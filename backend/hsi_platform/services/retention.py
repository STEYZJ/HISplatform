"""Data retention and housekeeping helpers.

All pruning functions are safe to call repeatedly. They accept ``dry_run``
where the effects are reportable before anything is removed. Filesystem
pruning never follows symbolic links. A non-positive retention period disables
that cleanup task instead of deleting everything.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_session_factory
from ..models import AuditEvent, Run, utcnow

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}
ACTIVE_LOG_NAMES = {"api.log", "minio.log", "orca-serve.log"}
ACTIVE_LOG_PATTERNS = ("*.scheduler.log",)
RUN_DIR_PATTERN = re.compile(r"^run_(\d+)$")
DEFAULT_RETENTION_INTERVAL_SECONDS = 6 * 60 * 60


def _setting_number(settings: Any, name: str, default: float) -> float:
    value = getattr(settings, name, default)
    if value is None:
        value = default
    return float(value)


def _cutoff(days: float | None = None, hours: float | None = None) -> datetime:
    now = utcnow()
    if days is not None:
        return now - timedelta(days=max(0.0, float(days)))
    if hours is not None:
        return now - timedelta(hours=max(0.0, float(hours)))
    return now


def _datetime_timestamp(value: datetime | None) -> float | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _result(
    cutoff: datetime,
    *,
    candidates: int,
    deleted: int,
    dry_run: bool,
    skipped: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "cutoff": cutoff.isoformat(),
        "candidates": int(candidates),
        "deleted": int(deleted),
        "dry_run": bool(dry_run),
        "skipped": bool(skipped),
    }
    payload.update(extra)
    return payload


def prune_audit_events(
    session: Session,
    days: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Delete audit events older than ``days`` (default 90)."""
    if days is None:
        days = getattr(get_settings(), "audit_retention_days", 90)
        if days is None:
            days = 90
    days = float(days)
    if days <= 0:
        return _result(
            utcnow(),
            candidates=0,
            deleted=0,
            dry_run=dry_run,
            skipped=True,
            days=days,
            reason="audit retention disabled (days <= 0)",
        )
    cutoff = utcnow() - timedelta(days=days)

    # SQLite stores DateTime values as naive UTC strings and returns naive
    # datetimes; compare using a naive UTC cutoff on that dialect.
    cutoff_db = cutoff
    try:
        dialect = session.get_bind().dialect.name
    except Exception:
        dialect = ""
    if dialect == "sqlite":
        cutoff_db = cutoff.replace(tzinfo=None)

    condition = AuditEvent.created_at < cutoff_db
    candidates = int(
        session.scalar(select(func.count(AuditEvent.id)).where(condition)) or 0
    )
    deleted = 0
    if not dry_run and candidates:
        result = session.execute(
            delete(AuditEvent)
            .where(condition)
            .execution_options(synchronize_session="fetch")
        )
        session.commit()
        deleted = int(result.rowcount or 0)
    return _result(
        cutoff,
        candidates=candidates,
        deleted=deleted,
        dry_run=dry_run,
        days=days,
    )


def _mtime(path: Path | str) -> float:
    return os.lstat(path).st_mtime


def _latest_tree_mtime(directory: Path) -> float:
    """Return the newest mtime of the directory and entries below it."""
    latest = _mtime(directory)
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                entries = list(iterator)
        except OSError:
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            latest = max(latest, float(info.st_mtime))
            if entry.is_dir(follow_symlinks=False) and not entry.is_symlink():
                stack.append(Path(entry.path))
    return latest


