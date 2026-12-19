from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_session_factory, init_db
from .models import Artifact, Run, utcnow
from .services.files import put_path_as_file
from .services.object_store import get_object_store
from .services.model_assets import create_asset_for_run
from .services import notifications as _notifications
from .services.resources import ResourceSampler, gpu_index_for_run, save_run_resources
from .services.runner_external import run_external_inference, run_external_training
from .training.trainer import run_training


ACTIVE_STATUSES = ("queued", "starting", "running", "cancelling")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")


def dispatch_run_notification_thread(*args, **kwargs):
    """Indirection so tests can monkeypatch either this module or the service."""
    return _notifications.dispatch_run_notification_thread(*args, **kwargs)


def _notify_run_safely(run_id: int, status: str) -> None:
    try:
        dispatch_run_notification_thread(run_id, status)
    except Exception:
        pass


class Tee:
    def __init__(self, *streams) -> None:
        self.streams = streams

    def write(self, data: str) -> int:
        for stream in self.streams:
            try:
                stream.write(data)
                stream.flush()
            except Exception:
                pass
        return len(data)

    def flush(self) -> None:
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass


def _upload_log(session: Session, run: Run, store, log_path: Path) -> None:
    if not log_path.is_file():
        return
    try:
        key = f"runs/{run.id}/logs/train.log"
        record = put_path_as_file(session, key, log_path, filename="train.log", store=store)
        session.add(
            Artifact(
                run_id=run.id,
                file_id=record.id,
                kind="log",
                name="train.log",
            )
        )
        session.flush()
    except Exception:
        pass


