from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml
from sqlalchemy import select

from hsi_platform.db import get_session_factory
from hsi_platform.models import Checkpoint, ModelRegistry, Run
from hsi_platform.runner import execute_run
from hsi_platform.services.dataset_ingest import ingest_dataset_dir
from hsi_platform.services.model_registry import sync_all_models
from hsi_platform.services.records import set_run_params
from hsi_platform.services.splits import create_split_record


def test_fake_external_adapter_end_to_end(isolated_platform, synthetic_dataset):
    repo = isolated_platform / "repos" / "fake"
    repo.mkdir(parents=True)
    (repo / "train.py").write_text(
        """
import argparse, json, os, sys
parser = argparse.ArgumentParser()
parser.add_argument('--dataset')
parser.add_argument('--output-root')
parser.add_argument('--epochs', type=int, default=1)
args, _ = parser.parse_known_args()
os.makedirs(args.output_root, exist_ok=True)
with open(os.path.join(args.output_root, 'summary.json'), 'w') as handle:
    json.dump({'OA': 91.2, 'AA': 88.4, 'Kappa': 86.1, 'best_epoch': 1}, handle)
with open(os.path.join(args.output_root, 'best.pt'), 'wb') as handle:
    handle.write(b'fake-checkpoint')
with open(os.path.join(args.output_root, 'prediction_color.png'), 'wb') as handle:
    handle.write(b'\\x89PNG\\r\\n\\x1a\\n')
print('epoch=1 oa=91.2 aa=88.4 kappa=86.1', flush=True)
""",
        encoding="utf-8",
    )
    adapter = {
        "slug": "fake_adapter",
        "name": "Fake Adapter",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "dataset_flag": "--dataset",
        "output_flag": "--output-root",
        "param_schema": [{"key": "epochs", "label": "Epochs", "type": "int", "default": 1, "cli": "--epochs"}],
        "defaults": {"epochs": 1},
        "result": {
            "glob": "**/summary.json",
            "metrics": {"oa": "OA", "aa": "AA", "kappa": "Kappa"},
            "scale": 100,
            "best_epoch": "best_epoch",
        },
        "artifacts": [
            {"glob": "**/best.pt", "kind": "checkpoint"},
            {"glob": "**/prediction_color.png", "kind": "classification_map"},
        ],
        "doctor": {"imports": ["json"]},
        "capabilities": {"per_epoch_metrics": False, "classification_map": True, "checkpoints": True},
    }
    (isolated_platform / "adapters" / "fake.yaml").write_text(
        yaml.safe_dump(adapter, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    session = get_session_factory()()
    sync_all_models(session)
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session, version, {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1}
    )
    model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "fake_adapter"))
    assert model is not None
    run = Run(
        name="fake external",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        model_id=model.id,
        seed=42,
        device="cpu",
        status="queued",
    )
    session.add(run)
    session.flush()
    set_run_params(session, run, "model", {"epochs": 1})
    session.commit()
    run_id = run.id
    session.close()

    assert execute_run(run_id) == 0

    session = get_session_factory()()
    run = session.get(Run, run_id)
    assert run.status == "completed"
    assert run.metrics["oa"] == 91.2
    assert run.metrics["aa"] == 88.4
    assert run.metrics["kappa"] == 86.1
    checkpoints = session.scalars(select(Checkpoint).where(Checkpoint.run_id == run_id)).all()
    assert checkpoints
    session.close()
