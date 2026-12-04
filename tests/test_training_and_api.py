from __future__ import annotations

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
    asset = session.scalar(select(ModelAsset).where(ModelAsset.run_id == run_id))
    assert asset is not None
    assert asset.checkpoint_id is not None
    payload = run_summary(session, run, detail=True)
    assert payload["metrics"]["oa"] is not None
    assert payload["metrics_series"]["test"]
    from hsi_platform.main import create_app as create_app_for_asset
    from fastapi.testclient import TestClient as AssetClient

    client = AssetClient(create_app_for_asset(start_scheduler=False))
    with client:
        response = client.patch(f"/api/model-assets/{asset.id}", json={"name": "renamed smoke model"})
        assert response.status_code == 200
        assert response.json()["name"] == "renamed smoke model"
        blocked = client.delete(f"/api/runs/{run_id}")
        assert blocked.status_code == 409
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
