from __future__ import annotations


def test_asset_deletion_endpoints(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import ModelAsset, ModelRegistry, Run

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        files = [
            ("files", ("toy_cube.mat", (synthetic_dataset / "toy_cube.mat").read_bytes(), "application/octet-stream")),
            ("files", ("toy_gt.mat", (synthetic_dataset / "toy_gt.mat").read_bytes(), "application/octet-stream")),
        ]
        response = client.post(
            "/api/datasets/upload",
            data={"name": "QA Delete Dataset", "slug": "qa-delete-dataset"},
            files=files,
        )
        assert response.status_code == 200, response.text
        dataset_id = response.json()["id"]

        response = client.delete(f"/api/datasets/{dataset_id}")
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == "deleted"
        assert all(item["id"] != dataset_id for item in client.get("/api/datasets").json())

        with session_scope() as session:
            model = ModelRegistry(
                slug="qa-delete-model",
                name="QA Delete Model",
                family="Test",
                base_model="QA Delete Model",
                source_type="external",
                status="ready",
            )
            session.add(model)
            session.flush()
            model_id = model.id

        response = client.delete(f"/api/models/{model_id}")
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == "hidden"
        assert all(item["id"] != model_id for item in client.get("/api/models").json())

        with session_scope() as session:
            run = Run(
                name="asset host",
                kind="train",
                model_id=model_id,
                seed=1,
                device="cpu",
                status="failed",
            )
            session.add(run)
            session.flush()
            asset = ModelAsset(name="QA asset", run_id=run.id, model_id=model_id)
            session.add(asset)
            session.flush()
            asset_id = asset.id

        response = client.delete(f"/api/model-assets/{asset_id}")
        assert response.status_code == 200, response.text
        assert client.get("/api/model-assets").json()["total"] == 0
