from __future__ import annotations

import io
import json

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from sqlalchemy import select

from hsi_platform.api.serializers import run_summary
from hsi_platform.db import get_session_factory
from hsi_platform.models import Artifact, Checkpoint, ModelAsset, ModelRegistry, Run
from hsi_platform.runner import execute_run
from hsi_platform.services.dataset_ingest import ingest_dataset_dir
from hsi_platform.services.model_registry import sync_all_models
from hsi_platform.services.records import set_run_params
from hsi_platform.services.splits import create_split_record


def _prepare(isolated_platform, synthetic_dataset):
    session = get_session_factory()()
    sync_all_models(session)
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    session.commit()
    return session, version


def test_ingest_split_and_native_training(isolated_platform, synthetic_dataset):
    session, version = _prepare(isolated_platform, synthetic_dataset)
    assert version.classes == 4
    assert version.shape == [24, 24, 20]
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    session.commit()
    assert split.train_count > 0
    model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
    run = Run(
        name="test mlp",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        model_id=model.id,
        seed=7,
        device="cpu",
        status="queued",
    )
    session.add(run)
    session.flush()
    set_run_params(session, run, "model", {"hidden_dim": 16, "layers": 1, "dropout": 0.1})
    set_run_params(
        session,
        run,
        "training",
        {"epochs": 2, "batch_size": 16, "lr": 0.01, "patch_size": 13, "map_after_train": True, "test_every": 1},
    )
    session.commit()
    run_id = run.id
    session.close()

    assert execute_run(run_id) == 0

    session = get_session_factory()()
    run = session.get(Run, run_id)
    assert run.status == "completed"
    assert run.metrics["oa"] is not None
    assert run.best_epoch is not None
    artifacts = session.scalars(select(Artifact).where(Artifact.run_id == run_id)).all()
    kinds = {artifact.kind for artifact in artifacts}
    assert "classification_map" in kinds
    assert "history" in kinds
    checkpoints = session.scalars(select(Checkpoint).where(Checkpoint.run_id == run_id)).all()
    assert checkpoints
    assert any(cp.is_best for cp in checkpoints)
    best_cp = next(cp for cp in checkpoints if cp.is_best)
    from hsi_platform.models import FileRecord, Split
    from hsi_platform.services.datasets import load_cube_gt
    from hsi_platform.services.object_store import get_object_store
    from hsi_platform.services.splits import load_split_record

    record = session.get(FileRecord, best_cp.file_id)
    payload = torch.load(
        io.BytesIO(get_object_store().read_bytes(record.object_key)),
        map_location="cpu",
        weights_only=True,
    )
    assert payload["source"] == "platform-native"
    assert payload["preprocessing"]["fit_on"] == "train_split_labeled_pixels"
    assert payload["preprocessing"]["bands_in"] == 20
    assert payload["preprocessing"]["bands_out"] == 20
    version_record = session.get(
        __import__("hsi_platform.models", fromlist=["DatasetVersion"]).DatasetVersion,
        version.id,
    )
    split_record = session.get(Split, split.id)
    split_data = load_split_record(session, split_record)
    cube, _, _ = load_cube_gt(session, version_record)
    train_pixels = cube[split_data.train_coords[:, 0], split_data.train_coords[:, 1]]
    assert np.allclose(payload["preprocessing"]["minmax"]["mins"], np.nanmin(train_pixels, axis=0))
    assert np.allclose(payload["preprocessing"]["minmax"]["maxs"], np.nanmax(train_pixels, axis=0))
    # Legacy torch checkpoint without an embedded transform falls back with a warning.
    from hsi_platform.services.files import put_bytes_as_file

    legacy_payload = {
        key: value
        for key, value in payload.items()
        if key
        not in {
            "preprocessing",
            "preprocessing_version",
            "preprocessing_fit",
            "bands_in",
            "source",
            "class_ids",
        }
    }
    legacy_buffer = io.BytesIO()
    torch.save(legacy_payload, legacy_buffer)
    legacy_record = put_bytes_as_file(
        session,
        f"runs/{run_id}/checkpoints/legacy.pt",
        legacy_buffer.getvalue(),
        filename="legacy.pt",
    )
    legacy_cp = Checkpoint(run_id=run_id, file_id=legacy_record.id, epoch=99, is_best=False)
    session.add(legacy_cp)
    session.flush()
    legacy_cp_id = legacy_cp.id
    session.commit()
    asset = session.scalar(select(ModelAsset).where(ModelAsset.run_id == run_id))
    assert asset is not None
    assert asset.checkpoint_id is not None
    payload = run_summary(session, run, detail=True)
    assert payload["metrics"]["oa"] is not None
    assert len(payload["metrics_series"]["test"]) == 1
    from hsi_platform.main import create_app as create_app_for_asset
    from fastapi.testclient import TestClient as AssetClient

    client = AssetClient(create_app_for_asset(start_scheduler=False))
    with client:
        legacy_inference = client.post(
            f"/api/runs/{run_id}/inference",
            json={
                "checkpoint_id": legacy_cp_id,
                "dataset_version_id": version.id,
                "split_id": split.id,
                "device": "cpu",
            },
        )
        assert legacy_inference.status_code == 200, legacy_inference.text
        legacy_inference_id = legacy_inference.json()["id"]
        response = client.patch(f"/api/model-assets/{asset.id}", json={"name": "renamed smoke model"})
        assert response.status_code == 200
        assert response.json()["name"] == "renamed smoke model"
        blocked = client.delete(f"/api/runs/{run_id}")
        assert blocked.status_code == 409
    session.close()

    assert execute_run(legacy_inference_id) == 0
    session = get_session_factory()()
    legacy_run = session.get(Run, legacy_inference_id)
    assert legacy_run.status == "completed", legacy_run.error
    assert legacy_run.metrics.get("oa") is not None
    summary_artifact = session.scalar(
        select(Artifact).where(Artifact.run_id == legacy_inference_id, Artifact.kind == "summary")
    )
    legacy_summary = json.loads(
        get_object_store().read_bytes(summary_artifact.file.object_key).decode("utf-8")
    )
    assert legacy_summary["evaluation_scope"] == "test_split"
    assert legacy_summary["split_id"] == split.id
    assert legacy_summary["preprocessing"]["source"] == "legacy_refit"
    assert "legacy_warning" in legacy_summary
    session.close()


