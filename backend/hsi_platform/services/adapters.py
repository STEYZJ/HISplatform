from __future__ import annotations

import glob
import json
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..utils import read_json

logger = logging.getLogger(__name__)


# External adapter inference contract (YAML top-level ``inference`` mapping):
#   inference:
#     entry: infer.py                  # required for capabilities.inference=true
#     checkpoint_flag: --checkpoint    # default
#     dataset_flag: --dataset          # optional override of spec.dataset_flag
#     data_root_flag: --data-root      # optional override of spec.data_root_flag
#     seed_flag: --seed                # optional override of spec.seed_flag
#     device_flag: --device            # optional override of spec.device_flag
#     device_mode: name|cuda_index     # optional override of spec.device_mode
#     output_flag: --output-root       # optional override of spec.output_flag
#     run_id_flag: --run-id            # optional override of spec.run_id_flag
#     fixed_args: [...]                # optional override of spec.fixed_args
#     output_subdir: outputs           # optional override of spec.output_subdir
#     labels_glob: '**/classification_labels.npy'  # 2D int labels: 0=background, 1..C classes
#     map_glob: '**/classification_map.png'        # used only when no labels map is found
# The inference command receives the checkpoint path, dataset slug/alias,
# optional data root, seed, device, output dir and run id. It must write the
# label map (HxW matching the dataset gt/cube) or a map image under output_dir;
# the platform validates the shape and computes metrics against the dataset gt.


@dataclass
class AdapterSpec:
    slug: str
    name: str
    family: str = "Other"
    base_model: str = ""
    variant_label: str = ""
    description: str = ""
    code_availability: str = "reproduction"
    source_path: Path = Path(".")
    entry: str = ""
    python: str = "python"
    python_env: str = ""
    supported_datasets: list[str] = field(default_factory=lambda: ["*"])
    dataset_aliases: dict[str, str] = field(default_factory=dict)
    dataset_flag: str | None = None
    data_root_flag: str | None = None
    seed_flag: str | None = None
    split_seed_flag: str | None = None
    split_seed_value: int = 42
    extra_seed_args: list[str] = field(default_factory=list)
    sandbox_links: list[str] = field(default_factory=list)
    device_flag: str | None = None
    device_mode: str = "name"
    output_flag: str | None = None
    output_subdir: str = "outputs"
    run_id_flag: str | None = None
    fixed_args: list[str] = field(default_factory=list)
    param_schema: list[dict] = field(default_factory=list)
    defaults: dict = field(default_factory=dict)
    result: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)
    artifacts: list[dict] = field(default_factory=list)
    doctor: dict = field(default_factory=dict)
    capabilities: dict = field(default_factory=dict)
    inference: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    cwd_mode: str = "sandbox"
    runtime: str = ""
    docker_image: str = ""
    docker_python: str = ""
    docker_extra_args: list[str] = field(default_factory=list)
    adapter_file: Path = Path("")

    @property
    def resolved_source_path(self) -> Path:
        from ..config import get_settings

        path = self.source_path
        if path.is_absolute():
            return path
        return (get_settings().root_dir / path).resolve()

    @property
    def effective_python(self) -> str:
        if self.python_env:
            candidate = Path.home() / "miniconda3" / "envs" / self.python_env / "bin" / "python"
            if candidate.is_file():
                return str(candidate)
        if self.python and self.python != "python":
            import os as _os

            path = Path(_os.path.expandvars(_os.path.expanduser(self.python)))
            if not path.is_absolute():
                from ..config import get_settings

                path = (get_settings().root_dir / path).resolve()
            return str(path)
        return str(shutil_which("python") or "python")

    @property
    def expected_datasets(self) -> list[str]:
        if not self.supported_datasets or "*" in self.supported_datasets:
            return ["*"]
        return list(self.supported_datasets)

    def accepts_dataset(self, slug: str) -> bool:
        if not self.supported_datasets or "*" in self.supported_datasets:
            return True
        normalized = {x.lower().replace("_", "-") for x in self.supported_datasets}
        return slug.lower().replace("_", "-") in normalized or slug in self.supported_datasets

    def dataset_arg_value(self, slug: str) -> str:
        return self.dataset_aliases.get(slug, self.dataset_aliases.get(slug.lower(), slug))

    def defaults_with_schema(self) -> dict:
        out = dict(self.defaults)
        for item in self.param_schema:
            if item.get("key") not in out and "default" in item:
                out[item["key"]] = item["default"]
        return out

    def validate_params(self, params: dict) -> dict:
        merged = {**self.defaults_with_schema(), **(params or {})}
        errors = []
        for item in self.param_schema:
            key = item.get("key")
            if key is None:
                continue
            value = merged.get(key)
            if value is None:
                continue
            type_ = item.get("type")
            try:
                if type_ == "int":
                    merged[key] = int(value)
                elif type_ == "float":
                    merged[key] = float(value)
                elif type_ == "bool":
                    merged[key] = bool(value)
            except (TypeError, ValueError):
                errors.append(f"{key} expects {type_}")
                continue
            if type_ in {"int", "float"}:
                if item.get("min") is not None and merged[key] < item["min"]:
                    errors.append(f"{key} must be >= {item['min']}")
                if item.get("max") is not None and merged[key] > item["max"]:
                    errors.append(f"{key} must be <= {item['max']}")
            if item.get("choices") and merged[key] not in item["choices"]:
                errors.append(f"{key} must be one of {item['choices']}")
        if errors:
            raise ValueError("; ".join(errors))
        return merged


