from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, BinaryIO, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..config import get_settings
from ..models import FileRecord, Paper, PaperTag
from ..utils import sha256_file
from .files import put_path_as_file
from .literature import pdf_catalog
from .object_store import get_object_store

PAPER_STATUSES = ("unread", "reading", "read")
MAX_PAPER_BYTES = 200 * 1024 * 1024
MAX_TAGS = 20
MAX_TAG_LENGTH = 64


def normalize_tags(values: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        name = " ".join(str(raw).split()).strip()[:MAX_TAG_LENGTH]
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
        if len(result) >= MAX_TAGS:
            break
    return result


def set_tags(paper: Paper, values: Iterable[str] | None) -> None:
    desired = normalize_tags(values)
    wanted = {name.casefold(): name for name in desired}
    existing = {tag.name.casefold(): tag for tag in paper.tags}
    for key, tag in list(existing.items()):
        if key not in wanted:
            paper.tags.remove(tag)
    for key in wanted:
        if key not in existing:
            paper.tags.append(PaperTag(name=wanted[key]))


def apply_update(paper: Paper, payload: Any) -> None:
    data = payload.model_dump(exclude_unset=True)
    if "title" in data:
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValueError("标题不能为空")
        paper.title = title
    for field in ("authors", "venue", "doi", "url", "abstract", "notes"):
        if field in data and data[field] is not None:
            value = str(data[field])
            setattr(paper, field, value if field in {"abstract", "notes"} else value.strip())
    if "year" in data:
        paper.year = data["year"]
    if "status" in data and data["status"] is not None:
        if data["status"] not in PAPER_STATUSES:
            raise ValueError("无效的阅读状态")
        paper.status = data["status"]
    if "favorite" in data and data["favorite"] is not None:
        paper.favorite = bool(data["favorite"])
    if "tags" in data:
        set_tags(paper, data["tags"])


def _title_from_filename(filename: str) -> str:
    stem = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
    return " ".join(stem.split()) or "未命名论文"


def _safe_year(value: Any) -> int | None:
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2100 else None


def create_paper_from_stream(
    session: Session,
    stream: BinaryIO,
    filename: str,
    *,
    owner: Any = None,
    title: str = "",
    authors: str = "",
    venue: str = "",
    year: int | None = None,
    doi: str = "",
    url: str = "",
    abstract: str = "",
    notes: str = "",
    status: str = "unread",
    tags: Iterable[str] | None = None,
) -> Paper:
    filename = Path(filename or "paper.pdf").name
    if not filename.lower().endswith(".pdf"):
        raise ValueError("仅支持上传 PDF 文件")
    if status not in PAPER_STATUSES:
        raise ValueError("无效的阅读状态")

    settings = get_settings()
    temp_dir = settings.data_dir / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"paper_{uuid.uuid4().hex}.pdf"
    try:
        size = 0
        with open(temp_path, "wb") as handle:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_PAPER_BYTES:
                    raise ValueError("PDF 超过 200 MB 上限")
                handle.write(chunk)
        if size == 0:
            raise ValueError("PDF 文件为空")
        record = put_path_as_file(
            session,
            f"papers/{uuid.uuid4().hex}.pdf",
            temp_path,
            filename=filename,
            content_type="application/pdf",
        )
    finally:
        temp_path.unlink(missing_ok=True)

    paper = Paper(
        title=(title or "").strip() or _title_from_filename(filename),
        authors=(authors or "").strip(),
        venue=(venue or "").strip(),
        year=_safe_year(year),
        doi=(doi or "").strip(),
        url=(url or "").strip(),
        abstract=abstract or "",
        notes=notes or "",
        status=status,
        file_id=record.id,
        owner_id=getattr(owner, "id", None),
    )
    paper.tags = [PaperTag(name=name) for name in normalize_tags(tags)]
    session.add(paper)
    session.flush()
    return paper


def import_local_papers(session: Session, owner: Any = None) -> dict:
    """Import PDFs already sitting in data/literature into the library."""
    directory = get_settings().data_dir / "literature"
    result: dict[str, Any] = {"imported": 0, "skipped": 0, "errors": [], "directory": str(directory)}
    if not directory.is_dir():
        return result
    catalog = pdf_catalog()
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        try:
            digest = sha256_file(path)
            exists = session.scalar(
                select(Paper.id)
                .join(FileRecord, Paper.file_id == FileRecord.id)
                .where(FileRecord.sha256 == digest)
                .limit(1)
            )
            if exists is not None:
                result["skipped"] += 1
                continue
            meta = catalog.get(path.name, {})
            record = put_path_as_file(
                session,
                f"papers/{uuid.uuid4().hex}.pdf",
                path,
                filename=path.name,
                content_type="application/pdf",
            )
            paper = Paper(
                title=str(meta.get("title") or _title_from_filename(path.name)),
                authors=str(meta.get("authors") or ""),
                venue=str(meta.get("venue") or ""),
                year=_safe_year(meta.get("year")),
                doi=str(meta.get("doi") or ""),
                url=str(meta.get("url") or ""),
                file_id=record.id,
                owner_id=getattr(owner, "id", None),
            )
            session.add(paper)
            result["imported"] += 1
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the import
            result["errors"].append({"file": path.name, "error": str(exc)})
    session.flush()
    return result


def delete_paper(session: Session, paper: Paper) -> None:
    file_id = paper.file_id
    session.delete(paper)
    session.flush()
    if not file_id:
        return
    record = session.get(FileRecord, file_id)
    if record is None:
        return
    object_key = record.object_key
    session.delete(record)
    session.flush()
    try:
        get_object_store().delete(object_key)
    except Exception:  # noqa: BLE001 - object may already be gone
        pass


def query_papers(
    session: Session,
    *,
    q: str = "",
    status: str = "",
    tag: str = "",
    favorite: bool | None = None,
    sort: str = "recent",
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Paper], int]:
    stmt = select(Paper).options(
        selectinload(Paper.tags), joinedload(Paper.owner), joinedload(Paper.file)
    )
    keyword = (q or "").strip().lower()
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                func.lower(Paper.title).like(pattern),
                func.lower(Paper.authors).like(pattern),
                func.lower(Paper.venue).like(pattern),
                func.lower(Paper.doi).like(pattern),
                func.lower(Paper.abstract).like(pattern),
                func.lower(Paper.notes).like(pattern),
            )
        )
    if status:
        if status not in PAPER_STATUSES:
            raise ValueError("无效的阅读状态")
        stmt = stmt.where(Paper.status == status)
    if tag:
        stmt = stmt.where(Paper.tags.any(PaperTag.name == tag))
    if favorite:
        stmt = stmt.where(Paper.favorite.is_(True))

    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    if sort == "title":
        ordering = (func.lower(Paper.title).asc(), Paper.id.desc())
    elif sort == "year":
        ordering = (Paper.year.is_(None), Paper.year.desc(), Paper.created_at.desc())
    else:
        ordering = (Paper.created_at.desc(), Paper.id.desc())
    items = list(
        session.scalars(
            stmt.order_by(*ordering).offset(max(0, offset)).limit(max(1, min(limit, 200)))
        ).all()
    )
    return items, total


def paper_stats(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(Paper.status, func.count(Paper.id)).group_by(Paper.status)
    ).all()
    stats = {"total": 0, "unread": 0, "reading": 0, "read": 0, "favorite": 0}
    for status, count in rows:
        stats["total"] += int(count)
        if status in stats:
            stats[status] = int(count)
    stats["favorite"] = int(
        session.scalar(select(func.count(Paper.id)).where(Paper.favorite.is_(True))) or 0
    )
    return stats


def tag_facets(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(PaperTag.name, func.count(PaperTag.id))
        .group_by(PaperTag.name)
        .order_by(func.count(PaperTag.id).desc(), func.lower(PaperTag.name).asc())
    ).all()
    return [{"name": name, "count": int(count)} for name, count in rows]
