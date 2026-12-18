"""独立后台 Worker 进程。

用于把训练调度、智能体自动任务、保留清理与告警检查从 API 进程拆分出来：
    python -m hsi_platform.worker

单机单进程运行一套 API + 内置调度器时无需启动本模块；多 worker/多 API 实例
场景下在 `.env` 设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false` 并只运行一个本进程。
通过 `var/worker.lock` 文件锁保证同一数据目录同一时刻只有一个调度器拥有者。
"""

from __future__ import annotations

import logging
import signal
import threading

from .config import get_settings
from .db import get_session_factory, init_db
from .services.app_settings import get_setting
from .services.observability import (
    configure_logging,
    start_alert_worker,
    stop_alert_worker,
)
from .services.retention import start_retention_worker, stop_retention_worker
from .services.run_queue import get_scheduler
from .services.worker_lock import acquire_worker_lock, release_worker_lock

logger = logging.getLogger("hsi_platform.worker")


def run_worker() -> int:
    settings = get_settings()
    configure_logging(settings)
    init_db()
    session = get_session_factory()()
    try:
        autopilot_enabled = bool(get_setting(session, "autopilot.enabled"))
    except Exception:
        logger.exception("读取自动任务设置失败，默认启用")
        autopilot_enabled = True
    finally:
        session.close()

    if not acquire_worker_lock():
        logger.error("另一个调度器/Worker 已持有 var/worker.lock，当前 Worker 退出")
        return 1

    from .services.agent.task_queue import get_agent_task_worker

    agent_worker = get_agent_task_worker()
    scheduler = get_scheduler()
    stop_event = threading.Event()

    def _handle_signal(signum, _frame):  # noqa: ANN001
        logger.info("收到信号 %s，准备停止 Worker", signum)
        stop_event.set()

    try:
        signal.signal(signal.SIGTERM, _handle_signal)
        signal.signal(signal.SIGINT, _handle_signal)
    except (ValueError, OSError):
        pass

    try:
        if autopilot_enabled:
            agent_worker.start()
        scheduler.start()
        start_retention_worker()
        start_alert_worker()
        logger.info("HISplatform Worker 已启动（pid=%s）", __import__("os").getpid())
        while not stop_event.wait(1.0):
            pass
    finally:
        try:
            agent_worker.stop()
        except Exception:
            logger.exception("停止 AgentTaskWorker 失败")
        try:
            stop_alert_worker()
        except Exception:
            logger.exception("停止 AlertWorker 失败")
        try:
            stop_retention_worker()
        except Exception:
            logger.exception("停止 RetentionWorker 失败")
        try:
            scheduler.stop()
        except Exception:
            logger.exception("停止 RunScheduler 失败")
        release_worker_lock()
        logger.info("HISplatform Worker 已停止")
    return 0


def main() -> int:
    return run_worker()


if __name__ == "__main__":
    raise SystemExit(main())
