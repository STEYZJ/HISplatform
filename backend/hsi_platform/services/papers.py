from __future__ import annotations

import difflib
import hashlib
import html
import re
import subprocess
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, BinaryIO, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..config import get_settings
from ..models import FileRecord, Paper, PaperContent, PaperTag
from ..utils import sha256_file
from .files import put_path_as_file
from .knowledge import paper_keyword_map
from .literature import pdf_catalog
from .object_store import get_object_store
from .paper_rank import PAPER_PARTITIONS, cas_partition, normalize_venue
from .upload_limits import MAX_UPLOAD_BYTES, limit_label

PAPER_STATUSES = ("unread", "reading", "read")
MAX_PAPER_BYTES = MAX_UPLOAD_BYTES
MAX_CONTENT_CHARS = 300_000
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
    venue_changed = False
    for field in ("authors", "venue", "doi", "url", "abstract", "notes"):
        if field in data and data[field] is not None:
            value = str(data[field])
            if field == "venue":
                value = normalize_venue(value)
                venue_changed = True
            setattr(paper, field, value if field in {"abstract", "notes"} else value.strip())
    if "year" in data:
        paper.year = data["year"]
    if "status" in data and data["status"] is not None:
        if data["status"] not in PAPER_STATUSES:
            raise ValueError("无效的阅读状态")
        paper.status = data["status"]
    if "favorite" in data and data["favorite"] is not None:
        paper.favorite = bool(data["favorite"])
    if "partition" in data and data["partition"] is not None:
        if data["partition"] not in PAPER_PARTITIONS:
            raise ValueError("无效的分区")
        paper.partition = data["partition"]
    elif venue_changed:
        paper.partition = cas_partition(paper.venue)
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
        match = re.match(r"^(.+?)\s*和\s*(.+?)\s*-\s*(\d{4})\s*-\s*(.+)$", stem)
        if match:
            authors = f"{_clean_text(match.group(1))}, {_clean_text(match.group(2))}"
            year = int(match.group(3))
            title = match.group(4)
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

    if title == stem:
        # Zotero journal format: "Venue - 2020 - Author - Title".
        match = re.match(r"^(.{2,80}?)\s*-\s*(\d{4})\s*-\s*(.{2,60}?)\s*-\s*(.{8,})$", stem)
        if match:
            venue = _clean_venue(match.group(1))
            year = int(match.group(2))
            authors = _clean_text(match.group(3))
            title = match.group(4)
        else:
            # Zotero names without a year: "Author 等 - Title" / "A和B - Title".
            match = re.match(r"^(.{2,60}?)\s+等\s*-\s*(.{8,})$", stem)
            if match:
                authors = f"{_clean_text(match.group(1))} et al."
                title = match.group(2)
            else:
                match = re.match(r"^(.{2,50}?)\s*和\s*(.{2,50}?)\s*-\s*(.{8,})$", stem)
                if match:
                    authors = f"{_clean_text(match.group(1))}, {_clean_text(match.group(2))}"
                    title = match.group(3)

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


def extract_pdf_text(path: Path, max_chars: int = MAX_CONTENT_CHARS) -> str:
    """Extract searchable text from a PDF with poppler; degrade silently."""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", "-q", str(path), "-"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    text = proc.stdout.decode("utf-8", errors="ignore").replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:max_chars]


def text_fingerprint(text: str) -> str:
    """Hash normalized PDF text so re-saved copies of the same paper collide."""
    normalized = re.sub(r"\s+", " ", str(text or "").casefold()).strip()
    if len(normalized) < 200:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def attach_paper_content(session: Session, paper: Paper, text: str) -> None:
    if not text:
        return
    record = session.get(PaperContent, paper.id)
    if record is None:
        record = PaperContent(paper_id=paper.id)
        session.add(record)
    record.content = text
    record.char_count = len(text)
    record.text_hash = text_fingerprint(text)
    session.flush()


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
        "venue": _clean_venue(normalize_venue(pick("venue"))),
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