def _code_availability(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"source", "official", "官方", "源码"}:
        return "source"
    return "reproduction"


def _boolish(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    return bool(value)


_BOOLEAN_CAPABILITY_KEYS = frozenset(
    {
        "inference",
        "sklearn",
        "requires_patch",
        "per_epoch_metrics",
        "classification_map",
        "checkpoints",
    }
)


def normalize_capabilities(capabilities: dict | None) -> dict:
    """Return capabilities with boolean flags normalized and inference always bool.

    Legacy databases may store booleans as strings (for example ``"false"`` or
    ``"0"``). Normalizing at sync/serialization time keeps API responses and
    capability checks consistent.
    """
    normalized = dict(capabilities or {})
    for key in _BOOLEAN_CAPABILITY_KEYS:
        if key in normalized:
            normalized[key] = _boolish(normalized[key])
    normalized["inference"] = bool(normalized.get("inference", False))
    return normalized


def capability_truthy(capabilities: dict | None, key: str = "inference") -> bool:
    if not isinstance(capabilities, dict):
        return False
    if key not in capabilities:
        return False
    return _boolish(capabilities.get(key))


def _normalized_capabilities(capabilities: dict, inference: dict) -> dict:
    """Never advertise inference without a configured inference entry.

    An adapter must explicitly configure ``inference.entry``. A missing
    ``capabilities.inference`` may be inferred as true only when the entry is
    configured; an explicit false (including legacy strings) always wins.
    """
    raw = dict(capabilities or {})
    normalized = normalize_capabilities(raw)
    entry = str((inference or {}).get("entry") or "").strip()
    if "inference" in raw:
        requested = _boolish(raw.get("inference"))
    else:
        requested = True
    normalized["inference"] = bool(entry) and requested
    return normalized


def _safe_relative_entry(entry: str, label: str = "inference.entry") -> str:
    raw = str(entry or "").strip()
    if not raw:
        raise ValueError(f"{label} 未配置")
    if os.path.isabs(raw) or Path(raw).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", raw):
        raise ValueError(f"{label} 必须为适配器源码目录内的相对路径，不能是绝对路径: {raw}")
    if ".." in Path(raw).parts:
        raise ValueError(f"{label} 不能使用 '..' 逃逸出适配器源码目录: {raw}")
    return raw


def _resolve_entry_path(source_path: Path, entry: str, label: str = "inference.entry") -> Path:
    raw = _safe_relative_entry(entry, label)
    base = Path(source_path).resolve()
    resolved = (base / raw).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"{label} 解析后必须位于适配器源码目录内: {raw}") from exc
    return resolved


