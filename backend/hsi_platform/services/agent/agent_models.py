from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..adapters import AdapterSpec
from .agent_datasets import known_dataset_names

REQUIRED_CAPABILITIES = ("train",)
COMMON_FLAGS = {
    "dataset_flag": ("--dataset", "--data-name", "--dataset-name", "--data"),
    "data_root_flag": ("--data-root", "--data-dir", "--data-path", "--root", "--dataset-root"),
    "seed_flag": ("--seed", "--random-seed", "--rand-seed"),
    "output_flag": ("--output-root", "--output-dir", "--save-dir", "--log-dir", "--output"),
    "device_flag": ("--device", "--gpu"),
}
PARAM_FLAGS = {
    "epochs": ("--epochs", "--num-epochs", "--max-epoch", "--epoches", "--n-epochs"),
    "batch_size": ("--batch-size", "--batch_size", "--bs"),
    "patch_size": ("--patch-size", "--patch_size", "--window-size", "--patch"),
    "pca_components": ("--pca-components", "--pca_components", "--n-components", "--pca-dim", "--pca"),
    "train_count_per_class": (
        "--train-count-per-class", "--train_count_per_class", "--num-train",
        "--train-num", "--train-samples",
    ),
    "val_ratio": ("--val-ratio", "--val_ratio", "--validation-ratio"),
}
ENTRY_NAMES = ("train.py", "main.py", "run.py", "train_main.py", "main_train.py", "demo.py")


def _read(path: Path, limit: int = 80_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:limit]
    except OSError:
        return ""


def _package_files(root: Path, limit: int = 40) -> list[Path]:
    result = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if any(part in {".git", "__pycache__", "data", "dataset", "datasets", "outputs"} for part in rel.parts):
            continue
        result.append(path)
        if len(result) >= limit:
            break
    return result


def _pick_entry(root: Path, files: list[Path]) -> tuple[Path | None, int]:
    best, best_score = None, 0
    for path in files:
        name = path.name.lower()
        rel = path.relative_to(root).as_posix().lower()
        text = _read(path, 40_000)
        score = 0
        if name in ENTRY_NAMES:
            score += 5
        if "if __name__" in text:
            score += 4
        if "argparse" in text:
            score += 3
        if "--dataset" in text or "--data-name" in text:
            score += 2
        if "train" in rel:
            score += 2
        if "demo" in rel:
            score -= 1
        if score > best_score:
            best, best_score = path, score
    return best, best_score


def _flags_in(text: str) -> set[str]:
    flags = set()
    for match in re.finditer(r"[\"'](--[A-Za-z0-9][A-Za-z0-9\-_]*)[\"']", text):
        flags.add(match.group(1))
    for match in re.finditer(r"add_argument\(\s*[\"'](--[A-Za-z0-9\-_]+)", text):
        flags.add(match.group(1))
    return flags


