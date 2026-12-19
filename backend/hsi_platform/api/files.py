from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import FileRecord
from ..services.files import (
    content_disposition_header,
    inline_media_type,
    safe_content_type,
)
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
    media_type, allow_inline = inline_media_type(record.filename, record.content_type)
    return StreamingResponse(
        store.iter_bytes(record.object_key),
        media_type=media_type,
        headers={
            "Content-Length": str(record.size),
            "Content-Disposition": content_disposition_header(
                "inline" if allow_inline else "attachment", record.filename
            ),
            "X-Content-Type-Options": "nosniff",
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
        media_type=safe_content_type(record.filename, record.content_type),
        headers={
            "Content-Length": str(record.size),
            "Content-Disposition": content_disposition_header(
                "attachment", record.filename
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/files/{file_id}/meta")
def file_meta(file_id: int, session: Session = Depends(get_db)):
    record = session.get(FileRecord, file_id)
    if record is None:
        raise HTTPException(404, "File not found")
    return record.to_dict()
