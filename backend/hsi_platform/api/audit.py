from __future__ import annotations

from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AuditEvent
from ..services.auth import require_admin
from .serializers import audit_event_summary

router = APIRouter(prefix="/api", tags=["audit"])


@router.get("/audit-logs")
def list_audit_logs(
    q: str | None = None,
    actor: str | None = None,
    method: str | None = None,
    result: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    conditions = []
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(or_(
            AuditEvent.path.ilike(pattern),
            AuditEvent.message.ilike(pattern),
            AuditEvent.detail.ilike(pattern),
            AuditEvent.actor_username.ilike(pattern),
            AuditEvent.entity_type.ilike(pattern),
        ))
    if actor:
        conditions.append(AuditEvent.actor_username.ilike(f"%{actor.strip()}%"))
    if method:
        conditions.append(AuditEvent.method == method.upper())
    if result == "success":
        conditions.append(AuditEvent.status_code >= 200)
        conditions.append(AuditEvent.status_code < 400)
    elif result == "failed":
        conditions.append(AuditEvent.status_code >= 400)
    if date_from:
        conditions.append(AuditEvent.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        conditions.append(AuditEvent.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))

    stmt = select(AuditEvent)
    count_stmt = select(func.count(AuditEvent.id))
    for condition in conditions:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = int(session.scalar(count_stmt) or 0)
    events = session.scalars(
        stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return {
        "items": [audit_event_summary(event) for event in events],
        "total": total,
    }
