from __future__ import annotations

import difflib
import html
import json
import re
import subprocess
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import Paper, PaperContent
from ..object_store import get_object_store
from ..paper_rank import cas_partition, normalize_venue
from ..papers import (
    _clean_text,
    _is_plausible_title,
    _normalize_title_key,
    extract_pdf_text,
    inspect_pdf_metadata,
    normalize_doi,
)

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
ARXIV_RE = re.compile(r"arxiv[:\s]*(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
JATS_RE = re.compile(r"<[^>]+>")
USER_AGENT = "HISplatform/0.1 (local-first research platform)"


def missing_fields(paper: Paper) -> list[str]:
    fields = []
    for field in ("authors", "venue", "year", "doi", "abstract"):
        value = getattr(paper, field, None)
        if value is None or (isinstance(value, str) and not value.strip()):
            fields.append(field)
    return fields


def _paper_pdf_path(session: Session, paper: Paper) -> Path | None:
    if not paper.file_id or paper.file is None:
        return None
    settings = get_settings()
    cache_dir = settings.cache_dir / "agent_papers"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"paper_{paper.id}_{paper.file.sha256[:12]}.pdf"
    if target.is_file() and target.stat().st_size == paper.file.size:
        return target
    try:
        data = get_object_store().read_bytes(paper.file.object_key, max_size=300 * 1024 * 1024)
    except Exception:
        return None
    target.write_bytes(data)
    return target


def _http_json(url: str, timeout: int) -> dict[str, Any] | None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _crossref_work(doi: str, timeout: int) -> dict[str, Any] | None:
    doi = normalize_doi(doi)
    if not doi:
        return None
    data = _http_json(
        f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}", timeout
    )
    message = (data or {}).get("message")
    return message if isinstance(message, dict) else None


def _crossref_search(title: str, timeout: int) -> dict[str, Any] | None:
    query = " ".join(title.split())[:300]
    if len(query) < 8:
        return None
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(
        {"query.bibliographic": query, "rows": 3, "select": "DOI,title,author,container-title,issued,abstract,URL"}
    )
    data = _http_json(url, timeout)
    items = ((data or {}).get("message") or {}).get("items") or []
    wanted = _normalize_title_key(query)
    best = None
    best_score = 0.0
    for item in items:
        candidate = " ".join((item.get("title") or [""])[0].split())
        if not candidate:
            continue
        score = difflib.SequenceMatcher(None, wanted, _normalize_title_key(candidate)).ratio()
        if score > best_score:
            best, best_score = item, score
    return best if best_score >= 0.90 else None


def _arxiv_work(arxiv_id: str, timeout: int) -> dict[str, Any] | None:
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": arxiv_id})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            root = ET.fromstring(response.read())
    except Exception:
        return None
    namespace = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    entry = root.find("a:entry", namespace)
    if entry is None:
        return None
    title = _clean_text((entry.findtext("a:title", "", namespace) or "").strip())
    authors = [
        (node.findtext("a:name", "", namespace) or "").strip()
        for node in entry.findall("a:author", namespace)
    ]
    published = entry.findtext("a:published", "", namespace) or ""
    summary = _clean_text(entry.findtext("a:summary", "", namespace) or "")
    journal = entry.findtext("arxiv:journal_ref", "", namespace) or ""
    doi = entry.findtext("arxiv:doi", "", namespace) or f"10.48550/arXiv.{arxiv_id}"
    year = int(published[:4]) if published[:4].isdigit() else None
    return {
        "title": title,
        "authors": [name for name in authors if name],
        "venue": journal,
        "year": year,
        "doi": doi,
        "abstract": summary,
        "url": f"https://arxiv.org/abs/{arxiv_id}",
    }


