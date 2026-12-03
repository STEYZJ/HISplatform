from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from sqlalchemy import func, select

from ..config import get_settings
from ..db import get_session_factory, init_db
from ..models import Run, utcnow
from .records import set_run_params

logger = logging.getLogger(__name__)


def _gpu_rows() -> list[tuple[int, int]]:
    try:
        import subprocess as sp

        output = sp.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.used",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    rows = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            rows.append((int(parts[0]), int(parts[1])))
    return rows


def choose_device(requested: str) -> tuple[str, str | None]:
    """Return (run.device, CUDA_VISIBLE_DEVICES value)."""
    requested = (requested or "auto").lower().strip()
    if requested == "cpu":
        return "cpu", ""
    if requested.startswith("cuda:"):
        index = requested.split(":", 1)[1]
        if index.isdigit():
            return "cuda:0", index
    if requested.isdigit():
        return "cuda:0", requested
    rows = _gpu_rows()
    if not rows:
        return "cpu", ""
    index = min(rows, key=lambda item: item[1])[0]
    return "cuda:0", str(index)


class RunScheduler:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._dead_since: dict[int, float] = {}
        self._kill_deadline: dict[int, float] = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="hsi-run-scheduler", daemon=True)
        self._thread.start()
        logger.info("RunScheduler started")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        init_db()
        self._reconcile()
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                logger.exception("RunScheduler tick failed")
            self._wake.wait(timeout=2.0)
            self._wake.clear()

    def _session(self):
        return get_session_factory()()

    def _reconcile(self) -> None:
        session = self._session()
        try:
            runs = session.scalars(
                select(Run).where(Run.status.in_(["starting", "running", "cancelling"]))
            ).all()
            for run in runs:
                if run.pid is None:
                    run.status = "cancelled" if run.cancel_requested else "failed"
                    run.error = run.error or "Run process was not started"
                    run.finished_at = utcnow()
                    continue
                alive = _pid_alive(run.pid)
                if not alive:
                    run.status = "cancelled" if run.cancel_requested else "failed"
                    run.error = run.error or "Run process exited before updating status"
                    run.finished_at = utcnow()
                    run.pid = None
            session.commit()
        finally:
            session.close()

    def _running_count(self, session) -> int:
        return int(
            session.scalar(
                select(func.count(Run.id)).where(
                    Run.status.in_(["starting", "running", "cancelling"])
                )
            )
            or 0
        )

    def _tick(self) -> None:
        settings = get_settings()
        session = self._session()
        try:
            self._handle_cancellations(session)
            max_runs = max(1, int(settings.max_concurrent_runs))
            if self._running_count(session) >= max_runs:
                self._reconcile_dead(session)
                session.commit()
                return
            run = session.scalar(
                select(Run)
                .where(Run.status == "queued")
                .order_by(Run.id.asc())
                .limit(1)
            )
            if run is None:
                self._reconcile_dead(session)
                session.commit()
                return
            self._launch(session, run, settings)
            session.commit()
        finally:
            session.close()

    def _handle_cancellations(self, session) -> None:
        runs = session.scalars(
            select(Run).where(Run.cancel_requested.is_(True), Run.status.in_(["starting", "running"]))
        ).all()
        now = time.time()
        for run in runs:
            if not run.pid:
                run.status = "cancelled"
                run.finished_at = utcnow()
                continue
            if run.id not in self._kill_deadline:
                try:
                    os.killpg(os.getpgid(run.pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                self._kill_deadline[run.id] = now + 8.0
                run.status = "cancelling"
                run.updated_at = utcnow()
            elif now >= self._kill_deadline[run.id]:
                try:
                    os.killpg(os.getpgid(run.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                run.status = "cancelled"
                run.finished_at = utcnow()
                run.pid = None
                self._kill_deadline.pop(run.id, None)

    def _reconcile_dead(self, session) -> None:
        runs = session.scalars(
            select(Run).where(Run.status.in_(["starting", "running"]))
        ).all()
        now = time.time()
        for run in runs:
            if not run.pid:
                continue
            if _pid_alive(run.pid):
                self._dead_since.pop(run.id, None)
                continue
            first = self._dead_since.setdefault(run.id, now)
            if now - first < 4.0:
                continue
            run.status = "cancelled" if run.cancel_requested else "failed"
            run.error = run.error or "Run process exited unexpectedly"
            run.finished_at = utcnow()
            run.pid = None
            self._dead_since.pop(run.id, None)

    def _launch(self, session, run: Run, settings) -> None:
        device, visible = choose_device(run.device)
        run.device = device
        set_run_params(session, run, "runtime", {"physical_gpu": visible or "cpu"})
        run.status = "starting"
        run.updated_at = utcnow()
        session.flush()

        log_path = settings.log_dir / f"run_{run.id}.scheduler.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(settings.root_dir / "backend"), env.get("PYTHONPATH", "")]
        ).strip(os.pathsep)
        env["PYTHONNOUSERSITE"] = "1"
        env["CUDA_VISIBLE_DEVICES"] = visible
        env["MPLBACKEND"] = "Agg"
        command = [sys.executable, "-m", "hsi_platform.runner", "--run-id", str(run.id)]
        log_handle = open(log_path, "a", encoding="utf-8", buffering=1)
        try:
            process = subprocess.Popen(
                command,
                cwd=str(settings.root_dir),
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
            run.pid = process.pid
            run.status = "running"
            run.started_at = utcnow()
            logger.info("Launched run %s pid=%s device=%s", run.id, process.pid, device)
        finally:
            log_handle.close()


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


_scheduler: RunScheduler | None = None


def get_scheduler() -> RunScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = RunScheduler()
    return _scheduler


def reset_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.stop()
    _scheduler = None