def _spec_from_dict(data: dict, path: Path) -> AdapterSpec:
    raw_inference = data.get("inference")
    inference = dict(raw_inference) if isinstance(raw_inference, dict) else {}
    raw_entry = str(inference.get("entry") or "").strip()
    if raw_entry:
        _safe_relative_entry(raw_entry, "inference.entry")
    capabilities = _normalized_capabilities(dict(data.get("capabilities") or {}), inference)
    return AdapterSpec(
        slug=str(data["slug"]).strip(),
        name=str(data.get("name", data["slug"])),
        family=str(data.get("family", "Other")),
        base_model=str(data.get("base_model", "")).strip(),
        variant_label=str(data.get("variant_label", "")).strip(),
        description=str(data.get("description", "")),
        code_availability=_code_availability(data.get("code_availability")),
        source_path=Path(data.get("source_path", ".")).expanduser(),
        entry=str(data.get("entry", "")),
        python=str(data.get("python", "python")),
        python_env=str(data.get("python_env", "")),
        supported_datasets=list(data.get("supported_datasets") or ["*"]),
        dataset_aliases=dict(data.get("dataset_aliases") or {}),
        dataset_flag=data.get("dataset_flag"),
        data_root_flag=data.get("data_root_flag"),
        seed_flag=data.get("seed_flag"),
        split_seed_flag=data.get("split_seed_flag"),
        split_seed_value=int(data.get("split_seed_value", 42)),
        extra_seed_args=[str(x) for x in (data.get("extra_seed_args") or [])],
        sandbox_links=[str(x) for x in (data.get("sandbox_links") or [])],
        device_flag=data.get("device_flag"),
        device_mode=str(data.get("device_mode", "name")),
        output_flag=data.get("output_flag"),
        output_subdir=str(data.get("output_subdir", "outputs")),
        run_id_flag=data.get("run_id_flag"),
        fixed_args=[str(x) for x in (data.get("fixed_args") or [])],
        param_schema=list(data.get("param_schema") or []),
        defaults=dict(data.get("defaults") or {}),
        result=dict(data.get("result") or {}),
        history=dict(data.get("history") or {}),
        artifacts=list(data.get("artifacts") or []),
        doctor=dict(data.get("doctor") or {}),
        capabilities=capabilities,
        inference=inference,
        meta=dict(data.get("meta") or {}),
        cwd_mode=str(data.get("cwd_mode", "sandbox")),
        runtime=str(data.get("runtime", "")),
        docker_image=str(data.get("docker_image", "")),
        docker_python=str(data.get("docker_python", "")),
        docker_extra_args=[str(x) for x in (data.get("docker_extra_args") or [])],
        adapter_file=path,
    )


