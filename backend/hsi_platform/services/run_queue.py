from __future__ import annotations

import logging
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from sqlalchemy import func, select

from ..config import get_settings
from ..db import get_session_factory, init_db
from ..models import Run, RunResource, utcnow
from .records import set_run_params

logger = logging.getLogger(__name__)


def _gpu_rows() -> list[tuple[int, int, int]]:
    try:
        import subprocess as sp

        output = sp.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.used,memory.total",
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
        if len(parts) >= 3 and all(part.isdigit() for part in parts[:3]):
            rows.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return rows


def choose_device(requested: str, required_mb: int = 0) -> tuple[str, str | None]:
    """Return (run.device, CUDA_VISIBLE_DEVICES value).

    ``required_mb`` is an optional historical peak estimate. When set, a GPU
    without enough free memory is not selected; ``wait`` asks the scheduler to
    keep the run queued instead of risking an OOM alongside other work.
    """
    requested = (requested or "auto").lower().strip()
    if requested == "cpu":
        return "cpu", ""
    rows = _gpu_rows()
    if requested.startswith("cuda:"):
        index = requested.split(":", 1)[1]
        if index.isdigit():
            if required_mb and rows:
                match = next((item for item in rows if item[0] == int(index)), None)
                if match and match[2] - match[1] < required_mb:
                    return "wait", ""
            return "cuda:0", index
    if requested.isdigit():
        if required_mb and rows:
            match = next((item for item in rows if item[0] == int(requested)), None)
            if match and match[2] - match[1] < required_mb:
                return "wait", ""
        return "cuda:0", requested
    if not rows:
        return "cpu", ""
    candidates = [row for row in rows if not required_mb or row[2] - row[1] >= required_mb]
    if not candidates:
        return "wait", ""
    index = min(candidates, key=lambda item: item[1])[0]
    return "cuda:0", str(index)


def _estimate_gpu_mb(session, run: Run) -> int:
    if run.device == "cpu":
        return 0
    average = session.scalar(
        select(func.avg(RunResource.gpu_memory_peak_mb))
        .join(Run, Run.id == RunResource.run_id)
        .where(
            Run.model_id == run.model_id,
            Run.status == "completed",
            RunResource.gpu_memory_peak_mb.isnot(None),
        )
    )
    if average is None:
        return 0
    return int(float(average) * 1.15) + 512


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
                if run.pid is None and not run.tmux_session:
                    run.status = "cancelled" if run.cancel_requested else "failed"
                    run.error = run.error or "Run process was not started"
                    run.finished_at = utcnow()
                    continue
                alive = _run_alive(run)
                if not alive:
                    run.status = "cancelled" if run.cancel_requested else "failed"
                    run.error = run.error or "Run process exited before updating status"
                    run.finished_at = utcnow()
                    run.pid = None
                    run.tmux_session = None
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
            select(Run).where(
                Run.cancel_requested.is_(True),
                Run.status.in_(["starting", "running", "cancelling"]),
            )
        ).all()
        now = time.time()
        for run in runs:
            if not run.pid and not run.tmux_session:
                run.status = "cancelled"
                run.finished_at = utcnow()
                continue
            if run.id not in self._kill_deadline:
                if run.tmux_session:
                    _tmux_kill(run.tmux_session)
                else:
                    try:
                        os.killpg(os.getpgid(run.pid), signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                self._kill_deadline[run.id] = now + 8.0
                run.status = "cancelling"
                run.updated_at = utcnow()
            elif now >= self._kill_deadline[run.id]:
                if run.tmux_session:
                    _tmux_kill(run.tmux_session)
                else:
                    try:
                        os.killpg(os.getpgid(run.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                run.status = "cancelled"
                run.finished_at = utcnow()
                run.pid = None
                run.tmux_session = None
                self._kill_deadline.pop(run.id, None)

    def _reconcile_dead(self, session) -> None:
        runs = session.scalars(
            select(Run).where(Run.status.in_(["starting", "running", "cancelling"]))
        ).all()
        now = time.time()
        for run in runs:
            if not run.pid and not run.tmux_session:
                continue
            if _run_alive(run):
                self._dead_since.pop(run.id, None)
                continue
            first = self._dead_since.setdefault(run.id, now)
            if now - first < 4.0:
                continue
            run.status = "cancelled" if run.cancel_requested else "failed"
            run.error = run.error or "Run process exited unexpectedly"
            run.finished_at = utcnow()
            run.pid = None
            run.tmux_session = None
            self._dead_since.pop(run.id, None)

    def _launch(self, session, run: Run, settings) -> bool:
        required_mb = _estimate_gpu_mb(session, run)
        device, visible = choose_device(run.device, required_mb)
        if device == "wait":
            logger.info(
                "Run %s stays queued: no GPU with %s MB free",
                run.id, required_mb,
            )
            return False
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

        if settings.runner_mode == "tmux" and shutil.which("tmux"):
            session_name = f"{settings.tmux_session_prefix}-{run.id}"
            _tmux_kill(session_name)
            script = settings.work_dir / "launch" / f"run_{run.id}.sh"
            script.parent.mkdir(parents=True, exist_ok=True)
            exports = ("PYTHONPATH", "PYTHONNOUSERSITE", "CUDA_VISIBLE_DEVICES", "MPLBACKEND")
            lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
            lines.extend(f"export {key}={shlex.quote(env.get(key, ''))}" for key in exports)
            lines.append(f"cd {shlex.quote(str(settings.root_dir))}")
            lines.append(
                f"exec {shlex.quote(sys.executable)} -m hsi_platform.runner --run-id {run.id} "
                f">> {shlex.quote(str(log_path))} 2>&1"
            )
            script.write_text("\n".join(lines) + "\n", encoding="utf-8")
            script.chmod(0o700)
            try:
                subprocess.run(
                    [
                        "tmux", "new-session", "-d", "-s", session_name,
                        "-c", str(settings.root_dir), "bash", str(script),
                    ],
                    check=True,
                    timeout=15,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                pane_pid = _tmux_pane_pid(session_name)
                run.pid = pane_pid
                run.tmux_session = session_name
                run.status = "running"
                run.started_at = utcnow()
                logger.info(
                    "Launched run %s tmux=%s pid=%s device=%s",
                    run.id, session_name, pane_pid, device,
                )
                return
            except Exception:
                logger.exception("tmux launch failed for run %s; falling back to process", run.id)
                run.tmux_session = None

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
            run.tmux_session = None
            run.status = "running"
            run.started_at = utcnow()
            logger.info("Launched run %s pid=%s device=%s", run.id, process.pid, device)
        finally:
            log_handle.close()
        return True


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _tmux_alive(session_name: str | None) -> bool:
    if not session_name or not shutil.which("tmux"):
        return False
    try:
        result = subprocess.run(
            ["tmux", "has-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        return False
    return result.returncode == 0


def _tmux_pane_pid(session_name: str) -> int | None:
    try:
        output = subprocess.check_output(
            ["tmux", "list-panes", "-t", session_name, "-F", "#{pane_pid}"],
            text=True,
            timeout=5,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    for line in output.splitlines():
        if line.strip().isdigit():
            return int(line.strip())
    return None


def _tmux_kill(session_name: str | None) -> None:
    if not session_name or not shutil.which("tmux"):
        return
    try:
        subprocess.run(
            ["tmux", "kill-session", "-t", session_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        pass


def _run_alive(run: Run) -> bool:
    if run.tmux_session:
        return _tmux_alive(run.tmux_session)
    return _pid_alive(run.pid)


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
