from __future__ import annotations

import html
import re
import subprocess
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

VENUE_TOKENS = {
    "ICML", "ICLR", "ICCV", "ECCV", "CVPR", "NeurIPS", "AAAI", "IJCAI",
    "ICASSP", "ACM", "IEEE", "TPAMI", "TGRS", "GRSL", "JSTARS", "ISPRS",
    "RSE", "JAG", "IF", "arXiv", "ArXiv", "Preprint", "preprint",
}
VENUE_WORDS = (
    "ieee", "acm", "spie", "journal", "transactions", "letters", "conference",
    "proceedings", "workshop", "symposium", "arxiv", "preprint", "remote sensing",
    "geoscience", "photogrammetry", "pattern analysis", "selected topics",
    "reports", "nature", "sensors", "heliyon", "neurocomputing", "information fusion",
)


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


def _clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(text.replace("_", " ").split()).strip()


def _clean_venue(value: Any) -> str:
    text = _clean_text(value)
    if not text or len(text) > 120:
        return ""
    low = text.lower()
    abstract_hints = (
        " in recent years", " this paper", " we propose", " we present",
        " plays ", " have gained ", " however,", " computing methodologies",
    )
    if low.startswith("-") or any(hint in low for hint in abstract_hints):
        return ""
    if not _looks_like_venue(text):
        return ""
    return text


def _normalize_title_key(value: str) -> str:
    text = str(value or "").lower().replace("–", "-").replace("—", "-")
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)


def _is_plausible_title(value: str) -> bool:
    text = _clean_text(value)
    if len(text) < 8:
        return False
    return not re.match(r"^(microsoft word|untitled|document|manuscript|paper|main)\b", text, re.I)


def _looks_like_venue(value: str) -> bool:
    candidate = value.strip()
    return candidate in VENUE_TOKENS or any(word in candidate.lower() for word in VENUE_WORDS)


def parse_filename_metadata(filename: str) -> dict[str, Any]:
    """Best-effort metadata for PDFs whose filename came from Zotero or a download."""
    stem = _clean_text(Path(filename).stem)
    authors = ""
    venue = ""
    year = None
    title = stem

    match = re.match(r"^(.+?)\s+等\s*-\s*(\d{4})\s*-\s*(.+)$", stem)
    if match:
        authors = _clean_text(match.group(1))
        authors = f"{authors} et al." if authors else ""
        year = int(match.group(2))
        title = match.group(3)
    else:
        match = re.match(r"^(\d{4})[-_ ](.+)$", stem)
        if match:
            year = int(match.group(1))
            rest = match.group(2).strip()
            parts = re.match(r"^([A-Za-z0-9&]+)[-_ ]+(.+)$", rest)
            if parts and parts.group(1) in VENUE_TOKENS:
                venue = parts.group(1)
                title = parts.group(2)
            else:
                title = rest

    match = re.match(r"^(.+?)\s*\(([^()]{2,80})\)\s*$", title)
    if match:
        candidate = match.group(2).strip()
        if not venue and _looks_like_venue(candidate):
            venue = candidate
        title = match.group(1)

    title = _clean_text(title).strip(" .-;,")
    if not _is_plausible_title(title):
        title = _clean_text(stem) or Path(filename).stem
    return {"title": title, "authors": authors, "venue": venue, "year": year, "doi": "", "url": ""}