def _first_flag(flags: set[str], candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if candidate in flags:
            return candidate
    return None


def _detected_datasets(text: str) -> list[str]:
    lowered = text.lower()
    result = []
    for name in known_dataset_names():
        if name.lower() in lowered or name.lower().replace("-", "_") in lowered:
            result.append(name)
    return result


def _infer_param_schema(flags: set[str]) -> list[dict[str, Any]]:
    schema = []
    for key, candidates in PARAM_FLAGS.items():
        flag = _first_flag(flags, candidates)
        if not flag:
            continue
        item: dict[str, Any] = {"key": key, "label": key, "type": "int", "cli": flag}
        if key == "epochs":
            item.update({"label": "训练轮数", "default": 100, "min": 1, "max": 5000, "step": 1})
        elif key == "batch_size":
            item.update({"label": "Batch size", "default": 64, "min": 1, "max": 4096, "step": 1})
        elif key == "patch_size":
            item.update({"label": "Patch size", "default": 13, "min": 1, "max": 127, "step": 2})
        elif key == "pca_components":
            item.update({"label": "PCA 波段数", "default": 30, "min": 0, "max": 512, "step": 1})
        elif key == "train_count_per_class":
            item.update({"label": "每类训练数", "default": 20, "min": 1, "max": 500, "step": 1})
        elif key == "val_ratio":
            item.update({"label": "验证比例", "type": "float", "default": 0.0, "min": 0, "max": 0.5, "step": 0.01})
        schema.append(item)
    return schema


def _infer_result_contract(text: str) -> dict[str, Any]:
    lowered = text.lower()
    if not any(token in lowered for token in ("oa", "kappa", "accuracy")):
        return {}
    return {
        "format": "text",
        "metrics_regex": {
            "oa": r"(?:OA|Overall Accuracy)[^0-9]{0,30}([0-9]+(?:\.[0-9]+)?)",
            "aa": r"(?:AA|Average Accuracy)[^0-9]{0,30}([0-9]+(?:\.[0-9]+)?)",
            "kappa": r"(?:Kappa|KAPPA)[^0-9]{0,30}([0-9]+(?:\.[0-9]+)?)",
        },
        "scale": 100,
    }


def _infer_artifacts(text: str) -> list[dict[str, str]]:
    lowered = text.lower()
    result = []
    for suffix in (".pth", ".pt", ".ckpt", ".h5", ".mat"):
        if suffix in lowered:
            result.append({"glob": f"**/*{suffix}"})
    return result[:3]


def synthesize_adapter(package_root: Path, name_hint: str = "") -> dict[str, Any]:
    """Draft an adapter.yaml from a model repository's entry point and flags.

    This is a heuristic first pass, not a promise that the repository is
    runnable: it produces a valid contract with explicit confidence and
    warnings so an agent or a human can finish the last mile.
    """
    root = Path(package_root)
    files = _package_files(root)
    if not files:
        raise ValueError("模型包中没有 Python 文件，无法生成适配器")
    entry, entry_score = _pick_entry(root, files)
    if entry is None:
        entry = files[0]
    text = "\n".join(_read(path, 60_000) for path in files[:12])
    entry_text = _read(entry, 120_000)
    flags = _flags_in(text + "\n" + entry_text)
    readme = ""
    for name in ("README.md", "README.rst", "README.txt", "readme.md"):
        candidate = root / name
        if candidate.is_file():
            readme = _read(candidate, 40_000)
            break
    searchable = "\n".join([text, entry_text, readme])
    dataset_flag = _first_flag(flags, COMMON_FLAGS["dataset_flag"])
    data_root_flag = _first_flag(flags, COMMON_FLAGS["data_root_flag"])
    seed_flag = _first_flag(flags, COMMON_FLAGS["seed_flag"])
    output_flag = _first_flag(flags, COMMON_FLAGS["output_flag"])
    device_flag = _first_flag(flags, COMMON_FLAGS["device_flag"])
    detected = _detected_datasets(searchable)
    result_contract = _infer_result_contract(searchable)
    artifacts = _infer_artifacts(searchable)
    slug = re.sub(r"[^a-z0-9]+", "-", (name_hint or root.name).lower()).strip("-") or "imported-model"
    warnings = []
    if not dataset_flag:
        warnings.append("未检测到数据集参数；模型可能只能运行固定数据集")
    if not result_contract:
        warnings.append("未检测到 OA/Kappa 输出；指标可能无法自动写入平台")
    if not artifacts:
        warnings.append("未检测到 checkpoint/分类图产物")
    if not detected:
        warnings.append("未识别到支持的数据集列表，暂按任意数据集处理")
    confidence = 0.25
    if entry_score >= 9:
        confidence += 0.35
    elif entry_score >= 6:
        confidence += 0.2
    if dataset_flag:
        confidence += 0.2
    if result_contract:
        confidence += 0.1
    if data_root_flag:
        confidence += 0.1
    confidence = round(min(confidence, 0.95), 2)
    param_schema = _infer_param_schema(flags)
    manifest = {
        "slug": slug,
        "name": name_hint or root.name,
        "family": "Imported",
        "description": f"由 OCRA 从模型包自动生成的适配草稿（置信度 {int(confidence * 100)}%）。",
        "code_availability": "source",
        "entry": entry.relative_to(root).as_posix(),
        "python": "python",
        "python_env": "",
        "supported_datasets": detected or ["*"],
        "dataset_flag": dataset_flag,
        "data_root_flag": data_root_flag,
        "seed_flag": seed_flag,
        "output_flag": output_flag,
        "device_flag": device_flag,
        "output_subdir": "outputs",
        "param_schema": param_schema,
        "defaults": {item["key"]: item.get("default") for item in param_schema},
        "result": result_contract,
        "artifacts": artifacts,
        "meta": {
            "adapted_by": "ocra",
            "confidence": confidence,
            "detected_flags": sorted(flags)[:60],
            "detected_datasets": detected,
            "warnings": warnings,
            # A heuristic adapter has not been smoke-tested even when the
            # confidence score is high; always ask for a human/agent review.
            "needs_review": True,
        },
    }
    return {
        "manifest": manifest,
        "confidence": confidence,
        "entry": manifest["entry"],
        "flags": sorted(flags),
        "warnings": warnings,
        "needs_review": True,
    }


def adapter_analysis(spec: AdapterSpec) -> dict[str, Any]:
    warnings = []
    if not spec.supported_datasets:
        warnings.append("supported_datasets 为空")
    if not spec.result.get("metrics_regex"):
        warnings.append("没有指标解析规则，训练结果不会自动入库")
    if not spec.artifacts:
        warnings.append("没有产物规则，checkpoint/分类图可能不会归档")
    if not spec.history:
        warnings.append("没有逐轮训练历史规则，曲线可能为空")
    if not spec.doctor:
        warnings.append("没有 doctor 检查规则")
    capabilities = {
        "train": True,
        "checkpoint": bool(spec.artifacts) or bool(spec.capabilities.get("checkpoint")),
        "classification_map": bool(spec.capabilities.get("classification_map")),
        "inference": bool(spec.capabilities.get("inference")),
        "history": bool(spec.history),
        "metrics": bool(spec.result.get("metrics_regex")),
    }
    missing = [name for name in REQUIRED_CAPABILITIES if not capabilities.get(name)]
    return {
        "slug": spec.slug,
        "name": spec.name,
        "family": spec.family,
        "entry": spec.entry,
        "source_path": str(spec.resolved_source_path),
        "supported_datasets": spec.supported_datasets,
        "dataset_aliases": spec.dataset_aliases,
        "dataset_flag": spec.dataset_flag,
        "data_root_flag": spec.data_root_flag,
        "param_count": len(spec.param_schema),
        "capabilities": capabilities,
        "missing_required": missing,
        "warnings": warnings,
        "adapter_file": str(spec.adapter_file),
    }