def load_adapter_files(directory: Path | str) -> list[AdapterSpec]:
    directory = Path(directory)
    specs: list[AdapterSpec] = []
    if not directory.is_dir():
        return specs
    for path in sorted(directory.glob("*.y*ml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict) or "slug" not in data:
                logger.warning("Skipping adapter without slug: %s", path)
                continue
            specs.append(_spec_from_dict(data, path))
        except Exception:
            logger.exception("Failed to load adapter %s", path)
    return specs


def load_adapter(slug: str) -> AdapterSpec | None:
    from ..config import get_settings

    for spec in load_adapter_files(get_settings().adapters_dir):
        if spec.slug == slug:
            return spec
    return None


def _device_value(spec: AdapterSpec, device: str, device_mode: str | None = None) -> str:
    device = (device or "auto").lower()
    mode = str(device_mode or spec.device_mode or "name").lower()
    if mode == "cuda_index":
        if device.startswith("cuda:"):
            return device.split(":", 1)[1]
        if device == "cuda":
            return "0"
        return "cpu"
    if device.startswith("cuda"):
        return "cuda"
    return device or "cpu"


def build_command(
    spec: AdapterSpec,
    *,
    params: dict,
    dataset_slug: str,
    seed: int,
    device: str,
    output_dir: Path,
    run_id: int,
    data_root: str | None = None,
) -> list[str]:
    merged = spec.validate_params(params)
    command: list[str] = [spec.effective_python, str(spec.resolved_source_path / spec.entry)]
    if spec.dataset_flag:
        command.extend([spec.dataset_flag, spec.dataset_arg_value(dataset_slug)])
    if spec.data_root_flag and data_root:
        command.extend([spec.data_root_flag, data_root])
    if spec.seed_flag:
        command.extend([spec.seed_flag, str(int(seed))])
    if spec.split_seed_flag:
        command.extend([spec.split_seed_flag, str(int(spec.split_seed_value))])
    for item in spec.extra_seed_args:
        command.append(item.replace("{seed}", str(int(seed))).replace("{split_seed}", str(int(spec.split_seed_value))))
    if spec.device_flag:
        command.extend([spec.device_flag, _device_value(spec, device)])
    if spec.output_flag:
        command.extend([spec.output_flag, str(output_dir)])
    if spec.run_id_flag:
        command.extend([spec.run_id_flag, f"platform_run_{run_id}"])
    for item in spec.param_schema:
        key = item.get("key")
        cli = item.get("cli")
        if not key or not cli or key not in merged:
            continue
        value = merged[key]
        if item.get("type") == "bool":
            if value:
                command.append(str(cli))
            elif item.get("cli_false"):
                command.append(str(item["cli_false"]))
            continue
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        command.extend([str(cli), str(value)])
    command.extend(spec.fixed_args)
    return command


def build_inference_command(
    spec: AdapterSpec,
    *,
    checkpoint_path: Path | str,
    dataset_slug: str,
    seed: int,
    device: str,
    output_dir: Path,
    run_id: int,
    data_root: str | None = None,
    params: dict | None = None,
) -> list[str]:
    """Build the external inference command from the adapter's ``inference`` config.

    ``params`` is accepted for forward compatibility; passing training
    ``param_schema`` flags to inference scripts is intentionally optional and
    currently left to ``inference.fixed_args``.
    """
    inference = dict(spec.inference or {})
    entry = str(inference.get("entry") or "").strip()
    if not entry:
        raise ValueError(f"外部模型适配器 {spec.slug} 未配置 inference.entry，无法执行推理")
    entry_path = _resolve_entry_path(spec.resolved_source_path, entry, f"{spec.slug} 的 inference.entry")
    command: list[str] = [spec.effective_python, str(entry_path)]

    checkpoint_flag = inference.get("checkpoint_flag", "--checkpoint")
    if checkpoint_flag is None:
        checkpoint_flag = "--checkpoint"
    if checkpoint_flag:
        command.extend([str(checkpoint_flag), str(checkpoint_path)])

    def pick(name: str):
        if name in inference:
            return inference.get(name)
        return getattr(spec, name, None)

    dataset_flag = pick("dataset_flag")
    if dataset_flag:
        command.extend([str(dataset_flag), spec.dataset_arg_value(dataset_slug)])
    data_root_flag = pick("data_root_flag")
    if data_root_flag and data_root:
        command.extend([str(data_root_flag), str(data_root)])
    seed_flag = pick("seed_flag")
    if seed_flag:
        command.extend([str(seed_flag), str(int(seed))])
    device_flag = pick("device_flag")
    if device_flag:
        mode = str(pick("device_mode") or "name")
        command.extend([str(device_flag), _device_value(spec, device, mode)])
    output_flag = pick("output_flag")
    if output_flag:
        command.extend([str(output_flag), str(output_dir)])
    run_id_flag = pick("run_id_flag")
    if run_id_flag:
        command.extend([str(run_id_flag), f"platform_run_{run_id}"])
    # Only inference.fixed_args belongs to the inference command; training
    # spec.fixed_args may contain training-only flags and must not leak here.
    fixed_args = inference.get("fixed_args")
    if fixed_args is None:
        fixed_args = []
    elif isinstance(fixed_args, (str, bytes)):
        fixed_args = [fixed_args]
    for item in fixed_args:
        command.append(str(item))
    return command


def _get_path(data: Any, path: str | None, default=None):
    if not path:
        return default
    current = data
    for part in str(path).split("."):
        if isinstance(current, list):
            try:
                current = current[int(part)]
                continue
            except (ValueError, IndexError):
                return default
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def _first_path(data: Any, paths: list[str] | str | None, default=None):
    if not paths:
        return default
    if isinstance(paths, str):
        paths = [paths]
    for path in paths:
        value = _get_path(data, path, None)
        if value is not None:
            return value
    return default


def _scale(value, scale) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if scale in (None, "auto"):
        return number * 100.0 if abs(number) <= 1.5 else number
    try:
        factor = float(scale)
    except (TypeError, ValueError):
        factor = 100.0
    return number * 100.0 / factor if factor else number


def _scaled_map(data, scale) -> dict:
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        number = _scale(value, scale)
        if number is not None:
            out[str(key)] = number
    return out


def find_result_file(spec: AdapterSpec, search_dir: Path) -> Path | None:
    pattern = spec.result.get("glob")
    if not pattern:
        return None
    candidates = [Path(p) for p in glob.glob(str(search_dir / pattern), recursive=True) if Path(p).is_file()]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (p.stat().st_mtime, len(p.parts)), reverse=True)
    return candidates[0]


def parse_result(spec: AdapterSpec, search_dir: Path) -> dict:
    result_file = find_result_file(spec, search_dir)
    if result_file is None:
        return {"metrics": {}, "result_file": None, "raw": {}}
    scale = spec.result.get("scale", 100)
    metric_scales = spec.result.get("metric_scales") or {}
    metric_paths = spec.result.get("metrics", {})
    text = ""
    try:
        text = result_file.read_text(encoding="utf-8", errors="replace")
    except Exception:
        text = ""
    if spec.result.get("format") == "text" or result_file.suffix.lower() in {".txt", ".log"}:
        data = {"text": text}
        regexes = spec.result.get("metrics_regex", {})
        metrics = {
            key: _scale(_first_regex(text, pattern), metric_scales.get(key, scale))
            for key, pattern in regexes.items()
            if key in {"oa", "aa", "kappa"}
        }
        metrics = {k: v for k, v in metrics.items() if v is not None}
        best_epoch = _first_regex(text, spec.result.get("best_epoch_regex"))
        raw = {"text": text[:20000]}
    else:
        try:
            data = read_json(result_file, {}) or {}
        except Exception:
            data = {}
        metrics = {
            "oa": _scale(_first_path(data, metric_paths.get("oa")), metric_scales.get("oa", scale)),
            "aa": _scale(_first_path(data, metric_paths.get("aa")), metric_scales.get("aa", scale)),
            "kappa": _scale(_first_path(data, metric_paths.get("kappa")), metric_scales.get("kappa", scale)),
        }
        metrics = {k: v for k, v in metrics.items() if v is not None}
        per_class = _first_path(data, spec.result.get("per_class") or metric_paths.get("per_class"), None)
        per_class_scale = spec.result.get("per_class_scale", metric_scales.get("per_class", scale))
        if isinstance(per_class, dict):
            metrics["per_class_accuracy"] = _scaled_map(per_class, per_class_scale)
        elif isinstance(per_class, list):
            metrics["per_class_accuracy"] = {
                str(index): _scale(value, per_class_scale) for index, value in enumerate(per_class)
            }
        support = _first_path(data, spec.result.get("support") or metric_paths.get("support"), None)
        if isinstance(support, dict):
            metrics["support"] = support
        confusion = _first_path(data, spec.result.get("confusion") or metric_paths.get("confusion"), None)
        if isinstance(confusion, list):
            metrics["confusion_matrix"] = confusion
            if "support" not in metrics:
                metrics["support"] = {
                    str(index): int(sum(row or [])) for index, row in enumerate(confusion)
                }
        best_epoch = _first_path(data, spec.result.get("best_epoch"), None)
        raw = data

    details = spec.result.get("details_npz")
    if details:
        detail_path = _find_glob(search_dir, details)
        if detail_path:
            try:
                import numpy as np

                with np.load(detail_path, allow_pickle=False) as payload:
                    per_key = spec.result.get("details_per_class_key", "per_class_accuracy")
                    cm_key = spec.result.get("details_confusion_key", "confusion_matrix")
                    support_key = spec.result.get("details_support_key", "support")
                    if per_key in payload:
                        arr = np.asarray(payload[per_key]).ravel()
                        detail_scale = spec.result.get("details_per_class_scale", scale)
                        metrics["per_class_accuracy"] = {
                            str(index): _scale(value, detail_scale) for index, value in enumerate(arr.tolist())
                        }
                    if cm_key in payload:
                        metrics["confusion_matrix"] = np.asarray(payload[cm_key]).astype(int).tolist()
                    if support_key in payload:
                        support = np.asarray(payload[support_key]).ravel()
                        metrics["support"] = {
                            str(index): int(value) for index, value in enumerate(support.tolist())
                        }
            except Exception:
                pass
    return {
        "metrics": metrics,
        "result_file": str(result_file),
        "best_epoch": best_epoch,
        "raw": raw,
    }


def _find_glob(search_dir: Path, pattern: str) -> Path | None:
    candidates = [Path(p) for p in glob.glob(str(search_dir / pattern), recursive=True) if Path(p).is_file()]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _first_regex(text: str, pattern: str | None):
    if not pattern or not text:
        return None
    matches = list(re.finditer(pattern, text, re.IGNORECASE | re.MULTILINE))
    if not matches:
        return None
    match = matches[-1]
    value = match.group(1) if match.groups() else match.group(0)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_log_result(spec: AdapterSpec, log_text: str) -> dict:
    scale = spec.result.get("scale", "auto")
    metric_scales = spec.result.get("metric_scales") or {}
    regexes = spec.result.get("log_metrics", {})
    metrics = {}
    for key, pattern in regexes.items():
        if key not in {"oa", "aa", "kappa"}:
            continue
        value = _first_regex(log_text, pattern)
        if value is not None:
            metrics[key] = _scale(value, metric_scales.get(key, scale))
    best_epoch = _first_regex(log_text, spec.result.get("log_best_epoch_regex"))
    return {"metrics": metrics, "best_epoch": best_epoch}


def collect_artifacts(spec: AdapterSpec, search_dir: Path) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for item in spec.artifacts:
        pattern = item.get("glob")
        if not pattern:
            continue
        kind = item.get("kind", "other")
        for raw in glob.glob(str(search_dir / pattern), recursive=True):
            path = Path(raw)
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            found.append((path, kind))
    return found


HISTORY_PATTERNS = {
    "epoch": re.compile(r"\bepoch\s*[=: ]\s*(\d+)", re.IGNORECASE),
    "loss": re.compile(r"\bloss\s*[=: ]\s*([0-9.]+)", re.IGNORECASE),
    "oa": re.compile(r"\b(?:oa|overall[_ ]accuracy)\s*[=: ]\s*([0-9.]+)", re.IGNORECASE),
    "aa": re.compile(r"\baa\s*[=: ]\s*([0-9.]+)", re.IGNORECASE),
    "kappa": re.compile(r"\bkappa\s*[=: ]\s*([0-9.]+)", re.IGNORECASE),
}


def parse_history_line(line: str) -> dict | None:
    if "epoch" not in line.lower():
        return None
    row: dict[str, Any] = {}
    for key, pattern in HISTORY_PATTERNS.items():
        match = pattern.search(line)
        if match:
            row[key] = int(match.group(1)) if key == "epoch" else float(match.group(1))
    if "epoch" in row and any(k in row for k in ("loss", "oa", "aa", "kappa")):
        return row
    return None


_DOCTOR_IMPORT_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$"
)
_DOCTOR_SAFE_ENV_KEYS = frozenset(
    {"LANG", "LC_ALL", "LC_CTYPE", "TZ", "CUDA_VISIBLE_DEVICES"}
)


