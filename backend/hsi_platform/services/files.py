from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Artifact, Checkpoint, DatasetFile, FileRecord, Paper, Split
from ..utils import guess_content_type, sha256_file
from .object_store import ObjectStore, StoredObject, get_object_store

SAFE_INLINE_MEDIA_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "application/pdf",
        "text/plain",
    }
)
_DANGEROUS_EXTENSIONS = frozenset(
    {
        ".html",
        ".htm",
        ".xhtml",
        ".svg",
        ".svgz",
        ".xml",
        ".xsl",
        ".xslt",
        ".js",
        ".mjs",
        ".cjs",
        ".css",
        ".swf",
        ".wasm",
    }
)
_MEDIA_TYPE_RE = re.compile(r"^[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+$")


def sanitize_content_type(
    content_type: str | None, filename: str | None = None
) -> str:
    """Return a safe, parameter-free MIME type (never a header injection)."""
    raw = str(content_type or "").split(";", 1)[0].strip().lower()
    if not raw and filename:
        raw = guess_content_type(filename).split(";", 1)[0].strip().lower()
    if raw and _MEDIA_TYPE_RE.fullmatch(raw):
        return raw
    return "application/octet-stream"


def safe_content_type(
    filename: str | None, content_type: str | None, *, inline: bool = False
) -> str:
    """Return a safely servable media type (allowlist; unknown -> octet-stream)."""
    base = sanitize_content_type(content_type, filename)
    if base in SAFE_INLINE_MEDIA_TYPES:
        return base
    return "application/octet-stream"


def inline_media_type(
    filename: str | None, content_type: str | None
) -> tuple[str, bool]:
    """Return ``(media_type, allow_inline)`` for the file preview endpoint.

    Only a small allowlist of passive types (PNG/JPEG/GIF/WebP/PDF/plain
    text) is rendered inline. HTML/SVG/JS/XML and unknown types are forced to
    ``application/octet-stream`` with attachment disposition.
    """
    ext = Path(str(filename or "")).suffix.lower()
    base = sanitize_content_type(content_type, filename)
    if ext in _DANGEROUS_EXTENSIONS:
        return "application/octet-stream", False
    if base in SAFE_INLINE_MEDIA_TYPES:
        if base == "text/plain":
            return "text/plain; charset=utf-8", True
        return base, True
    return "application/octet-stream", False


def sanitize_filename(filename: str | None) -> str:
    raw = str(filename or "").replace("\\", "/").split("/")[-1]
    cleaned = "".join(
        ch for ch in raw if ch.isprintable() and ch not in {'"', "\\", "/"}
    ).strip()
    cleaned = cleaned[:200]
    return cleaned or "file"


def content_disposition_header(disposition: str, filename: str | None) -> str:
    """Build a header-injection-safe Content-Disposition value."""
    kind = "inline" if str(disposition).lower() == "inline" else "attachment"
    clean = sanitize_filename(filename)
    ascii_name = clean.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", ascii_name).strip("._") or "file"
    return (
        f'{kind}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(clean, safe='')}"
    )


def put_bytes_as_file(
    session: Session,
    key: str,
    data: bytes,
    filename: str,
    content_type: str | None = None,
    store: ObjectStore | None = None,
) -> FileRecord:
    store = store or get_object_store()
    stored = store.put_bytes(key, data, content_type=content_type, filename=filename)
    return register_stored(session, stored, filename, content_type)


def put_path_as_file(
    session: Session,
    key: str,
    path: Path | str,
    filename: str | None = None,
    content_type: str | None = None,
    store: ObjectStore | None = None,
) -> FileRecord:
    store = store or get_object_store()
    path = Path(path)
    filename = filename or path.name
    stored = store.put_file(key, path, content_type=content_type, filename=filename)
    return register_stored(session, stored, filename, content_type)


def register_stored(
    session: Session,
    stored: StoredObject,
    filename: str,
    content_type: str | None = None,
) -> FileRecord:
    content_type = sanitize_content_type(
        content_type or stored.content_type or guess_content_type(filename), filename
    )
    record = session.scalar(select(FileRecord).where(FileRecord.object_key == stored.key))
    if record is not None:
        record.sha256 = stored.sha256
        record.filename = filename
        record.content_type = content_type
        record.size = stored.size
        session.flush()
        return record
    record = FileRecord(
        sha256=stored.sha256,
        object_key=stored.key,
        filename=filename,
        content_type=content_type,
        size=stored.size,
    )
    session.add(record)
    session.flush()
    return record


def register_existing_key(
    session: Session,
    key: str,
    filename: str,
    content_type: str | None = None,
    store: ObjectStore | None = None,
) -> FileRecord:
    store = store or get_object_store()
    info = store.stat(key)
    existing = session.scalar(
        select(FileRecord).where(FileRecord.object_key == key, FileRecord.size == info["size"])
    )
    if existing:
        return existing
    record = FileRecord(
        sha256=info.get("sha256") or "",
        object_key=key,
        filename=filename,
        content_type=sanitize_content_type(
            content_type or info.get("content_type") or guess_content_type(filename),
            filename,
        ),
        size=info.get("size", 0),
    )
    session.add(record)
    session.flush()
    return record


def cleanup_orphan_files(session: Session, file_ids: list[int] | None = None) -> int:
    """Delete FileRecord rows no longer referenced by artifacts/checkpoints/etc."""
    stmt = select(FileRecord.id)
    if file_ids is not None:
        if not file_ids:
            return 0
        stmt = stmt.where(FileRecord.id.in_(set(file_ids)))
    removed = 0
    for file_id in session.scalars(stmt).all():
        referenced = any(
            session.scalar(select(model.id).where(model.file_id == file_id).limit(1)) is not None
            for model in (Artifact, Checkpoint, DatasetFile, Paper, Split)
        )
        if referenced:
            continue
        record = session.get(FileRecord, file_id)
        if record is not None:
            session.delete(record)
            removed += 1
    session.flush()
    return removed


def verify_file(path: Path | str, expected_sha256: str) -> bool:
    if not expected_sha256:
        return True
    return sha256_file(path) == expected_sha256