class DuplicatePaperError(ValueError):
    def __init__(self, paper: Paper, reason: str = ""):
        super().__init__(f"论文已在库中：{paper.title}")
        self.paper = paper
        self.reason = reason


def normalize_doi(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    return text.rstrip(" .;,")


def _title_matches(title_key: str, titles: set[str], threshold: float = 0.92) -> str | None:
    if not title_key:
        return None
    if title_key in titles:
        return title_key
    if len(title_key) < 12:
        return None
    for existing in titles:
        if not existing or len(existing) < 12:
            continue
        if abs(len(existing) - len(title_key)) > max(len(existing), len(title_key)) * 0.2:
            continue
        if difflib.SequenceMatcher(None, title_key, existing).ratio() >= threshold:
            return existing
    return None


def find_duplicate_paper(
    session: Session,
    *,
    digest: str | None = None,
    text_hash: str | None = None,
    title: str | None = None,
    doi: str | None = None,
    exclude_id: int | None = None,
) -> Paper | None:
    """Return an existing paper matching file bytes, PDF text, DOI or (fuzzy) title."""
    if digest:
        stmt = (
            select(Paper)
            .join(FileRecord, Paper.file_id == FileRecord.id)
            .where(FileRecord.sha256 == digest)
        )
        if exclude_id is not None:
            stmt = stmt.where(Paper.id != exclude_id)
        paper = session.scalar(stmt.limit(1))
        if paper is not None:
            return paper

    if text_hash:
        stmt = (
            select(Paper)
            .join(PaperContent, PaperContent.paper_id == Paper.id)
            .where(PaperContent.text_hash == text_hash)
        )
        if exclude_id is not None:
            stmt = stmt.where(Paper.id != exclude_id)
        paper = session.scalar(stmt.limit(1))
        if paper is not None:
            return paper

    doi_key = normalize_doi(doi)
    title_key = _normalize_title_key(title or "")
    if not doi_key and not title_key:
        return None

    rows = session.execute(select(Paper.id, Paper.title, Paper.doi)).all()
    if doi_key:
        for paper_id, _paper_title, paper_doi in rows:
            if exclude_id is not None and paper_id == exclude_id:
                continue
            if normalize_doi(paper_doi) == doi_key:
                return session.get(Paper, paper_id)

    if title_key:
        title_keys = {
            _normalize_title_key(paper_title)
            for _paper_id, paper_title, _paper_doi in rows
            if paper_title
        }
        matching = _title_matches(title_key, title_keys)
        if matching:
            for paper_id, paper_title, _paper_doi in rows:
                if exclude_id is not None and paper_id == exclude_id:
                    continue
                if _normalize_title_key(paper_title) == matching:
                    return session.get(Paper, paper_id)
    return None


def paper_dedupe_keys(session: Session) -> tuple[set[str], set[str], set[str], set[str]]:
    """Return existing file hashes, PDF text hashes, normalized titles and DOIs."""
    hashes = {
        row[0]
        for row in session.execute(
            select(FileRecord.sha256).join(Paper, Paper.file_id == FileRecord.id)
        ).all()
        if row[0]
    }
    text_hashes = {
        row[0]
        for row in session.execute(
            select(PaperContent.text_hash)
            .join(Paper, PaperContent.paper_id == Paper.id)
        ).all()
        if row[0]
    }
    titles: set[str] = set()
    dois: set[str] = set()
    for title, doi in session.execute(select(Paper.title, Paper.doi)).all():
        titles.add(_normalize_title_key(title))
        doi_key = normalize_doi(doi)
        if doi_key:
            dois.add(doi_key)
    return hashes, text_hashes, titles, dois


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
    text_hashes: set[str] | None = None,
    titles: set[str] | None = None,
    dois: set[str] | None = None,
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
    if hashes is None or text_hashes is None or titles is None or dois is None:
        known_hashes, known_text_hashes, known_titles, known_dois = paper_dedupe_keys(session)
        hashes = known_hashes if hashes is None else hashes
        text_hashes = known_text_hashes if text_hashes is None else text_hashes
        titles = known_titles if titles is None else titles
        dois = known_dois if dois is None else dois

    digest = sha256_file(path)
    if digest in hashes:
        return None
    text = extract_pdf_text(path)
    text_hash = text_fingerprint(text)
    if text_hash and text_hash in text_hashes:
        return None
    entry = catalog.get(path.name)
    if entry is None:
        entry = catalog_by_title.get(
            _normalize_title_key(parse_filename_metadata(path.name)["title"])
        )
    resolved = _resolve_paper_metadata(path, entry)
    title_key = _normalize_title_key(resolved["title"])
    doi_key = normalize_doi(resolved["doi"])
    if doi_key and doi_key in dois:
        return None
    if title_key and _title_matches(title_key, titles):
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
        partition=cas_partition(resolved["venue"]),
        file_id=record.id,
        owner_id=getattr(owner, "id", None),
    )
    paper.tags = [PaperTag(name=name) for name in normalize_tags(tags)]
    session.add(paper)
    session.flush()
    attach_paper_content(session, paper, text)
    hashes.add(digest)
    if text_hash:
        text_hashes.add(text_hash)
    if title_key:
        titles.add(title_key)
    if doi_key:
        dois.add(doi_key)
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
                    raise ValueError(f"PDF 超过 {limit_label(MAX_PAPER_BYTES)} 上限")
                handle.write(chunk)
        if size == 0:
            raise ValueError("PDF 文件为空")
        auto = _resolve_paper_metadata(temp_path, pdf_catalog().get(filename), filename)
        final_title = (title or "").strip() or auto["title"]
        final_doi = (doi or "").strip() or auto["doi"]
        text = extract_pdf_text(temp_path)
        text_hash = text_fingerprint(text)
        duplicate = find_duplicate_paper(
            session,
            digest=sha256_file(temp_path),
            text_hash=text_hash,
            title=final_title,
            doi=final_doi,
        )
        if duplicate is not None:
            raise DuplicatePaperError(duplicate)
        record = put_path_as_file(
            session,
            f"papers/{uuid.uuid4().hex}.pdf",
            temp_path,
            filename=filename,
            content_type="application/pdf",
        )
    finally:
        temp_path.unlink(missing_ok=True)

    final_venue = normalize_venue((venue or "").strip() or auto["venue"])
    paper = Paper(
        title=final_title,
        authors=(authors or "").strip() or auto["authors"],
        venue=final_venue,
        year=_safe_year(year) or auto["year"],
        doi=final_doi,
        url=(url or "").strip() or auto["url"],
        abstract=abstract or "",
        notes=notes or "",
        status=status,
        partition=cas_partition(final_venue),
        file_id=record.id,
        owner_id=getattr(owner, "id", None),
    )
    paper.tags = [PaperTag(name=name) for name in normalize_tags(tags)]
    session.add(paper)
    session.flush()
    attach_paper_content(session, paper, text)
    return paper


