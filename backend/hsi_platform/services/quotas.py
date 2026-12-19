"""Per-user storage and active-run quotas.

The storage quota attributes files to their owner through the existing
``FileRecord`` rows:

* datasets: ``Dataset.owner_id`` -> ``DatasetVersion`` -> ``DatasetFile`` and
  ``Split.file_id``;
* runs: ``Run.owner_id`` -> ``Artifact.file_id`` and ``Checkpoint.file_id``;
* papers: ``Paper.owner_id`` -> ``Paper.file_id``.

``FileRecord`` rows are deduplicated globally (datasets -> runs -> papers
priority for the breakdown) so a shared object never counts twice.  When
``user_id`` is ``None`` (``auth_disabled`` local mode), rows whose owner is
also ``NULL`` are counted; unowned legacy rows are not attributed to any
logged-in user.  Papers/datasets without an owner are therefore not charged to
a specific account, which matches the shared-library / shared-dataset model.

Quotas are disabled by default (``user_storage_quota_gb <= 0`` and
``max_active_runs_per_user <= 0``).  The settings are read with ``getattr`` so
older config files keep working until the fields are rolled out.
"""

from __future__ import annotations

import math
import threading
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    Artifact,
    Checkpoint,
    Dataset,
    DatasetFile,
    DatasetVersion,
    FileRecord,
    Paper,
    Run,
    Split,
)

ACTIVE_RUN_STATUSES = ("queued", "starting", "running", "cancelling")

_BYTES_PER_MB = 1024 ** 2
_BYTES_PER_GB = 1024 ** 3
# Serialize quota checks within the process to reduce check-then-act (TOCTOU)
# races between concurrent uploads/run creations.
_quota_lock = threading.Lock()


def quota_bytes(settings=None) -> int:
    """Return the per-user storage quota in bytes; <= 0 means unlimited."""
    settings = settings or get_settings()
    raw = getattr(settings, "user_storage_quota_gb", 0.0)
    if raw is None:
        return 0
    try:
        gigabytes = float(raw)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(gigabytes) or gigabytes <= 0:
        return 0
    return int(gigabytes * _BYTES_PER_GB)


def _user_id(user: Any) -> int | None:
    """Accept a user object, a plain user id or ``None``."""
    if user is None:
        return None
    if isinstance(user, int) and not isinstance(user, bool):
        return user
    return getattr(user, "id", None)


def _owner_condition(column, user_id: int | None):
    if user_id is None:
        return column.is_(None)
    return column == user_id


def _sizes_for_queries(session: Session, *id_queries) -> dict[int, int]:
    """Load FileRecord sizes for a set of ``SELECT file_id`` queries."""
    predicates = [FileRecord.id.in_(query) for query in id_queries if query is not None]
    if not predicates:
        return {}
    rows = session.execute(
        select(FileRecord.id, FileRecord.size).where(or_(*predicates))
    ).all()
    return {
        int(file_id): int(size or 0)
        for file_id, size in rows
        if file_id is not None
    }


