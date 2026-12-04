from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import Dataset, DatasetVersion
from ...utils import slugify
from ..adapters import AdapterSpec, load_adapter_files
from ..datasets import load_cube_gt

SOURCE_SUFFIXES = {".py", ".m", ".yaml", ".yml", ".json", ".md", ".txt"}
_SOURCE_CACHE: dict[str, tuple[float, str]] = {}
DATASET_NAMES = (
    "PaviaU", "Pavia", "IndianPines", "Indian_pines", "Salinas", "KSC",
    "Botswana", "Houston", "HoustonU", "WHU-Hi-HanChuan", "WHU-Hi-HongHu",
    "WHU-Hi-LongKou", "Chikusei", "Urban",
)


def _bridge_dir() -> Path:
    path = get_settings().cache_dir / "agent" / "bridges"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bridge_path(adapter_slug: str, dataset_slug: str) -> Path:
    return _bridge_dir() / f"{slugify(adapter_slug)}__{slugify(dataset_slug)}.json"


def load_bridge(adapter_slug: str, dataset_slug: str) -> dict[str, Any] | None:
    path = _bridge_path(adapter_slug, dataset_slug)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def list_bridges(dataset_slug: str | None = None) -> list[dict[str, Any]]:
    result = []
    for path in sorted(_bridge_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if dataset_slug and data.get("dataset_slug") != dataset_slug:
            continue
        result.append(data)
    return result


def _read_source_text(spec: AdapterSpec, max_bytes: int = 1_500_000) -> str:
    root = spec.resolved_source_path
    if not root.is_dir():
        return ""
    try:
        stamp = root.stat().st_mtime
    except OSError:
        stamp = 0.0
    cached = _SOURCE_CACHE.get(str(root))
    if cached and cached[0] == stamp:
        return cached[1]
    chunks = []
    used = 0
    for path in sorted(root.rglob("*")):
        if used >= max_bytes:
            break
        if not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        if any(part in {".git", "__pycache__", "data", "dataset", "datasets"} for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        chunks.append(text[:120_000])
        used += len(chunks[-1])
    result = "\n".join(chunks)
    _SOURCE_CACHE[str(root)] = (stamp, result)
    return result


def _mat_names(text: str) -> list[str]:
    names = []
    for match in re.finditer(r"[\"']([A-Za-z0-9_\-]+\.mat)[\"']", text):
        name = match.group(1)
        if name not in names:
            names.append(name)
    return names[:20]


def infer_alias(dataset: Dataset, spec: AdapterSpec, requested: str = "") -> str:
    if requested:
        return re.sub(r"[^A-Za-z0-9_\-]", "_", requested).strip("_") or dataset.slug
    for key, value in spec.dataset_aliases.items():
        if key.lower() in {dataset.slug.lower(), dataset.name.lower()}:
            return value
    name = dataset.name or dataset.slug
    if re.fullmatch(r"[A-Za-z0-9_\- ]+", name):
        return name.replace("-", "_").replace(" ", "_")
    return dataset.slug.replace("-", "_")


def adapter_contract(spec: AdapterSpec, dataset: Dataset) -> dict[str, Any]:
    text = _read_source_text(spec)
    lowered = text.lower()
    tokens = {
        dataset.slug.lower(),
        dataset.slug.lower().replace("-", "_"),
        dataset.name.lower(),
        dataset.name.lower().replace("-", "_").replace(" ", ""),
    }
    mentions = sorted(token for token in tokens if token and token in lowered)
    mat_files = _mat_names(text)
    return {
        "mentions_dataset": bool(mentions),
        "matched_tokens": mentions[:5],
        "mat_files": mat_files,
        "has_dataset_flag": bool(spec.dataset_flag),
        "has_data_root_flag": bool(spec.data_root_flag),
        "has_seed_flag": bool(spec.seed_flag),
        "has_result_contract": bool(spec.result.get("metrics_regex")),
        "has_artifact_contract": bool(spec.artifacts),
        "source_readable": bool(text),
    }


def _platform_readiness(dataset: Dataset) -> dict[str, Any]:
    version = dataset.latest_version
    if version is None:
        return {"ready": False, "issues": ["数据集没有版本"], "version": None}
    issues = []
    roles = {item.role for item in version.files}
    if not ({"cube", "cube_gt"} & roles):
        issues.append("缺少高光谱立方体文件")
    if not ({"gt", "cube_gt"} & roles):
        issues.append("缺少 ground truth")
    if version.status != "ready":
        issues.append(f"版本状态为 {version.status}")
    if int(version.bands or 0) < 2:
        issues.append("波段数异常")
    classes = len(version.class_rows)
    if classes == 0:
        issues.append("未识别地物类别")
    return {
        "ready": not issues,
        "issues": issues,
        "version": {
            "id": version.id,
            "version": version.version,
            "shape": [version.height, version.width] if version.height else None,
            "bands": version.bands,
            "dtype": version.dtype,
            "classes": classes,
            "status": version.status,
            "files": [{"role": item.role, "path": item.relative_path} for item in version.files],
            "warnings": [item.message for item in version.warnings],
        },
    }


def dataset_compatibility(session: Session, dataset: Dataset) -> dict[str, Any]:
    readiness = _platform_readiness(dataset)
    models = []
    for spec in load_adapter_files(get_settings().adapters_dir):
        accepted = spec.accepts_dataset(dataset.slug)
        bridge = load_bridge(spec.slug, dataset.slug)
        contract = adapter_contract(spec, dataset)
        if accepted:
            state = "supported"
            action = ""
        elif bridge:
            state = "bridged"
            action = "已有桥接数据，可直接训练"
        elif contract["mentions_dataset"]:
            state = "likely"
            action = "代码中出现该数据集名，可生成桥接数据后尝试"
        else:
            state = "needs_bridge"
            action = "可生成通用 MAT/NPY 桥接数据；若仓库有专用加载器，需要适配脚本"
        models.append({
            "model_id": None,
            "slug": spec.slug,
            "name": spec.name,
            "family": spec.family,
            "state": state,
            "action": action,
            "accepted": accepted,
            "bridge": bridge,
            "contract": contract,
        })
    return {
        "dataset": {
            "id": dataset.id,
            "slug": dataset.slug,
            "name": dataset.name,
            "readiness": readiness,
        },
        "models": models,
        "summary": {
            "supported": sum(1 for item in models if item["state"] == "supported"),
            "bridged": sum(1 for item in models if item["state"] == "bridged"),
            "likely": sum(1 for item in models if item["state"] == "likely"),
            "needs_bridge": sum(1 for item in models if item["state"] == "needs_bridge"),
        },
    }


def _bridge_file_names(dataset: Dataset, alias: str) -> dict[str, str]:
    stem = alias.replace(" ", "_")
    return {
        "mat": f"{stem}.mat",
        "gt_mat": f"{stem}_gt.mat",
        "npy": f"{stem}.npy",
        "gt_npy": f"{stem}_gt.npy",
    }


def build_bridge(
    session: Session,
    dataset: Dataset,
    spec: AdapterSpec,
    *,
    alias: str = "",
) -> dict[str, Any]:
    """Materialise a dataset in the generic MAT/NPY layout external repos expect."""
    import numpy as np
    from scipy.io import savemat

    version = dataset.latest_version
    if version is None:
        raise ValueError("数据集没有可用的版本")
    alias = infer_alias(dataset, spec, alias)
    cube, gt, meta = load_cube_gt(session, version)
    if gt is None:
        raise ValueError("数据集缺少 ground truth，无法生成外部模型桥接数据")
    cube = np.asarray(cube)
    gt = np.asarray(gt)
    if cube.ndim != 3:
        raise ValueError(f"立方体维度异常: {cube.shape}")
    target = get_settings().cache_dir / "hsi_data" / alias
    target.mkdir(parents=True, exist_ok=True)
    names = _bridge_file_names(dataset, alias)
    np.save(target / names["npy"], cube)
    np.save(target / names["gt_npy"], gt.astype("int32"))
    savemat(
        target / names["mat"],
        {"data": cube, alias: cube, "gt": gt.astype("int32")},
        do_compression=True,
    )
    savemat(
        target / names["gt_mat"],
        {f"{alias}_gt": gt.astype("int32"), "gt": gt.astype("int32")},
        do_compression=True,
    )
    (target / "README_bridge.txt").write_text(
        "\n".join([
            "HISplatform dataset bridge",
            f"dataset: {dataset.slug}",
            f"alias: {alias}",
            f"model: {spec.slug}",
            f"cube: {cube.shape} {cube.dtype}",
            f"gt: {gt.shape} {gt.dtype}",
            "keys: data, gt and alias-specific keys",
            "",
        ]),
        encoding="utf-8",
    )
    manifest = {
        "adapter_slug": spec.slug,
        "dataset_slug": dataset.slug,
        "dataset_id": dataset.id,
        "version_id": version.id,
        "version": version.version,
        "alias": alias,
        "directory": str(target),
        "files": names,
        "shape": list(cube.shape),
        "classes": int(len(version.class_rows)),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "warnings": [
            "桥接文件使用通用的 data/gt 键；若模型仓库要求专用文件名或结构，需继续修改适配器或加载脚本。",
        ],
    }
    _bridge_path(spec.slug, dataset.slug).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def ensure_bridge(session: Session, dataset: Dataset, spec: AdapterSpec) -> dict[str, Any] | None:
    manifest = load_bridge(spec.slug, dataset.slug)
    if manifest is None:
        return None
    directory = Path(manifest.get("directory", ""))
    files = manifest.get("files") or {}
    if all((directory / name).is_file() for name in files.values()):
        return manifest
    return build_bridge(session, dataset, spec, alias=manifest.get("alias", ""))


def bridge_for_run(
    session: Session, dataset: Dataset, spec: AdapterSpec
) -> dict[str, Any] | None:
    if spec.accepts_dataset(dataset.slug):
        return None
    return ensure_bridge(session, dataset, spec)


def prepare_bridge_for_adapter(
    session: Session, dataset_id: int, model_id: int | None = None, alias: str = ""
) -> dict[str, Any]:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise ValueError("数据集不存在")
    specs = load_adapter_files(get_settings().adapters_dir)
    if model_id is not None:
        from ...models import ModelRegistry

        record = session.get(ModelRegistry, model_id)
        if record is None:
            raise ValueError("模型不存在")
        specs = [spec for spec in specs if spec.slug == record.slug]
        if not specs:
            raise ValueError("该模型没有可用的适配器配置")
    results = []
    for spec in specs:
        if spec.accepts_dataset(dataset.slug):
            results.append({"adapter": spec.slug, "status": "already_supported"})
            continue
        try:
            manifest = build_bridge(session, dataset, spec, alias=alias)
            results.append({"adapter": spec.slug, "status": "bridged", "manifest": manifest})
        except Exception as exc:
            results.append({"adapter": spec.slug, "status": "failed", "error": str(exc)})
    return {
        "dataset_id": dataset.id,
        "dataset_slug": dataset.slug,
        "results": results,
        "bridged": sum(1 for item in results if item["status"] == "bridged"),
    }


def bridge_summary(session: Session, dataset_id: int) -> dict[str, Any]:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise ValueError("数据集不存在")
    bridges = list_bridges(dataset.slug)
    readiness = _platform_readiness(dataset)
    return {
        "dataset_id": dataset.id,
        "dataset_slug": dataset.slug,
        "readiness": readiness,
        "bridges": bridges,
        "adapter_hints": [
            {
                "slug": spec.slug,
                "name": spec.name,
                "accepted": spec.accepts_dataset(dataset.slug),
                "contract": adapter_contract(spec, dataset),
            }
            for spec in load_adapter_files(get_settings().adapters_dir)
        ],
    }


def known_dataset_names() -> list[str]:
    return list(DATASET_NAMES)


def version_brief(version: DatasetVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "version": version.version,
        "shape": [version.height, version.width] if version.height else None,
        "bands": version.bands,
        "classes": len(version.class_rows),
        "status": version.status,
    }
