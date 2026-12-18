"""实验/任务通知：Webhook 与 SMTP 邮件（失败不影响 runner）。"""

from __future__ import annotations

import logging
import math
import smtplib
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from types import SimpleNamespace
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_session_factory
from ..models import Run, User

logger = logging.getLogger(__name__)

EVENT_NAMES = {
    "completed": "run_completed",
    "failed": "run_failed",
    "cancelled": "run_cancelled",
}
STATUS_LABELS = {
    "completed": "实验完成",
    "failed": "实验失败",
    "cancelled": "实验已取消",
}


@dataclass
class NotificationPlan:
    user: SimpleNamespace
    payload: dict[str, Any]
    settings: Any


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _finite_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _metrics_summary(run: Run, metrics: dict[str, Any] | None) -> dict[str, Any] | None:
    data: dict[str, Any] | None = metrics if isinstance(metrics, dict) else None
    if data is None:
        try:
            data = run.metrics or {}
        except Exception:  # noqa: BLE001 - 通知构建失败不应影响主流程
            data = {}
    if not data:
        return None
    summary = {key: _finite_or_none(data.get(key)) for key in ("oa", "aa", "kappa")}
    if all(value is None for value in summary.values()):
        return None
    return summary


def build_run_payload(
    run: Run,
    status: str,
    *,
    error: str = "",
    metrics: dict[str, Any] | None = None,
    model_name: str | None = None,
    dataset_name: str | None = None,
) -> dict[str, Any]:
    status_key = str(status or "").strip().lower()
    event = EVENT_NAMES.get(status_key, f"run_{status_key or 'unknown'}")
    if model_name is None:
        try:
            model_name = run.model_record.name if run.model_record else ""
        except Exception:  # noqa: BLE001
            model_name = ""
    if dataset_name is None:
        dataset_name = ""
        try:
            version = run.dataset_version
            if version is not None and version.dataset is not None:
                dataset_name = version.dataset.name or version.dataset.slug
        except Exception:  # noqa: BLE001
            dataset_name = ""
    error_text = str(error or "")
    if not error_text and status_key != "completed":
        error_text = str(run.error or "")
    error_text = error_text[:500]
    created_at = run.created_at or run.finished_at
    return {
        "event": event,
        "run_id": run.id,
        "run_name": run.name or "",
        "status": status_key,
        "model": model_name or "",
        "dataset": dataset_name or "",
        "metrics": _metrics_summary(run, metrics),
        "error": error_text,
        "created_at": _iso(created_at),
    }


def _settings_value(settings: Any, name: str, default: Any = "") -> Any:
    if isinstance(settings, dict):
        return settings.get(name, default)
    return getattr(settings, name, default)


def _user_value(user: Any, name: str, default: Any = "") -> Any:
    if isinstance(user, dict):
        return user.get(name, default)
    return getattr(user, name, default)


def collect_run_notification(
    run_id: int,
    status: str,
    error: str = "",
    metrics: dict[str, Any] | None = None,
    settings: Any | None = None,
    session: Session | None = None,
) -> NotificationPlan | None:
    """Load run + owner in an independent session and decide whether to notify.

    Returns ``None`` when the event is terminal-unsupported, the owner disabled
    the matching notification flag, or no channel is configured.  This keeps
    default tests free of background threads and outbound requests.
    """
    status_key = str(status or "").strip().lower()
    if status_key not in EVENT_NAMES:
        return None
    settings = settings or get_settings()
    own_session = session is None
    session = session or get_session_factory()()
    try:
        run = session.get(Run, run_id)
        if run is None:
            return None
        user = session.get(User, run.owner_id) if run.owner_id else None
        if user is None:
            return None
        if status_key == "completed":
            if not bool(getattr(user, "notify_on_success", True)):
                return None
        else:
            if not bool(getattr(user, "notify_on_failure", True)):
                return None
        webhook_url = str(getattr(user, "notify_webhook_url", "") or "").strip()
        email = str(getattr(user, "notify_email", "") or "").strip()
        smtp_host = str(_settings_value(settings, "smtp_host", "") or "").strip()
        smtp_from = str(_settings_value(settings, "smtp_from", "") or "").strip()
        email_ready = bool(email and smtp_host and smtp_from)
        if not webhook_url and not email_ready:
            return None
        payload = build_run_payload(
            run, status_key, error=error, metrics=metrics
        )
        snapshot = SimpleNamespace(
            id=user.id,
            username=user.username,
            notify_webhook_url=webhook_url,
            notify_email=email,
        )
        return NotificationPlan(user=snapshot, payload=payload, settings=settings)
    finally:
        if own_session:
            session.close()


