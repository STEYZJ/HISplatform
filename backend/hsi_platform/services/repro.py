"""Reproducibility helpers: environment snapshot, run bundle export/import."""

from __future__ import annotations

import importlib.metadata
import json
import math
import os
import platform
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import PROJECT_ROOT, get_settings
from ..models import (
    Artifact,
    Checkpoint,
    Dataset,
    DatasetVersion,
    ModelRegistry,
    Run,
    Split,
    User,
    utcnow,
)
from ..utils import ensure_within, json_safe, read_json
from .files import put_path_as_file
from .object_store import get_object_store
from .records import (
    save_final_metrics,
    set_run_params,
    set_run_summary,
    set_run_tags,
)
from .upload_limits import MAX_EXTRACTED_BYTES, MAX_UPLOAD_BYTES, limit_label

BUNDLE_SCHEMA_VERSION = 1
MAX_BUNDLE_FILES = 20000
MAX_MANIFEST_BYTES = 10 * 1024 * 1024

PRIMARY_ARTIFACT_NAMES = {
    "config": "config.json",
    "summary": "summary.json",
    "history": "history.jsonl",
    "log": "train.log",
    "environment": "environment.json",
}
CANONICAL_IMPORTS = (
    ("config.json", "config"),
    ("summary.json", "summary"),
    ("history.jsonl", "history"),
    ("train.log", "log"),
    ("environment.json", "environment"),
)


class BundleImportError(ValueError):
    """Raised when an imported bundle is invalid or unsafe."""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


# ---------------------------------------------------------------------------
# Environment snapshot
# ---------------------------------------------------------------------------


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


def _git_info() -> tuple[str, bool]:
    commit = ""
    dirty = False
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0:
            commit = (result.stdout or "").strip()
    except Exception:
        commit = ""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0:
            dirty = bool((result.stdout or "").strip())
    except Exception:
        dirty = False
    return commit, dirty


def _nvidia_smi() -> str:
    try:
        if shutil.which("nvidia-smi") is None:
            return ""
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if result.returncode != 0:
            return ""
        lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
        return lines[0] if lines else ""
    except Exception:
        return ""


def _collect_environment_snapshot() -> dict[str, Any]:
    try:
        app_version = str(get_settings().app_version)
    except Exception:
        app_version = ""

    cuda_available: bool | None = None
    cuda_version = ""
    try:
        import torch  # type: ignore

        cuda_available = bool(torch.cuda.is_available())
        torch_cuda = getattr(getattr(torch, "version", None), "cuda", None)
        cuda_version = str(torch_cuda) if torch_cuda else ""
    except Exception:
        cuda_available = None
        cuda_version = ""

    git_commit, git_dirty = _git_info()
    packages = {
        "torch": _package_version("torch"),
        "cuda": cuda_version or None,
        "numpy": _package_version("numpy"),
        "scipy": _package_version("scipy"),
        "sklearn": _package_version("scikit-learn"),
        "alembic": _package_version("alembic"),
        "fastapi": _package_version("fastapi"),
        "sqlalchemy": _package_version("sqlalchemy"),
    }
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "platform_version": app_version,
        "python_version": sys.version.split()[0] if sys.version else "",
        "platform": platform.platform(),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_count": os.cpu_count(),
        "git_commit": git_commit,
        "git_dirty": bool(git_dirty),
        "cuda_available": cuda_available,
        "cuda_version": cuda_version,
        "packages": packages,
        "nvidia_smi": _nvidia_smi(),
    }


def collect_environment_snapshot() -> dict[str, Any]:
    """Collect a best-effort, JSON-serializable environment snapshot.

    Never raises: each probe is guarded and falls back to empty / null values.
    """
    try:
        return _collect_environment_snapshot()
    except Exception:
        return {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "platform_version": "",
            "python_version": "",
            "platform": "",
            "os": "",
            "cpu_count": os.cpu_count(),
            "git_commit": "",
            "git_dirty": False,
            "cuda_available": None,
            "cuda_version": "",
            "packages": {
                "torch": None,
                "cuda": None,
                "numpy": None,
                "scipy": None,
                "sklearn": None,
                "alembic": None,
                "fastapi": None,
                "sqlalchemy": None,
            },
            "nvidia_smi": "",
        }


