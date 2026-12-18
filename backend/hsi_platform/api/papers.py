from __future__ import annotations

import shutil
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Paper
from ..schemas import PaperUpdate
from ..services import papers as papers_service
from ..services.app_settings import get_app_settings
from ..services.auth import require_user
from ..utils import repair_filename_encoding
from ..services.agent.task_queue import enqueue_task, get_agent_task_worker
from ..services.knowledge import keyword_facets, paper_keyword_map
from ..services.paper_archives import MAX_ARCHIVE_BYTES, extract_pdf_archive, is_pdf_archive
from ..services.quotas import ensure_storage_quota
from ..services.papers import (
    MAX_PAPER_BYTES,
    PAPER_STATUSES,
    DuplicatePaperError,
    apply_update,
    catalog_index,
    create_paper_from_stream,
    delete_paper,
    duplicate_groups,
    find_duplicate_paper,
    import_local_papers,
    import_pdf_path,
    inspect_pdf_metadata,
    paper_dedupe_keys,
    paper_stats,
    partition_facets,
    query_papers,
    tag_facets,
    venue_facets,
    year_facets,
)
from ..services.upload_limits import limit_label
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


def _schedule_metadata_enrichment(paper_ids: list[int], limit: int = 100) -> None:
    """Fill metadata for a batch after the upload response has been sent."""
    settings = get_settings()
    ids = paper_ids[:limit]
    if not ids or not settings.agent_online_enrich:
        return

    def worker() -> None:
        from ..db import get_session_factory
        from ..services.agent.literature import enrich_paper

        Session = get_session_factory()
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
        name=f"paper-enrich-{len(ids)}",
    ).start()


def _save_upload(upload: UploadFile, target: Path, max_bytes: int, label: str) -> int:
    size = 0
    with open(target, "wb") as handle:
        while chunk := upload.file.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise HTTPException(400, f"{label}超过 {limit_label(max_bytes)} 上限")
            handle.write(chunk)
    if size == 0:
        raise HTTPException(400, f"{label}为空")
    return size


