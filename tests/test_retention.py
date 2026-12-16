from __future__ import annotations

import os
import time
from datetime import timedelta

from sqlalchemy import func, select

from hsi_platform.config import get_settings
from hsi_platform.db import get_session_factory
from hsi_platform.models import AuditEvent, Run, utcnow
from hsi_platform.services.retention import (
    RetentionWorker,
    prune_audit_events,
    prune_old_logs,
    prune_temp_files,
    prune_work_dirs,
    run_retention,
)


def _session():
    return get_session_factory()()


def _set_mtime(path, timestamp: float) -> None:
    os.utime(path, (timestamp, timestamp))


def test_prune_audit_events_deletes_old_and_respects_dry_run(isolated_platform):
    session = _session()
    try:
        now = utcnow()
        old = AuditEvent(
            kind="test",
            message="old-default-retention",
            created_at=now - timedelta(days=120),
        )
        recent = AuditEvent(
            kind="test",
            message="recent",
            created_at=now - timedelta(days=1),
        )
        session.add_all([old, recent])
        session.commit()

        dry = prune_audit_events(session, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["candidates"] == 1
        assert dry["deleted"] == 0
        assert dry["cutoff"]
        assert session.scalar(select(func.count(AuditEvent.id))) == 2

        result = prune_audit_events(session)
        assert result["candidates"] == 1
        assert result["deleted"] == 1
        session.expire_all()
        messages = [row.message for row in session.scalars(select(AuditEvent)).all()]
        assert messages == ["recent"]
    finally:
        session.close()

    # The deletion is committed and visible from a fresh session.
    fresh = _session()
    try:
        assert fresh.scalar(select(func.count(AuditEvent.id))) == 1
    finally:
        fresh.close()


def test_prune_temp_files_removes_old_files_and_empty_dirs(isolated_platform):
    settings = get_settings()
    # Settings.data_dir is derived from root_dir; point it at the temp root.
    settings.root_dir = isolated_platform
    root = settings.data_dir / "tmp"
    root.mkdir(parents=True, exist_ok=True)
    old_ts = time.time() - 48 * 3600

    old_file = root / "old.tmp"
    old_file.write_text("old", encoding="utf-8")
    _set_mtime(old_file, old_ts)

    new_file = root / "new.tmp"
    new_file.write_text("new", encoding="utf-8")

    old_empty_dir = root / "old_empty"
    old_empty_dir.mkdir()
    _set_mtime(old_empty_dir, old_ts)

    nested = root / "nested"
    nested_sub = nested / "sub"
    nested_sub.mkdir(parents=True)
    nested_old_file = nested_sub / "old.bin"
    nested_old_file.write_text("nested-old", encoding="utf-8")
    _set_mtime(nested_old_file, old_ts)
    _set_mtime(nested_sub, old_ts)
    _set_mtime(nested, old_ts)

    new_dir = root / "new_dir"
    new_dir.mkdir()
    new_nested = new_dir / "keep.tmp"
    new_nested.write_text("keep", encoding="utf-8")

    outside = isolated_platform / "outside"
    outside.mkdir()
    outside_file = outside / "keep.bin"
    outside_file.write_text("outside", encoding="utf-8")
    _set_mtime(outside_file, old_ts)
    link = root / "link_to_outside"
    os.symlink(outside, link)

    dry = prune_temp_files(settings, hours=24, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["deleted"] == 0
    assert dry["candidates"] == 5
    assert old_file.exists()
    assert old_empty_dir.exists()
    assert nested_old_file.exists()

    result = prune_temp_files(settings, hours=24)
    assert result["candidates"] == 5
    assert result["deleted"] == 5
    assert result["deleted_files"] == 2
    assert result["deleted_dirs"] == 3
    assert not old_file.exists()
    assert not old_empty_dir.exists()
    assert not nested.exists()
    assert new_file.exists()
    assert new_dir.is_dir()
    assert new_nested.exists()
    # Symlinks are never followed or removed.
    assert link.is_symlink()
    assert outside_file.exists()


def test_prune_work_dirs_only_deletes_old_terminal_runs(isolated_platform):
    settings = get_settings()
    session = _session()
    try:
        runs = [
            Run(name="completed-old", status="completed"),
            Run(name="failed-old", status="failed"),
            Run(name="cancelled-new", status="cancelled"),
            Run(name="running-old", status="running"),
            Run(name="queued-old", status="queued"),
        ]
        session.add_all(runs)
        session.commit()
        ids = {run.name: run.id for run in runs}
        assert all(ids.values())

        old_ts = time.time() - 30 * 86400
        paths = {}
        for name, run_id in ids.items():
            path = settings.work_dir / f"run_{run_id}"
            path.mkdir(parents=True, exist_ok=True)
            paths[name] = path
            if name == "cancelled-new":
                _set_mtime(path, time.time())
            else:
                _set_mtime(path, old_ts)

        unknown_dir = settings.work_dir / "run_999999"
        unknown_dir.mkdir()
        _set_mtime(unknown_dir, old_ts)
        launch_dir = settings.work_dir / "launch"
        launch_dir.mkdir()
        _set_mtime(launch_dir, old_ts)

        dry = prune_work_dirs(session, settings, days=14, dry_run=True)
        assert dry["candidates"] == 2
        assert dry["deleted"] == 0
        assert paths["completed-old"].exists()
        assert paths["failed-old"].exists()

        result = prune_work_dirs(session, settings, days=14)
        assert result["candidates"] == 2
        assert result["deleted"] == 2
        assert not paths["completed-old"].exists()
        assert not paths["failed-old"].exists()
        assert paths["cancelled-new"].exists()
        assert paths["running-old"].exists()
        assert paths["queued-old"].exists()
        assert unknown_dir.exists()
        assert launch_dir.exists()
    finally:
        session.close()


def test_prune_old_logs_preserves_active_logs(isolated_platform):
    settings = get_settings()
    log_dir = settings.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    old_ts = time.time() - 30 * 86400

    api_log = log_dir / "api.log"
    minio_log = log_dir / "minio.log"
    old_log = log_dir / "old.log"
    rotated_log = log_dir / "old.log.1"
    new_log = log_dir / "new.log"
    for path in (api_log, minio_log, old_log, rotated_log):
        path.write_text(path.name, encoding="utf-8")
        _set_mtime(path, old_ts)
    new_log.write_text("new", encoding="utf-8")

    dry = prune_old_logs(settings, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["candidates"] == 2
    assert dry["deleted"] == 0
    assert dry["skipped_active"] == 2
    assert old_log.exists()

    result = prune_old_logs(settings)
    assert result["candidates"] == 2
    assert result["deleted"] == 2
    assert api_log.exists()
    assert minio_log.exists()
    assert new_log.exists()
    assert not old_log.exists()
    assert not rotated_log.exists()


def test_run_retention_combined_dry_run(isolated_platform):
    settings = get_settings()
    settings.root_dir = isolated_platform
    session = _session()
    try:
        session.add(
            AuditEvent(
                kind="test",
                message="old",
                created_at=utcnow() - timedelta(days=200),
            )
        )
        session.commit()
    finally:
        session.close()

    tmp_dir = settings.data_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    old_tmp = tmp_dir / "old.tmp"
    old_tmp.write_text("old", encoding="utf-8")
    _set_mtime(old_tmp, time.time() - 48 * 3600)

    session = _session()
    try:
        summary = run_retention(
            session=session,
            settings=settings,
            dry_run=True,
            audit_days=90,
            temp_hours=24,
        )
    finally:
        session.close()
    assert summary["dry_run"] is True
    assert summary["audit"]["candidates"] == 1
    assert summary["temp"]["candidates"] == 1
    assert summary["totals"]["deleted"] == 0
    assert summary["errors"] == []
    assert old_tmp.exists()

    fresh = _session()
    try:
        assert fresh.scalar(select(func.count(AuditEvent.id))) == 1
    finally:
        fresh.close()


def test_retention_worker_runs_once_and_stops(isolated_platform):
    settings = get_settings()
    settings.root_dir = isolated_platform
    session = _session()
    try:
        session.add(
            AuditEvent(
                kind="test",
                message="worker-old",
                created_at=utcnow() - timedelta(days=150),
            )
        )
        session.commit()
    finally:
        session.close()

    worker = RetentionWorker(interval_seconds=3600)
    worker.start()
    worker.start()  # idempotent while running
    assert worker.is_running

    deadline = time.monotonic() + 5.0
    remaining = 1
    try:
        while time.monotonic() < deadline:
            check = _session()
            try:
                remaining = int(
                    check.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.message == "worker-old"
                        )
                    )
                    or 0
                )
            finally:
                check.close()
            if remaining == 0:
                break
            time.sleep(0.05)
    finally:
        worker.stop()
    assert not worker.is_running
    assert remaining == 0


def test_prune_old_logs_preserves_orca_and_scheduler_logs(isolated_platform):
    settings = get_settings()
    log_dir = settings.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    old_ts = time.time() - 30 * 86400

    protected = [
        log_dir / "orca-serve.log",
        log_dir / "nightly.scheduler.log",
    ]
    stale = log_dir / "stale.log"
    for path in protected + [stale]:
        path.write_text(path.name, encoding="utf-8")
        _set_mtime(path, old_ts)

    dry = prune_old_logs(settings, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["candidates"] == 1
    assert dry["skipped_active"] == 2
    assert stale.exists()

    result = prune_old_logs(settings)
    assert result["candidates"] == 1
    assert result["deleted"] == 1
    assert result["skipped_active"] == 2
    for path in protected:
        assert path.exists()
    assert not stale.exists()


def test_prune_work_dirs_uses_finished_at_and_nested_mtime(isolated_platform):
    settings = get_settings()
    session = _session()
    try:
        now = utcnow()
        long_run = Run(
            name="long-completed",
            status="completed",
            finished_at=now - timedelta(days=1),
        )
        old_finished_new_file = Run(
            name="old-finished-new-file",
            status="completed",
            finished_at=now - timedelta(days=30),
        )
        old_finished = Run(
            name="old-finished",
            status="failed",
            finished_at=now - timedelta(days=30),
        )
        old_finished_running = Run(
            name="old-finished-but-running",
            status="running",
            finished_at=now - timedelta(days=30),
        )
        session.add_all(
            [long_run, old_finished_new_file, old_finished, old_finished_running]
        )
        session.commit()
        ids = {
            run.name: run.id
            for run in (long_run, old_finished_new_file, old_finished, old_finished_running)
        }

        old_ts = time.time() - 30 * 86400
        paths = {}
        for name, run_id in ids.items():
            path = settings.work_dir / f"run_{run_id}"
            path.mkdir(parents=True, exist_ok=True)
            paths[name] = path

        # Nested file is recent even though the directory mtime is old.
        nested = paths["old-finished-new-file"] / "nested"
        nested.mkdir()
        recent_file = nested / "metrics.json"
        recent_file.write_text("{}", encoding="utf-8")
        _set_mtime(nested, old_ts)
        _set_mtime(paths["old-finished-new-file"], old_ts)
        _set_mtime(paths["old-finished"], old_ts)
        _set_mtime(paths["old-finished-but-running"], old_ts)
        _set_mtime(paths["long-completed"], old_ts)

        dry = prune_work_dirs(session, settings, days=14, dry_run=True)
        assert dry["candidates"] == 1
        assert dry["deleted"] == 0
        assert paths["old-finished"].exists()

        result = prune_work_dirs(session, settings, days=14)
        assert result["candidates"] == 1
        assert result["deleted"] == 1
        assert not paths["old-finished"].exists()
        assert paths["long-completed"].exists()
        assert paths["old-finished-new-file"].exists()
        assert recent_file.exists()
        assert paths["old-finished-but-running"].exists()
    finally:
        session.close()


def test_non_positive_retention_periods_disable_cleanup(isolated_platform):
    settings = get_settings()
    session = _session()
    try:
        now = utcnow()
        old_audit = AuditEvent(
            kind="test",
            message="old-disabled",
            created_at=now - timedelta(days=200),
        )
        old_run = Run(
            name="disabled-old",
            status="completed",
            finished_at=now - timedelta(days=60),
        )
        session.add_all([old_audit, old_run])
        session.commit()
        run_id = old_run.id

        tmp_dir = settings.data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        old_tmp = tmp_dir / "old.tmp"
        old_tmp.write_text("old", encoding="utf-8")
        _set_mtime(old_tmp, time.time() - 48 * 3600)

        log_dir = settings.log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        old_log = log_dir / "old.log"
        old_log.write_text("old", encoding="utf-8")
        _set_mtime(old_log, time.time() - 30 * 86400)

        work_path = settings.work_dir / f"run_{run_id}"
        work_path.mkdir(parents=True, exist_ok=True)
        _set_mtime(work_path, time.time() - 30 * 86400)

        audit_result = prune_audit_events(session, days=0)
        assert audit_result["skipped"] is True
        assert audit_result["deleted"] == 0
        temp_result = prune_temp_files(settings, hours=0)
        assert temp_result["skipped"] is True
        assert temp_result["deleted"] == 0
        log_result = prune_old_logs(settings, days=-1)
        assert log_result["skipped"] is True
        assert log_result["deleted"] == 0
        work_result = prune_work_dirs(session, settings, days=-2)
        assert work_result["skipped"] is True
        assert work_result["deleted"] == 0

        summary = run_retention(
            session=session,
            settings=settings,
            audit_days=0,
            temp_hours=0,
            log_days=0,
            work_days=0,
        )
        assert summary["totals"]["deleted"] == 0
        assert all(
            summary[name]["skipped"] is True
            for name in ("audit", "temp", "logs", "work")
        )
        assert summary["errors"] == []

        session.expire_all()
        assert session.scalar(
            select(func.count(AuditEvent.id)).where(
                AuditEvent.message == "old-disabled"
            )
        ) == 1
        assert old_tmp.exists()
        assert old_log.exists()
        assert work_path.exists()
    finally:
        session.close()


def test_retention_worker_module_singleton(isolated_platform):
    import threading

    from hsi_platform.services.retention import (
        RetentionWorker,
        start_retention_worker,
        stop_retention_worker,
    )

    worker = start_retention_worker(interval_seconds=3600)
    try:
        assert worker.start() is worker
        again = start_retention_worker(interval_seconds=3600)
        assert again is worker
        other = RetentionWorker(interval_seconds=3600)
        returned = other.start()
        assert returned is worker
        live = [
            thread
            for thread in threading.enumerate()
            if thread.name == "hsi-retention-worker" and thread.is_alive()
        ]
        assert len(live) == 1
        assert worker.is_running
    finally:
        assert stop_retention_worker(timeout=5) is True
    assert not worker.is_running


def test_retention_worker_stop_timeout_keeps_thread_reference(isolated_platform):
    import threading

    worker = RetentionWorker(interval_seconds=3600)
    release = threading.Event()

    def slow_execute():
        release.wait(timeout=5)
        return None

    worker._execute = slow_execute  # type: ignore[method-assign]
    assert worker.start() is worker
    try:
        stopped = worker.stop(timeout=0.05)
        assert stopped is False
        assert worker.is_running is True
        assert worker._thread is not None
        assert worker.stop_timed_out is True
    finally:
        release.set()
        assert worker.stop(timeout=5) is True
    assert not worker.is_running
    assert worker._thread is None
    assert worker.stop_timed_out is False
