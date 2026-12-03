from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import FileRecord
from ..services.object_store import get_object_store

router = APIRouter(prefix="/api", tags=["files"])


@router.get("/files/{file_id}")
def stream_file(file_id: int, session: Session = Depends(get_db)):
    record = session.get(FileRecord, file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    store = get_object_store()
    if not store.exists(record.object_key):
        raise HTTPException(404, "Object not found in storage")
    return StreamingResponse(
        store.iter_bytes(record.object_key),
        media_type=record.content_type or "application/octet-stream",
        headers={
            "Content-Length": str(record.size),
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(record.filename)}",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/files/{file_id}/download")
def download_file(file_id: int, session: Session = Depends(get_db)):
    record = session.get(FileRecord, file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    store = get_object_store()
    if not store.exists(record.object_key):
        raise HTTPException(404, "Object not found in storage")
    return StreamingResponse(
        store.iter_bytes(record.object_key),
        media_type=record.content_type or "application/octet-stream",
        headers={
            "Content-Length": str(record.size),
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(record.filename)}",
        },
    )


@router.get("/files/{file_id}/meta")
def file_meta(file_id: int, session: Session = Depends(get_db)):
    record = session.get(FileRecord, file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    return record.to_dict()