@router.get("/papers")
def list_papers(
    q: str = Query(default="", max_length=200),
    status: str = Query(default=""),
    tag: str = Query(default=""),
    venue: str = Query(default=""),
    year: int | None = Query(default=None, ge=1900, le=2100),
    partition: str = Query(default=""),
    keyword: str = Query(default="", max_length=128),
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
            venue=venue,
            year=year,
            partition=partition,
            keyword=keyword,
            favorite=favorite,
            sort=sort,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    keyword_map = paper_keyword_map(session)
    return {
        "items": [
            paper_summary(session, paper, keyword_map.get(paper.id, []))
            for paper in items
        ],
        "total": total,
        "stats": paper_stats(session),
        "tags": tag_facets(session),
        "venues": venue_facets(session),
        "years": year_facets(session),
        "partitions": partition_facets(session),
        "keywords": keyword_facets(keyword_map),
    }


def _autopilot_mode(session, key: str) -> str:
    values = get_app_settings(session)
    mode = str(values.get(key) or "off")
    if not values.get("autopilot.enabled", True) and mode == "agent":
        return "off"
    return mode


def _enqueue_literature(session, paper_ids: list[int], *, created_by: int | None, source: str) -> int | None:
    if not paper_ids:
        return None
    task = enqueue_task(
        session,
        kind="literature",
        title=f"自动补全文献元数据（{len(paper_ids)} 篇）",
        target_type="paper",
        target_id=paper_ids[0],
        input_payload={"paper_ids": paper_ids, "source": source},
        created_by=created_by,
        dedupe_key=f"literature:{source}:{','.join(map(str, paper_ids[:20]))}",
    )
    session.commit()
    get_agent_task_worker().wake()
    return task.id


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
    filename = repair_filename_encoding(file.filename or "paper.pdf")
    if not Path(filename).name.lower().endswith(".pdf"):
        raise HTTPException(400, "仅支持上传 PDF 文件")
    if status not in PAPER_STATUSES:
        raise HTTPException(400, "无效的阅读状态")
    parsed_year = _parse_year(year)
    settings = get_settings()
    temp_dir = settings.data_dir / "tmp"
    temp_path = temp_dir / f"upload_{uuid.uuid4().hex}.pdf"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        if getattr(file, "size", None) is not None:
            ensure_storage_quota(session, user, int(file.size))
        size = _save_upload(file, temp_path, MAX_PAPER_BYTES, "PDF ")
        ensure_storage_quota(session, user, size)
        with open(temp_path, "rb") as handle:
            paper = create_paper_from_stream(
                session,
                handle,
                filename,
                owner=user,
                title=title,
                authors=authors,
                venue=venue,
                year=parsed_year,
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
    except DuplicatePaperError as exc:
        session.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface storage errors to the uploader
        session.rollback()
        raise HTTPException(400, f"上传失败：{exc}") from exc
    finally:
        temp_path.unlink(missing_ok=True)
    payload = paper_summary(session, paper)
    mode = _autopilot_mode(session, "autopilot.literature_upload")
    if mode == "agent":
        task_id = _enqueue_literature(
            session, [paper.id], created_by=getattr(user, "id", None), source="upload"
        )
        payload["autopilot"] = "agent"
        payload["task_id"] = task_id
        return payload
    if mode == "legacy":
        # A failure must never lose the uploaded PDF.
        from ..services.agent.literature import enrich_paper

        try:
            adaptation = enrich_paper(session, paper, online=None)
            session.commit()
            payload = paper_summary(session, paper)
            payload["adaptation"] = adaptation
        except Exception as exc:  # noqa: BLE001 - enrichment must not lose the upload
            session.rollback()
            payload["adaptation"] = {"error": str(exc)}
    return payload


@router.post("/papers/{paper_id}/enrich")
def enrich_paper_metadata(
    paper_id: int,
    online: bool = True,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    """Fill blank literature metadata from the PDF and public catalogues."""
    paper = _get_paper(session, paper_id)
    from ..services.agent.literature import enrich_paper

    try:
        result = enrich_paper(session, paper, online=online)
        session.commit()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        raise HTTPException(400, f"补全失败：{exc}") from exc
    return {"result": result, "paper": paper_summary(session, paper)}


@router.post("/papers/inspect")
def inspect_paper(
    file: UploadFile = File(...),
    user=Depends(require_user),
):
    filename = Path(repair_filename_encoding(file.filename or "paper.pdf")).name
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "仅支持识别 PDF 文件")
    settings = get_settings()
    temp_dir = settings.data_dir / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"inspect_{uuid.uuid4().hex}.pdf"
    try:
        _save_upload(file, temp_path, MAX_PAPER_BYTES, "PDF ")
        return inspect_pdf_metadata(temp_path, filename)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"识别失败：{exc}") from exc
    finally:
        temp_path.unlink(missing_ok=True)


@router.post("/papers/upload-archive")
def upload_paper_archive(
    file: UploadFile = File(...),
    status: str = Form("unread"),
    tags: str = Form(""),
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    filename = Path(repair_filename_encoding(file.filename or "papers.zip")).name
    if not is_pdf_archive(filename):
        raise HTTPException(400, "请上传 .zip、.tar、.tar.gz 或 .tgz 压缩包")
    if status not in PAPER_STATUSES:
        raise HTTPException(400, "无效的阅读状态")

    settings = get_settings()
    temp_root = settings.data_dir / "tmp"
    temp_dir = temp_root / f"paper_archive_{uuid.uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    archive_path = temp_dir / filename
    try:
        if getattr(file, "size", None) is not None:
            ensure_storage_quota(session, user, int(file.size))
        _save_upload(file, archive_path, MAX_ARCHIVE_BYTES, "压缩包")
        extracted = extract_pdf_archive(archive_path, temp_dir / "extracted")
        if not extracted:
            raise HTTPException(400, "压缩包中没有 PDF 文件")
        pending_bytes = sum(
            path.stat().st_size for path in extracted if path.is_file()
        )
        ensure_storage_quota(session, user, pending_bytes)

        catalog, catalog_by_title = catalog_index()
        hashes, text_hashes, titles, dois = paper_dedupe_keys(session)
        imported: list[dict] = []
        imported_ids: list[int] = []
        skipped = 0
        errors: list[dict] = []
        for path in extracted:
            try:
                paper = import_pdf_path(
                    session,
                    path,
                    owner=user,
                    status=status,
                    tags=_parse_tags(tags),
                    hashes=hashes,
                    text_hashes=text_hashes,
                    titles=titles,
                    dois=dois,
                    catalog=catalog,
                    catalog_by_title=catalog_by_title,
                )
                if paper is None:
                    skipped += 1
                else:
                    imported.append(paper_summary(session, paper))
                    imported_ids.append(paper.id)
            except Exception as exc:  # noqa: BLE001 - one bad PDF must not stop the batch
                errors.append({"file": path.name, "error": str(exc)})
        session.commit()
        mode = _autopilot_mode(session, "autopilot.literature_upload")
        task_id = None
        if mode == "agent":
            task_id = _enqueue_literature(
                session, imported_ids, created_by=getattr(user, "id", None), source="archive"
            )
        elif mode == "legacy":
            _schedule_metadata_enrichment(imported_ids)
        return {
            "imported": len(imported),
            "skipped": skipped,
            "errors": errors,
            "papers": imported,
            "autopilot": mode,
            "task_id": task_id,
        }
    except HTTPException:
        session.rollback()
        raise
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        raise HTTPException(400, f"压缩包导入失败：{exc}") from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _pending_local_import_bytes() -> int:
    """Total size of local PDFs the literature importer may copy."""
    settings = papers_service.get_settings()
    directory = Path(settings.data_dir) / "literature"
    if not directory.is_dir():
        return 0
    total = 0
    for path in directory.iterdir():
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


@router.post("/papers/import-local")
def import_local(
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    try:
        pending_bytes = _pending_local_import_bytes()
        if pending_bytes > 0:
            ensure_storage_quota(session, user, pending_bytes)
        result = import_local_papers(session, user)
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        raise HTTPException(400, f"导入失败：{exc}") from exc
    paper_ids = result.pop("paper_ids", [])
    mode = _autopilot_mode(session, "autopilot.literature_upload")
    if mode == "agent":
        result["task_id"] = _enqueue_literature(
            session, paper_ids, created_by=getattr(user, "id", None), source="local-import"
        )
    elif mode == "legacy":
        _schedule_metadata_enrichment(paper_ids)
    result["autopilot"] = mode
    return result


@router.get("/papers/duplicates")
def paper_duplicates(session: Session = Depends(get_db)):
    groups = duplicate_groups(session)
    paper_ids = {paper.id for group in groups for paper in group["papers"]}
    return {
        "groups": [
            {
                "kind": group["kind"],
                "label": group["label"],
                "key": group["key"],
                "papers": [paper_summary(session, paper) for paper in group["papers"]],
            }
            for group in groups
        ],
        "group_count": len(groups),
        "paper_count": len(paper_ids),
    }


@router.get("/papers/{paper_id}")
def get_paper(paper_id: int, session: Session = Depends(get_db)):
    paper = _get_paper(session, paper_id)
    keyword_map = paper_keyword_map(session)
    return paper_summary(session, paper, keyword_map.get(paper.id, []))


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
        if payload.model_fields_set & {"title", "doi"}:
            duplicate = find_duplicate_paper(
                session, title=paper.title, doi=paper.doi, exclude_id=paper.id
            )
            if duplicate is not None:
                session.rollback()
                raise HTTPException(409, f"论文已在库中：{duplicate.title}")
        session.commit()
    except HTTPException:
        raise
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