def user_storage_usage(
    session: Session, user_id: int | None, settings=None
) -> dict[str, Any]:
    """Aggregate storage used by one user (owner_id IS NULL for local mode)."""
    user_id = _user_id(user_id)

    dataset_files = (
        select(DatasetFile.file_id)
        .join(DatasetVersion, DatasetFile.version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(_owner_condition(Dataset.owner_id, user_id))
    )
    split_files = (
        select(Split.file_id)
        .join(DatasetVersion, Split.dataset_version_id == DatasetVersion.id)
        .join(Dataset, DatasetVersion.dataset_id == Dataset.id)
        .where(
            _owner_condition(Dataset.owner_id, user_id),
            Split.file_id.isnot(None),
        )
    )
    run_artifacts = (
        select(Artifact.file_id)
        .join(Run, Artifact.run_id == Run.id)
        .where(_owner_condition(Run.owner_id, user_id))
    )
    run_checkpoints = (
        select(Checkpoint.file_id)
        .join(Run, Checkpoint.run_id == Run.id)
        .where(_owner_condition(Run.owner_id, user_id))
    )
    paper_files = (
        select(Paper.file_id)
        .where(
            _owner_condition(Paper.owner_id, user_id),
            Paper.file_id.isnot(None),
        )
    )

    dataset_sizes = _sizes_for_queries(session, dataset_files, split_files)
    run_sizes = _sizes_for_queries(session, run_artifacts, run_checkpoints)
    paper_sizes = _sizes_for_queries(session, paper_files)

    counted: set[int] = set()

    def _take(sizes: dict[int, int]) -> int:
        subtotal = 0
        for file_id, size in sizes.items():
            if file_id in counted:
                continue
            counted.add(file_id)
            subtotal += size
        return subtotal

    datasets_bytes = _take(dataset_sizes)
    runs_bytes = _take(run_sizes)
    papers_bytes = _take(paper_sizes)
    other_bytes = 0
    total_bytes = datasets_bytes + runs_bytes + papers_bytes + other_bytes

    quota = quota_bytes(settings)
    unlimited = quota <= 0
    return {
        "user_id": user_id,
        "total_bytes": total_bytes,
        "breakdown": {
            "datasets_bytes": datasets_bytes,
            "runs_bytes": runs_bytes,
            "papers_bytes": papers_bytes,
            "other_bytes": other_bytes,
        },
        "quota_bytes": quota,
        "remaining_bytes": None if unlimited else max(0, quota - total_bytes),
        "unlimited": unlimited,
    }


def _format_mb(byte_count: int) -> str:
    return f"{max(0, byte_count) / _BYTES_PER_MB:.2f} MB"


def _format_gb(byte_count: int) -> str:
    gigabytes = max(0, byte_count) / _BYTES_PER_GB
    if gigabytes >= 1:
        text = f"{gigabytes:.2f}"
    elif gigabytes >= 0.01:
        text = f"{gigabytes:.4f}"
    else:
        text = f"{gigabytes:.6f}"
    text = text.rstrip("0").rstrip(".")
    return f"{text or '0'} GB"


def ensure_storage_quota(
    session: Session, user: Any, additional_bytes: int, settings=None
) -> None:
    """Raise HTTP 413 when the upload would exceed the user's storage quota."""
    settings = settings or get_settings()
    quota = quota_bytes(settings)
    if quota <= 0:
        return
    additional = max(0, int(additional_bytes or 0))
    with _quota_lock:
        usage = user_storage_usage(session, _user_id(user), settings=settings)
        current = int(usage["total_bytes"])
        if current + additional <= quota:
            return
    raise HTTPException(
        413,
        "存储配额不足："
        f"已使用 {_format_mb(current)}，配额 {_format_gb(quota)}，"
        f"本次需要 {_format_mb(additional)}"
        "（管理员可在 .env 调整 HISPLATFORM_USER_STORAGE_QUOTA_GB）",
    )


def ensure_run_concurrency(
    session: Session, user: Any, additional_runs: int = 1, settings=None
) -> None:
    """Raise HTTP 429 when creating runs would exceed the active-run limit."""
    settings = settings or get_settings()
    raw_limit = getattr(settings, "max_active_runs_per_user", 0)
    try:
        limit = int(raw_limit or 0)
    except (TypeError, ValueError):
        limit = 0
    if limit <= 0:
        return
    owner_id = _user_id(user)
    additional = max(0, int(additional_runs or 0))
    with _quota_lock:
        active = int(
            session.scalar(
                select(func.count(Run.id)).where(
                    _owner_condition(Run.owner_id, owner_id),
                    Run.status.in_(ACTIVE_RUN_STATUSES),
                )
            )
            or 0
        )
        if active + additional <= limit:
            return
    raise HTTPException(
        429,
        f"活动实验数已达上限（{active}/{limit}）："
        "请等待运行中的实验完成或联系管理员调整 "
        "HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER",
    )


def user_quota_payload(session: Session, user: Any, settings=None) -> dict[str, Any]:
    """Payload returned by ``GET /api/auth/quota``."""
    return user_storage_usage(session, _user_id(user), settings=settings)
