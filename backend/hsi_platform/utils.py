from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str, fallback: str = "item") -> str:
    value = (value or "").strip().lower()
    value = value.replace("_", "-").replace(".", "-")
    value = SLUG_RE.sub("-", value).strip("-")
    return value or fallback


def sha256_file(path: Path | str, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def guess_content_type(filename: str) -> str:
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if hasattr(value, "tolist"):
        try:
            return value.tolist()
        except Exception:
            pass
    return str(value)


def read_json(path: Path | str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path | str, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(json_safe(payload), handle, ensure_ascii=False, indent=2)
    tmp.replace(path)


def append_jsonl(path: Path | str, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(json_safe(payload), ensure_ascii=False) + "\n")


def human_size(num_bytes: int | float | None) -> str:
    value = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def safe_rmtree(path: Path | str) -> None:
    path = Path(path)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def ensure_within(root: Path, candidate: Path) -> Path:
    root = root.resolve()
    candidate = candidate.resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError(f"Path escapes root: {candidate}")
    return candidate


def flatten_dict(value: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in value.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(item, dict):
            out.update(flatten_dict(item, name))
        else:
            out[name] = item
    return out


def diff_dicts(left: dict, right: dict) -> list[dict[str, Any]]:
    left_flat = flatten_dict(left or {})
    right_flat = flatten_dict(right or {})
    keys = sorted(set(left_flat) | set(right_flat))
    rows: list[dict[str, Any]] = []
    for key in keys:
        a = left_flat.get(key)
        b = right_flat.get(key)
        if a != b:
            rows.append({"key": key, "left": json_safe(a), "right": json_safe(b)})
    return rows


def normalize_metric_scale(value: float | None, scale: float | str | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if scale in (None, "", "auto"):
        return number
    try:
        factor = float(scale)
    except (TypeError, ValueError):
        return number
    if factor == 0:
        return number
    return number * 100.0 / factor


def dedupe_preserve(items: Iterable[Any]) -> list[Any]:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def env_with_path(extra_paths: Iterable[Path | str], base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base or os.environ)
    existing = env.get("PYTHONPATH", "")
    parts = [str(p) for p in extra_paths if p] + ([existing] if existing else [])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


_CJK_RE = re.compile(r"[\u3400-\u9fff]")

_MOJIBAKE_REPLACEMENTS = {
    "ΓÇÉ": "‐", "ΓÇô": "–", "ΓÇö": "—", "ΓÇÖ": "’", "ΓÇÿ": "‘",
    "ΓÇ£": "“", "ΓÇ¥": "”", "â€“": "–", "â€”": "—", "â€™": "’",
    "â€œ": "“", "â€\x9d": "”", "â€˜": "‘", "Ã©": "é", "Ã¨": "è",
    "Ã ": "à", "Ã§": "ç", "Ã¼": "ü", "Ã¶": "ö", "Ã¤": "ä",
}


def _cjk_count(value: str) -> int:
    return len(_CJK_RE.findall(value or ""))


def repair_filename_encoding(value: str) -> str:
    """Undo CP437/latin-1 decoding of UTF-8 or GBK archive/file names.

    ZIP members without the UTF-8 flag are decoded as CP437 by Python, which
    turns Chinese names into strings like ``∩╝êµÿÄσ«í``. Only accept a repair
    that decodes as UTF-8 and yields CJK characters.
    """
    text = str(value or "")
    for broken, fixed in _MOJIBAKE_REPLACEMENTS.items():
        text = text.replace(broken, fixed)
    if text.startswith("._") and text.lower().endswith(".pdf"):
        text = text[2:]
    if not text or _cjk_count(text) > 0:
        return text
    for source in ("cp437", "latin-1"):
        try:
            raw = text.encode(source)
        except UnicodeEncodeError:
            continue
        try:
            candidate = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if _cjk_count(candidate) > 0:
            return candidate
    return text