def _pdfinfo_metadata(path: Path) -> dict[str, Any]:
    """Read embedded PDF metadata with poppler's pdfinfo when available."""
    try:
        proc = subprocess.run(
            ["pdfinfo", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    fields: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip()

    subject = fields.get("subject", "")
    venue = ""
    year = None
    doi = ""
    if subject:
        match = re.search(r"10\.\d{4,9}/[^\s;]+", subject, re.I)
        if match:
            doi = match.group(0).rstrip(".,;)")
        match = re.search(r"\b(19|20)\d{2}\b", subject)
        if match:
            year = int(match.group(0))
        venue = re.split(r"[;,]", subject, maxsplit=1)[0].strip()

    title = fields.get("title", "")
    return {
        "title": _clean_text(title) if _is_plausible_title(title) else "",
        "authors": _clean_text(fields.get("author", "")),
        "venue": _clean_venue(venue),
        "year": year,
        "doi": doi,
    }


def _resolve_paper_metadata(
    path: Path, catalog_entry: dict | None, filename: str | None = None
) -> dict[str, Any]:
    name = filename or path.name
    embedded = _pdfinfo_metadata(path)
    parsed = parse_filename_metadata(name)
    sources = [catalog_entry or {}, embedded, parsed]

    def pick(key: str, default: Any = "") -> Any:
        for source in sources:
            value = source.get(key)
            if value not in (None, "", 0):
                return value
        return default

    title = _clean_text(pick("title")) or _title_from_filename(name)
    doi = _clean_text(pick("doi"))
    url = _clean_text(pick("url"))
    if not url and doi:
        url = f"https://doi.org/{doi}"
    return {
        "title": title,
        "authors": _clean_text(pick("authors")),
        "venue": _clean_venue(pick("venue")),
        "year": _safe_year(pick("year", None)),
        "doi": doi,
        "url": url,
    }


def catalog_index() -> tuple[dict[str, dict], dict[str, dict]]:
    catalog = pdf_catalog()
    by_title = {
        _normalize_title_key(entry.get("title", "")): entry
        for entry in catalog.values()
        if entry.get("title")
    }
    return catalog, by_title


def paper_dedupe_keys(session: Session) -> tuple[set[str], set[str]]:
    hashes = {
        row[0]
        for row in session.execute(
            select(FileRecord.sha256).join(Paper, Paper.file_id == FileRecord.id)
        ).all()
        if row[0]
    }
    titles = {
        _normalize_title_key(title)
        for (title,) in session.execute(select(Paper.title)).all()
    }
    return hashes, titles


def inspect_pdf_metadata(path: Path, filename: str | None = None) -> dict[str, Any]:
    catalog, by_title = catalog_index()
    name = filename or path.name
    entry = catalog.get(name)
    if entry is None:
        entry = by_title.get(_normalize_title_key(parse_filename_metadata(name)["title"]))
    resolved = _resolve_paper_metadata(path, entry, name)
    resolved["filename"] = name
    return resolved


def import_pdf_path(
    session: Session,
    path: Path,
    *,
    owner: Any = None,
    status: str = "unread",
    tags: Iterable[str] | None = None,
    hashes: set[str] | None = None,
    titles: set[str] | None = None,
    catalog: dict[str, dict] | None = None,
    catalog_by_title: dict[str, dict] | None = None,
) -> Paper | None:
    """Import one PDF file; returns None when it duplicates an existing paper."""
    if status not in PAPER_STATUSES:
        raise ValueError("无效的阅读状态")
    catalog = catalog if catalog is not None else pdf_catalog()
    if catalog_by_title is None:
        catalog_by_title = {
            _normalize_title_key(entry.get("title", "")): entry
            for entry in catalog.values()
            if entry.get("title")
        }
    if hashes is None or titles is None:
        known_hashes, known_titles = paper_dedupe_keys(session)
        hashes = known_hashes if hashes is None else hashes
        titles = known_titles if titles is None else titles

    digest = sha256_file(path)
    if digest in hashes:
        return None
    entry = catalog.get(path.name)
    if entry is None:
        entry = catalog_by_title.get(
            _normalize_title_key(parse_filename_metadata(path.name)["title"])
        )
    resolved = _resolve_paper_metadata(path, entry)
    title_key = _normalize_title_key(resolved["title"])
    if title_key and title_key in titles:
        return None

    record = put_path_as_file(
        session,
        f"papers/{uuid.uuid4().hex}.pdf",
        path,
        filename=path.name,
        content_type="application/pdf",
    )
    paper = Paper(
        title=resolved["title"],
        authors=resolved["authors"],
        venue=resolved["venue"],
        year=resolved["year"],
        doi=resolved["doi"],
        url=resolved["url"],
        status=status,
        file_id=record.id,
        owner_id=getattr(owner, "id", None),
    )
    paper.tags = [PaperTag(name=name) for name in normalize_tags(tags)]
    session.add(paper)
    session.flush()
    hashes.add(digest)
    if title_key:
        titles.add(title_key)
    return paper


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
        auto = _resolve_paper_metadata(temp_path, pdf_catalog().get(filename), filename)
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
        title=(title or "").strip() or auto["title"],
        authors=(authors or "").strip() or auto["authors"],
        venue=(venue or "").strip() or auto["venue"],
        year=_safe_year(year) or auto["year"],
        doi=(doi or "").strip() or auto["doi"],
        url=(url or "").strip() or auto["url"],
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
    catalog, catalog_by_title = catalog_index()
    hashes, titles = paper_dedupe_keys(session)
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        try:
            paper = import_pdf_path(
                session,
                path,
                owner=owner,
                hashes=hashes,
                titles=titles,
                catalog=catalog,
                catalog_by_title=catalog_by_title,
            )
            if paper is None:
                result["skipped"] += 1
            else:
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
