from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import RunGroup
from .serializers import group_summary

router = APIRouter(prefix="/api", tags=["groups"])


@router.get("/groups")
def list_groups(session: Session = Depends(get_db)):
    groups = session.scalars(select(RunGroup).order_by(RunGroup.id.desc())).all()
    return [group_summary(session, group) for group in groups]


@router.get("/groups/{group_id}")
def get_group(group_id: int, session: Session = Depends(get_db)):
    group = session.get(RunGroup, group_id)
    if group is None:
        raise HTTPException(404, "Group not found")
    return group_summary(session, group, detail=True)


@router.delete("/groups/{group_id}")
def delete_group(group_id: int, session: Session = Depends(get_db)):
    group = session.get(RunGroup, group_id)
    if group is None:
        raise HTTPException(404, "Group not found")
    for run in group.runs:
        run.group_id = None
    session.delete(group)
    session.commit()
    return {"ok": True}