def import_local_papers(session: Session, owner: Any = None) -> dict:
    """Import PDFs already sitting in data/literature into the library."""
    directory = get_settings().data_dir / "literature"
    result: dict[str, Any] = {
        "imported": 0,
        "skipped": 0,
        "errors": [],
        "directory": str(directory),
        "paper_ids": [],
    }
    if not directory.is_dir():
        return result
    catalog, catalog_by_title = catalog_index()
    hashes, text_hashes, titles, dois = paper_dedupe_keys(session)
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        try:
            paper = import_pdf_path(
                session,
                path,
                owner=owner,
                hashes=hashes,
                text_hashes=text_hashes,
                titles=titles,
                dois=dois,
                catalog=catalog,
                catalog_by_title=catalog_by_title,
            )
            if paper is None:
                result["skipped"] += 1
            else:
                result["imported"] += 1
                result["paper_ids"].append(paper.id)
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


def _best_token_ratio(token: str, text: str) -> float:
    text = text.casefold()
    if not text:
        return 0.0
    if token in text:
        return 1.0
    best = 0.0
    for word in set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", text)):
        if abs(len(word) - len(token)) > 3:
            continue
        ratio = difflib.SequenceMatcher(None, token, word).ratio()
        if ratio > best:
            best = ratio
        if best >= 0.95:
            break
    return best


