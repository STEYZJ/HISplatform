from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Paper
from ..schemas import PaperUpdate
from ..services.auth import require_user
from ..services.papers import (
    apply_update,
    create_paper_from_stream,
    delete_paper,
    import_local_papers,
    paper_stats,
    query_papers,
    tag_facets,
)
from .serializers import paper_summary

router = APIRouter(prefix="/api", tags=["papers"])


def _get_paper(session: Session, paper_id: int) -> Paper:
    paper = session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(404, "论文不存在")
    return paper


def _parse_tags(value: str) -> list[str]:
    return [item for item in value.replace("，", ",").split(",") if item.strip()]


def _parse_year(value: str) -> int | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        year = int(value)
    except ValueError as exc:
        raise HTTPException(400, "年份必须是数字") from exc
    if not 1900 <= year <= 2100:
        raise HTTPException(400, "年份需在 1900–2100 之间")
    return year


@router.get("/papers")
def list_papers(
    q: str = Query(default="", max_length=200),
    status: str = Query(default=""),
    tag: str = Query(default=""),
    favorite: bool = Query(default=False),
    sort: str = Query(default="recent"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
):
    try:
        items, total = query_papers(
            session,
            q=q,
            status=status,
            tag=tag,
            favorite=favorite,
            sort=sort,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "items": [paper_summary(session, paper) for paper in items],
        "total": total,
        "stats": paper_stats(session),
        "tags": tag_facets(session),
    }


@router.post("/papers/upload")
def upload_paper(
    file: UploadFile = File(...),
    title: str = Form(""),
    authors: str = Form(""),
    venue: str = Form(""),
    year: str = Form(""),
    doi: str = Form(""),
    url: str = Form(""),
    abstract: str = Form(""),
    notes: str = Form(""),
    status: str = Form("unread"),
    tags: str = Form(""),
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    try:
        paper = create_paper_from_stream(
            session,
            file.file,
            file.filename or "paper.pdf",
            owner=user,
            title=title,
            authors=authors,
            venue=venue,
            year=_parse_year(year),
            doi=doi,
            url=url,
            abstract=abstract,
            notes=notes,
            status=status,
            tags=_parse_tags(tags),
        )
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface storage errors to the uploader
        session.rollback()
        raise HTTPException(400, f"上传失败：{exc}") from exc
    return paper_summary(session, paper)


@router.post("/papers/import-local")
def import_local(
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    try:
        result = import_local_papers(session, user)
        session.commit()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        raise HTTPException(400, f"导入失败：{exc}") from exc
    return result


@router.get("/papers/{paper_id}")
def get_paper(paper_id: int, session: Session = Depends(get_db)):
    return paper_summary(session, _get_paper(session, paper_id))


@router.patch("/papers/{paper_id}")
def update_paper(
    paper_id: int,
    payload: PaperUpdate,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    paper = _get_paper(session, paper_id)
    try:
        apply_update(paper, payload)
        session.commit()
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    return paper_summary(session, paper)


@router.delete("/papers/{paper_id}")
def remove_paper(
    paper_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    paper = _get_paper(session, paper_id)
    delete_paper(session, paper)
    session.commit()
    return {"ok": True, "id": paper_id}
