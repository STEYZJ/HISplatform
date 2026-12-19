from __future__ import annotations

import io
import json

import joblib
import numpy as np
import torch
from fastapi.testclient import TestClient
from scipy.io import loadmat, savemat
from sklearn.svm import SVC
from sqlalchemy import select

from hsi_platform.db import get_session_factory
from hsi_platform.models import Artifact, Checkpoint, ModelRegistry, Run
from hsi_platform.runner import execute_run
from hsi_platform.services.dataset_ingest import ingest_dataset_dir
from hsi_platform.services.files import put_bytes_as_file, put_path_as_file
from hsi_platform.services.model_registry import sync_all_models
from hsi_platform.services.object_store import get_object_store
from hsi_platform.services.records import set_run_params, set_run_tags
from hsi_platform.services.splits import create_split_record


def _summary_json(session, run_id):
    from hsi_platform.models import Run as RunModel

    run = session.get(RunModel, run_id)
    artifact = session.scalar(
        select(Artifact).where(Artifact.run_id == run_id, Artifact.kind == "summary")
    )
    store = get_object_store()
    return json.loads(store.read_bytes(artifact.file.object_key).decode("utf-8"))


def _make_alt_version(session, synthetic_dataset, tmp_root, *, classes=3):
    cube = loadmat(synthetic_dataset / "toy_cube.mat")["toy"]
    gt = loadmat(synthetic_dataset / "toy_gt.mat")["toy_gt"].copy()
    gt[gt > classes] = classes
    alt_root = tmp_root / f"Toy{classes}"
    alt_root.mkdir(parents=True)
    savemat(alt_root / "alt_cube.mat", {"cube": cube})
    savemat(alt_root / "alt_gt.mat", {"gt": gt})
    version = ingest_dataset_dir(session, alt_root, slug=f"Toy{classes}", name=f"Toy{classes}")
    assert version.classes == classes
    return version


def _create_completed_train_run(
    session,
    *,
    model_id: int,
    version_id: int,
    split_id: int | None = None,
    seed: int = 7,
    training_params: dict | None = None,
    model_params: dict | None = None,
    status: str = "completed",
):
    run = Run(
        name="prepared train",
        kind="train",
        dataset_version_id=version_id,
        split_id=split_id,
        model_id=model_id,
        seed=seed,
        device="cpu",
        status=status,
    )
    session.add(run)
    session.flush()
    if model_params:
        set_run_params(session, run, "model", model_params)
    if training_params:
        set_run_params(session, run, "training", training_params)
    return run


def _store_checkpoint(session, run_id: int, payload_bytes: bytes, filename: str, *, epoch=1, is_best=True):
    record = put_bytes_as_file(
        session,
        f"runs/{run_id}/checkpoints/{filename}",
        payload_bytes,
        filename=filename,
    )
    checkpoint = Checkpoint(run_id=run_id, file_id=record.id, epoch=epoch, is_best=is_best)
    session.add(checkpoint)
    session.flush()
    return checkpoint