# ---------------------------------------------------------------------------
# Bundle export helpers
# ---------------------------------------------------------------------------


def _safe_token(value: Any, fallback: str = "other", limit: int = 48) -> str:
    raw = str(value or "").strip()
    clean = re.sub(r"[^\w.\-]+", "_", raw, flags=re.UNICODE).strip(" .")
    if not clean:
        clean = fallback
    return clean[:limit]


def _safe_name(value: Any, fallback: str = "file") -> str:
    raw = str(value or "").replace("\\", "/").split("/")[-1].replace("\x00", "")
    clean = re.sub(r"[^\w.\-]+", "_", raw, flags=re.UNICODE).strip(" .")
    if not clean or clean in {".", ".."}:
        clean = fallback
    if len(clean) > 160:
        stem, suffix = posixpath.splitext(clean)
        clean = stem[: max(1, 160 - len(suffix))] + suffix
    return clean


def _store_has(store, key: str | None) -> bool:
    if not key:
        return False
    try:
        return bool(store.exists(key))
    except Exception:
        return False


def _read_environment_snapshot(store, artifacts: list[Artifact], work_dir: Path) -> dict[str, Any]:
    env_artifact = next((item for item in artifacts if item.kind == "environment" and item.file), None)
    if env_artifact is not None and _store_has(store, env_artifact.file.object_key):
        try:
            raw = store.read_bytes(env_artifact.file.object_key, max_size=1024 * 1024)
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    env_path = work_dir / "environment.json"
    if env_path.is_file():
        try:
            parsed = read_json(env_path, None)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return collect_environment_snapshot()


def _write_zip_entry(zf: zipfile.ZipFile, arcname: str, plan: dict[str, Any], store) -> None:
    with zf.open(arcname, "w", force_zip64=True) as target:
        if plan.get("path") is not None:
            with open(plan["path"], "rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    target.write(chunk)
        else:
            for chunk in store.iter_bytes(plan["key"], chunk_size=1024 * 1024):
                target.write(chunk)


def _build_manifest(
    session: Session,
    run: Run,
    *,
    environment: dict[str, Any],
    artifact_entries: list[dict[str, Any]],
    checkpoint_entries: list[dict[str, Any]],
    extra_files: list[dict[str, Any]],
) -> dict[str, Any]:
    owner = session.get(User, run.owner_id) if run.owner_id else None
    model = session.get(ModelRegistry, run.model_id) if run.model_id else None
    version = (
        session.get(DatasetVersion, run.dataset_version_id)
        if run.dataset_version_id
        else None
    )
    dataset = session.get(Dataset, version.dataset_id) if version is not None else None
    split = session.get(Split, run.split_id) if run.split_id else None
    metrics = json_safe(run.metrics or {})
    summary = json_safe(run.summary or {})

    model_payload = None
    if model is not None:
        model_payload = {
            "id": model.id,
            "slug": model.slug,
            "name": model.name,
            "family": model.family,
            "source_type": model.source_type,
            "base_model": model.base_model or model.name,
            "variant_label": model.variant_label or "",
        }
    dataset_payload = None
    if dataset is not None and version is not None:
        dataset_payload = {
            "id": dataset.id,
            "slug": dataset.slug,
            "name": dataset.name,
            "version": version.version,
            "dataset_version_id": version.id,
            "classes": version.classes,
            "shape": version.shape,
            "class_names": version.class_names,
        }
    split_payload = None
    if split is not None:
        split_payload = {
            "id": split.id,
            "name": split.name,
            "method": split.method,
            "seed": split.seed,
            "fingerprint": split.fingerprint,
            "counts": {
                "train": split.train_count,
                "val": split.val_count,
                "test": split.test_count,
            },
        }
    best_checkpoint = next(
        (item for item in checkpoint_entries if item.get("is_best")),
        checkpoint_entries[0] if checkpoint_entries else None,
    )
    checkpoint_payload = (
        {
            "id": best_checkpoint["id"],
            "epoch": best_checkpoint["epoch"],
            "is_best": best_checkpoint["is_best"],
            "filename": best_checkpoint["filename"],
            "archive_path": best_checkpoint.get("archive_path"),
        }
        if best_checkpoint
        else None
    )
    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "environment": environment,
        "run": {
            "id": run.id,
            "name": run.name,
            "kind": run.kind,
            "status": run.status,
            "seed": run.seed,
            "device": run.device,
            "stage": run.stage,
            "notes": run.notes,
            "owner_username": owner.username if owner is not None else None,
            "tags": list(run.tags or []),
            "created_at": _iso(run.created_at),
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "duration_sec": run.duration_sec,
            "best_epoch": run.best_epoch,
            "metrics": metrics,
            "summary": summary,
            "params": json_safe(run.params or {}),
            "config": json_safe(run.config or {}),
        },
        "model": model_payload,
        "dataset": dataset_payload,
        "split": split_payload,
        "checkpoint": checkpoint_payload,
        "checkpoints": checkpoint_entries,
        "artifacts": artifact_entries,
        "files": extra_files,
    }


