from __future__ import annotations

import io
import json
import sys
import zipfile

import yaml
from fastapi.testclient import TestClient


def test_import_model_package(isolated_platform):
    adapter = {
        "slug": "imported_demo",
        "name": "Imported Demo",
        "family": "Test",
        "base_model": "Imported Base",
        "variant_label": "第一次复现",
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "dataset_flag": "--dataset",
        "output_flag": "--output-root",
        "param_schema": [],
        "defaults": {},
        "result": {"glob": "**/summary.json", "metrics": {"oa": "OA"}, "scale": 100},
        "artifacts": [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("adapter.yaml", yaml.safe_dump(adapter, allow_unicode=True))
        archive.writestr("train.py", "print('demo')\n")
    buffer.seek(0)

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/models/import-package",
            files={"file": ("demo.zip", buffer.getvalue(), "application/zip")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["slug"] == "imported-demo"
        assert payload["source_type"] == "external"
        assert payload["code_availability"] == "reproduction"
        assert payload["base_model"] == "Imported Base"
        assert payload["variant_label"] == "第一次复现"
        models = client.get("/api/models").json()
        assert any(item["slug"] == "imported-demo" for item in models)


def test_import_package_synthesizes_manifest(isolated_platform):
    """A package without adapter.yaml gets an OCRA draft instead of a 422."""
    source = """
import argparse
parser = argparse.ArgumentParser()
parser.add_argument("--dataset", default="PaviaU")
parser.add_argument("--epochs", type=int, default=100)
parser.add_argument("--output-root", default="outputs")
print("OA: 91.2")
"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("train.py", source)
        archive.writestr("README.md", "Train on PaviaU. Reports OA, AA and Kappa.")
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/models/import-package",
            files={"file": ("demo.zip", buffer.getvalue(), "application/zip")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["slug"] == "demo"
        assert payload["adaptation"]["confidence"] > 0
        assert payload["adaptation"]["needs_review"] is True
        adapter_path = isolated_platform / "adapters" / "imported_demo.yaml"
        assert adapter_path.is_file()
        adapter = yaml.safe_load(adapter_path.read_text(encoding="utf-8"))
        assert adapter["entry"] == "train.py"
        assert adapter["dataset_flag"] == "--dataset"
        assert adapter["meta"]["adapted_by"] == "ocra"
