from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update

from ...db import get_session_factory
from ...models import AgentTask, utcnow
from . import personal_agent
from .llm_config import get_config
from .zcode_runner import cancel_current, run_task

logger = logging.getLogger(__name__)


def run_personal_task(task_id: int) -> dict[str, Any]:
    """个人 API 任务执行入口（便于测试替换，默认委托 personal_agent）。"""
    return personal_agent.run_personal_task(task_id)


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
        """Recover tasks left running by a previous worker process.

        尚未超过重试上限的 running 任务重新排队一次，避免单次重启直接丢失任务；
        已达到上限的标记失败，防止崩溃循环无限重试。
        """
        Session = get_session_factory()
        with Session() as session:
            rows = session.scalars(
                select(AgentTask).where(AgentTask.status == "running")
            ).all()
            changed = False
            for task in rows:
                changed = True
                if int(task.attempts or 0) < 2:
                    task.status = "queued"
                    task.claimed_at = None
                    task.started_at = None
                    task.error = "服务重启，任务已重新排队"
                else:
                    task.status = "failed"
                    task.error = "服务重启，任务中断（已达最大尝试次数）"
                    task.finished_at = utcnow()
            if changed:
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
            task_id = task.id
            use_personal_llm = False
            if task.created_by is not None:
                config = get_config(session, int(task.created_by))
                use_personal_llm = bool(config is not None and config.enabled)
            now = utcnow()
            claimed = session.execute(
                update(AgentTask)
                .where(AgentTask.id == task_id, AgentTask.status == "queued")
                .values(
                    status="running",
                    attempts=func.coalesce(AgentTask.attempts, 0) + 1,
                    claimed_at=now,
                    started_at=now,
                    error="",
                    updated_at=now,
                )
            )
            if claimed.rowcount != 1:
                session.rollback()
                return False
            session.commit()
        try:
            if use_personal_llm:
                result = run_personal_task(task_id)
            else:
                result = run_task(task_id)
            status = str(result.get("status") or "succeeded")
            if status not in {"succeeded", "failed"}:
                status = "succeeded"
            error = str(result.get("error") or "")
            if status == "failed" and not error:
                if result.get("agent") == "personal-llm":
                    error = "个人智能体任务返回 failed"
                else:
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