def test_svm_inference_end_to_end(isolated_platform, synthetic_dataset):
    session = get_session_factory()()
    sync_all_models(session)
    svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
    assert svm is not None
    assert svm.capabilities.get("inference") is True
    assert svm.capabilities.get("sklearn") is True
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    assert version.classes == 4
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    session.commit()
    assert split.test_count > 0

    run = Run(
        name="svm train",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        model_id=svm.id,
        seed=7,
        device="cpu",
        status="queued",
    )
    session.add(run)
    session.flush()
    set_run_params(
        session,
        run,
        "model",
        {"C": 10.0, "gamma": "scale", "kernel": "rbf", "class_weight": "balanced"},
    )
    set_run_params(session, run, "training", {"pca_components": 4, "map_after_train": True})
    session.commit()
    train_id = run.id
    version_id = version.id
    session.close()

    assert execute_run(train_id) == 0
    session = get_session_factory()()
    train_run = session.get(Run, train_id)
    assert train_run.status == "completed", train_run.error
    assert train_run.metrics.get("oa") is not None
    checkpoint = session.scalar(
        select(Checkpoint).where(Checkpoint.run_id == train_id, Checkpoint.is_best.is_(True))
    )
    assert checkpoint is not None
    checkpoint_id = checkpoint.id
    from hsi_platform.models import FileRecord

    file_record = session.get(FileRecord, checkpoint.file_id)
    store = get_object_store()
    payload = joblib.load(io.BytesIO(store.read_bytes(file_record.object_key)))
    assert payload["source"] == "platform-native"
    assert payload["preprocessing"]["fit_on"] == "train_split_labeled_pixels"
    assert payload["preprocessing"]["bands_in"] == 20
    assert payload["preprocessing"]["bands_out"] == 4
    assert payload["preprocessing"]["pca"]["n_components"] == 4
    assert len(payload["preprocessing"]["pca"]["components"]) == 4
    assert payload["class_ids"] == [1, 2, 3, 4]
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        detail = client.get(f"/api/runs/{train_id}")
        assert detail.status_code == 200, detail.text
        model_payload = detail.json()["model"]
        assert model_payload["capabilities"]["inference"] is True
        assert model_payload["capabilities"]["sklearn"] is True
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={"checkpoint_id": checkpoint_id, "dataset_version_id": version_id, "device": "cpu"},
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
        assert response.json()["kind"] == "inference"

        response_full = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": version_id,
                "split_id": split.id,
                "device": "cpu",
                "labeled_only": False,
            },
        )
        assert response_full.status_code == 200, response_full.text
        full_inference_id = response_full.json()["id"]

    assert execute_run(inference_id) == 0
    session = get_session_factory()()
    inference_run = session.get(Run, inference_id)
    assert inference_run.status == "completed", inference_run.error
    # No split_id: full-scene map only; standard test metrics are omitted.
    assert inference_run.metrics == {}
    artifacts = session.scalars(select(Artifact).where(Artifact.run_id == inference_id)).all()
    kinds = {artifact.kind for artifact in artifacts}
    assert {"classification_map", "classification_labels", "summary"} <= kinds
    assert "metrics_json" not in kinds
    summary = inference_run.summary
    assert summary["model_kind"] == "inference"
    assert summary["metrics_source"] == "inference"
    assert summary["selection_mode"] == "inference"

    store = get_object_store()
    label_artifact = next(item for item in artifacts if item.kind == "classification_labels")
    labels = np.load(io.BytesIO(store.read_bytes(label_artifact.file.object_key)))
    assert labels.shape == (24, 24)
    assert labels.dtype.kind in "iu"
    positive = labels[labels > 0]
    assert positive.size > 0
    assert int(positive.min()) >= 1
    assert int(positive.max()) <= 4

    summary_artifact = next(item for item in artifacts if item.kind == "summary")
    summary_json = json.loads(store.read_bytes(summary_artifact.file.object_key).decode("utf-8"))
    assert summary_json["inference"] is True
    assert summary_json["model_kind"] == "sklearn"
    assert summary_json["checkpoint_id"] == checkpoint_id
    assert summary_json["pca_components"] == 4
    assert summary_json["pixels"] > 0
    assert summary_json["labeled_only"] is True
    assert summary_json["pixels"] == 128
    assert summary_json["evaluation_scope"] == "full_scene"
    assert summary_json["metrics"] == {}
    assert summary_json["full_scene_metrics"]["oa"] is not None
    assert summary_json["preprocessing"]["source"] == "checkpoint"

    assert execute_run(full_inference_id) == 0
    full_run = session.get(Run, full_inference_id)
    assert full_run.status == "completed", full_run.error
    assert full_run.metrics.get("oa") is not None
    full_summary = _summary_json(session, full_inference_id)
    assert full_summary["labeled_only"] is False
    assert full_summary["pixels"] == 24 * 24
    assert full_summary["evaluation_scope"] == "test_split"
    assert full_summary["split_id"] == split.id
    assert full_summary["metrics"]["oa"] is not None
    full_kinds = {
        artifact.kind
        for artifact in session.scalars(
            select(Artifact).where(Artifact.run_id == full_inference_id)
        ).all()
    }
    assert "metrics_json" in full_kinds
    full_label_artifact = session.scalar(
        select(Artifact).where(
            Artifact.run_id == full_inference_id, Artifact.kind == "classification_labels"
        )
    )
    full_labels = np.load(io.BytesIO(store.read_bytes(full_label_artifact.file.object_key)))
    assert int(np.count_nonzero(full_labels > 0)) == 24 * 24
    session.close()