def _build_email_message(payload: dict[str, Any], sender: str, recipient: str) -> EmailMessage:
    status = str(payload.get("status") or "")
    label = STATUS_LABELS.get(status, "实验状态更新")
    run_name = str(payload.get("run_name") or "")
    subject = f"[HISplatform] {label}: {run_name or payload.get('run_id', '')}"
    metrics = payload.get("metrics") or {}
    metric_text = ""
    if metrics:
        metric_text = ", ".join(
            f"{key.upper()}={metrics.get(key)}"
            for key in ("oa", "aa", "kappa")
            if metrics.get(key) is not None
        )
    lines = [
        f"实验 #{payload.get('run_id')} 状态：{status}",
        f"实验名称：{run_name}",
        f"模型：{payload.get('model') or '-'}",
        f"数据集：{payload.get('dataset') or '-'}",
    ]
    if metric_text:
        lines.append(f"指标：{metric_text}")
    if payload.get("error"):
        lines.append(f"错误：{payload.get('error')}")
    lines.append(f"时间：{payload.get('created_at') or '-'}")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(lines))
    return message


def deliver_run_notification(
    user: Any,
    payload: dict[str, Any],
    settings: Any | None = None,
) -> dict[str, Any]:
    """Synchronously deliver a notification payload to configured channels.

    Never raises: delivery failures are logged as warnings and reported in the
    returned dict.  Secrets (SMTP password, webhook query strings) are never
    logged.
    """
    settings = settings or get_settings()
    result: dict[str, Any] = {"webhook": "skipped", "email": "skipped", "ok": True}
    run_id = payload.get("run_id")

    webhook_url = str(_user_value(user, "notify_webhook_url", "") or "").strip()
    if webhook_url:
        timeout = _settings_value(settings, "notification_timeout_seconds", 8)
        try:
            response = httpx.post(webhook_url, json=payload, timeout=timeout)
            status_code = getattr(response, "status_code", 200)
            if isinstance(status_code, int) and not (200 <= status_code < 300):
                raise RuntimeError(f"webhook returned HTTP {status_code}")
            result["webhook"] = "sent"
        except Exception as exc:  # noqa: BLE001 - 通知失败不能影响主流程
            result["webhook"] = "failed"
            result["ok"] = False
            logger.warning(
                "Webhook notification failed for run %s (%s)",
                run_id,
                type(exc).__name__,
            )

    email = str(_user_value(user, "notify_email", "") or "").strip()
    smtp_host = str(_settings_value(settings, "smtp_host", "") or "").strip()
    smtp_from = str(_settings_value(settings, "smtp_from", "") or "").strip()
    if email and smtp_host and smtp_from:
        try:
            message = _build_email_message(payload, smtp_from, email)
            port = int(_settings_value(settings, "smtp_port", 587))
            timeout = _settings_value(settings, "notification_timeout_seconds", 8)
            smtp = smtplib.SMTP(smtp_host, port, timeout)
            try:
                if bool(_settings_value(settings, "smtp_starttls", True)):
                    smtp.starttls()
                username = str(_settings_value(settings, "smtp_username", "") or "")
                if username:
                    smtp.login(
                        username,
                        str(_settings_value(settings, "smtp_password", "") or ""),
                    )
                if hasattr(smtp, "sendmail"):
                    smtp.sendmail(smtp_from, [email], message.as_string())
                else:
                    smtp.send_message(message)
                result["email"] = "sent"
            finally:
                try:
                    smtp.quit()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            result["email"] = "failed"
            result["ok"] = False
            logger.warning(
                "SMTP notification failed for run %s (%s)",
                run_id,
                type(exc).__name__,
            )
    return result


def dispatch_run_notification(
    run_id: int,
    status: str,
    error: str = "",
    metrics: dict[str, Any] | None = None,
    settings: Any | None = None,
) -> dict[str, Any]:
    """Synchronously collect + deliver a run notification (testable entry)."""
    try:
        plan = collect_run_notification(
            run_id,
            status,
            error=error,
            metrics=metrics,
            settings=settings,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Notification lookup failed for run %s (%s)", run_id, type(exc).__name__
        )
        return {"webhook": "skipped", "email": "skipped", "ok": True, "skipped": True}
    if plan is None:
        return {"webhook": "skipped", "email": "skipped", "ok": True, "skipped": True}
    result = deliver_run_notification(plan.user, plan.payload, plan.settings)
    result["skipped"] = False
    return result


def dispatch_run_notification_thread(
    run_id: int,
    status: str,
    error: str = "",
    metrics: dict[str, Any] | None = None,
    settings: Any | None = None,
) -> threading.Thread | None:
    """Start a daemon delivery thread only when a notification is configured."""
    try:
        plan = collect_run_notification(
            run_id,
            status,
            error=error,
            metrics=metrics,
            settings=settings,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Notification lookup failed for run %s (%s)", run_id, type(exc).__name__
        )
        return None
    if plan is None:
        return None

    def _worker() -> None:
        try:
            deliver_run_notification(plan.user, plan.payload, plan.settings)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Run notification failed for run %s (%s)",
                run_id,
                type(exc).__name__,
            )

    thread = threading.Thread(
        target=_worker, name=f"hsi-run-notify-{run_id}", daemon=True
    )
    thread.start()
    return thread