def prune_temp_files(
    settings: Any,
    hours: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove old files and leftover empty directories under data/tmp."""
    if hours is None:
        hours = _setting_number(settings, "temp_retention_hours", 24)
    hours = float(hours)
    root = Path(settings.data_dir) / "tmp"
    if hours <= 0:
        return _result(
            utcnow(),
            candidates=0,
            deleted=0,
            dry_run=dry_run,
            skipped=True,
            hours=hours,
            root=str(root),
            deleted_files=0,
            deleted_dirs=0,
            scanned=0,
            reason="temp retention disabled (hours <= 0)",
        )
    cutoff = utcnow() - timedelta(hours=hours)
    cutoff_ts = cutoff.timestamp()

    files_to_delete: list[Path] = []
    dirs_to_delete: list[Path] = []
    scanned = 0

    def scan_dir(directory: Path) -> tuple[bool, int]:
        """Return (removed_anything_below, surviving_entry_count)."""
        nonlocal scanned
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            return False, 1
        removed_any = False
        remaining = 0
        for entry in entries:
            scanned += 1
            try:
                if entry.is_symlink():
                    # Never follow or remove symbolic links.
                    remaining += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    child = Path(entry.path)
                    child_removed, child_remaining = scan_dir(child)
                    if child_remaining == 0 and (
                        child_removed or _mtime(child) < cutoff_ts
                    ):
                        dirs_to_delete.append(child)
                        removed_any = True
                    else:
                        remaining += 1
                elif entry.is_file(follow_symlinks=False):
                    path = Path(entry.path)
                    if _mtime(path) < cutoff_ts:
                        files_to_delete.append(path)
                        removed_any = True
                    else:
                        remaining += 1
                else:
                    remaining += 1
            except OSError:
                remaining += 1
        return removed_any, remaining

    if root.is_dir() and not root.is_symlink():
        scan_dir(root)

    candidates = len(files_to_delete) + len(dirs_to_delete)
    deleted_files = 0
    deleted_dirs = 0
    if not dry_run:
        for path in files_to_delete:
            try:
                path.unlink()
                deleted_files += 1
            except OSError:
                logger.warning("Failed to remove temp file %s", path, exc_info=True)
        # Children are collected before their parents; sort defensively.
        for path in sorted(dirs_to_delete, key=lambda item: len(item.parts), reverse=True):
            try:
                path.rmdir()
                deleted_dirs += 1
            except OSError:
                logger.warning("Failed to remove temp directory %s", path, exc_info=True)

    return _result(
        cutoff,
        candidates=candidates,
        deleted=deleted_files + deleted_dirs,
        dry_run=dry_run,
        hours=hours,
        root=str(root),
        deleted_files=deleted_files,
        deleted_dirs=deleted_dirs,
        scanned=scanned,
    )


def _is_active_log(name: str) -> bool:
    if name in ACTIVE_LOG_NAMES:
        return True
    return any(fnmatch.fnmatch(name, pattern) for pattern in ACTIVE_LOG_PATTERNS)


def prune_old_logs(
    settings: Any,
    days: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove old log files while preserving currently active logs."""
    if days is None:
        days = _setting_number(settings, "log_retention_days", 14)
    days = float(days)
    log_dir = Path(settings.log_dir)
    if days <= 0:
        return _result(
            utcnow(),
            candidates=0,
            deleted=0,
            dry_run=dry_run,
            skipped=True,
            days=days,
            root=str(log_dir),
            skipped_active=0,
            reason="log retention disabled (days <= 0)",
        )
    cutoff = utcnow() - timedelta(days=days)
    cutoff_ts = cutoff.timestamp()

    candidates: list[Path] = []
    skipped_active = 0
    if log_dir.is_dir() and not log_dir.is_symlink():
        try:
            with os.scandir(log_dir) as iterator:
                entries = list(iterator)
        except OSError:
            entries = []
        for entry in entries:
            if _is_active_log(entry.name):
                skipped_active += 1
                continue
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                if _mtime(path) < cutoff_ts:
                    candidates.append(path)
            except OSError:
                continue

    deleted = 0
    if not dry_run:
        for path in candidates:
            try:
                path.unlink()
                deleted += 1
            except OSError:
                logger.warning("Failed to remove old log %s", path, exc_info=True)

    return _result(
        cutoff,
        candidates=len(candidates),
        deleted=deleted,
        dry_run=dry_run,
        days=days,
        root=str(log_dir),
        skipped_active=skipped_active,
    )


def prune_work_dirs(
    session: Session,
    settings: Any,
    days: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove stale work directories for terminal runs only.

    Expiry is based on ``Run.finished_at`` (and conservatively the newest mtime
    inside the directory, whichever is newer), never on the directory mtime
    alone. If ``finished_at`` is missing, the directory's newest mtime is used.
    """
    if days is None:
        days = _setting_number(settings, "log_retention_days", 14)
    days = float(days)
    work_dir = Path(settings.work_dir)
    if days <= 0:
        return _result(
            utcnow(),
            candidates=0,
            deleted=0,
            dry_run=dry_run,
            skipped=True,
            days=days,
            root=str(work_dir),
            reason="work directory retention disabled (days <= 0)",
        )
    cutoff = utcnow() - timedelta(days=days)
    cutoff_ts = cutoff.timestamp()

    candidates: list[tuple[int, Path]] = []
    if work_dir.is_dir() and not work_dir.is_symlink():
        try:
            with os.scandir(work_dir) as iterator:
                entries = list(iterator)
        except OSError:
            entries = []
        for entry in entries:
            match = RUN_DIR_PATTERN.match(entry.name)
            if not match:
                continue
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                run_id = int(match.group(1))
                run = session.get(Run, run_id)
                if run is None or run.status not in TERMINAL_RUN_STATUSES:
                    continue
                latest_mtime = _latest_tree_mtime(path)
                finished_ts = _datetime_timestamp(run.finished_at)
                if finished_ts is None:
                    effective_ts = latest_mtime
                else:
                    effective_ts = max(finished_ts, latest_mtime)
                if effective_ts >= cutoff_ts:
                    continue
                candidates.append((run_id, path))
            except (OSError, ValueError):
                continue

    deleted = 0
    if not dry_run:
        for _run_id, path in candidates:
            try:
                shutil.rmtree(path)
                deleted += 1
            except OSError:
                logger.warning("Failed to remove work directory %s", path, exc_info=True)

    return _result(
        cutoff,
        candidates=len(candidates),
        deleted=deleted,
        dry_run=dry_run,
        days=days,
        root=str(work_dir),
    )


def run_retention(
    session: Session | None = None,
    settings: Any | None = None,
    dry_run: bool = False,
    *,
    audit_days: float | None = None,
    temp_hours: float | None = None,
    log_days: float | None = None,
    work_days: float | None = None,
) -> dict[str, Any]:
    """Run all retention tasks and return a combined summary."""
    settings = settings or get_settings()
    owned_session = session is None
    if session is None:
        session = get_session_factory()()

    sections: dict[str, Any] = {}
    errors: list[dict[str, str]] = []

    def run_section(name: str, fn) -> None:
        try:
            sections[name] = fn()
        except Exception as exc:  # keep other cleanup tasks running
            logger.exception("Retention task %s failed", name)
            try:
                session.rollback()
            except Exception:
                pass
            sections[name] = {"error": str(exc)}
            errors.append({"task": name, "error": str(exc)})

    try:
        run_section(
            "audit",
            lambda: prune_audit_events(session, days=audit_days, dry_run=dry_run),
        )
        run_section(
            "temp",
            lambda: prune_temp_files(settings, hours=temp_hours, dry_run=dry_run),
        )
        run_section(
            "logs",
            lambda: prune_old_logs(settings, days=log_days, dry_run=dry_run),
        )
        run_section(
            "work",
            lambda: prune_work_dirs(
                session, settings, days=work_days, dry_run=dry_run
            ),
        )
    finally:
        if owned_session:
            session.close()

    def _count(key: str) -> int:
        section = sections.get(key) or {}
        value = section.get(key)
        return int(value) if isinstance(value, (int, float)) else 0

    totals = {
        "deleted": sum(_count("deleted") for name in ("audit", "temp", "logs", "work")),
        "candidates": sum(
            _count("candidates") for name in ("audit", "temp", "logs", "work")
        ),
    }
    return {
        "dry_run": bool(dry_run),
        "audit": sections.get("audit", {}),
        "temp": sections.get("temp", {}),
        "logs": sections.get("logs", {}),
        "work": sections.get("work", {}),
        "totals": totals,
        "errors": errors,
    }


_worker_lock = threading.Lock()
_shared_worker: "RetentionWorker | None" = None


class RetentionWorker:
    """Daemon thread that runs retention once at startup and periodically after.

    Only one retention thread may run per process. Creating additional worker
    instances and calling ``start()`` returns the already-running singleton
    instead of spawning a duplicate thread.
    """

    def __init__(
        self,
        interval_seconds: float = DEFAULT_RETENTION_INTERVAL_SECONDS,
    ) -> None:
        self.interval_seconds = max(0.01, float(interval_seconds))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._stop_timed_out = False

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def stop_timed_out(self) -> bool:
        return bool(self._stop_timed_out and self.is_running)

    def _execute(self) -> dict[str, Any] | None:
        session = None
        try:
            session = get_session_factory()()
            summary = run_retention(session=session)
            logger.info("Retention run completed: %s", summary.get("totals"))
            return summary
        except Exception:
            logger.exception("Retention run failed")
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    pass
            return None
        finally:
            if session is not None:
                session.close()

    def _loop(self) -> None:
        self._execute()
        while not self._stop_event.wait(self.interval_seconds):
            self._execute()

    def start(self) -> "RetentionWorker":
        global _shared_worker
        with _worker_lock:
            active = _shared_worker
            if active is not None and active is not self and active.is_running:
                logger.info("RetentionWorker already running; reusing active worker")
                return active
            if self.is_running:
                return self
            self._stop_timed_out = False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="hsi-retention-worker",
                daemon=True,
            )
            self._thread.start()
            _shared_worker = self
            logger.info("RetentionWorker started (interval=%.1fs)", self.interval_seconds)
            return self

    def stop(self, timeout: float = 10.0) -> bool:
        global _shared_worker
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, float(timeout)))
            if thread.is_alive():
                self._stop_timed_out = True
                logger.warning(
                    "RetentionWorker did not stop within %.1fs; keeping thread reference",
                    timeout,
                )
                return False
        self._thread = None
        self._stop_timed_out = False
        with _worker_lock:
            if _shared_worker is self:
                _shared_worker = None
        logger.info("RetentionWorker stopped")
        return True


def start_retention_worker(
    interval_seconds: float = DEFAULT_RETENTION_INTERVAL_SECONDS,
) -> RetentionWorker:
    global _shared_worker
    with _worker_lock:
        worker = _shared_worker
        if worker is None:
            worker = RetentionWorker(interval_seconds=interval_seconds)
            _shared_worker = worker
        elif not worker.is_running:
            worker.interval_seconds = max(0.01, float(interval_seconds))
    return worker.start()


def stop_retention_worker(timeout: float = 10.0) -> bool:
    global _shared_worker
    with _worker_lock:
        worker = _shared_worker
    if worker is None:
        return True
    stopped = worker.stop(timeout=timeout)
    if stopped:
        with _worker_lock:
            if _shared_worker is worker:
                _shared_worker = None
    return stopped
