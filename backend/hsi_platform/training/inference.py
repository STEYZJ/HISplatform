from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
from sqlalchemy.orm import Session

from ..models import Artifact, Checkpoint, DatasetVersion, FileRecord, ModelRegistry, Run, utcnow
from ..services.datasets import load_cube_gt
from ..services.files import put_path_as_file
from ..services.object_store import ObjectStore
from ..services.preview import classification_map_png
from ..services.records import save_final_metrics, set_run_summary
from ..utils import write_json
from .metrics import classification_metrics
from .native_models import build_native_model
from .pipeline import prepare_cube, predict_full_scene
from .trainer import resolve_device


def _upload(session: Session, run: Run, store: ObjectStore, path: Path, kind: str) -> None:
    key = f"runs/{run.id}/{kind}/{path.name}"
    record = put_path_as_file(session, key, path, filename=path.name, store=store)
    session.add(Artifact(run_id=run.id, file_id=record.id, kind=kind, name=path.name))
    session.flush()


def run_inference(session: Session, run: Run, store: ObjectStore, work_dir: Path) -> dict:
    model_record = session.get(ModelRegistry, run.model_id)
    version = session.get(DatasetVersion, run.dataset_version_id)
    checkpoint = session.get(Checkpoint, run.checkpoint_id) if run.checkpoint_id else None
    if model_record is None or version is None:
        raise ValueError("Inference run is missing model or dataset version")
    if model_record.source_type != "native":
        raise ValueError("Inference is only implemented for native models")
    if checkpoint is None:
        raise ValueError("Inference run is missing a checkpoint")
    record = session.get(FileRecord, checkpoint.file_id)
    if record is None:
        raise ValueError("Checkpoint file record is missing")
    local_ckpt = work_dir / "checkpoint.pt"
    store.download_to(record.object_key, local_ckpt)
    payload = torch.load(local_ckpt, map_location="cpu")
    cube, gt, _ = load_cube_gt(session, version, store)
    pca_components = int(payload.get("pca_components", 0))
    prepared = prepare_cube(cube, pca_components, seed=run.seed)
    bands = int(payload.get("bands", prepared.shape[2]))
    if bands != prepared.shape[2]:
        raise ValueError(f"Checkpoint expects {bands} bands but prepared cube has {prepared.shape[2]}")
    num_classes = int(payload.get("num_classes", version.classes))
    params = payload.get("params", {})
    patch_size = int(payload.get("patch_size", 13))
    model = build_native_model(str(payload.get("model_slug", model_record.slug)), bands, num_classes, params)
    state = payload.get("model_state")
    if state is None:
        raise ValueError("Checkpoint does not contain model_state")
    model.load_state_dict(state)
    device = resolve_device(run.device)
    model.to(device)
    model.eval()
    labels, positions = predict_full_scene(
        model,
        prepared,
        gt=gt,
        patch_size=patch_size,
        input_type=model_record.capabilities.get("input_type", "patch2d"),
        batch_size=int((run.params or {}).get("inference_batch_size", 2048)),
        device=device,
        labeled_only=bool((run.config or {}).get("labeled_only", True)),
    )
    np.save(work_dir / "classification_labels.npy", labels)
    (work_dir / "classification_map.png").write_bytes(classification_map_png(labels))
    summary = {
        "metrics": {},
        "inference": True,
        "checkpoint_id": checkpoint.id,
        "dataset_version_id": version.id,
        "pixels": int(len(positions)),
        "patch_size": patch_size,
        "pca_components": pca_components,
    }
    if gt is not None and len(positions):
        truth = gt[positions[:, 0], positions[:, 1]].astype(np.int64) - 1
        pred = labels[positions[:, 0], positions[:, 1]].astype(np.int64) - 1
        valid = truth >= 0
        if valid.any():
            metrics = classification_metrics(truth[valid], pred[valid], list(range(num_classes)))
            summary["metrics"] = metrics
            save_final_metrics(session, run, 1, "test", metrics)
            write_json(work_dir / "summary_metrics.json", metrics)
    write_json(work_dir / "summary.json", summary)
    _upload(session, run, store, work_dir / "classification_map.png", "classification_map")
    _upload(session, run, store, work_dir / "classification_labels.npy", "classification_labels")
    _upload(session, run, store, work_dir / "summary.json", "summary")
    if (work_dir / "summary_metrics.json").is_file():
        _upload(session, run, store, work_dir / "summary_metrics.json", "metrics_json")
    set_run_summary(
        session,
        run,
        epochs_ran=1,
        selection_mode="inference",
        val_is_train=False,
        model_kind="inference",
        metrics_source="inference",
        result_file=f"runs/{run.id}/summary/summary.json",
    )
    run.best_epoch = 1
    run.updated_at = utcnow()
    session.flush()
    print(f"inference complete: {len(positions)} pixels", flush=True)
    return summary