def test_legacy_svc_checkpoint_fallback_and_retry(isolated_platform, synthetic_dataset):
    session = get_session_factory()()
    sync_all_models(session)
    svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    run = _create_completed_train_run(
        session,
        model_id=svm.id,
        version_id=version.id,
        split_id=split.id,
        training_params={"pca_components": 4, "map_after_train": True},
        model_params={"C": 10.0, "gamma": "scale", "kernel": "rbf", "class_weight": "balanced"},
        status="queued",
    )
    train_id = run.id
    version_id = version.id
    session.commit()
    session.close()
    assert execute_run(train_id) == 0

    session = get_session_factory()()
    train_run = session.get(Run, train_id)
    assert train_run.status == "completed", train_run.error
    checkpoint = session.scalar(
        select(Checkpoint).where(Checkpoint.run_id == train_id, Checkpoint.is_best.is_(True))
    )
    assert checkpoint is not None
    from hsi_platform.models import FileRecord

    original = session.get(FileRecord, checkpoint.file_id)
    store = get_object_store()
    payload = joblib.load(io.BytesIO(store.read_bytes(original.object_key)))
    raw_model = payload["model"]
    legacy_path = isolated_platform / "legacy_svc.joblib"
    joblib.dump(raw_model, legacy_path)
    legacy_record = put_path_as_file(
        session,
        f"runs/{train_id}/checkpoints/legacy_svc.joblib",
        legacy_path,
        filename="legacy_svc.joblib",
        store=store,
    )
    legacy_checkpoint = Checkpoint(
        run_id=train_id, file_id=legacy_record.id, epoch=2, is_best=False
    )
    session.add(legacy_checkpoint)
    session.flush()
    legacy_checkpoint_id = legacy_checkpoint.id
    session.commit()
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": legacy_checkpoint_id,
                "dataset_version_id": version_id,
                "device": "cpu",
            },
        )
        assert response.status_code == 200, response.text
        legacy_inference_id = response.json()["id"]
    assert execute_run(legacy_inference_id) == 0
    session = get_session_factory()()
    legacy_run = session.get(Run, legacy_inference_id)
    assert legacy_run.status == "completed", legacy_run.error
    legacy_summary = _summary_json(session, legacy_inference_id)
    assert legacy_summary["checkpoint_format"] == "legacy_svc"
    assert legacy_summary["pca_components"] == 4
    assert legacy_summary["pca_components_source"] == "training_config"
    assert legacy_summary["preprocessing"]["source"] == "legacy_refit"
    assert legacy_summary["evaluation_scope"] == "full_scene"
    assert "legacy_warning" in legacy_summary

    # Simulate a legacy inference run with no training config copied, then retry
    # it: the fallback must walk via checkpoint.run_id to the training run.
    set_run_params(session, legacy_run, "training", {})
    session.commit()
    session.close()

    with TestClient(app) as client:
        retried = client.post(f"/api/runs/{legacy_inference_id}/retry")
        assert retried.status_code == 200, retried.text
        retry_id = retried.json()["id"]
    assert execute_run(retry_id) == 0
    session = get_session_factory()()
    retry_run = session.get(Run, retry_id)
    assert retry_run.status == "completed", retry_run.error
    retry_summary = _summary_json(session, retry_id)
    assert retry_summary["pca_components"] == 4
    assert retry_summary["pca_components_source"] == "training_config"

    # If the training run has no PCA config either, refuse instead of silently
    # defaulting legacy checkpoints to pca_components=0.
    train_run = session.get(Run, train_id)
    set_run_params(session, train_run, "training", {"map_after_train": True})
    session.commit()
    session.close()
    with TestClient(app) as client:
        missing = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": legacy_checkpoint_id,
                "dataset_version_id": version_id,
                "device": "cpu",
            },
        )
        assert missing.status_code == 200, missing.text
        missing_id = missing.json()["id"]
    assert execute_run(missing_id) == 1
    session = get_session_factory()()
    failed = session.get(Run, missing_id)
    assert failed.status == "failed"
    assert "pca_components" in failed.error
    assert "缺少" in failed.error
    session.close()


