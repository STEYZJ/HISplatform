from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from ...db import get_session_factory
from ...models import AgentTask, utcnow
from .zcode_runner import cancel_current, run_task

logger = logging.getLogger(__name__)


def enqueue_task(
    session,
    *,
    kind: str,
    title: str,
    target_type: str = "",
    target_id: int | None = None,
    input_payload: dict[str, Any] | None = None,
    created_by: int | None = None,
    dedupe_key: str = "",
) -> AgentTask:
    """Queue an automatic ZCode task, reusing an active duplicate if present."""
    if dedupe_key:
        existing = session.scalar(
            select(AgentTask)
            .where(
                AgentTask.dedupe_key == dedupe_key,
                AgentTask.status.in_(["queued", "running"]),
            )
            .order_by(AgentTask.id.desc())
            .limit(1)
        )
        if existing is not None:
            return existing
    task = AgentTask(
        kind=kind,
        title=title[:256],
        target_type=target_type,
        target_id=target_id,
        status="queued",
        input_json=json.dumps(input_payload or {}, ensure_ascii=False, default=str),
        dedupe_key=dedupe_key[:256],
        created_by=created_by,
    )
    session.add(task)
    session.flush()
    return task


class AgentTaskWorker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="agent-task-worker"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        cancel_current()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        self._reconcile()
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:
                logger.exception("Agent task worker iteration failed")
                worked = False
            self._wake.wait(timeout=2 if not worked else 0.2)
            self._wake.clear()
        self._stop.clear()

    def _reconcile(self) -> None:
        Session = get_session_factory()
        with Session() as session:
            rows = session.scalars(
                select(AgentTask).where(AgentTask.status == "running")
            ).all()
            for task in rows:
                task.status = "failed"
                task.error = "服务重启，任务中断"
                task.finished_at = utcnow()
            if rows:
                session.commit()

    def run_once(self) -> bool:
        Session = get_session_factory()
        with Session() as session:
            task = session.scalar(
                select(AgentTask)
                .where(AgentTask.status == "queued")
                .order_by(AgentTask.id)
                .limit(1)
            )
            if task is None:
                return False
            task.status = "running"
            task.attempts = (task.attempts or 0) + 1
            task.claimed_at = utcnow()
            task.started_at = utcnow()
            task.error = ""
            session.commit()
            task_id = task.id
        try:
            result = run_task(task_id)
            status = str(result.get("status") or "succeeded")
            if status not in {"succeeded", "failed"}:
                status = "succeeded"
            error = str(result.get("error") or "")
            if status == "failed" and not error:
                error = "ZCode 任务返回 failed"
        except Exception as exc:
            logger.exception("Agent task %s failed", task_id)
            status = "failed"
            result = {}
            error = str(exc)
        with Session() as session:
            task = session.get(AgentTask, task_id)
            if task is not None:
                task.status = status
                task.result_json = json.dumps(result, ensure_ascii=False, default=str)
                task.error = error[:4000]
                task.finished_at = utcnow()
                if status == "succeeded" and task.kind in {"model_import", "dataset_script"}:
                    from ...services.model_registry import sync_all_models
                    sync_all_models(session)
                if status == "succeeded" and task.kind == "dataset_bridge":
                    from ..app_settings import get_app_settings
                    values = get_app_settings(session)
                    if values.get("autopilot.enabled", True) and values.get("autopilot.dataset_script") == "agent":
                        needs = result.get("needs_script") or []
                        for item in needs[:20]:
                            if not isinstance(item, dict) or not item.get("model_id"):
                                continue
                            enqueue_task(
                                session,
                                kind="dataset_script",
                                title=f"数据集脚本适配: model#{item['model_id']}",
                                target_type="model",
                                target_id=int(item["model_id"]),
                                input_payload={
                                    "dataset_id": item.get("dataset_id") or task.target_id,
                                    "model_id": int(item["model_id"]),
                                    "reason": item.get("reason", ""),
                                },
                                created_by=task.created_by,
                                dedupe_key=f"dataset_script:{item.get('dataset_id') or task.target_id}:{item['model_id']}",
                            )
                session.commit()
                if status == "succeeded" and task.kind == "dataset_bridge":
                    self.wake()
        return True

    def run_next_blocking(self) -> bool:
        """Test helper: claim and execute at most one queued task."""
        return self.run_once()


_WORKER = AgentTaskWorker()


def get_agent_task_worker() -> AgentTaskWorker:
    return _WORKER
