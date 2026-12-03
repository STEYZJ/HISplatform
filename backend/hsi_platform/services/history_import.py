"""Import historical experiment results from the original research repositories.

The importer scans result directories for ``summary.json`` / ``metrics.json``,
normalizes the heterogeneous metric schemas, writes platform run records and
copies result files into the object store. Original repositories are only read.

The scan is intentionally conservative: backups, legacy reproductions, smoke
tests, probes, debug output and worktrees are skipped by default. Every import
is keyed by a content hash stored in the run notes, so rerunning the command is
idempotent.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog import DATASETS
from ..config import PROJECT_ROOT, get_settings
from ..models import (
    Artifact,
    Checkpoint,
    Dataset,
    DatasetVersion,
    ModelRegistry,
    Run,
    RunConfusion,
    RunMetric,
    RunMetricClass,
    RunParam,
    RunSummary,
    RunTag,
    User,
    encode_value,
)
from .adapters import load_adapter_files, parse_log_result, parse_result
from .files import put_path_as_file
from .model_assets import create_asset_for_run

DEFAULT_ROOTS = [
    PROJECT_ROOT.parent / "lab" / "Mamba_test",
    PROJECT_ROOT.parent / "lab" / "对比模型",
    PROJECT_ROOT.parent / "lab" / "对比结果",
]

EXCLUDE_WORDS = (
    "backup", "legacy", "smoke", "probe", "debug", "tmp", "worktree",
    "_review", "scratch", "demo", "pilot", "fixture", "sample",
)
EXCLUDE_DIR_NAMES = {".git", "__pycache__", "node_modules", ".venv", "venv", "env"}

# These repositories store completed runs as result/<batch>/<dataset>/<model>/
# with DONE + run.log and model-specific result files. The adapter parsers are
# reused instead of duplicating every result format here.
LAUNCHER_REPOS = {
    "SSEFN", "SCMT", "CSCANet-main", "DBMGNet",
    "IEEE_TGRS_SpectralFormer", "SS_Mamba", "Mamba-in-Mamba",
}

CHECKPOINT_EXT = {".pt", ".pth", ".ckpt", ".joblib"}
MAP_WORDS = ("map", "classification", "prediction", "predict", "color", "colour")
LOG_EXT = {".log"}
CONFUSION_WORDS = ("confusion",)
MAX_ARTIFACT_BYTES = 2_000_000_000

PARAM_KEYS = {
    "epochs", "epochs_requested", "epochs_ran", "batch_size", "eval_batch_size",
    "lr", "learning_rate", "weight_decay", "dropout", "augment", "patch_size",
    "token_patch_size", "pca_components", "num_stages", "num_hibs", "hidden_dim",
    "depth", "knn_k", "num_parameters", "num_params", "protocol", "split_mode",
    "selection_mode", "train_count", "val_count", "test_count", "train_samples",
    "val_samples", "test_samples", "num_test_samples", "num_classes",
    "model_seed", "split_seed", "run_index", "device", "reproduction_version",
    "normalize", "use_pca", "bands",
}


@dataclass
class ImportOptions:
    roots: list[Path] = field(default_factory=lambda: list(DEFAULT_ROOTS))
    include_metrics: bool = True
    copy_artifacts: bool = True
    limit: int | None = None
    apply: bool = False


@dataclass
class HistoryRecord:
    source_file: Path
    relative: str
    payload: dict[str, Any]
    model_slug: str
    model_id: int | None
    dataset_version_id: int | None
    dataset_name: str
    seed: int
    best_epoch: int | None
    metrics: dict[str, Any]
    params: dict[str, Any]
    history_key: str
    files: list[tuple[Path, str, str]]  # path, kind, name


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


def _parse_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        try:
            number = float(value.strip().rstrip("%"))
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _pct(value: float | None) -> float | None:
    if value is None:
        return None
    return value * 100.0 if abs(value) <= 1.5 else value


def _key_lookup(data: dict[str, Any], names: set[str]) -> Any:
    for key, value in data.items():
        normalized = re.sub(r"[^a-z0-9]+", "", str(key).lower())
        if normalized in names:
            return value
    return None


def _find_metric_dict(payload: dict[str, Any], depth: int = 0) -> dict[str, Any] | None:
    for key in ("metrics", "test_metrics", "final_metrics", "test", "results", "result"):
        value = payload.get(key)
        if isinstance(value, dict) and _key_lookup(value, {"oa", "overallaccuracy"}) is not None:
            return value
    if _key_lookup(payload, {"oa", "overallaccuracy"}) is not None:
        return payload
    if depth >= 2:
        return None
    for value in payload.values():
        if isinstance(value, dict):
            found = _find_metric_dict(value, depth + 1)
            if found is not None:
                return found
    return None


def _normalize_metrics(payload: dict[str, Any]) -> dict[str, Any]:
    source = _find_metric_dict(payload) or {}
    oa = _pct(_num(_key_lookup(source, {"oa", "overallaccuracy", "overallaccuracypercent"})))
    aa = _pct(_num(_key_lookup(source, {"aa", "averageaccuracy"})))
    kappa = _pct(_num(_key_lookup(source, {"kappa", "kappacoefficient"})))
    loss = _num(_key_lookup(source, {"loss", "testloss", "trainingloss"}))
    if oa is None:
        return {}
    per_class = _key_lookup(source, {"perclassaccuracy", "perclass", "classaccuracy", "testperclassaccuracy"})
    if isinstance(per_class, str):
        try:
            per_class = json.loads(per_class)
        except json.JSONDecodeError:
            per_class = None
    if isinstance(per_class, dict):
        per_class = [per_class.get(str(i), per_class.get(i)) for i in range(len(per_class))]
    if not isinstance(per_class, list):
        per_class = []
    support = _key_lookup(source, {"support", "classsupport", "testsamplesperclass", "perclasssupport"})
    if isinstance(support, dict):
        support = [support.get(str(i), support.get(i)) for i in range(len(support))]
    if not isinstance(support, list):
        support = []
    f1 = _key_lookup(source, {"perclassf1", "perclassf1score", "f1"})
    if not isinstance(f1, list):
        f1 = []
    confusion = _key_lookup(source, {"confusionmatrix", "confusion"})
    if isinstance(confusion, str):
        try:
            confusion = ast.literal_eval(confusion)
        except (ValueError, SyntaxError):
            confusion = None
    if not isinstance(confusion, list):
        confusion = []
    per_class_pct = [_pct(_num(item)) for item in per_class]
    return {
        "oa": oa,
        "aa": aa,
        "kappa": kappa,
        "loss": loss,
        "per_class_accuracy": [value for value in per_class_pct if value is not None],
        "per_class_f1": [_pct(_num(item)) for item in f1],
        "support": [int(_num(item) or 0) for item in support],
        "confusion_matrix": confusion,
    }


def _payload_params(payload: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    config = payload.get("config")
    sources = [payload, config] if isinstance(config, dict) else [payload]
    for source in sources:
        for key, value in source.items():
            normalized = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
            if normalized not in PARAM_KEYS:
                continue
            if isinstance(value, (str, int, float, bool)) and not isinstance(value, bool):
                params[normalized] = value
            elif isinstance(value, bool):
                params[normalized] = value
    return params


def _infer_dataset(payload: dict[str, Any], relative: Path) -> str:
    named = payload.get("dataset") or payload.get("dataset_name") or payload.get("data")
    if isinstance(named, str) and named.strip():
        return named.strip()
    return ""


def _resolve_dataset(name: str, datasets: list[Dataset], versions: dict[int, DatasetVersion]) -> tuple[int | None, str]:
    target = _normalize(name)
    if not target:
        return None, name
    aliases: dict[str, str] = {}
    for spec in DATASETS.values():
        for alias in (spec.slug, spec.name, *spec.aliases):
            aliases.setdefault(_normalize(alias), spec.slug)
    spec_slug = aliases.get(target)
    for dataset in datasets:
        candidates = {_normalize(dataset.slug), _normalize(dataset.name)}
        spec = DATASETS.get(dataset.slug)
        if spec:
            candidates.update(_normalize(alias) for alias in (spec.slug, spec.name, *spec.aliases))
        if spec_slug and dataset.slug == spec_slug or target in candidates or target == _normalize(dataset.slug):
            version = versions.get(dataset.id)
            if version is not None and version.status == "ready":
                return version.id, dataset.name
    return None, name


def _infer_dataset_from_path(relative: Path, datasets: list[Dataset]) -> str:
    normalized_parts = {_normalize(part) for part in relative.parts}
    for dataset in datasets:
        spec = DATASETS.get(dataset.slug)
        aliases = {_normalize(dataset.slug), _normalize(dataset.name)}
        if spec:
            aliases.update(_normalize(alias) for alias in (spec.slug, spec.name, *spec.aliases))
        if normalized_parts & aliases:
            return dataset.name
    return ""


def _resolve_model(relative: Path, payload: dict[str, Any], models: list[ModelRegistry]) -> tuple[str, int | None]:
    text = relative.as_posix()
    lower = text.lower()
    if "nocode_" in lower:
        for part in relative.parts:
            match = re.fullmatch(r"NoCode_([A-Za-z0-9_]+)", part)
            if not match or match.group(1).lower() == "reproductions":
                continue
            slug = "no_code_" + match.group(1).lower().replace("-", "_")
            record = next((model for model in models if model.slug == slug), None)
            if record:
                return record.slug, record.id
    if "cspt2" in lower:
        record = next((model for model in models if model.slug == "cspt2"), None)
        if record:
            return record.slug, record.id
    if "cspt" in lower and ("cspt_variants" in lower or "cspt_runs" in lower or "cspt_paperfix" in lower or "对比模型/cspt" in lower):
        record = next((model for model in models if model.slug == "cspt"), None)
        if record:
            return record.slug, record.id
    repo = ""
    if "对比模型" in relative.parts:
        index = relative.parts.index("对比模型")
        if index + 1 < len(relative.parts):
            repo = relative.parts[index + 1]
    candidates = [model for model in models if Path(model.source_path).name == repo]
    if len(candidates) == 1:
        return candidates[0].slug, candidates[0].id
    hint = str(payload.get("model") or payload.get("model_name") or payload.get("backbone") or "").lower()
    for model in candidates:
        if model.slug.lower() in lower or model.name.lower() in hint or model.slug.lower() in hint:
            return model.slug, model.id
    return repo.lower().replace("-", "_"), candidates[0].id if candidates else None


def _artifact_candidates(base: Path) -> list[tuple[Path, str, str]]:
    found: dict[Path, tuple[str, str]] = {}
    for dirpath, dirnames, filenames in os_walk_limited(base, max_depth=3):
        dirnames[:] = [
            name for name in dirnames
            if name not in EXCLUDE_DIR_NAMES and name not in {"data", "dataset", "datasets", "result", "results"}
        ]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > MAX_ARTIFACT_BYTES:
                continue
            suffix = path.suffix.lower()
            lowered = name.lower()
            if suffix in CHECKPOINT_EXT:
                found.setdefault(path, ("checkpoint", name))
            elif suffix in LOG_EXT:
                found.setdefault(path, ("log", name))
            elif suffix in {".json", ".npz"} and any(word in lowered for word in CONFUSION_WORDS):
                found.setdefault(path, ("confusion_matrix", name))
            elif suffix in {".png", ".jpg", ".jpeg"} and any(word in lowered for word in MAP_WORDS):
                found.setdefault(path, ("classification_map", name))
            elif name in {"config.json", "command.txt"}:
                found.setdefault(path, ("config", name))
    return [(path, kind, name) for path, (kind, name) in found.items()]


def os_walk_limited(base: Path, max_depth: int):
    base_depth = len(base.parts)
    for dirpath, dirnames, filenames in os.walk(base):
        current = Path(dirpath)
        if len(current.parts) - base_depth >= max_depth:
            dirnames[:] = []
        yield dirpath, dirnames, filenames


def _excluded(relative: Path) -> bool:
    lowered = relative.as_posix().lower()
    return any(word in lowered for word in EXCLUDE_WORDS)


def _launcher_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    oa = _pct(_num(metrics.get("oa")))
    if oa is None:
        return {}
    per_class = metrics.get("per_class_accuracy") or []
    if isinstance(per_class, dict):
        per_class = [per_class.get(str(index), per_class.get(index)) for index in range(len(per_class))]
    support = metrics.get("support") or []
    if isinstance(support, dict):
        support = [support.get(str(index), support.get(index)) for index in range(len(support))]
    return {
        "oa": oa,
        "aa": _pct(_num(metrics.get("aa"))),
        "kappa": _pct(_num(metrics.get("kappa"))),
        "loss": _num(metrics.get("loss")),
        "per_class_accuracy": [_pct(_num(item)) for item in per_class if _num(item) is not None],
        "per_class_f1": [],
        "support": [int(_num(item) or 0) for item in support],
        "confusion_matrix": metrics.get("confusion_matrix") or [],
    }


def _command_seed(run_dir: Path) -> int:
    command = run_dir / "command.txt"
    try:
        text = command.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    match = re.search(r"--seed[ =](\d+)", text)
    return int(match.group(1)) if match else 0


def _scan_launcher(
    root: Path,
    records: list[HistoryRecord],
    skipped: dict[str, int],
    existing_keys: set[str],
    datasets: list[Dataset],
    versions: dict[int, DatasetVersion],
    models: list[ModelRegistry],
    limit: int | None,
) -> None:
    specs = load_adapter_files(get_settings().adapters_dir)
    by_repo = {Path(spec.source_path).name: spec for spec in specs}
    for repo in sorted(LAUNCHER_REPOS):
        spec = by_repo.get(repo)
        base = root / repo / "result"
        if spec is None or not base.is_dir():
            continue
        model = next((item for item in models if item.slug == spec.slug), None)
        if model is None:
            continue
        for done in base.rglob("DONE"):
            run_dir = done.parent
            relative = run_dir.relative_to(PROJECT_ROOT.parent)
            if _excluded(relative):
                skipped["excluded"] += 1
                continue
            dataset_name = _infer_dataset_from_path(relative, datasets)
            version_id, resolved_name = _resolve_dataset(dataset_name, datasets, versions)
            if version_id is None:
                skipped["no_dataset"] += 1
                continue
            parsed = parse_result(spec, run_dir)
            metrics = _launcher_metrics(parsed.get("metrics") or {})
            if not metrics:
                log_path = run_dir / "run.log"
                try:
                    text = log_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""
                metrics = _launcher_metrics(parse_log_result(spec, text).get("metrics") or {})
            if not metrics:
                skipped["no_metrics"] += 1
                continue
            log_path = run_dir / "run.log"
            try:
                key_source = f"{relative}:{_file_hash(log_path)}" if log_path.is_file() else str(relative)
            except OSError:
                key_source = str(relative)
            key = hashlib.sha256(key_source.encode()).hexdigest()[:16]
            if key in existing_keys:
                skipped["duplicate"] += 1
                continue
            seed = _command_seed(run_dir)
            best_epoch = parsed.get("best_epoch")
            if not isinstance(best_epoch, int):
                best_epoch = None
            files: list[tuple[Path, str, str]] = []
            result_file = parsed.get("result_file")
            if isinstance(result_file, Path) and result_file.is_file():
                files.append((result_file, "result", result_file.name))
            if log_path.is_file():
                files.append((log_path, "log", log_path.name))
            files.extend(_artifact_candidates(run_dir))
            records.append(HistoryRecord(
                source_file=log_path if log_path.is_file() else done,
                relative=str(relative),
                payload={
                    "dataset": dataset_name,
                    "seed": seed,
                    "best_epoch": best_epoch,
                    "selection_mode": "imported",
                },
                model_slug=spec.slug,
                model_id=model.id,
                dataset_version_id=version_id,
                dataset_name=resolved_name,
                seed=seed,
                best_epoch=best_epoch,
                metrics=metrics,
                params={"seed": seed},
                history_key=key,
                files=files,
            ))
            existing_keys.add(key)
            if limit and len(records) >= limit:
                return


def scan_history(options: ImportOptions, session: Session) -> tuple[list[HistoryRecord], dict[str, int]]:
    datasets = list(session.scalars(select(Dataset)))
    versions: dict[int, DatasetVersion] = {}
    for version in session.scalars(select(DatasetVersion).order_by(DatasetVersion.dataset_id, DatasetVersion.version)):
        versions[version.dataset_id] = version
    models = [model for model in session.scalars(select(ModelRegistry)) if model.source_type == "external"]

    records: list[HistoryRecord] = []
    skipped = {"no_metrics": 0, "no_dataset": 0, "no_model": 0, "excluded": 0, "invalid": 0, "duplicate": 0}
    seen_files: set[str] = set()
    existing_keys = _existing_history_keys(session)

    for root in options.roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os_walk_limited(root, max_depth=9):
            current = Path(dirpath)
            dirnames[:] = [
                name for name in dirnames
                if name not in EXCLUDE_DIR_NAMES and not _excluded(current.relative_to(root) / name)
            ]
            names = []
            if "summary.json" in filenames:
                names.append("summary.json")
            if options.include_metrics and "metrics.json" in filenames and "summary.json" not in filenames:
                names.append("metrics.json")
            for name in names:
                path = current / name
                relative = path.relative_to(PROJECT_ROOT.parent)
                if _excluded(relative):
                    skipped["excluded"] += 1
                    continue
                payload = _parse_json(path)
                if payload is None:
                    skipped["invalid"] += 1
                    continue
                metrics = _normalize_metrics(payload)
                if not metrics:
                    skipped["no_metrics"] += 1
                    continue
                dataset_name = _infer_dataset(payload, relative)
                version_id, resolved_name = _resolve_dataset(dataset_name, datasets, versions)
                if version_id is None:
                    dataset_name = _infer_dataset_from_path(relative, datasets)
                    version_id, resolved_name = _resolve_dataset(dataset_name, datasets, versions)
                if version_id is None:
                    skipped["no_dataset"] += 1
                    continue
                model_slug, model_id = _resolve_model(relative, payload, models)
                if model_id is None:
                    skipped["no_model"] += 1
                    continue
                try:
                    file_hash = _file_hash(path)
                except OSError:
                    skipped["invalid"] += 1
                    continue
                key = hashlib.sha256(f"{relative}:{file_hash}".encode()).hexdigest()[:16]
                if key in existing_keys:
                    skipped["duplicate"] += 1
                    continue
                if str(path) in seen_files:
                    continue
                seen_files.add(str(path))
                seed_value = payload.get("model_seed") or payload.get("seed") or payload.get("split_seed") or 0
                try:
                    seed = int(seed_value)
                except (TypeError, ValueError):
                    seed = 0
                epoch_value = payload.get("best_epoch") or payload.get("selected_epoch") or payload.get("epoch")
                best_epoch = int(epoch_value) if isinstance(epoch_value, (int, float)) else None
                files = [(path, "result", name)]
                if options.copy_artifacts:
                    files.extend(_artifact_candidates(current))
                records.append(HistoryRecord(
                    source_file=path,
                    relative=str(relative),
                    payload=payload,
                    model_slug=model_slug,
                    model_id=model_id,
                    dataset_version_id=version_id,
                    dataset_name=resolved_name,
                    seed=seed,
                    best_epoch=best_epoch,
                    metrics=metrics,
                    params=_payload_params(payload),
                    history_key=key,
                    files=files,
                ))
                existing_keys.add(key)
                if options.limit and len(records) >= options.limit:
                    return records, skipped
    for root in options.roots:
        if root.name == "对比模型" and root.is_dir():
            _scan_launcher(
                root, records, skipped, existing_keys, datasets, versions, models, options.limit
            )
    return records, skipped


def _existing_history_keys(session: Session) -> set[str]:
    pattern = re.compile(r"\[history:([0-9a-f]{16})\]")
    keys: set[str] = set()
    for notes in session.scalars(select(Run.notes).where(Run.notes.like("%[history:%"))):
        match = pattern.search(notes or "")
        if match:
            keys.add(match.group(1))
    return keys


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return cleaned[:120] or "file"


def _run_name(record: HistoryRecord, model: ModelRegistry | None, dataset_name: str) -> str:
    parts = [model.name if model else record.model_slug, dataset_name, f"seed {record.seed}"]
    run_index = record.payload.get("run_index")
    if isinstance(run_index, int):
        parts.append(f"r{run_index}")
    name = " · ".join(parts)
    return name[:240]


def import_records(
    records: list[HistoryRecord],
    session: Session,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    report = {"imported": 0, "failed": 0, "artifacts": 0, "bytes": 0, "errors": []}
    if not apply:
        for record in records:
            report["bytes"] += sum(path.stat().st_size for path, _, _ in record.files if path.is_file())
        return report

    settings = get_settings()
    owner = session.scalar(select(User).where(User.role == "admin").order_by(User.id))
    for index, record in enumerate(records, start=1):
        try:
            model = session.get(ModelRegistry, record.model_id) if record.model_id else None
            if model is None:
                raise ValueError(f"model missing: {record.model_slug}")
            dataset_version = session.get(DatasetVersion, record.dataset_version_id)
            if dataset_version is None:
                raise ValueError("dataset version missing")
            dataset = session.get(Dataset, dataset_version.dataset_id)
            dataset_name = dataset.name if dataset else record.dataset_name
            finished = datetime.fromtimestamp(record.source_file.stat().st_mtime, tz=timezone.utc)
            run = Run(
                name=_run_name(record, model, dataset_name),
                kind="train",
                status="completed",
                model_id=record.model_id,
                dataset_version_id=record.dataset_version_id,
                seed=record.seed,
                device="历史",
                stage="历史导入",
                owner_id=owner.id if owner else None,
                notes=f"[history:{record.history_key}] 导入自历史结果：{record.relative}",
                best_epoch=record.best_epoch,
                duration_sec=_num(record.payload.get("train_seconds")) or None,
                created_at=finished,
                started_at=finished,
                finished_at=finished,
            )
            session.add(run)
            session.flush()

            for key, value in record.params.items():
                text, value_type = encode_value(value)
                session.add(RunParam(run_id=run.id, section="model", key=key, value_text=text, value_type=value_type))
            for tag in ("imported", record.model_slug):
                session.add(RunTag(run_id=run.id, tag=tag))

            metric = RunMetric(
                run_id=run.id,
                epoch=record.best_epoch or 1,
                phase="test",
                loss=record.metrics.get("loss"),
                oa=record.metrics.get("oa"),
                aa=record.metrics.get("aa"),
                kappa=record.metrics.get("kappa"),
            )
            session.add(metric)
            session.flush()
            per_class = record.metrics.get("per_class_accuracy") or []
            f1 = record.metrics.get("per_class_f1") or []
            support = record.metrics.get("support") or []
            for class_id, accuracy in enumerate(per_class):
                session.add(RunMetricClass(
                    metric_id=metric.id,
                    class_id=class_id,
                    accuracy=accuracy,
                    f1=f1[class_id] if class_id < len(f1) else None,
                    support=int(support[class_id]) if class_id < len(support) else 0,
                ))
            confusion = record.metrics.get("confusion_matrix") or []
            for true_class, row in enumerate(confusion):
                if not isinstance(row, list):
                    continue
                for pred_class, count in enumerate(row):
                    value = _num(count)
                    if value is not None:
                        session.add(RunConfusion(
                            run_id=run.id,
                            epoch=metric.epoch,
                            phase="test",
                            true_class=true_class,
                            pred_class=pred_class,
                            count=int(value),
                        ))
            session.add(RunSummary(
                run_id=run.id,
                epochs_ran=int(_num(record.payload.get("epochs_ran") or record.payload.get("epochs_requested") or record.payload.get("epochs") or 0)) or None,
                selection_mode=str(record.payload.get("selection_mode") or "imported"),
                val_is_train=False,
                model_kind="imported",
                metrics_source="imported",
                result_file=record.relative,
            ))

            best_checkpoint = None
            has_best_named = any(kind == "checkpoint" and "best" in name.lower() for _, kind, name in record.files)
            used_keys: set[str] = set()
            seen_files: set[Path] = set()
            for path, kind, name in record.files:
                if not path.is_file() or path in seen_files:
                    continue
                seen_files.add(path)
                key = f"runs/{run.id}/imported/{_safe_name(str(path.relative_to(record.source_file.parent)))}"
                if kind == "checkpoint":
                    key = f"runs/{run.id}/checkpoints/{_safe_name(name)}"
                elif kind == "classification_map":
                    key = f"runs/{run.id}/maps/{_safe_name(name)}"
                elif kind == "log":
                    key = f"runs/{run.id}/logs/{_safe_name(name)}"
                elif kind == "confusion_matrix":
                    key = f"runs/{run.id}/confusion/{_safe_name(name)}"
                if key in used_keys:
                    key = f"{key}-{len(used_keys)}"
                used_keys.add(key)
                file_record = put_path_as_file(session, key, path, filename=name)
                if kind == "checkpoint":
                    is_best = "best" in name.lower() or (best_checkpoint is None and not has_best_named)
                    checkpoint = Checkpoint(
                        run_id=run.id,
                        file_id=file_record.id,
                        epoch=record.best_epoch or 1,
                        is_best=is_best,
                    )
                    session.add(checkpoint)
                    session.flush()
                    if is_best:
                        best_checkpoint = checkpoint
                else:
                    session.add(Artifact(run_id=run.id, file_id=file_record.id, kind=kind, name=name))
                report["artifacts"] += 1
                report["bytes"] += path.stat().st_size
            if best_checkpoint is not None:
                run.checkpoint_id = best_checkpoint.id
                session.flush()
            asset = create_asset_for_run(session, run)
            if asset is not None:
                asset.created_at = finished
            session.commit()
            report["imported"] += 1
            if index % 25 == 0:
                print(f"  imported {index}/{len(records)} ...", flush=True)
        except Exception as exc:  # noqa: BLE001 - report and continue
            session.rollback()
            report["failed"] += 1
            if len(report["errors"]) < 20:
                report["errors"].append(f"{record.relative}: {exc}")
    return report
