from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from ..config import get_settings

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "model_literature.json"


@lru_cache
def _catalog() -> dict[str, list[dict]]:
    if not CATALOG_PATH.is_file():
        return {}
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def model_literature(slug: str) -> list[dict]:
    entries = _catalog().get(slug, [])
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