def test_api_upload_and_queue(isolated_platform, synthetic_dataset):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        files = [
            ("files", ("toy_cube.mat", (synthetic_dataset / "toy_cube.mat").read_bytes(), "application/octet-stream")),
            ("files", ("toy_gt.mat", (synthetic_dataset / "toy_gt.mat").read_bytes(), "application/octet-stream")),
        ]
        response = client.post("/api/datasets/upload", data={"name": "Toy API", "slug": "toy-api"}, files=files)
        assert response.status_code == 200, response.text
        dataset = response.json()
        version_id = dataset["latest_version"]["id"]
        assert dataset["latest_version"]["classes"] == 4
        split = client.post(
            f"/api/dataset-versions/{version_id}/splits",
            json={"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
        )
        assert split.status_code == 200, split.text
        split_id = split.json()["id"]
        models = client.get("/api/models").json()
        mlp = next(item for item in models if item["slug"] == "mlp")
        response = client.post(
            "/api/runs",
            json={
                "dataset_version_id": version_id,
                "split_id": split_id,
                "model_id": mlp["id"],
                "params": {"epochs": 1, "batch_size": 8, "lr": 0.01},
                "seed": 42,
                "device": "cpu",
                "stage": "baseline",
                "tags": ["paper", "pavia"],
                "notes": "note-searchable",
                "repeats": 1,
            },
        )
        assert response.status_code == 200, response.text
        run = response.json()["runs"][0]
        assert run["status"] == "queued"
        for term in ["baseline", "paper", "note-searchable", "mlp"]:
            listed = client.get("/api/runs", params={"q": term})
            assert listed.status_code == 200, listed.text
            assert any(item["id"] == run["id"] for item in listed.json()["items"]), term
        searched = client.get("/api/search", params={"q": "note-searchable"})
        assert searched.status_code == 200, searched.text
        assert any(item["id"] == run["id"] for item in searched.json()["runs"])
        second = client.post(
            "/api/runs",
            json={
                "dataset_version_id": version_id,
                "split_id": split_id,
                "model_id": mlp["id"],
                "params": {"epochs": 1, "batch_size": 8, "lr": 0.01},
                "seed": 43,
                "device": "cpu",
                "repeats": 1,
            },
        )
        assert second.status_code == 200, second.text
        ascending = client.get("/api/runs", params={"sort_by": "id", "sort_dir": "asc", "limit": 10}).json()["items"]
        assert [item["id"] for item in ascending] == sorted(item["id"] for item in ascending)
        descending = client.get("/api/runs", params={"sort_by": "id", "sort_dir": "desc", "limit": 10}).json()["items"]
        assert [item["id"] for item in descending] == sorted((item["id"] for item in descending), reverse=True)
        by_name = client.get("/api/runs", params={"sort_by": "name", "sort_dir": "asc", "limit": 10}).json()["items"]
        assert [item["name"] for item in by_name] == sorted(item["name"] for item in by_name)
        detail = client.get(f"/api/runs/{run['id']}")
        assert detail.status_code == 200
        assert detail.json()["summary"]["metrics"] == {}
        comparison = client.post(
            "/api/comparisons/preview",
            json={"name": "x", "run_ids": [run["id"]], "group_ids": [], "options": {}},
        )
        assert comparison.status_code == 200
        assert comparison.json()["summary_table"][0]["run_id"] == run["id"]

        # Comparison selection validation: dedupe + reject unknown/empty.
        dup_preview = client.post(
            "/api/comparisons/preview",
            json={"name": "dup", "run_ids": [run["id"], run["id"]], "group_ids": [], "options": {}},
        )
        assert dup_preview.status_code == 200, dup_preview.text
        assert [row["run_id"] for row in dup_preview.json()["summary_table"]] == [run["id"]]
        saved = client.post(
            "/api/comparisons",
            json={"name": "saved dup", "run_ids": [run["id"], run["id"]], "group_ids": []},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["run_ids"] == [run["id"]]
        assert (
            client.post(
                "/api/comparisons",
                json={"name": "bad", "run_ids": [999999], "group_ids": []},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/comparisons/preview",
                json={"name": "bad group", "run_ids": [], "group_ids": [999999]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/comparisons/preview",
                json={"name": "empty", "run_ids": [], "group_ids": []},
            ).status_code
            == 400
        )

        # Native training params are validated against native_training_schema().
        for bad_params in (
            {"epochs": "bad"},
            {"epochs": 0},
            {"batch_size": 0},
            {"lr": 2.0},
            {"scheduler": "bogus"},
            {"amp": "yes"},
            {"pca_components": -1},
        ):
            bad = client.post(
                "/api/runs",
                json={
                    "dataset_version_id": version_id,
                    "split_id": split_id,
                    "model_id": mlp["id"],
                    "params": bad_params,
                    "seed": 51,
                    "device": "cpu",
                },
            )
            assert bad.status_code == 400, (bad_params, bad.status_code, bad.text)
            assert "参数" in bad.json()["detail"] or "Invalid parameters" in bad.json()["detail"]
        bad_sweep = client.post(
            "/api/runs/sweep",
            json={
                "dataset_version_id": version_id,
                "split_id": split_id,
                "model_id": mlp["id"],
                "params": {"epochs": 1},
                "sweep": {"lr": [2.0]},
                "seeds": [42],
                "device": "cpu",
            },
        )
        assert bad_sweep.status_code == 400, bad_sweep.text

        second_run = second.json()["runs"][0]
        from hsi_platform.db import session_scope
        from hsi_platform.models import ModelAsset, Run

        with session_scope() as session:
            session.get(Run, run["id"]).status = "completed"
            session.get(Run, second_run["id"]).status = "failed"
            blocked = Run(
                name="active run",
                kind="train",
                dataset_version_id=version_id,
                split_id=split_id,
                model_id=mlp["id"],
                seed=44,
                device="cpu",
                status="queued",
            )
            protected = Run(
                name="protected run",
                kind="train",
                dataset_version_id=version_id,
                split_id=split_id,
                model_id=mlp["id"],
                seed=45,
                device="cpu",
                status="completed",
            )
            session.add_all([blocked, protected])
            session.flush()
            session.add(ModelAsset(
                name="protected asset",
                run_id=protected.id,
                model_id=mlp["id"],
                dataset_version_id=version_id,
            ))
            blocked_id = blocked.id
            protected_id = protected.id

        response = client.post(
            "/api/runs/batch-delete",
            json={"ids": [run["id"], second_run["id"], blocked_id, protected_id]},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert set(result["deleted"]) == {run["id"], second_run["id"]}
        assert result["blocked_active"] == [blocked_id]
        assert [item["run_id"] for item in result["blocked_assets"]] == [protected_id]
        assert client.get(f"/api/runs/{run['id']}").status_code == 404
        assert client.get(f"/api/runs/{second_run['id']}").status_code == 404


def test_classification_metrics_aa_ignores_zero_support_classes():
    from hsi_platform.training.metrics import classification_metrics

    metrics = classification_metrics(
        np.array([0, 0, 1, 1, 1]),
        np.array([0, 1, 1, 1, 0]),
        [0, 1, 2],
    )
    assert metrics["support"] == {"0": 2, "1": 3, "2": 0}
    assert metrics["per_class_accuracy"]["2"] == 0.0
    expected_aa = ((1 / 2) + (2 / 3)) / 2 * 100.0
    assert metrics["aa"] == pytest.approx(expected_aa)
    assert metrics["confusion_matrix"] == [[1, 1, 0], [1, 2, 0], [0, 0, 0]]


def test_fit_preprocessing_only_on_train_pixels():
    import pytest

    from hsi_platform.training.pipeline import (
        apply_preprocessing,
        fit_preprocessing,
    )

    rng = np.random.default_rng(0)
    cube = rng.normal(size=(10, 10, 4)).astype(np.float32)
    cube[8:, 8:] += 50.0
    train_coords = np.array([[0, 0], [1, 1], [2, 2], [3, 3], [4, 4]], dtype=np.int64)
    transform = fit_preprocessing(cube, train_coords, pca_components=2, seed=3)
    train_pixels = cube[train_coords[:, 0], train_coords[:, 1]]
    assert np.allclose(transform["minmax"]["mins"], train_pixels.min(axis=0))
    assert np.allclose(transform["minmax"]["maxs"], train_pixels.max(axis=0))
    assert not np.allclose(transform["minmax"]["maxs"], cube.reshape(-1, 4).max(axis=0))
    assert transform["fit_on"] == "train_split_labeled_pixels"
    assert transform["bands_in"] == 4 and transform["bands_out"] == 2
    assert transform["pca"]["whiten"] is True
    prepared = apply_preprocessing(cube, transform)
    assert prepared.shape == (10, 10, 2)
    assert np.isfinite(prepared).all()
    # Fit again on the same training pixels reproduces identical parameters.
    again = fit_preprocessing(cube, train_coords, pca_components=2, seed=3)
    assert transform == again
    with pytest.raises(ValueError, match="input bands"):
        apply_preprocessing(cube[:, :, :3], transform)


def test_noncontiguous_gt_ingest_train_metrics_inference(isolated_platform, tmp_path):
    from scipy.io import savemat

    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import Artifact, Checkpoint, ModelRegistry, Run
    from hsi_platform.runner import execute_run
    from hsi_platform.services.dataset_ingest import ingest_dataset_dir
    from hsi_platform.services.dataset_reader import (
        map_original_to_internal,
        resolve_class_ids,
    )
    from hsi_platform.services.model_registry import sync_all_models
    from hsi_platform.services.object_store import get_object_store
    from hsi_platform.services.records import set_run_params
    from hsi_platform.services.splits import create_split_record, load_split_record

    root = tmp_path / "NonContig"
    root.mkdir()
    rng = np.random.default_rng(3)
    cube = rng.normal(size=(16, 16, 5)).astype(np.float32)
    gt = np.zeros((16, 16), dtype=np.uint8)
    gt[1:5, 1:6] = 1
    gt[6:10, 1:6] = 2
    gt[11:15, 1:6] = 5
    savemat(root / "cube.mat", {"cube": cube})
    savemat(root / "gt.mat", {"gt": gt})

    session = get_session_factory()()
    sync_all_models(session)
    version = ingest_dataset_dir(session, root, slug="ToyNonContig", name="ToyNonContig")
    assert version.classes == 3
    assert version.class_counts == {"1": 20, "2": 20, "5": 20}
    assert version.class_names == ["Class 1", "Class 2", "Class 3"]
    class_ids = resolve_class_ids(version, gt)
    assert class_ids == [1, 2, 5]
    assert set(np.unique(map_original_to_internal(gt, class_ids))) == {-1, 0, 1, 2}
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    session.commit()
    split_data = load_split_record(session, split)
    for coords, labels in (
        (split_data.train_coords, split_data.train_labels),
        (split_data.val_coords, split_data.val_labels),
        (split_data.test_coords, split_data.test_labels),
    ):
        assert int(labels.min()) >= 0 and int(labels.max()) <= 2
        for (row, col), label in zip(coords, labels):
            assert class_ids[int(label)] == int(gt[row, col])
    svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
    run = Run(
        name="noncontig svm",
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
    set_run_params(session, run, "training", {"pca_components": 2, "map_after_train": True})
    session.commit()
    train_id = run.id
    version_id = version.id
    split_id = split.id
    session.close()

    assert execute_run(train_id) == 0
    session = get_session_factory()()
    train_run = session.get(Run, train_id)
    assert train_run.status == "completed", train_run.error
    metrics = train_run.metrics
    assert metrics["support"] == {"0": metrics["support"]["0"], "1": metrics["support"]["1"], "2": metrics["support"]["2"]}
    assert metrics["class_ids"] == [0, 1, 2]
    assert len(metrics["confusion_matrix"]) == 3
    assert metrics["per_class_accuracy"].keys() == {"0", "1", "2"}
    checkpoint = session.scalar(
        select(Checkpoint).where(Checkpoint.run_id == train_id, Checkpoint.is_best.is_(True))
    )
    assert checkpoint is not None
    checkpoint_id = checkpoint.id
    label_artifact = session.scalar(
        select(Artifact).where(Artifact.run_id == train_id, Artifact.kind == "classification_labels")
    )
    labels = np.load(
        io.BytesIO(get_object_store().read_bytes(label_artifact.file.object_key))
    )
    positives = labels[labels > 0]
    assert positives.size > 0
    assert int(positives.min()) >= 1 and int(positives.max()) <= 3
    session.close()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/runs/{train_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": version_id,
                "split_id": split_id,
                "device": "cpu",
            },
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
    assert execute_run(inference_id) == 0
    session = get_session_factory()()
    inference_run = session.get(Run, inference_id)
    assert inference_run.status == "completed", inference_run.error
    assert inference_run.metrics.get("oa") is not None
    assert inference_run.metrics["class_ids"] == [0, 1, 2]
    assert len(inference_run.metrics["confusion_matrix"]) == 3
    summary_artifact = session.scalar(
        select(Artifact).where(Artifact.run_id == inference_id, Artifact.kind == "summary")
    )
    summary = json.loads(
        get_object_store().read_bytes(summary_artifact.file.object_key).decode("utf-8")
    )
    assert summary["evaluation_scope"] == "test_split"
    assert summary["split_id"] == split_id
    assert summary["class_ids"] == [1, 2, 5]
    assert summary["metrics"]["support"].keys() == {"0", "1", "2"}
    session.close()


def test_soft_deleted_dataset_endpoints_rejected(isolated_platform, synthetic_dataset):
    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import Run

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        files = [
            ("files", ("toy_cube.mat", (synthetic_dataset / "toy_cube.mat").read_bytes(), "application/octet-stream")),
            ("files", ("toy_gt.mat", (synthetic_dataset / "toy_gt.mat").read_bytes(), "application/octet-stream")),
        ]
        response = client.post(
            "/api/datasets/upload",
            data={"name": "Soft Delete", "slug": "soft-delete"},
            files=files,
        )
        assert response.status_code == 200, response.text
        dataset = response.json()
        dataset_id = dataset["id"]
        version_id = dataset["latest_version"]["id"]
        session = get_session_factory()()
        session.add(
            Run(
                name="keeps dataset hidden",
                kind="train",
                dataset_version_id=version_id,
                seed=1,
                device="cpu",
                status="failed",
            )
        )
        session.commit()
        session.close()

        deleted = client.delete(f"/api/datasets/{dataset_id}")
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["mode"] == "hidden"
        assert client.get(f"/api/datasets/{dataset_id}").status_code == 404
        assert client.patch(f"/api/datasets/{dataset_id}", json={"name": "x"}).status_code == 404
        assert client.get(f"/api/datasets/{dataset_id}/versions").status_code == 404
        assert client.get(f"/api/dataset-versions/{version_id}").status_code == 404
        assert client.get(f"/api/dataset-versions/{version_id}/files").status_code == 404
        assert client.get(f"/api/dataset-versions/{version_id}/splits").status_code == 404
        assert client.delete(f"/api/datasets/{dataset_id}").status_code == 404
        assert all(item["id"] != dataset_id for item in client.get("/api/datasets").json())


def test_activity_date_expressions_support_sqlite_and_postgresql():
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql, sqlite

    from hsi_platform.api.system import _activity_date_expressions

    day_pg, year_pg = _activity_date_expressions("postgresql")
    assert "to_char" in str(select(day_pg).compile(dialect=postgresql.dialect()))
    assert "to_char" in str(select(year_pg).compile(dialect=postgresql.dialect()))
    day_sqlite, year_sqlite = _activity_date_expressions("sqlite")
    assert "strftime" in str(select(day_sqlite).compile(dialect=sqlite.dialect()))
    assert "strftime" in str(select(year_sqlite).compile(dialect=sqlite.dialect()))


def test_scheduler_atomic_claim_and_terminal_preservation(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Run, RunParam, utcnow
    from hsi_platform.services import run_queue

    settings = get_settings()
    monkeypatch.setattr(settings, "runner_mode", "process")
    session = get_session_factory()()
    run = Run(name="race run", kind="train", seed=1, device="cpu", status="queued")
    session.add(run)
    session.commit()
    run_id = run.id
    session.close()

    observed: dict = {}

    class FakeProc:
        pid = 424242

    def fake_popen(command, **kwargs):
        other = get_session_factory()()
        current = other.get(Run, run_id)
        observed["status_at_spawn"] = current.status
        param = other.scalar(
            select(RunParam).where(
                RunParam.run_id == run_id,
                RunParam.section == "runtime",
                RunParam.key == "physical_gpu",
            )
        )
        observed["gpu_param"] = param.value_text if param is not None else None
        # Simulate a fast runner reaching a terminal state before the scheduler
        # performs its post-spawn metadata update.
        current.status = "completed"
        current.pid = 424242
        current.finished_at = utcnow()
        current.duration_sec = 0.1
        other.commit()
        other.close()
        return FakeProc()

    monkeypatch.setattr(run_queue.subprocess, "Popen", fake_popen)
    scheduler = run_queue.RunScheduler()
    scheduler._tick()
    assert observed["status_at_spawn"] == "starting"
    assert observed["gpu_param"] is not None

    session = get_session_factory()()
    final = session.get(Run, run_id)
    assert final.status == "completed"
    assert final.error == ""
    assert final.pid == 424242
    session.close()


def test_cancel_queued_run_is_not_claimed(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings
    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import Run
    from hsi_platform.services import run_queue

    settings = get_settings()
    monkeypatch.setattr(settings, "runner_mode", "process")
    session = get_session_factory()()
    run = Run(name="cancel race", kind="train", seed=1, device="cpu", status="queued")
    session.add(run)
    session.commit()
    run_id = run.id
    session.close()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(f"/api/runs/{run_id}/cancel")
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "cancelled"

    spawned: list = []

    def fake_popen(*args, **kwargs):
        spawned.append(args)
        raise AssertionError("cancelled run must not be spawned")

    monkeypatch.setattr(run_queue.subprocess, "Popen", fake_popen)
    run_queue.RunScheduler()._tick()
    assert spawned == []
    session = get_session_factory()()
    current = session.get(Run, run_id)
    assert current.status == "cancelled"
    assert current.cancel_requested is True
    session.close()


def test_runner_preserves_concurrently_set_terminal_state(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import ModelRegistry, Run, utcnow
    from hsi_platform.services.model_registry import sync_all_models
    from hsi_platform import runner as runner_module

    session = get_session_factory()()
    sync_all_models(session)
    model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
    run = Run(
        name="runner terminal race",
        kind="train",
        model_id=model.id,
        seed=1,
        device="cpu",
        status="queued",
    )
    session.add(run)
    session.commit()
    run_id = run.id
    session.close()

    notified: list = []

    def fake_notify(run_id_value, status, *args, **kwargs):
        notified.append((run_id_value, status))

    def fake_training(session_obj, run_obj, store, work_dir):
        other = get_session_factory()()
        current = other.get(Run, run_id)
        current.status = "cancelled"
        current.cancel_requested = True
        current.finished_at = utcnow()
        other.commit()
        other.close()
        return {"metrics": {}}

    monkeypatch.setattr(runner_module, "dispatch_run_notification_thread", fake_notify)
    monkeypatch.setattr(runner_module, "run_training", fake_training)
    assert runner_module.execute_run(run_id) == 0
    session = get_session_factory()()
    current = session.get(Run, run_id)
    assert current.status == "cancelled"
    assert (run_id, "cancelled") in notified
    session.close()