def execute_run(run_id: int) -> int:
    settings = get_settings()
    init_db()
    session = get_session_factory()()
    work_dir = settings.work_dir / f"run_{run_id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    log_path = work_dir / "train.log"
    log_handle = open(log_path, "a", encoding="utf-8", buffering=1)
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout = Tee(old_stdout, log_handle)
    sys.stderr = Tee(old_stderr, log_handle)
    started = time.time()
    sampler: ResourceSampler | None = None
    try:
        run = session.get(Run, run_id)
        if run is None:
            print(f"run {run_id} not found", flush=True)
            return 2
        if run.status in TERMINAL_STATUSES:
            print(f"run {run_id} is already {run.status}; refusing to overwrite", flush=True)
            return 0
        if run.cancel_requested:
            result = session.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status.in_(ACTIVE_STATUSES),
                    Run.cancel_requested.is_(True),
                )
                .values(
                    status="cancelled",
                    finished_at=utcnow(),
                    updated_at=utcnow(),
                    error=run.error or "cancelled before start",
                )
                .execution_options(synchronize_session=False)
            )
            session.commit()
            if int(result.rowcount or 0) == 1:
                _notify_run_safely(run_id, "cancelled")
            return 0
        result = session.execute(
            update(Run)
            .where(
                Run.id == run_id,
                Run.status.in_(("queued", "starting", "running")),
                Run.cancel_requested.is_(False),
            )
            .values(
                status="running",
                started_at=utcnow(),
                updated_at=utcnow(),
                pid=os.getpid(),
            )
            .execution_options(synchronize_session=False)
        )
        session.commit()
        if int(result.rowcount or 0) != 1:
            session.expire_all()
            current = session.get(Run, run_id)
            if current is None:
                print(f"run {run_id} disappeared before start", flush=True)
                return 0
            if current.status in TERMINAL_STATUSES:
                print(
                    f"run {run_id} changed to {current.status} before start; not overwriting",
                    flush=True,
                )
                return 0
            if current.cancel_requested:
                cancelled = session.execute(
                    update(Run)
                    .where(
                        Run.id == run_id,
                        Run.status.in_(ACTIVE_STATUSES),
                        Run.cancel_requested.is_(True),
                    )
                    .values(
                        status="cancelled",
                        finished_at=utcnow(),
                        updated_at=utcnow(),
                        error=current.error or "cancelled before start",
                    )
                    .execution_options(synchronize_session=False)
                )
                session.commit()
                if int(cancelled.rowcount or 0) == 1:
                    _notify_run_safely(run_id, "cancelled")
                return 0
            print(f"run {run_id} could not be claimed (status={current.status})", flush=True)
            return 1
        session.expire_all()
        run = session.get(Run, run_id)
        assert run is not None
        sampler = ResourceSampler(gpu_index_for_run(session, run.id))
        sampler.start()
        print(f"=== HISplatform run {run.id} ===", flush=True)
        print(f"model_id={run.model_id} dataset_version_id={run.dataset_version_id} split_id={run.split_id}", flush=True)
        model_record = run.model_id
        from .models import ModelRegistry

        model = session.get(ModelRegistry, model_record) if model_record else None
        if model is None:
            raise ValueError("Run has no model")
        store = get_object_store()
        if run.kind == "inference":
            if model.source_type == "native":
                from .training.inference import run_inference

                summary = run_inference(session, run, store, work_dir)
            else:
                summary = run_external_inference(session, run, store, work_dir)
        elif model.source_type == "native":
            summary = run_training(session, run, store, work_dir)
        else:
            summary = run_external_training(session, run, store, work_dir)
        session.expire_all()
        run = session.get(Run, run_id)
        assert run is not None
        final_status = "cancelled" if run.cancel_requested else "completed"
        result = session.execute(
            update(Run)
            .where(Run.id == run_id, Run.status.in_(ACTIVE_STATUSES))
            .values(
                status=final_status,
                finished_at=utcnow(),
                duration_sec=time.time() - started,
                pid=None,
                error="",
                updated_at=utcnow(),
            )
            .execution_options(synchronize_session=False)
        )
        if int(result.rowcount or 0) == 1:
            session.expire_all()
            run = session.get(Run, run_id)
            assert run is not None
            if run.kind == "train" and final_status == "completed":
                try:
                    create_asset_for_run(session, run)
                except Exception:
                    print("warning: could not create model asset", flush=True)
            _upload_log(session, run, store, log_path)
            session.commit()
            _notify_run_safely(run_id, final_status)
            print(f"=== run {run_id} {final_status} in {run.duration_sec:.1f}s ===", flush=True)
        else:
            # Another writer already set a terminal state; do not overwrite it.
            session.rollback()
            current = session.get(Run, run_id)
            actual = current.status if current is not None else final_status
            print(
                f"run {run_id} already finalized as {actual}; preserving state",
                flush=True,
            )
            if current is not None and current.status == "completed" and current.kind == "train":
                try:
                    create_asset_for_run(session, current)
                    session.commit()
                except Exception:
                    session.rollback()
            _notify_run_safely(run_id, actual)
        return 0
    except Exception as exc:
        session.rollback()
        run = session.get(Run, run_id)
        final_status: str | None = None
        if run is not None:
            if run.status in TERMINAL_STATUSES and not run.cancel_requested:
                final_status = run.status
            else:
                desired = "cancelled" if (run.cancel_requested or run.status == "cancelled") else "failed"
                error_text = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"[-20000:]
                result = session.execute(
                    update(Run)
                    .where(
                        Run.id == run_id,
                        Run.status.in_(ACTIVE_STATUSES),
                    )
                    .values(
                        status=desired,
                        finished_at=utcnow(),
                        duration_sec=time.time() - started,
                        pid=None,
                        error=error_text,
                        updated_at=utcnow(),
                    )
                    .execution_options(synchronize_session=False)
                )
                if int(result.rowcount or 0) == 1:
                    final_status = desired
                    session.expire_all()
                    run = session.get(Run, run_id)
                    if run is not None:
                        try:
                            _upload_log(session, run, get_object_store(), log_path)
                        except Exception:
                            pass
                    session.commit()
                else:
                    session.rollback()
                    current = session.get(Run, run_id)
                    final_status = current.status if current is not None else desired
        if final_status is not None:
            _notify_run_safely(run_id, final_status)
        print(traceback.format_exc(), file=old_stderr, flush=True)
        return 1
    finally:
        if sampler is not None:
            stats = sampler.stop()
            try:
                save_run_resources(session, run_id, stats)
                session.commit()
            except Exception:
                session.rollback()
        sys.stdout, sys.stderr = old_stdout, old_stderr
        log_handle.close()
        session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute one HISplatform run")
    parser.add_argument("--run-id", type=int, required=True)
    args = parser.parse_args(argv)
    return execute_run(args.run_id)


if __name__ == "__main__":
    raise SystemExit(main())