def _paper_fuzzy_score(paper: Paper, tokens: list[str], content: str) -> float:
    fields = (
        (paper.title, 1.0),
        (paper.authors, 0.9),
        (paper.venue, 0.9),
        (paper.abstract, 0.7),
        (paper.notes, 0.7),
    )
    scores: list[float] = []
    for token in tokens:
        best = max(_best_token_ratio(token, text) * weight for text, weight in fields)
        if best < 0.9 and content:
            best = max(best, _best_token_ratio(token, content) * 0.75)
        scores.append(best)
    if not scores or min(scores) < 0.6:
        return 0.0
    return sum(scores) / len(scores)


def _fuzzy_query(
    session: Session,
    base_stmt,
    keyword: str,
    limit: int,
    offset: int,
) -> tuple[list[Paper], int]:
    """Fallback for typos/partial words: rank metadata and text similarity."""
    candidates = list(session.scalars(base_stmt).all())
    if not candidates:
        return [], 0
    contents = dict(
        session.execute(
            select(PaperContent.paper_id, PaperContent.content).where(
                PaperContent.paper_id.in_([paper.id for paper in candidates])
            )
        ).all()
    )
    tokens = [token for token in re.split(r"\s+", keyword.casefold()) if token]
    scored = []
    for paper in candidates:
        score = _paper_fuzzy_score(paper, tokens, contents.get(paper.id, "")[:120_000])
        if score >= 0.75:
            scored.append((score, paper))
    scored.sort(key=lambda item: (-item[0], -(item[1].year or 0), -item[1].id))
    total = len(scored)
    page = [paper for _, paper in scored[max(0, offset): max(0, offset) + limit]]
    return page, total


def query_papers(
    session: Session,
    *,
    q: str = "",
    status: str = "",
    tag: str = "",
    venue: str = "",
    year: int | None = None,
    partition: str = "",
    keyword: str = "",
    favorite: bool | None = None,
    sort: str = "recent",
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Paper], int]:
    base = select(Paper).options(
        selectinload(Paper.tags), joinedload(Paper.owner), joinedload(Paper.file)
    )
    if status:
        if status not in PAPER_STATUSES:
            raise ValueError("无效的阅读状态")
        base = base.where(Paper.status == status)
    if tag:
        base = base.where(Paper.tags.any(PaperTag.name == tag))
    if venue:
        base = base.where(Paper.venue == venue)
    if year is not None:
        base = base.where(Paper.year == year)
    if partition:
        if partition == "none":
            base = base.where(Paper.partition == "")
        elif partition in PAPER_PARTITIONS:
            base = base.where(Paper.partition == partition)
        else:
            raise ValueError("无效的分区")
    if keyword:
        keyword_map = paper_keyword_map(session)
        needle = keyword.casefold()
        matching = {
            paper_id
            for paper_id, terms in keyword_map.items()
            if needle in {term.casefold() for term in terms}
        }
        base = base.where(Paper.id.in_(matching))
    if favorite:
        base = base.where(Paper.favorite.is_(True))

    search_keyword = (q or "").strip().lower()
    stmt = base
    if search_keyword:
        keyword_map = paper_keyword_map(session)
        for token in [item for item in re.split(r"\s+", search_keyword) if item]:
            pattern = f"%{token}%"
            content_ids = select(PaperContent.paper_id).where(
                func.lower(PaperContent.content).like(pattern)
            )
            keyword_ids = {
                paper_id
                for paper_id, terms in keyword_map.items()
                if any(token in term.casefold() for term in terms)
            }
            stmt = stmt.where(
                or_(
                    func.lower(Paper.title).like(pattern),
                    func.lower(Paper.authors).like(pattern),
                    func.lower(Paper.venue).like(pattern),
                    func.lower(Paper.doi).like(pattern),
                    func.lower(Paper.abstract).like(pattern),
                    func.lower(Paper.notes).like(pattern),
                    Paper.id.in_(content_ids),
                    Paper.id.in_(keyword_ids),
                )
            )

    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    if search_keyword and total == 0:
        return _fuzzy_query(session, base, search_keyword, max(1, min(limit, 200)), max(0, offset))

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