def write_run_bundle(
    session: Session,
    run: Run,
    destination: Path | str,
    *,
    include_checkpoints: bool = True,
    include_artifacts: bool = True,
    light: bool = False,
) -> dict[str, Any]:
    """Write a reproducible run bundle (zip) to ``destination``.

    Returns the manifest dict that was written to ``manifest.json``.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    work_dir = settings.work_dir / f"run_{run.id}"
    store = get_object_store()

    artifacts = list(
        session.scalars(
            select(Artifact).where(Artifact.run_id == run.id).order_by(Artifact.id)
        ).all()
    )
    checkpoints = list(
        session.scalars(
            select(Checkpoint)
            .where(Checkpoint.run_id == run.id)
            .order_by(Checkpoint.epoch, Checkpoint.id)
        ).all()
    )

    environment = _read_environment_snapshot(store, artifacts, work_dir)

    used_arc: set[str] = set()
    plans: list[dict[str, Any]] = []
    artifact_entries: list[dict[str, Any]] = []

    def add_plan(arcname: str, *, key: str | None = None, path: Path | None = None) -> bool:
        if arcname in used_arc:
            return False
        used_arc.add(arcname)
        plans.append({"arcname": arcname, "key": key, "path": path})
        return True

    for artifact in artifacts:
        kind = str(artifact.kind or "other")
        file_record = artifact.file
        filename = (
            file_record.filename
            if file_record is not None and file_record.filename
            else (artifact.name or f"artifact-{artifact.id}")
        )
        canonical_name = PRIMARY_ARTIFACT_NAMES.get(kind)
        use_canonical = bool(canonical_name) and canonical_name not in used_arc
        archive_path: str | None = None
        source_key: str | None = None
        source_path: Path | None = None

        if use_canonical:
            if file_record is not None and _store_has(store, file_record.object_key):
                if add_plan(canonical_name, key=file_record.object_key):
                    archive_path = canonical_name
                    source_key = file_record.object_key
            elif (work_dir / canonical_name).is_file():
                if add_plan(canonical_name, path=work_dir / canonical_name):
                    archive_path = canonical_name
                    source_path = work_dir / canonical_name
        elif include_artifacts and not light:
            if file_record is not None and _store_has(store, file_record.object_key):
                safe_kind = _safe_token(kind, fallback="other")
                safe_name = _safe_name(filename, f"artifact-{artifact.id}")
                candidate = f"artifacts/{safe_kind}/{safe_name}"
                if candidate in used_arc:
                    stem, suffix = posixpath.splitext(safe_name)
                    candidate = f"artifacts/{safe_kind}/{stem}-{artifact.id}{suffix}"
                    index = 2
                    while candidate in used_arc:
                        candidate = f"artifacts/{safe_kind}/{stem}-{artifact.id}-{index}{suffix}"
                        index += 1
                if add_plan(candidate, key=file_record.object_key):
                    archive_path = candidate
                    source_key = file_record.object_key

        artifact_entries.append(
            {
                "id": artifact.id,
                "kind": kind,
                "name": artifact.name or filename,
                "filename": filename,
                "size": int(file_record.size) if file_record is not None else 0,
                "sha256": file_record.sha256 if file_record is not None else "",
                "content_type": (
                    file_record.content_type if file_record is not None else "application/octet-stream"
                ),
                "archive_path": archive_path,
                "included": archive_path is not None,
            }
        )

    extra_files: list[dict[str, Any]] = []
    for canonical_name, kind in CANONICAL_IMPORTS:
        if canonical_name in used_arc:
            continue
        path = work_dir / canonical_name
        if path.is_file() and add_plan(canonical_name, path=path):
            extra_files.append(
                {"kind": kind, "name": canonical_name, "archive_path": canonical_name}
            )

    checkpoint_entries: list[dict[str, Any]] = []
    include_cp = bool(include_checkpoints) and not light
    for checkpoint in checkpoints:
        file_record = checkpoint.file
        filename = (
            file_record.filename
            if file_record is not None and file_record.filename
            else f"checkpoint-{checkpoint.id}.pt"
        )
        archive_path = None
        if include_cp and file_record is not None and _store_has(store, file_record.object_key):
            safe_name = _safe_name(filename, f"checkpoint-{checkpoint.id}.pt")
            candidate = f"checkpoints/{safe_name}"
            if candidate in used_arc:
                stem, suffix = posixpath.splitext(safe_name)
                candidate = f"checkpoints/{stem}-{checkpoint.id}{suffix}"
                index = 2
                while candidate in used_arc:
                    candidate = f"checkpoints/{stem}-{checkpoint.id}-{index}{suffix}"
                    index += 1
            if add_plan(candidate, key=file_record.object_key):
                archive_path = candidate
        checkpoint_entries.append(
            {
                "id": checkpoint.id,
                "epoch": checkpoint.epoch,
                "is_best": bool(checkpoint.is_best),
                "filename": filename,
                "size": int(file_record.size) if file_record is not None else 0,
                "sha256": file_record.sha256 if file_record is not None else "",
                "archive_path": archive_path,
                "included": archive_path is not None,
            }
        )

    manifest = _build_manifest(
        session,
        run,
        environment=environment,
        artifact_entries=artifact_entries,
        checkpoint_entries=checkpoint_entries,
        extra_files=extra_files,
    )
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr("manifest.json", manifest_bytes)
        for plan in plans:
            _write_zip_entry(archive, plan["arcname"], plan, store)
    return manifest


# ---------------------------------------------------------------------------
# Bundle import helpers
# ---------------------------------------------------------------------------


def _normalize_zip_name(name: Any) -> str:
    raw = str(name or "").replace("\\", "/")
    if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise BundleImportError(f"非法压缩包路径：{name}")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise BundleImportError(f"非法压缩包路径：{name}")
        parts.append(part)
    if not parts:
        raise BundleImportError(f"非法压缩包路径：{name}")
    return "/".join(parts)


def _parse_dt(value: Any, default: datetime | None = None) -> datetime | None:
    if value in (None, ""):
        return default
    try:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return default


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _entry_path(entry: dict[str, Any]) -> str | None:
    raw = entry.get("archive_path")
    if raw in (None, ""):
        raw = entry.get("path")
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise BundleImportError("manifest 文件路径格式非法")
    normalized = _normalize_zip_name(raw)
    if normalized == "manifest.json":
        return None
    return normalized


def _resolve_manifest_links(
    session: Session,
    manifest: dict[str, Any],
    warnings: list[str],
) -> tuple[int | None, int | None, int | None]:
    model_info = manifest.get("model") if isinstance(manifest.get("model"), dict) else {}
    dataset_info = manifest.get("dataset") if isinstance(manifest.get("dataset"), dict) else {}
    split_info = manifest.get("split") if isinstance(manifest.get("split"), dict) else {}

    model_id: int | None = None
    model_slug = str(model_info.get("slug") or "").strip()
    if model_slug:
        model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == model_slug))
        if model is not None:
            model_id = model.id
        else:
            warnings.append(f"未找到模型 {model_slug}，导入实验的模型关联已置空")

    version_id: int | None = None
    dataset_slug = str(dataset_info.get("slug") or "").strip()
    if dataset_slug:
        dataset = session.scalar(select(Dataset).where(Dataset.slug == dataset_slug))
        if dataset is None:
            warnings.append(f"未找到数据集 {dataset_slug}，导入实验的数据集关联已置空")
        else:
            version: DatasetVersion | None = None
            version_number = _as_int(dataset_info.get("version"))
            raw_version_id = _as_int(dataset_info.get("dataset_version_id"))
            if version_number is not None:
                version = session.scalar(
                    select(DatasetVersion).where(
                        DatasetVersion.dataset_id == dataset.id,
                        DatasetVersion.version == version_number,
                    )
                )
            if version is None and raw_version_id is not None:
                candidate = session.get(DatasetVersion, raw_version_id)
                if candidate is not None and candidate.dataset_id == dataset.id:
                    version = candidate
            if version is None and version_number is None and raw_version_id is None:
                versions = list(dataset.versions)
                if len(versions) == 1:
                    version = versions[0]
            if version is None:
                warnings.append(
                    f"未找到数据集 {dataset_slug} 的匹配版本，导入实验的数据集关联已置空"
                )
            else:
                version_id = version.id

    split_id: int | None = None
    if version_id is not None and split_info:
        fingerprint = str(split_info.get("fingerprint") or "").strip()
        split: Split | None = None
        if fingerprint:
            split = session.scalar(
                select(Split).where(
                    Split.dataset_version_id == version_id,
                    Split.fingerprint == fingerprint,
                )
            )
        if split is None:
            raw_split_id = _as_int(split_info.get("id"))
            if raw_split_id is not None:
                candidate = session.get(Split, raw_split_id)
                if candidate is not None and candidate.dataset_version_id == version_id:
                    split = candidate
        if split is not None:
            split_id = split.id
        else:
            warnings.append("未找到匹配的划分（fingerprint），导入实验的划分关联已置空")
    return model_id, version_id, split_id


def import_run_bundle(
    session: Session,
    archive_path: Path | str,
    *,
    owner_id: int | None = None,
    filename: str = "bundle.zip",
) -> dict[str, Any]:
    """Import a run bundle zip into the database and object store.

    Returns ``{"run": Run, "imported": {"artifacts": int, "checkpoints": int},
    "warnings": [...]}``.  Raises :class:`BundleImportError` for malformed or
    unsafe bundles.
    """
    archive_path = Path(archive_path)
    try:
        archive_size = archive_path.stat().st_size
    except OSError as exc:
        raise BundleImportError(f"无法读取实验包：{exc}") from exc
    if archive_size <= 0:
        raise BundleImportError("实验包为空")
    if archive_size > MAX_UPLOAD_BYTES:
        raise BundleImportError(f"实验包超过 {limit_label(MAX_UPLOAD_BYTES)} 上限")

    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise BundleImportError("不是有效的 ZIP 压缩包") from exc

    with archive, tempfile.TemporaryDirectory(prefix="hsi-bundle-import-") as tmpdir:
        try:
            infos = archive.infolist()
        except Exception as exc:
            raise BundleImportError(f"无法读取压缩包：{exc}") from exc

        file_infos = [info for info in infos if not info.is_dir()]
        if len(file_infos) > MAX_BUNDLE_FILES:
            raise BundleImportError(f"压缩包内文件数量超过 {MAX_BUNDLE_FILES} 个")

        by_name: dict[str, zipfile.ZipInfo] = {}
        total_declared = 0
        for info in infos:
            if not info.filename:
                continue
            normalized = _normalize_zip_name(info.filename)
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                raise BundleImportError("不支持加密的 ZIP 压缩包")
            if normalized in by_name:
                raise BundleImportError(f"压缩包内存在重复路径：{normalized}")
            total_declared += int(info.file_size or 0)
            if total_declared > MAX_EXTRACTED_BYTES:
                raise BundleImportError(
                    f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限"
                )
            by_name[normalized] = info

        manifest_info = by_name.get("manifest.json")
        if manifest_info is None:
            raise BundleImportError("实验包缺少 manifest.json")
        if int(manifest_info.file_size or 0) > MAX_MANIFEST_BYTES:
            raise BundleImportError("manifest.json 过大")
        try:
            with archive.open(manifest_info) as handle:
                manifest_bytes = handle.read(MAX_MANIFEST_BYTES + 1)
        except Exception as exc:
            raise BundleImportError(f"无法读取 manifest.json：{exc}") from exc
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise BundleImportError("manifest.json 过大")
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BundleImportError("manifest.json 不是有效的 UTF-8 JSON") from exc
        if not isinstance(manifest, dict):
            raise BundleImportError("manifest.json 格式非法")
        schema_version = manifest.get("schema_version")
        if isinstance(schema_version, bool) or schema_version != BUNDLE_SCHEMA_VERSION:
            raise BundleImportError("不支持的 manifest schema_version（需要 1）")
        run_data = manifest.get("run")
        if not isinstance(run_data, dict):
            raise BundleImportError("manifest 缺少 run 信息")

        raw_artifacts = manifest.get("artifacts")
        if raw_artifacts is None:
            raw_artifacts = []
        if not isinstance(raw_artifacts, list):
            raise BundleImportError("manifest artifacts 格式非法")
        raw_checkpoints = manifest.get("checkpoints")
        if raw_checkpoints is None:
            raw_checkpoints = []
        if not isinstance(raw_checkpoints, list):
            raise BundleImportError("manifest checkpoints 格式非法")

        warnings: list[str] = []
        artifact_plans: list[tuple[dict[str, Any], str]] = []
        for entry in raw_artifacts:
            if not isinstance(entry, dict):
                raise BundleImportError("manifest artifacts 格式非法")
            arc = _entry_path(entry)
            if arc is None:
                continue
            if arc not in by_name:
                warnings.append(f"压缩包缺少文件：{arc}")
                continue
            artifact_plans.append((entry, arc))

        checkpoint_plans: list[tuple[dict[str, Any], str]] = []
        for entry in raw_checkpoints:
            if not isinstance(entry, dict):
                raise BundleImportError("manifest checkpoints 格式非法")
            arc = _entry_path(entry)
            if arc is None:
                continue
            if arc not in by_name:
                warnings.append(f"压缩包缺少文件：{arc}")
                continue
            checkpoint_plans.append((entry, arc))

        model_id, version_id, split_id = _resolve_manifest_links(session, manifest, warnings)

        run_name = str(run_data.get("name") or "Imported run").strip() or "Imported run"
        run_name = (run_name + " (imported)")[:256]
        best_epoch = _as_int(run_data.get("best_epoch"))
        summary_data = run_data.get("summary") if isinstance(run_data.get("summary"), dict) else {}
        if best_epoch is None:
            best_epoch = _as_int(summary_data.get("best_epoch"))
        metrics = run_data.get("metrics") if isinstance(run_data.get("metrics"), dict) else {}
        if not metrics and isinstance(summary_data.get("metrics"), dict):
            metrics = summary_data.get("metrics") or {}
        metric_epoch = best_epoch if best_epoch is not None else 1
        created_at = _parse_dt(run_data.get("created_at")) or utcnow()
        started_at = _parse_dt(run_data.get("started_at"))
        finished_at = _parse_dt(run_data.get("finished_at")) or created_at
        duration_sec = _as_float(run_data.get("duration_sec"))
        if duration_sec is None and started_at is not None:
            try:
                duration_sec = max(0.0, (finished_at - started_at).total_seconds())
            except Exception:
                duration_sec = None
        seed_value = _as_int(run_data.get("seed"))
        seed = 42 if seed_value is None else seed_value
        raw_tags = run_data.get("tags") if isinstance(run_data.get("tags"), list) else []
        tags = [str(tag) for tag in raw_tags if str(tag).strip()]
        if "imported-bundle" not in tags:
            tags.append("imported-bundle")

        params = run_data.get("params") if isinstance(run_data.get("params"), dict) else {}
        config = run_data.get("config") if isinstance(run_data.get("config"), dict) else {}

        store = get_object_store()
        uploaded_keys: list[str] = []
        extract_root = Path(tmpdir) / "extract"
        extract_root.mkdir(parents=True, exist_ok=True)
        extracted_paths: dict[str, Path] = {}
        total_extracted = 0

        def extract_member(arc_norm: str) -> Path:
            nonlocal total_extracted
            cached = extracted_paths.get(arc_norm)
            if cached is not None:
                return cached
            info = by_name.get(arc_norm)
            if info is None:
                raise BundleImportError(f"压缩包缺少文件：{arc_norm}")
            remaining = MAX_EXTRACTED_BYTES - total_extracted
            if remaining <= 0 or int(info.file_size or 0) > remaining:
                raise BundleImportError(
                    f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限"
                )
            relative = Path(*arc_norm.split("/"))
            target = ensure_within(extract_root, extract_root / relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            try:
                with archive.open(info) as source, open(target, "wb") as destination:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if total_extracted + written > MAX_EXTRACTED_BYTES:
                            raise BundleImportError(
                                f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限"
                            )
                        destination.write(chunk)
            except BundleImportError:
                raise
            except Exception as exc:
                raise BundleImportError(f"无法解压文件 {arc_norm}：{exc}") from exc
            total_extracted += written
            extracted_paths[arc_norm] = target
            return target

        try:
            run = Run(
                name=run_name,
                kind="train",
                group_id=None,
                parent_run_id=None,
                dataset_version_id=version_id,
                split_id=split_id,
                model_id=model_id,
                owner_id=owner_id,
                seed=seed,
                device=str(run_data.get("device") or "auto")[:32],
                status="completed",
                stage=str(run_data.get("stage") or "")[:64],
                notes=str(run_data.get("notes") or ""),
                error="",
                duration_sec=duration_sec,
                best_epoch=best_epoch,
                created_at=created_at,
                started_at=started_at,
                finished_at=finished_at,
            )
            session.add(run)
            session.flush()
            if params:
                set_run_params(session, run, "model", params)
            if config:
                set_run_params(session, run, "training", config)
            source_bundle = {
                key: manifest.get(key)
                for key in ("model", "dataset", "split")
                if isinstance(manifest.get(key), dict)
            }
            if source_bundle:
                set_run_params(session, run, "runtime", {"source_bundle": source_bundle})
            set_run_tags(session, run, tags)
            if metrics:
                save_final_metrics(session, run, int(metric_epoch), "test", metrics)
            set_run_summary(
                session,
                run,
                epochs_ran=_as_int(summary_data.get("epochs_ran")),
                selection_mode=str(summary_data.get("selection_mode") or "imported"),
                val_is_train=bool(summary_data.get("val_is_train") or False),
                model_kind=str(summary_data.get("model_kind") or ""),
                metrics_source=str(summary_data.get("metrics_source") or "imported_bundle"),
                result_file=str(summary_data.get("result_file") or ""),
            )

            imported_artifacts = 0
            imported_checkpoints = 0
            processed_arc_paths: set[str] = set()
            imported_kinds: set[str] = set()
            used_artifact_names: dict[str, set[str]] = {}

            def upload_artifact(entry: dict[str, Any], arc_norm: str) -> None:
                nonlocal imported_artifacts
                kind = str(entry.get("kind") or "other")[:64] or "other"
                default_name = posixpath.basename(arc_norm)
                name = str(entry.get("name") or default_name)[:256]
                raw_filename = entry.get("filename") or default_name
                safe_filename = _safe_name(raw_filename, f"artifact-{imported_artifacts + 1}")
                used = used_artifact_names.setdefault(kind, set())
                candidate = safe_filename
                if candidate.lower() in used:
                    stem, suffix = posixpath.splitext(safe_filename)
                    index = 2
                    candidate = f"{stem}-{index}{suffix}"
                    while candidate.lower() in used:
                        index += 1
                        candidate = f"{stem}-{index}{suffix}"
                used.add(candidate.lower())
                extracted = extract_member(arc_norm)
                safe_kind = _safe_token(kind, fallback="other")
                key = f"runs/{run.id}/{safe_kind}/{candidate}"
                record = put_path_as_file(session, key, extracted, filename=safe_filename, store=store)
                uploaded_keys.append(key)
                session.add(
                    Artifact(run_id=run.id, file_id=record.id, kind=kind, name=name)
                )
                session.flush()
                imported_artifacts += 1
                imported_kinds.add(kind)
                processed_arc_paths.add(arc_norm)

            for entry, arc_norm in artifact_plans:
                upload_artifact(entry, arc_norm)

            for canonical_name, kind in CANONICAL_IMPORTS:
                if (
                    canonical_name in by_name
                    and canonical_name not in processed_arc_paths
                    and kind not in imported_kinds
                ):
                    upload_artifact(
                        {"kind": kind, "name": canonical_name, "filename": canonical_name},
                        canonical_name,
                    )

            used_checkpoint_names: set[str] = set()
            best_checkpoint_id: int | None = None
            first_checkpoint_id: int | None = None
            for entry, arc_norm in checkpoint_plans:
                epoch_value = _as_int(entry.get("epoch"))
                epoch = 0 if epoch_value is None else epoch_value
                is_best = bool(entry.get("is_best"))
                raw_filename = entry.get("filename") or posixpath.basename(arc_norm)
                safe_filename = _safe_name(raw_filename, f"checkpoint-{epoch}.pt")
                candidate = safe_filename
                if candidate.lower() in used_checkpoint_names:
                    stem, suffix = posixpath.splitext(safe_filename)
                    index = 2
                    candidate = f"{stem}-{index}{suffix}"
                    while candidate.lower() in used_checkpoint_names:
                        index += 1
                        candidate = f"{stem}-{index}{suffix}"
                used_checkpoint_names.add(candidate.lower())
                extracted = extract_member(arc_norm)
                key = f"runs/{run.id}/checkpoints/{candidate}"
                record = put_path_as_file(session, key, extracted, filename=safe_filename, store=store)
                uploaded_keys.append(key)
                checkpoint = Checkpoint(
                    run_id=run.id,
                    file_id=record.id,
                    epoch=int(epoch),
                    is_best=is_best,
                )
                session.add(checkpoint)
                session.flush()
                imported_checkpoints += 1
                processed_arc_paths.add(arc_norm)
                if is_best and best_checkpoint_id is None:
                    best_checkpoint_id = checkpoint.id
                if first_checkpoint_id is None:
                    first_checkpoint_id = checkpoint.id
            if run.checkpoint_id is None:
                run.checkpoint_id = best_checkpoint_id or first_checkpoint_id
            session.commit()
        except BundleImportError:
            session.rollback()
            for key in uploaded_keys:
                try:
                    store.delete(key)
                except Exception:
                    pass
            raise
        except Exception:
            session.rollback()
            for key in uploaded_keys:
                try:
                    store.delete(key)
                except Exception:
                    pass
            raise

    return {
        "run": run,
        "imported": {
            "artifacts": imported_artifacts,
            "checkpoints": imported_checkpoints,
        },
        "warnings": warnings,
    }
