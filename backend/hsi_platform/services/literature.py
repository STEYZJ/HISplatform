from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from ..config import get_settings

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
MODEL_CATALOG_PATH = DATA_DIR / "model_literature.json"
DATASET_CATALOG_PATH = DATA_DIR / "dataset_literature.json"


def _read_catalog(path: Path) -> dict[str, list[dict]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache
def _model_catalog() -> dict[str, list[dict]]:
    return _read_catalog(MODEL_CATALOG_PATH)


@lru_cache
def _dataset_catalog() -> dict[str, list[dict]]:
    return _read_catalog(DATASET_CATALOG_PATH)


@lru_cache
def pdf_catalog() -> dict[str, dict]:
    """Map PDF filename -> catalog entry, used to seed the paper library."""
    result: dict[str, dict] = {}
    for catalog in (_model_catalog(), _dataset_catalog()):
        for entries in catalog.values():
            for entry in entries:
                pdf = entry.get("pdf")
                if pdf and pdf not in result:
                    result[pdf] = entry
    return result


def _hydrate(entries: list[dict]) -> list[dict]:
    literature_dir = get_settings().data_dir / "literature"
    result = []
    for entry in entries:
        item = dict(entry)
        pdf = item.get("pdf")
        if pdf and (literature_dir / pdf).is_file():
            item["pdf_url"] = f"/literature/{quote(pdf)}"
        else:
            item.pop("pdf", None)
        result.append(item)
    return result


def model_literature(slug: str) -> list[dict]:
    return _hydrate(_model_catalog().get(slug, []))


def dataset_literature(slug: str) -> list[dict]:
    return _hydrate(_dataset_catalog().get(slug, []))