def test_sklearn_inference_rejects_num_classes_mismatch(isolated_platform, synthetic_dataset):
    session = get_session_factory()()
    sync_all_models(session)
    svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    alt_version = _make_alt_version(session, synthetic_dataset, synthetic_dataset.parent, classes=3)
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    rng = np.random.default_rng(0)
    features = rng.normal(size=(40, 20)).astype(np.float32)
    labels = np.tile(np.arange(4), 10)
    model = SVC(C=1.0, kernel="rbf", gamma="scale").fit(features, labels)
    buffer = io.BytesIO()
    joblib.dump(
        {
            "model": model,
            "model_kind": "sklearn",
            "model_slug": "svm",
            "bands": 20,
            "num_classes": 4,
            "pca_components": 0,
            "seed": 7,
            "params": {},
        },
        buffer,
    )
    train = _create_completed_train_run(
        session,
        model_id=svm.id,
        version_id=version.id,
        split_id=split.id,
        training_params={"pca_components": 0},
    )
    checkpoint = _store_checkpoint(
        session, train.id, buffer.getvalue(), "best.joblib", epoch=1, is_best=True
    )
    session.commit()
    train_id = train.id
    checkpoint_id = checkpoint.id
    alt_version_id = alt_version.id
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        wrong_split = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": alt_version_id,
                "split_id": split.id,
                "device": "cpu",
            },
        )
        assert wrong_split.status_code == 400, wrong_split.text
        assert "Split" in wrong_split.json()["detail"]
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": alt_version_id,
                "device": "cpu",
            },
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
    assert execute_run(inference_id) == 1
    session = get_session_factory()()
    run = session.get(Run, inference_id)
    assert run.status == "failed"
    assert "num_classes" in run.error
    assert "不一致" in run.error
    session.close()


def test_torch_inference_rejects_num_classes_mismatch(isolated_platform, synthetic_dataset):
    from hsi_platform.training.native_models import build_native_model

    session = get_session_factory()()
    sync_all_models(session)
    mlp = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
    assert mlp is not None and mlp.capabilities.get("inference") is True
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    train = _create_completed_train_run(session, model_id=mlp.id, version_id=version.id)
    state = build_native_model("mlp", 20, 3, {}).state_dict()
    buffer = io.BytesIO()
    torch.save(
        {
            "model_slug": "mlp",
            "bands": 20,
            "num_classes": 3,
            "params": {},
            "patch_size": 1,
            "pca_components": 0,
            "model_state": state,
        },
        buffer,
    )
    checkpoint = _store_checkpoint(
        session, train.id, buffer.getvalue(), "best.pt", epoch=1, is_best=True
    )
    session.commit()
    train_id = train.id
    checkpoint_id = checkpoint.id
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={"checkpoint_id": checkpoint_id, "device": "cpu"},
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
    assert execute_run(inference_id) == 1
    session = get_session_factory()()
    run = session.get(Run, inference_id)
    assert run.status == "failed"
    assert "num_classes" in run.error
    assert "不一致" in run.error
    session.close()


def test_sklearn_inference_rejects_imported_bundle_checkpoint(
    isolated_platform, synthetic_dataset
):
    session = get_session_factory()()
    sync_all_models(session)
    svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    run = Run(
        name="imported svm train",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        model_id=svm.id,
        seed=7,
        device="cpu",
        status="completed",
    )
    session.add(run)
    session.flush()
    set_run_tags(session, run, ["imported-bundle"])
    buffer = io.BytesIO()
    joblib.dump({"model": SVC(), "num_classes": 4, "source": "external"}, buffer)
    record = put_bytes_as_file(
        session,
        f"runs/{run.id}/checkpoints/imported.joblib",
        buffer.getvalue(),
        filename="best.joblib",
    )
    checkpoint = Checkpoint(run_id=run.id, file_id=record.id, epoch=1, is_best=True)
    session.add(checkpoint)
    session.flush()
    train_id = run.id
    checkpoint_id = checkpoint.id
    version_id = version.id
    session.commit()
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": version_id,
                "device": "cpu",
            },
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
    assert execute_run(inference_id) == 1
    session = get_session_factory()()
    failed = session.get(Run, inference_id)
    assert failed.status == "failed"
    assert "拒绝加载" in failed.error
    assert "imported-bundle" in failed.error
    session.close()
