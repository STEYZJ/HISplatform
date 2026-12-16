"""Read-only consistency inspection and conservative repairs.

The platform keeps metadata in SQLite and object bytes in an ObjectStore. These
helpers compare both sides, report orphan/missing records, and only offer a
narrow repair that deletes unreferenced FileRecord rows whose object no longer
exists. Object bytes are never deleted automatically.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from ..db import Base
from ..models import Artifact, Checkpoint, DatasetFile, FileRecord, Paper, Split
from .object_store import ObjectStore, get_object_store

SAMPLE_LIMIT = 100

# Keep in sync with services/files.py:cleanup_orphan_files.
REFERENCE_MODELS = (Artifact, Checkpoint, DatasetFile, Paper, Split)

# SQLite internal tables and migration bookkeeping are not unmanaged tables.
IGNORED_TABLES = {"alembic_version", "sqlite_sequence"}


def _file_sample(record: FileRecord) -> dict:
    return {
        "id": record.id,
        "object_key": record.object_key,
        "filename": record.filename,
        "size": record.size,
    }


def _file_records(session: Session) -> list[FileRecord]:
    return list(session.scalars(select(FileRecord).order_by(FileRecord.id)).all())


def _referenced_file_ids(session: Session) -> set[int]:
    referenced: set[int] = set()
    for model in REFERENCE_MODELS:
        rows = session.scalars(
            select(model.file_id).where(model.file_id.is_not(None))
        ).all()
        referenced.update(int(file_id) for file_id in rows if file_id is not None)
    return referenced


def _unmanaged_tables(session: Session) -> list[str]:
    bind = session.get_bind()
    if bind.dialect.name == "sqlite":
        table_names = list(
            session.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            ).scalars()
        )
    else:
        table_names = list(inspect(bind).get_table_names())
    managed = set(Base.metadata.tables.keys())
    return sorted(
        name
        for name in table_names
        if name not in managed
        and name not in IGNORED_TABLES
        and not name.startswith("sqlite_")
    )


def _listed_object_keys(store: ObjectStore) -> tuple[list[str] | None, str]:
    try:
        keys = store.list_keys()
    except NotImplementedError:
        return None, "object store does not implement list_keys()"
    except AttributeError:
        return None, "object store does not implement list_keys()"
    except Exception as exc:  # pragma: no cover - backend/network dependent
        return None, str(exc)
    if keys is None:
        return None, "object store returned no key listing"
    return [str(key) for key in keys], ""


def consistency_report(session: Session, store: ObjectStore | None = None) -> dict:
    """Inspect database/object-store consistency without mutating anything.

    A definitive missing object is represented by ``store.exists()`` returning
    ``False``. Backend/network errors raised by ``exists()`` are recorded in
    ``object_store_error`` and are never misclassified as missing objects.
    """
    store = store or get_object_store()
    records = _file_records(session)
    known_keys = {record.object_key for record in records}

    missing_records: list[FileRecord] = []
    object_errors: list[dict] = []
    for record in records:
        try:
            exists = bool(store.exists(record.object_key))
        except Exception as exc:
            object_errors.append(
                {
                    "id": record.id,
                    "object_key": record.object_key,
                    "error": str(exc),
                }
            )
            continue
        if not exists:
            missing_records.append(record)

    listing, listing_error = _listed_object_keys(store)
    if object_errors:
        # A failed existence check means the store is not reliably readable.
        # Mark listing unavailable too so no caller mistakes this report for a
        # complete inspection.
        listing = None
        listing_error = listing_error or (
            f"{len(object_errors)} object existence check(s) failed: "
            f"{object_errors[0]['error']}"
        )

    if listing is None:
        object_count: int | None = None
        orphan_keys: list[str] = []
        orphan_available = False
    else:
        stored_keys = set(listing)
        object_count = len(stored_keys)
        orphan_keys = sorted(stored_keys - known_keys)
        orphan_available = True

    referenced = _referenced_file_ids(session)
    unreferenced_records = [
        record for record in records if record.id not in referenced
    ]
    unmanaged_tables = _unmanaged_tables(session)

    missing_count = len(missing_records)
    unreferenced_count = len(unreferenced_records)
    orphan_count = len(orphan_keys) if orphan_available else None

    status = getattr(store, "status", None) or {}
    backend_name = status.get("backend") or getattr(store, "backend_name", "unknown")
    object_store_error = (
        f"{len(object_errors)} object existence check(s) failed: "
        f"{object_errors[0]['error']}"
        if object_errors
        else None
    )

    report = {
        "ok": (
            missing_count == 0
            and unreferenced_count == 0
            and len(unmanaged_tables) == 0
            and not object_errors
            and orphan_available
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "storage_backend": backend_name,
        "file_record_count": len(records),
        "object_count": object_count,
        "missing_object_count": missing_count,
        "missing_objects": {
            "total": missing_count,
            "samples": [
                _file_sample(record) for record in missing_records[:SAMPLE_LIMIT]
            ],
        },
        "orphan_object_count": orphan_count,
        "orphan_objects": {
            "total": orphan_count,
            "samples": orphan_keys[:SAMPLE_LIMIT],
            "available": orphan_available,
        },
        "unreferenced_file_record_count": unreferenced_count,
        "unreferenced_file_records": {
            "total": unreferenced_count,
            "samples": [
                _file_sample(record) for record in unreferenced_records[:SAMPLE_LIMIT]
            ],
        },
        "unmanaged_tables": unmanaged_tables,
        "objects_listing_available": orphan_available,
        "object_store_error": object_store_error,
        "object_store_errors": {
            "total": len(object_errors),
            "samples": object_errors[:SAMPLE_LIMIT],
        },
    }
    if listing_error:
        report["orphan_objects"]["error"] = listing_error
    report["summary"] = {
        "file_record_count": len(records),
        "object_count": object_count,
        "missing_object_count": missing_count,
        "orphan_object_count": orphan_count,
        "unreferenced_file_record_count": unreferenced_count,
        "unmanaged_table_count": len(unmanaged_tables),
    }
    return report


def _refused_result(
    dry_run: bool,
    error: str,
    *,
    extra: dict | None = None,
) -> dict:
    payload = {
        "dry_run": bool(dry_run),
        "refused": True,
        "reason": error,
        "error": error,
        "object_store_error": error,
        "candidate_count": 0,
        "deleted_count": 0,
        "candidate_ids": [],
        "would_delete_ids": [],
        "deleted_ids": [],
    }
    if extra:
        payload.update(extra)
    return payload


def repair_missing_unreferenced(
    session: Session,
    store: ObjectStore | None = None,
    dry_run: bool = True,
    allowed_ids: Iterable[int] | None = None,
) -> dict:
    """Delete unreferenced FileRecord rows whose object is missing.

    Objects are never deleted. Referenced records (including records pointing at
    missing objects) are left untouched so the report keeps flagging them.
    Any object-store error (not a definitive missing result) refuses the whole
    repair without mutating the database. When ``allowed_ids`` is provided, only
    the intersection with those ids is considered (used by the CLI to enforce
    the dry-run candidate set).
    """
    store = store or get_object_store()
    records = _file_records(session)
    referenced = _referenced_file_ids(session)

    allowed: set[int] | None = None
    if allowed_ids is not None:
        allowed = {int(item) for item in allowed_ids}

    targets: list[FileRecord] = []
    for record in records:
        if record.id in referenced:
            continue
        if allowed is not None and int(record.id) not in allowed:
            continue
        try:
            exists = bool(store.exists(record.object_key))
        except Exception as exc:
            return _refused_result(
                dry_run,
                f"对象存储检查失败，已拒绝修复：{exc}",
            )
        if not exists:
            targets.append(record)

    target_ids = sorted({int(record.id) for record in targets})
    if dry_run:
        return {
            "dry_run": True,
            "refused": False,
            "candidate_count": len(target_ids),
            "deleted_count": 0,
            "candidate_ids": target_ids,
            "would_delete_ids": target_ids,
            "deleted_ids": [],
        }

    # Re-check every candidate right before deleting; an object may have
    # reappeared (or the store may fail again) after the dry-run.
    confirmed: list[FileRecord] = []
    reappeared: list[int] = []
    for record in targets:
        try:
            exists = bool(store.exists(record.object_key))
        except Exception as exc:
            return _refused_result(
                False,
                f"删除前重新检查对象存储失败，已拒绝修复：{exc}",
                extra={"would_delete_ids": target_ids},
            )
        if exists:
            reappeared.append(int(record.id))
            continue
        confirmed.append(record)

    for record in confirmed:
        session.delete(record)
    if confirmed:
        session.flush()

    deleted_ids = sorted({int(record.id) for record in confirmed})
    return {
        "dry_run": False,
        "refused": False,
        "candidate_count": len(target_ids),
        "deleted_count": len(deleted_ids),
        "candidate_ids": target_ids,
        "would_delete_ids": [],
        "deleted_ids": deleted_ids,
        "skipped_existing_ids": sorted(set(reappeared)),
    }