def _validated_doctor_imports(raw_imports: Any) -> tuple[list[str], str]:
    """Validate doctor.imports as dotted module identifiers only.

    Paths, relative components, shell metacharacters and arbitrary code are
    rejected before reaching the interpreter. Package-local modules are not
    on ``sys.path`` because the subprocess runs with ``-I`` from an isolated
    temporary working directory.
    """
    if isinstance(raw_imports, str):
        raw_imports = [raw_imports]
    imports: list[str] = []
    for item in raw_imports or []:
        name = str(item).strip()
        if not name or not _DOCTOR_IMPORT_RE.fullmatch(name):
            return [], f"doctor.imports 中存在非法模块名: {item!r}（只允许点分 Python 模块标识符）"
        if name not in imports:
            imports.append(name)
    return imports, ""


def _doctor_sandbox_env(python_executable: str, home: str) -> dict[str, str]:
    """Minimal environment for doctor imports: no platform secrets or user site."""
    import os as _os

    python_dir = ""
    candidate = Path(python_executable)
    if candidate.is_absolute():
        python_dir = str(candidate.parent)
    path_parts = [part for part in (python_dir, "/usr/local/bin", "/usr/bin", "/bin") if part]
    env = {
        "PATH": _os.pathsep.join(dict.fromkeys(path_parts)),
        "HOME": home,
        "TMPDIR": home,
        "TEMP": home,
        "TMP": home,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key in _DOCTOR_SAFE_ENV_KEYS:
        value = _os.environ.get(key)
        if value:
            env[key] = value
    return env


def doctor(spec: AdapterSpec, timeout: int = 20) -> dict:
    checks = []
    ok = True
    source_path = spec.resolved_source_path
    entry_path = source_path / spec.entry
    checks.append({"name": "entry", "ok": entry_path.is_file(), "detail": str(entry_path)})
    ok &= entry_path.is_file()
    effective_python = spec.effective_python
    python_path = Path(effective_python)
    python_ok = python_path.is_file() if python_path.is_absolute() else bool(shutil_which(effective_python))
    checks.append({"name": "python", "ok": python_ok, "detail": effective_python})
    ok &= python_ok
    raw_imports = spec.doctor.get("imports") or []
    if raw_imports and python_ok:
        imports, validation_error = _validated_doctor_imports(raw_imports)
        if validation_error:
            checks.append({"name": "imports", "ok": False, "detail": validation_error})
            ok = False
        else:
            code = "import " + ", ".join(imports)
            try:
                with tempfile.TemporaryDirectory(prefix="hsi-doctor-") as temp_home:
                    env = _doctor_sandbox_env(effective_python, temp_home)
                    result = subprocess.run(
                        [effective_python, "-I", "-c", code],
                        cwd=temp_home,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                    )
                import_ok = result.returncode == 0
                detail = (result.stderr or result.stdout).strip()[-800:]
            except Exception as exc:
                import_ok = False
                detail = str(exc)
            checks.append({"name": "imports", "ok": import_ok, "detail": detail})
            ok &= import_ok
    return {"ok": ok, "checks": checks, "status": "ready" if ok else "unavailable"}


def shutil_which(command: str) -> str | None:
    import shutil

    return shutil.which(command)


_DOCKER_DISALLOWED_FLAGS = frozenset(
    {
        "-v",
        "--volume",
        "--mount",
        "--volume-driver",
        "--network",
        "--net",
        "--ipc",
        "--pid",
        "--uts",
        "--userns",
        "--privileged",
        "--cap-add",
        "--cap-drop",
        "--security-opt",
        "--device",
        "--devices",
        "--device-cgroup-rule",
        "--read-only",
        "--tmpfs",
        "--sysctl",
        "--add-host",
        "--hostname",
        "-h",
        "--name",
        "--link",
        "--group-add",
        "--cgroup-parent",
        "--entrypoint",
        "-e",
        "--env",
        "--env-file",
        "--user",
        "-u",
        "--publish",
        "-p",
    }
)
_DOCKER_VALUE_FLAGS = frozenset(
    {
        "-v",
        "--volume",
        "--mount",
        "--volume-driver",
        "--network",
        "--net",
        "--ipc",
        "--pid",
        "--uts",
        "--userns",
        "--security-opt",
        "--device",
        "--devices",
        "--device-cgroup-rule",
        "--tmpfs",
        "--sysctl",
        "--add-host",
        "--hostname",
        "-h",
        "--name",
        "--link",
        "--group-add",
        "--cgroup-parent",
        "--entrypoint",
        "-e",
        "--env",
        "--env-file",
        "--user",
        "-u",
        "--publish",
        "-p",
    }
)


def _safe_docker_extra_args(extra_args: list[str] | None) -> list[str]:
    """Drop container-escape/override flags from adapter-supplied extra args.

    Adapter YAML can be imported from untrusted packages; isolation flags must
    not be overridable via ``docker_extra_args``.
    """
    cleaned: list[str] = []
    items = [str(item) for item in (extra_args or [])]
    index = 0
    while index < len(items):
        token = items[index]
        flag = token.split("=", 1)[0]
        if flag in _DOCKER_DISALLOWED_FLAGS:
            logger.warning("Ignoring unsafe docker_extra_args token: %s", flag)
            if flag in _DOCKER_VALUE_FLAGS and "=" not in token:
                index += 2
                continue
            index += 1
            continue
        cleaned.append(token)
        index += 1
    return cleaned


def build_docker_command(
    spec: AdapterSpec,
    host_command: list[str],
    *,
    image: str,
    docker_python: str,
    data_root: str,
    work_dir: Path,
    device: str,
    extra_args: list[str] | None = None,
) -> list[str]:
    import os as _os

    source_path = spec.resolved_source_path.resolve()
    work_path = Path(work_dir).resolve()
    mounts: dict[str, str] = {}

    def add_mount(path: Path, mode: str) -> None:
        text = str(path.resolve())
        if mode == "rw" or text not in mounts:
            mounts[text] = mode

    # Mount only the model source tree read-only, the materialized data root
    # read-only, explicit sandbox link inputs read-only, and the dedicated
    # per-run work/output directory read-write.
    add_mount(source_path, "ro")
    for link in spec.sandbox_links:
        link_path = (source_path / link).resolve()
        if link_path.exists():
            add_mount(link_path, "ro")
    if str(data_root or "").strip():
        add_mount(Path(data_root), "ro")
    add_mount(work_path, "rw")

    source = str(source_path)
    pythonpath = source
    command = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--ipc=private",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=2g",
        "--pids-limit",
        "512",
    ]
    if str(device).lower().startswith("cuda"):
        command.extend(["--gpus", "all"])
    command.extend(["--user", f"{_os.getuid()}:{_os.getgid()}"])
    for path, mode in mounts.items():
        suffix = ":ro" if mode == "ro" else ""
        command.extend(["-v", f"{path}:{path}{suffix}"])
    command.extend(["-w", str(work_path)])
    command.extend(["-e", f"HSI_DATA_ROOT={data_root}"])
    command.extend(["-e", f"PYTHONPATH={pythonpath}"])
    command.extend(["-e", "PYTHONNOUSERSITE=1"])
    command.extend(["-e", "MPLBACKEND=Agg"])
    command.extend(["-e", "HOME=/tmp"])
    cuda_visible = _os.environ.get("CUDA_VISIBLE_DEVICES", "")
    if cuda_visible:
        command.extend(["-e", f"CUDA_VISIBLE_DEVICES={cuda_visible}"])
    command.extend(_safe_docker_extra_args(extra_args))
    command.extend([image, docker_python or "/opt/env/bin/python"])
    command.extend(host_command[1:])
    return command