def _crossref_fields(message: dict[str, Any]) -> dict[str, Any]:
    authors = []
    for author in message.get("author") or []:
        name = " ".join(
            part for part in (author.get("given", ""), author.get("family", "")) if part
        ).strip()
        if name:
            authors.append(name)
    year = None
    for key in ("published-print", "published-online", "issued", "created"):
        parts = ((message.get(key) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            year = int(parts[0])
            break
    venue = ""
    container = message.get("container-title") or []
    if container:
        venue = container[0] if isinstance(container[0], str) else str(container[0])
    abstract = _clean_text(JATS_RE.sub(" ", message.get("abstract") or ""))
    return {
        "title": _clean_text((message.get("title") or [""])[0]),
        "authors": authors,
        "venue": venue,
        "year": year,
        "doi": normalize_doi(message.get("DOI", "")),
        "abstract": abstract,
        "url": message.get("URL") or "",
    }


def _doi_from_text(text: str, paper: Paper) -> tuple[str, str]:
    doi = normalize_doi(paper.doi)
    if doi:
        return doi, ""
    match = DOI_RE.search(text[:120_000])
    if match:
        return normalize_doi(match.group(0)), ""
    arxiv = ARXIV_RE.search(text[:120_000])
    if arxiv:
        return f"10.48550/arXiv.{arxiv.group(1)}", arxiv.group(1)
    return "", ""


def _local_fields(path: Path | None, paper: Paper) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        return inspect_pdf_metadata(path, paper.file.filename if paper.file else None)
    except Exception:
        return {}


def _looks_like_filename_title(value: str) -> bool:
    text = _clean_text(value)
    if not text:
        return True
    if re.match(
        r"^(?:1-s2\.0-|s\d{4}-|remotesensing-|sensors-|applsci-|rs-|water-|land-|forests-|ieee[-_])",
        text,
        re.I,
    ):
        return True
    return " " not in text and bool(re.search(r"\d", text))


def _authors_from_content(content: str) -> str:
    """Recover the author line from the first page when no catalogue has it."""
    head = (content or "")[:3500]
    candidates: list[str] = []
    for raw in head.splitlines():
        line = " ".join(raw.split())
        if len(line) < 6 or len(line) > 500:
            continue
        if not re.search(r"[A-Za-z]", line):
            continue
        if re.search(
            r"\b(university|institute|laboratory|department|school|college|academy|"
            r"centre|center|faculty|research center)\b",
            line,
            re.I,
        ):
            continue
        low = line.lower()
        if any(token in low for token in (
            "journal", "transactions", "proceedings", "conference", "symposium",
            "vol.", "issn", "doi", "abstract", "keywords", "received",
        )):
            continue
        if "@" in line or "http" in low:
            continue
        has_marker = re.search(
            r"\b(?:Student|Senior|Life)?\s*Member\s*,?\s*IEEE\b|\bFellow\s*,?\s*IEEE\b",
            line,
            re.I,
        )
        if has_marker or ("," in line and re.search(r"[A-Z][a-z]+ [A-Z]", line)):
            candidates.append(line)
    if not candidates:
        return ""
    line = candidates[0]
    line = re.sub(
        r"\b(?:Student|Senior|Life)?\s*Member\s*,?\s*IEEE\b|\bFellow\s*,?\s*IEEE\b|\bIEEE\b",
        "",
        line,
        flags=re.I,
    )
    line = re.sub(r"[0-9*†‡]+", "", line)
    parts = re.split(r",|&|\band\b", line)
    names = []
    for part in parts:
        name = " ".join(part.split()).strip(" .-")
        if len(name) < 4 or len(name) > 80:
            continue
        if not re.fullmatch(r"[A-Za-zÀ-ÿ.\-' ]+", name):
            continue
        if len(name.split()) < 2:
            continue
        names.append(name)
    return ", ".join(names[:12])


def _abstract_from_nature_layout(text: str) -> str:
    """Nature/Scientific Reports put the abstract just before Introduction."""
    intro = re.search(r"\n\s*(?:1\s*)?Introduction\b", text, re.I)
    head = text[: intro.start()] if intro else text[:9000]
    paragraphs = [" ".join(block.split()) for block in re.split(r"\n\s*\n", head)]
    bad = ("university", "institute", "department", "faculty", "laboratory", "received:", "accepted:", "www.", "https://doi.org")
    candidates = [
        block for block in paragraphs
        if len(block) >= 250
        and not any(token in block.lower() for token in bad)
        and not block.lower().startswith(("article", "open"))
    ]
    if not candidates:
        return ""
    abstract = candidates[-1]
    abstract = re.sub(r"^[\d,;*†‡\s.]+", "", abstract)
    if len(abstract) < 80:
        return ""
    return abstract[:3000]


def _abstract_from_pdf(path: Path | None) -> str:
    """Extract a clean abstract with pdftotext's reading order (not -layout).

    The layout mode used for full-text search interleaves two-column text; the
    default reading order keeps the abstract readable and puts Elsevier's
    keyword column before it, where it can be skipped.
    """
    if path is None or not path.is_file():
        return ""
    try:
        result = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "2", "-q", str(path), "-"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    text = result.stdout.decode("utf-8", errors="ignore").replace("\x00", " ")
    if not text:
        return ""
    headings = [m for m in re.finditer(r"(?:^|\n)\s*(?:A B S T R A C T|Abstract|ABSTRACT)\b\s*[—\-:.]?\s*", text)]
    if not headings:
        return _abstract_from_nature_layout(text)
    head = headings[0]
    block = text[head.end(): head.end() + 8000]
    if block.lstrip().lower().startswith("keywords:"):
        parts = re.split(r"\n\s*\n", block.lstrip(), maxsplit=1)
        block = parts[1] if len(parts) > 1 else ""
    lines = [line.strip() for line in block.splitlines()]
    while lines and (not lines[0] or re.fullmatch(r"\d+", lines[0])):
        lines.pop(0)
    block = "\n".join(lines)
    block = re.split(
        r"\n\s*(?:Index Terms|Keywords?:|I\.\s|1\.\s*Introduction|INTRODUCTION)",
        block,
        maxsplit=1,
        flags=re.I,
    )[0]
    block = re.sub(r"-\n", "", block)
    abstract = " ".join(block.split())
    abstract = re.sub(r"^[—\-:.\s]+", "", abstract)
    abstract = re.sub(r"\b(?:Check for updates|Download PDF|View publication stats)\b", "", abstract, flags=re.I)
    abstract = " ".join(abstract.split())
    if len(abstract) < 80:
        return ""
    return abstract[:3000]


def _abstract_from_nature_content(content: str) -> str:
    """Nature layout with the abstract after the author line and before Introduction."""
    text = (content or "")[:12_000]
    intro = re.search(r"\n\s*(?:1\s*)?(?:Introduction|Related works?)\b", text, re.I)
    head = text[: intro.start()] if intro else text[:9000]
    lines = head.splitlines()
    author_index = None
    for index, line in enumerate(lines[:40]):
        if "&" in line or re.search(r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\d(?:,\d+)*", line):
            author_index = index
            break
    if author_index is None:
        return ""
    start = author_index + 1
    while start < len(lines):
        line = lines[start].strip()
        if not line or re.fullmatch(r"[\d,;*†‡\s]+", line):
            start += 1
            continue
        # Author-list continuations and affiliations end without a sentence.
        if len(line) < 50 and re.search(r"\d", line) and not line.endswith("."):
            start += 1
            continue
        if "&" in line and len(line) < 180:
            start += 1
            continue
        if len(line) < 120 and re.search(r"\d", line) and line.count(",") >= 1 and not line.endswith("."):
            start += 1
            continue
        break
    abstract = " ".join(" ".join(lines[start:]).split())
    if len(abstract) < 80:
        return ""
    return abstract[:3000]


def _abstract_from_content(content: str) -> str:
    """Pull the abstract out of the already-extracted paper text.

    This avoids re-downloading PDFs for publishers whose Crossref records do
    not include an abstract.
    """
    text = (content or "")[:60_000]
    # Elsevier two-column PDFs put the keyword list beside the abstract, so
    # pdftotext interleaves them. Do not store that as the abstract.
    if "A B S T R A C T" in text[:6000]:
        return ""
    match = re.search(
        r"(?:^|\n)\s*(?:Abstract|ABSTRACT)\s*[—\-:.]?\s*"
        r"(.{80,4000}?)"
        r"(?=\n\s*(?:Index Terms|Keywords?|I\.\s|1\.\s*Introduction|INTRODUCTION))",
        text,
        re.S,
    )
    if not match:
        return _abstract_from_nature_content(text)
    abstract = " ".join(match.group(1).split())
    abstract = re.sub(r"^[—\-:.\s]+", "", abstract)
    abstract = re.sub(r"\b(?:Check for updates|Download PDF|View publication stats)\b", "", abstract, flags=re.I)
    abstract = " ".join(abstract.split())
    if len(abstract) < 80:
        return ""
    return abstract[:3000]


def enrich_paper(
    session: Session,
    paper: Paper,
    *,
    online: bool | None = None,
) -> dict[str, Any]:
    """Fill blank literature metadata from the PDF itself and public catalogues.

    Existing values are never overwritten. The only exception is a title that
    is still just the filename, which is replaced when a better title is found.
    """
    settings = get_settings()
    if online is None:
        online = settings.agent_online_enrich
    timeout = max(2, int(settings.agent_http_timeout))
    changes: dict[str, dict[str, Any]] = {}
    sources: list[str] = []
    warnings: list[str] = []

    # Prefer the text already extracted at import time. A paper with a DOI can
    # be enriched from Crossref/arXiv without touching the PDF at all.
    has_doi = bool(normalize_doi(paper.doi))
    content_record = session.get(PaperContent, paper.id)
    stored_text = (content_record.content if content_record else "") or ""
    path = None
    if not has_doi and not stored_text:
        path = _paper_pdf_path(session, paper)
    text = stored_text[:120_000]
    if not text and path is not None:
        try:
            text = extract_pdf_text(path, max_chars=120_000)
        except Exception as exc:
            warnings.append(f"PDF 文本提取失败: {exc}")
    local = _local_fields(path, paper) if path is not None else {}
    current_title = (paper.title or "").strip()
    title_is_placeholder = (
        not current_title
        or not _is_plausible_title(current_title)
        or _looks_like_filename_title(current_title)
    )

    remote: dict[str, Any] = {}
    doi, arxiv_id = _doi_from_text(text, paper)
    if not arxiv_id:
        match = re.match(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]{4,5})", doi, re.I)
        if match:
            arxiv_id = match.group(1)
    if online and arxiv_id:
        found = _arxiv_work(arxiv_id, timeout)
        if found:
            remote = found
            sources.append("arXiv")
    if online and not remote and doi:
        message = _crossref_work(doi, timeout)
        if message:
            remote = _crossref_fields(message)
            sources.append("Crossref")
    if online and not remote and not doi:
        query_title = current_title if not title_is_placeholder else (local.get("title") or "")
        message = _crossref_search(query_title, timeout) if query_title else None
        if message:
            remote = _crossref_fields(message)
            sources.append("Crossref 标题匹配")
        elif arxiv_id:
            found = _arxiv_work(arxiv_id, timeout)
            if found:
                remote = found
                sources.append("arXiv")
    if not online:
        warnings.append("已关闭联网补全，仅使用 PDF 内嵌信息和文件名")

    def pick(field: str) -> str:
        local_value = local.get(field)
        remote_value = remote.get(field)
        if field == "authors":
            local_value = _clean_text(local_value) if local_value else ""
            if remote_value and len(remote_value) > len(local_value or ""):
                return ", ".join(remote_value[:12])
            return local_value or ""
        if field == "abstract":
            return _clean_text(remote_value) if remote_value else ""
        if field == "year":
            return str(remote_value or local_value or "")
        return _clean_text(remote_value or local_value or "")

    def apply(field: str, value: Any, *, replace: bool = False) -> None:
        if value in (None, ""):
            return
        current = getattr(paper, field, None)
        has_current = bool(current) and not (isinstance(current, str) and not current.strip())
        if has_current and not replace:
            return
        if field == "year":
            try:
                value = int(value)
            except (TypeError, ValueError):
                return
            if not 1900 <= value <= 2100:
                return
        if field == "venue":
            value = normalize_venue(_clean_text(value))[:256]
        if field == "doi":
            value = normalize_doi(value)[:256]
        if field == "title":
            value = " ".join(str(value).split())[:512]
        if current == value:
            return
        setattr(paper, field, value)
        changes[field] = {"old": current, "new": value}

    if title_is_placeholder:
        candidate = remote.get("title") or local.get("title")
        if candidate and _is_plausible_title(candidate) and not _looks_like_filename_title(candidate):
            apply("title", candidate, replace=True)
    for field in ("authors", "venue", "doi", "url", "abstract"):
        apply(field, pick(field))
    apply("year", remote.get("year") or local.get("year"))
    if not paper.doi and doi:
        apply("doi", doi)
    if not paper.url and paper.doi:
        apply("url", f"https://doi.org/{paper.doi}")
    if not paper.authors and content_record is not None and content_record.content:
        apply("authors", _authors_from_content(content_record.content))
    if not paper.abstract:
        pdf_path = _paper_pdf_path(session, paper)
        abstract = _abstract_from_pdf(pdf_path)
        if not abstract and content_record is not None and content_record.content:
            abstract = _abstract_from_content(content_record.content)
        apply("abstract", abstract)
    if "venue" in changes:
        new_partition = cas_partition(paper.venue)
        if new_partition != (paper.partition or ""):
            changes["partition"] = {"old": paper.partition, "new": new_partition}
            paper.partition = new_partition
    if changes:
        paper.updated_at = datetime.now(timezone.utc)
        session.flush()
    return {
        "paper_id": paper.id,
        "title": paper.title,
        "changed": changes,
        "sources": sources,
        "missing": missing_fields(paper),
        "warnings": warnings,
        "pdf_available": path is not None,
    }


def enrich_missing_papers(
    session: Session,
    *,
    limit: int = 20,
    online: bool | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    rows = session.scalars(
        select(Paper)
        .where(
            or_(
                Paper.authors == "",
                Paper.venue == "",
                Paper.year.is_(None),
                Paper.doi == "",
                Paper.abstract == "",
            )
        )
        .order_by(Paper.updated_at.desc())
        .limit(limit)
    ).all()
    results = []
    for paper in rows:
        try:
            results.append(enrich_paper(session, paper, online=online))
        except Exception as exc:  # keep one bad PDF from stopping the batch
            results.append({"paper_id": paper.id, "title": paper.title, "error": str(exc)})
    session.commit()
    changed = sum(1 for item in results if item.get("changed"))
    return {
        "checked": len(results),
        "changed": changed,
        "items": results,
    }


def paper_content_excerpt(session: Session, paper: Paper, limit: int = 4000) -> str:
    content = session.get(PaperContent, paper.id)
    if content and content.content:
        return content.content[:limit]
    return ""


def paper_metadata_payload(session: Session, paper: Paper) -> dict[str, Any]:
    return {
        "id": paper.id,
        "title": paper.title,
        "authors": paper.authors,
        "venue": paper.venue,
        "year": paper.year,
        "doi": paper.doi,
        "url": paper.url,
        "abstract": paper.abstract,
        "partition": paper.partition,
        "status": paper.status,
        "tags": [tag.name for tag in paper.tags],
        "missing_fields": missing_fields(paper),
        "has_pdf": bool(paper.file_id),
        "excerpt": paper_content_excerpt(session, paper, 600),
    }


def schedule_missing_metadata_enrichment(limit: int = 20) -> None:
    """Fill legacy rows in the background so upload-time enrichment is enough.

    Only runs in a real app (not the auth-disabled test profile) and respects
    the online-enrichment switch. Existing values are never overwritten.
    """
    import threading

    settings = get_settings()
    if settings.auth_disabled or not settings.agent_online_enrich:
        return

    def worker() -> None:
        from ...db import get_session_factory

        Session = get_session_factory()
        with Session() as session:
            ids = session.scalars(
                select(Paper.id)
                .where(
                    or_(
                        Paper.authors == "",
                        Paper.venue == "",
                        Paper.year.is_(None),
                        Paper.doi == "",
                        Paper.abstract == "",
                    )
                )
                .order_by(Paper.updated_at.desc())
                .limit(max(1, min(int(limit), 100)))
            ).all()
        for paper_id in ids:
            with Session() as session:
                paper = session.get(Paper, paper_id)
                if paper is None:
                    continue
                try:
                    enrich_paper(session, paper, online=True)
                    session.commit()
                except Exception:
                    session.rollback()

    threading.Thread(
        target=worker,
        daemon=True,
        name="paper-metadata-enrichment",
    ).start()
