from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..services.knowledge import get_knowledge_graph
from ..services.obsidian import build_obsidian_vault

router = APIRouter(prefix="/api", tags=["knowledge"])


@router.get("/knowledge/graph")
def knowledge_graph(session: Session = Depends(get_db)):
    return get_knowledge_graph(session)


@router.get("/knowledge/obsidian")
def export_obsidian(session: Session = Depends(get_db)):
    payload = build_obsidian_vault(session)
    filename = f"his-paper-obsidian-{datetime.now(timezone.utc):%Y%m%d}.zip"
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