def venue_facets(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Paper.venue, func.count(Paper.id))
        .where(Paper.venue != "")
        .group_by(Paper.venue)
        .order_by(func.count(Paper.id).desc(), func.lower(Paper.venue).asc())
    ).all()
    return [{"name": name, "count": int(count)} for name, count in rows]


def year_facets(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Paper.year, func.count(Paper.id))
        .where(Paper.year.is_not(None))
        .group_by(Paper.year)
        .order_by(Paper.year.desc())
    ).all()
    return [{"year": int(year), "count": int(count)} for year, count in rows]


def partition_facets(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Paper.partition, func.count(Paper.id)).group_by(Paper.partition)
    ).all()
    order = {"1区": 0, "2区": 1, "3区": 2, "4区": 3, "会议": 4, "预印本": 5, "": 6}
    items = [
        {
            "name": partition or "未分区",
            "value": partition or "none",
            "count": int(count),
        }
        for partition, count in rows
    ]
    items.sort(key=lambda item: order.get("" if item["value"] == "none" else item["value"], 9))
    return items


def duplicate_groups(session: Session) -> list[dict[str, Any]]:
    """Check the whole library for identical files, text, DOI or titles."""
    groups: list[dict[str, Any]] = []

    file_bucket: dict[str, list[Paper]] = defaultdict(list)
    file_rows = session.execute(
        select(FileRecord.sha256, Paper)
        .join(Paper, Paper.file_id == FileRecord.id)
        .where(FileRecord.sha256 != "")
    ).all()
    for digest, paper in file_rows:
        file_bucket[digest].append(paper)
    for digest, papers in file_bucket.items():
        if len(papers) > 1:
            groups.append({"kind": "file", "label": "文件完全相同", "key": digest, "papers": papers})

    text_bucket: dict[str, list[Paper]] = defaultdict(list)
    text_rows = session.execute(
        select(PaperContent.text_hash, Paper)
        .join(Paper, PaperContent.paper_id == Paper.id)
        .where(PaperContent.text_hash != "")
    ).all()
    for text_hash, paper in text_rows:
        text_bucket[text_hash].append(paper)
    for text_hash, papers in text_bucket.items():
        if len(papers) > 1:
            groups.append({"kind": "content", "label": "PDF 正文相同", "key": text_hash, "papers": papers})

    doi_bucket: dict[str, list[Paper]] = defaultdict(list)
    for paper in session.scalars(select(Paper).where(Paper.doi != "")).all():
        doi_key = normalize_doi(paper.doi)
        if doi_key:
            doi_bucket[doi_key].append(paper)
    for doi_key, papers in doi_bucket.items():
        if len(papers) > 1:
            groups.append({"kind": "doi", "label": "DOI 相同", "key": doi_key, "papers": papers})

    title_bucket: dict[str, list[Paper]] = defaultdict(list)
    for paper in session.scalars(select(Paper)).all():
        title_key = _normalize_title_key(paper.title)
        if title_key:
            title_bucket[title_key].append(paper)
    for title_key, papers in title_bucket.items():
        if len(papers) > 1:
            groups.append({"kind": "title", "label": "规范化标题相同", "key": title_key, "papers": papers})

    order = {"file": 0, "content": 1, "doi": 2, "title": 3}
    groups.sort(key=lambda group: (order.get(group["kind"], 9), -len(group["papers"])))
    return groups
