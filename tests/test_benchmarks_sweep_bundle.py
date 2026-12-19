from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from hsi_platform.db import get_session_factory
from hsi_platform.models import Artifact, Checkpoint, ModelRegistry, Run, RunGroup
from hsi_platform.runner import execute_run
from hsi_platform.services.dataset_ingest import ingest_dataset_dir
from hsi_platform.services.model_registry import sync_all_models
from hsi_platform.services.records import (
    save_final_metrics,
    set_run_params,
    set_run_tags,
)
from hsi_platform.services.splits import create_split_record


def _prepare_resources(synthetic_dataset, slug="Toy", name="Toy"):
    session = get_session_factory()()
    try:
        sync_all_models(session)
        version = ingest_dataset_dir(session, synthetic_dataset, slug=slug, name=name)
        split = create_split_record(
            session,
            version,
            {
                "method": "ratio",
                "train_ratio": 0.3,
                "val_ratio": 0.2,
                "seed": 1,
                "use_train_as_val": False,
            },
        )
        session.commit()
        mlp = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
        svm = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "svm"))
        return {
            "version_id": version.id,
            "dataset_slug": version.dataset.slug,
            "dataset_name": version.dataset.name,
            "split_id": split.id,
            "split_fingerprint": split.fingerprint,
            "mlp_id": mlp.id,
            "mlp_name": mlp.name,
            "svm_id": svm.id,
            "svm_name": svm.name,
        }
    finally:
        session.close()


def _create_completed_run(
    session,
    *,
    model_id: int,
    version_id: int,
    split_id: int,
    name: str,
    oa: float | None,
    aa: float | None = None,
    kappa: float | None = None,
    seed: int = 42,
    stage: str = "",
    duration: float | None = 10.0,
    best_epoch: int = 1,
    kind: str = "train",
    status: str = "completed",
    created_at: datetime | None = None,
    tags: list[str] | None = None,
) -> Run:
    run = Run(
        name=name,
        kind=kind,
        dataset_version_id=version_id,
        split_id=split_id,
        model_id=model_id,
        seed=seed,
        device="cpu",
        status=status,
        stage=stage,
        duration_sec=duration,
        best_epoch=best_epoch,
        created_at=created_at or datetime.now(timezone.utc),
    )
    session.add(run)
    session.flush()
    if oa is not None:
        save_final_metrics(
            session,
            run,
            best_epoch,
            "test",
            {
                "oa": oa,
                "aa": aa if aa is not None else oa,
                "kappa": kappa if kappa is not None else oa,
            },
        )
    if tags:
        set_run_tags(session, run, tags)
    session.flush()
    return run


def test_collect_environment_snapshot(isolated_platform):
    from hsi_platform.services.repro import collect_environment_snapshot

    snapshot = collect_environment_snapshot()
    assert isinstance(snapshot, dict)
    for key in (
        "exported_at",
        "platform_version",
        "python_version",
        "platform",
        "git_commit",
        "git_dirty",
        "packages",
        "os",
        "cpu_count",
    ):
        assert key in snapshot
    assert isinstance(snapshot["packages"], dict)
    for name in ("torch", "numpy", "scipy", "sklearn", "alembic", "fastapi", "sqlalchemy"):
        assert name in snapshot["packages"]
    assert isinstance(snapshot["git_dirty"], bool)


def test_benchmark_matrix_ranking_and_exports(isolated_platform, synthetic_dataset):
    from hsi_platform.main import create_app

    res = _prepare_resources(synthetic_dataset)
    session = get_session_factory()()
    try:
        old_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
        mlp_run_low = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="mlp low",
            oa=80.0,
            aa=70.0,
            kappa=60.0,
            seed=1,
            stage="baseline",
            duration=10.0,
            created_at=old_time,
        )
        mlp_run_high = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="mlp high",
            oa=90.0,
            aa=80.0,
            kappa=70.0,
            seed=2,
            stage="baseline",
            duration=30.0,
        )
        svm_run = _create_completed_run(
            session,
            model_id=res["svm_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="svm",
            oa=84.0,
            aa=76.0,
            kappa=66.0,
            seed=3,
            stage="other",
            duration=5.0,
        )
        # Failed and inference runs must never enter the benchmark.
        _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="mlp failed",
            oa=99.0,
            status="failed",
        )
        _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="mlp inference",
            oa=99.0,
            kind="inference",
        )
        session.commit()
        low_id, high_id, svm_id = mlp_run_low.id, mlp_run_high.id, svm_run.id
        res["svm_name"] = session.get(ModelRegistry, res["svm_id"]).name
        res["mlp_name"] = session.get(ModelRegistry, res["mlp_id"]).name
    finally:
        session.close()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.get("/api/benchmarks", params={"dataset_slug": res["dataset_slug"]})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["filters"]["metric"] == "oa"
        assert data["filters"]["dataset_slug"] == res["dataset_slug"]
        assert [item["slug"] for item in data["datasets"]] == [res["dataset_slug"]]
        assert {item["slug"] for item in data["models"]} == {"mlp", "svm"}
        assert data["summary"] == {
            "models_count": 2,
            "datasets_count": 1,
            "runs_count": 3,
            "cells_count": 2,
        }
        cells = {cell["model_id"]: cell for cell in data["cells"]}
        mlp_cell = cells[res["mlp_id"]]
        assert mlp_cell["dataset_slug"] == res["dataset_slug"]
        assert mlp_cell["runs_count"] == 2
        assert mlp_cell["mean"] == pytest.approx(85.0)
        assert mlp_cell["std"] == pytest.approx(7.0710678, rel=1e-4)
        assert mlp_cell["min"] == pytest.approx(80.0)
        assert mlp_cell["max"] == pytest.approx(90.0)
        assert mlp_cell["best"] == pytest.approx(90.0)
        assert mlp_cell["best_run_id"] == high_id
        assert mlp_cell["mean_aa"] == pytest.approx(75.0)
        assert mlp_cell["mean_kappa"] == pytest.approx(65.0)
        assert mlp_cell["avg_duration_sec"] == pytest.approx(20.0)
        assert mlp_cell["last_run_at"]
        svm_cell = cells[res["svm_id"]]
        assert svm_cell["runs_count"] == 1
        assert svm_cell["std"] == 0.0
        assert svm_cell["mean"] == pytest.approx(84.0)

        ranking = data["ranking"]
        assert [item["slug"] for item in ranking] == ["mlp", "svm"]
        assert ranking[0]["rank"] == 1
        assert ranking[0]["model_id"] == res["mlp_id"]
        assert ranking[0]["datasets_count"] == 1
        assert ranking[0]["runs_count"] == 2
        assert ranking[0]["mean_metric"] == pytest.approx(85.0)
        assert ranking[0]["mean_rank"] == pytest.approx(1.0)
        assert ranking[0]["best_metric"] == pytest.approx(90.0)
        assert ranking[1]["rank"] == 2
        assert ranking[1]["mean_metric"] == pytest.approx(84.0)
        assert ranking[1]["mean_rank"] == pytest.approx(2.0)

        # Switch metric to kappa: svm (66) beats mlp (65).
        kappa = client.get(
            "/api/benchmarks",
            params={"dataset_slug": res["dataset_slug"], "metric": "kappa"},
        ).json()
        assert kappa["filters"]["metric"] == "kappa"
        assert kappa["ranking"][0]["slug"] == "svm"
        assert kappa["ranking"][0]["mean_metric"] == pytest.approx(66.0)

        # Fuzzy model name/slug filter.
        filtered = client.get("/api/benchmarks", params={"q": "mlp"}).json()
        assert {item["slug"] for item in filtered["models"]} == {"mlp"}
        assert filtered["summary"]["runs_count"] == 2

        # source_type filter (both models are native) and stage filter.
        external = client.get("/api/benchmarks", params={"source_type": "external"}).json()
        assert external["cells"] == []
        assert external["summary"]["models_count"] == 0
        staged = client.get("/api/benchmarks", params={"stage": "other"}).json()
        assert {item["slug"] for item in staged["models"]} == {"svm"}
        assert staged["cells"][0]["runs_count"] == 1

        # min_runs drops svm (only 1 run).
        min_two = client.get(
            "/api/benchmarks", params={"dataset_slug": res["dataset_slug"], "min_runs": 2}
        ).json()
        assert [item["slug"] for item in min_two["models"]] == ["mlp"]
        assert min_two["summary"] == {
            "models_count": 1,
            "datasets_count": 1,
            "runs_count": 2,
            "cells_count": 1,
        }

        # Date filters.
        future = client.get(
            "/api/benchmarks",
            params={"dataset_slug": res["dataset_slug"], "since": "2099-01-01"},
        ).json()
        assert future["cells"] == []
        old_only = client.get(
            "/api/benchmarks",
            params={"dataset_slug": res["dataset_slug"], "until": "2020-12-31"},
        ).json()
        assert old_only["summary"]["runs_count"] == 1
        assert old_only["cells"][0]["best_run_id"] == low_id

        # Invalid parameters return 400.
        assert client.get("/api/benchmarks", params={"metric": "bad"}).status_code == 400
        assert (
            client.get(
                "/api/benchmarks",
                params={"since": "2025-01-02", "until": "2025-01-01"},
            ).status_code
            == 400
        )
        assert client.get("/api/benchmarks/export", params={"format": "xls"}).status_code == 400

        # Leaderboard reuses benchmark ranking.
        leaderboard = client.get(
            "/api/benchmarks/leaderboard",
            params={"dataset_slug": res["dataset_slug"], "metric": "oa"},
        )
        assert leaderboard.status_code == 200
        leader_payload = leaderboard.json()
        assert [item["slug"] for item in leader_payload["ranking"]] == ["mlp", "svm"]
        assert leader_payload["summary"]["runs_count"] == 3

        # CSV export.
        csv_response = client.get(
            "/api/benchmarks/export",
            params={"dataset_slug": res["dataset_slug"], "format": "csv"},
        )
        assert csv_response.status_code == 200, csv_response.text
        assert csv_response.headers["content-type"].startswith("text/csv")
        disposition = csv_response.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "benchmark-" in disposition and disposition.endswith('.csv"')
        csv_text = csv_response.content.decode("utf-8")
        assert csv_text.startswith("\ufeff")
        lines = csv_text.lstrip("\ufeff").splitlines()
        assert lines[0] == "Model,Dataset,Runs,Mean,Std,Min,Max,Best,AA,Kappa,BestRun"
        assert any(
            line.startswith(f"{res['mlp_name']},{res['dataset_name']},2,85.00,7.07,80.00,90.00,90.00,75.00,65.00,{high_id}")
            for line in lines[1:]
        ), lines

        # Markdown export.
        md_response = client.get(
            "/api/benchmarks/export",
            params={"dataset_slug": res["dataset_slug"], "format": "markdown"},
        )
        assert md_response.status_code == 200
        assert md_response.headers["content-type"].startswith("text/markdown")
        assert md_response.headers["content-disposition"].endswith('.md"')
        md_text = md_response.text
        assert "# Benchmark Results" in md_text
        assert "Filters:" in md_text and "metric=oa" in md_text
        assert "| Model | Dataset |" in md_text
        assert "85.00 ± 7.07" in md_text
        assert res["mlp_name"] in md_text

        # LaTeX export.
        tex_response = client.get(
            "/api/benchmarks/export",
            params={"dataset_slug": res["dataset_slug"], "format": "latex"},
        )
        assert tex_response.status_code == 200
        assert tex_response.headers["content-type"].startswith("text/x-tex")
        assert tex_response.headers["content-disposition"].endswith('.tex"')
        tex_text = tex_response.text
        assert r"\toprule" in tex_text and r"\midrule" in tex_text and r"\bottomrule" in tex_text
        assert "85.00 ± 7.07" in tex_text
        assert "OA" in tex_text


def test_sweep_runs_group_validation_and_quota(
    isolated_platform, synthetic_dataset, monkeypatch
):
    from hsi_platform.main import create_app
    from hsi_platform.services import quotas
    from hsi_platform.services.auth import require_user

    res = _prepare_resources(synthetic_dataset)
    base_payload = {
        "model_id": res["mlp_id"],
        "dataset_version_id": res["version_id"],
        "split_id": res["split_id"],
        "params": {"epochs": 1, "batch_size": 8},
        "sweep": {"lr": [0.001, 0.01], "patch_size": [9, 13]},
        "seeds": [42],
        "device": "cpu",
        "stage": "sweep-stage",
        "tags": ["sweep-tag"],
        "notes": "sweep note",
    }
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post("/api/runs/sweep", json=base_payload)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["total"] == 4
        assert payload["combos"] == 4
        assert payload["seeds"] == [42]
        group = payload["group"]
        assert group is not None
        assert group["name"].startswith("Sweep: ")
        assert group["seeds"] == [42]
        runs = payload["runs"]
        assert len(runs) == 4
        assert all(run["status"] == "queued" for run in runs)
        assert any("sweep 1 · seed 42" in run["name"] for run in runs)
        assert any("sweep 4 · seed 42" in run["name"] for run in runs)

        session = get_session_factory()()
        try:
            stored_group = session.get(RunGroup, group["id"])
            assert stored_group is not None
            stored_runs = [
                session.get(Run, item["id"]) for item in runs
            ]
            assert all(run.group_id == stored_group.id for run in stored_runs)
            assert all(run.kind == "train" for run in stored_runs)
            assert all(run.stage == "sweep-stage" for run in stored_runs)
            assert all(run.tags == ["sweep-tag"] for run in stored_runs)
            combos = set()
            for run in stored_runs:
                assert run.config["epochs"] == 1
                assert run.config["batch_size"] == 8
                assert "lr" not in run.params
                assert "patch_size" not in run.params
                combos.add((run.config["lr"], run.config["patch_size"]))
            assert combos == {
                (0.001, 9),
                (0.001, 13),
                (0.01, 9),
                (0.01, 13),
            }
        finally:
            session.close()

        # Multiple seeds: every combination gets one run per seed in one group.
        multi = {
            **base_payload,
            "sweep": {"lr": [0.001, 0.002]},
            "params": {"epochs": 1},
            "seeds": [1, 2],
        }
        response = client.post("/api/runs/sweep", json=multi)
        assert response.status_code == 200, response.text
        multi_payload = response.json()
        assert multi_payload["total"] == 4
        assert multi_payload["combos"] == 2
        assert multi_payload["seeds"] == [1, 2]
        assert multi_payload["group"] is not None
        by_seed_lr = []
        session = get_session_factory()()
        try:
            for item in multi_payload["runs"]:
                run = session.get(Run, item["id"])
                by_seed_lr.append((run.seed, run.config["lr"], run.group_id))
            assert sorted((seed, lr) for seed, lr, _ in by_seed_lr) == [
                (1, 0.001),
                (1, 0.002),
                (2, 0.001),
                (2, 0.002),
            ]
            assert len({group_id for _, _, group_id in by_seed_lr}) == 1
            assert {group_id for _, _, group_id in by_seed_lr} == {multi_payload["group"]["id"]}
        finally:
            session.close()

        # Invalid sweep payloads.
        for invalid in (
            {**base_payload, "sweep": {}},
            {**base_payload, "sweep": {"lr": []}},
            {**base_payload, "sweep": {"lr": 0.01}},
            {**base_payload, "sweep": {"lr": [0.01, 0.01]}},
            {**base_payload, "sweep": {"lr": list(range(21))}},
            {**base_payload, "sweep": {"a": list(range(15)), "b": list(range(15))}},
            {
                **base_payload,
                "sweep": {"a": list(range(10)), "b": list(range(10))},
                "seeds": [1, 2, 3, 4, 5],
            },
            {**base_payload, "seeds": [7, 7]},
            {**base_payload, "seeds": []},
            {**base_payload, "split_id": res["split_id"] + 999999},
        ):
            bad = client.post("/api/runs/sweep", json=invalid)
            assert bad.status_code == 400, (invalid, bad.status_code, bad.text)

        missing_model = client.post(
            "/api/runs/sweep", json={**base_payload, "model_id": 999999}
        )
        assert missing_model.status_code == 404
        missing_version = client.post(
            "/api/runs/sweep", json={**base_payload, "dataset_version_id": 999999}
        )
        assert missing_version.status_code == 404

        session = get_session_factory()()
        try:
            groups_before = int(session.scalar(select(func.count(RunGroup.id))) or 0)
            runs_before = int(session.scalar(select(func.count(Run.id))) or 0)
        finally:
            session.close()

        # Concurrency quota: 4 runs requested with limit 2 -> 429 and no records.
        monkeypatch.setattr(
            quotas,
            "get_settings",
            lambda: SimpleNamespace(
                user_storage_quota_gb=0.0, max_active_runs_per_user=2
            ),
        )
        limited = client.post("/api/runs/sweep", json=base_payload)
        assert limited.status_code == 429, limited.text
        assert "活动实验数已达上限" in limited.json()["detail"]
        session = get_session_factory()()
        try:
            assert int(session.scalar(select(func.count(RunGroup.id))) or 0) == groups_before
            assert int(session.scalar(select(func.count(Run.id))) or 0) == runs_before
        finally:
            session.close()
        monkeypatch.undo()

        # Viewer permission is enforced by the router write dependency.
        app.dependency_overrides[require_user] = lambda: SimpleNamespace(
            id=1, username="viewer", display_name="Viewer", role="viewer", is_active=True
        )
        try:
            forbidden = client.post("/api/runs/sweep", json=base_payload)
            assert forbidden.status_code == 403, forbidden.text
        finally:
            app.dependency_overrides.pop(require_user, None)


def test_bundle_export_import_and_benchmark_integration(
    isolated_platform, synthetic_dataset
):
    from hsi_platform.main import create_app
    from hsi_platform.services.object_store import get_object_store

    res = _prepare_resources(synthetic_dataset)
    session = get_session_factory()()
    try:
        run = Run(
            name="bundle mlp train",
            kind="train",
            dataset_version_id=res["version_id"],
            split_id=res["split_id"],
            model_id=res["mlp_id"],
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
            {
                "epochs": 2,
                "batch_size": 16,
                "lr": 0.01,
                "patch_size": 13,
                "map_after_train": True,
                "test_every": 1,
            },
        )
        session.commit()
        run_id = run.id
    finally:
        session.close()

    assert execute_run(run_id) == 0
    session = get_session_factory()()
    try:
        run = session.get(Run, run_id)
        assert run.status == "completed", run.error
        original_oa = run.metrics["oa"]
        assert original_oa is not None
        kinds = {
            item.kind
            for item in session.scalars(
                select(Artifact).where(Artifact.run_id == run_id)
            ).all()
        }
        assert "environment" in kinds
        assert "classification_map" in kinds
        checkpoint_count = int(
            session.scalar(select(func.count(Checkpoint.id)).where(Checkpoint.run_id == run_id))
            or 0
        )
        assert checkpoint_count >= 1
    finally:
        session.close()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.get(f"/api/runs/{run_id}/bundle")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/zip")
        disposition = response.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert f'filename="run-{run_id}-bundle.zip"' in disposition
        bundle_bytes = response.content

        with zipfile.ZipFile(io.BytesIO(bundle_bytes)) as archive:
            names = set(archive.namelist())
            assert "manifest.json" in names
            assert {
                "config.json",
                "summary.json",
                "history.jsonl",
                "train.log",
                "environment.json",
            } <= names
            assert any(name.startswith("checkpoints/") for name in names)
            assert any(
                name.startswith("artifacts/") and name.endswith("classification_map.png")
                for name in names
            )
            assert all(not name.startswith("/") and ".." not in name.split("/") for name in names)
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            environment = json.loads(archive.read("environment.json").decode("utf-8"))
            assert environment["platform_version"]
            assert "packages" in environment

        assert manifest["schema_version"] == 1
        assert manifest["environment"]["python_version"]
        assert "packages" in manifest["environment"]
        assert manifest["run"]["id"] == run_id
        assert manifest["run"]["status"] == "completed"
        assert manifest["run"]["metrics"]["oa"] == pytest.approx(original_oa)
        assert manifest["run"]["params"]["hidden_dim"] == 16
        assert manifest["run"]["config"]["epochs"] == 2
        assert manifest["model"]["slug"] == "mlp"
        assert manifest["dataset"]["slug"] == res["dataset_slug"]
        assert manifest["dataset"]["dataset_version_id"] == res["version_id"]
        assert manifest["split"]["fingerprint"] == res["split_fingerprint"]
        assert manifest["split"]["counts"]["train"] > 0
        assert manifest["checkpoint"] is not None
        assert manifest["checkpoint"]["is_best"] is True
        included_checkpoints = [
            item for item in manifest["checkpoints"] if item.get("included")
        ]
        included_artifacts = [item for item in manifest["artifacts"] if item.get("included")]
        assert included_checkpoints and included_artifacts
        for item in included_artifacts:
            assert item["archive_path"] in names
        for item in included_checkpoints:
            assert item["archive_path"] in names

        # Light bundle keeps metadata/logs but omits checkpoints and big artifacts.
        light_response = client.get(f"/api/runs/{run_id}/bundle", params={"light": "true"})
        assert light_response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(light_response.content)) as archive:
            light_names = set(archive.namelist())
            assert "manifest.json" in light_names
            assert {"config.json", "summary.json", "history.jsonl", "train.log"} <= light_names
            assert not any(name.startswith("checkpoints/") for name in light_names)
            assert not any(name.startswith("artifacts/") for name in light_names)
            light_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            assert all(not item.get("included") for item in light_manifest["checkpoints"])
            primary_kinds = {"config", "summary", "history", "log", "environment"}
            assert all(
                not item.get("included")
                for item in light_manifest["artifacts"]
                if item["kind"] not in primary_kinds
            )
            assert all(
                item["archive_path"] in light_names
                for item in light_manifest["artifacts"]
                if item.get("included")
            )

        # include_checkpoints=false keeps artifacts but drops weights.
        no_cp_response = client.get(
            f"/api/runs/{run_id}/bundle", params={"include_checkpoints": "false"}
        )
        assert no_cp_response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(no_cp_response.content)) as archive:
            no_cp_names = set(archive.namelist())
            assert not any(name.startswith("checkpoints/") for name in no_cp_names)
            assert any(name.startswith("artifacts/") for name in no_cp_names)

        # Import full bundle into the same platform.
        imported = client.post(
            "/api/runs/import-bundle",
            files={"file": ("run-bundle.zip", bundle_bytes, "application/zip")},
        )
        assert imported.status_code == 200, imported.text
        imported_payload = imported.json()
        imported_run = imported_payload["run"]
        assert imported_run["id"] != run_id
        assert imported_run["name"].endswith("(imported)")
        assert imported_run["status"] == "completed"
        assert imported_run["kind"] == "train"
        assert "imported-bundle" in imported_run["tags"]
        assert imported_run["metrics"]["oa"] == pytest.approx(original_oa)
        assert imported_run["model"]["slug"] == "mlp"
        assert imported_run["dataset"]["slug"] == res["dataset_slug"]
        assert imported_run["split"]["fingerprint"] == res["split_fingerprint"]
        assert imported_payload["imported"]["artifacts"] == len(included_artifacts)
        assert imported_payload["imported"]["checkpoints"] == len(included_checkpoints)
        assert imported_payload["warnings"] == []
        new_run_id = imported_run["id"]

        session = get_session_factory()()
        try:
            new_run = session.get(Run, new_run_id)
            assert new_run is not None
            assert new_run.model_id == res["mlp_id"]
            assert new_run.dataset_version_id == res["version_id"]
            assert new_run.split_id == res["split_id"]
            assert new_run.metrics["oa"] == pytest.approx(original_oa)
            new_artifacts = session.scalars(
                select(Artifact).where(Artifact.run_id == new_run_id)
            ).all()
            assert new_artifacts
            new_kinds = {item.kind for item in new_artifacts}
            assert {"config", "summary", "history", "log", "environment", "classification_map"} <= new_kinds
            new_checkpoints = session.scalars(
                select(Checkpoint).where(Checkpoint.run_id == new_run_id)
            ).all()
            assert len(new_checkpoints) == len(included_checkpoints)
            assert any(cp.is_best for cp in new_checkpoints)
            assert new_run.checkpoint_id is not None
            store = get_object_store()
            for item in new_artifacts:
                assert store.exists(item.file.object_key)
            for cp in new_checkpoints:
                assert store.exists(cp.file.object_key)
        finally:
            session.close()

        # Imported bundle runs are excluded from comparable benchmarks/leaderboards.
        benchmark = client.get(
            "/api/benchmarks", params={"dataset_slug": res["dataset_slug"], "metric": "oa"}
        )
        assert benchmark.status_code == 200, benchmark.text
        benchmark_payload = benchmark.json()
        mlp_cell = next(
            cell for cell in benchmark_payload["cells"] if cell["model_id"] == res["mlp_id"]
        )
        assert mlp_cell["runs_count"] == 1
        assert mlp_cell["mean"] == pytest.approx(original_oa)
        assert mlp_cell["std"] == pytest.approx(0.0)
        assert mlp_cell["best_run_id"] == run_id
        assert mlp_cell["dataset_version_id"] == res["version_id"]
        assert mlp_cell["split_fingerprint"] == res["split_fingerprint"]
        assert mlp_cell["protocol"]
        assert benchmark_payload["summary"]["runs_count"] == 1
        assert all(
            item["model_id"] != res["mlp_id"] or item["runs_count"] == 1
            for item in benchmark_payload["cells"]
            if item["dataset_slug"] == res["dataset_slug"]
        )
        imported_summary = client.get(
            "/api/benchmarks/leaderboard",
            params={"dataset_slug": res["dataset_slug"], "metric": "oa"},
        ).json()
        assert imported_summary["summary"]["runs_count"] == 1

        # Light bundle import has no checkpoints.
        light_import = client.post(
            "/api/runs/import-bundle",
            files={"file": ("light.zip", light_response.content, "application/zip")},
        )
        assert light_import.status_code == 200, light_import.text
        light_payload = light_import.json()
        assert light_payload["imported"]["checkpoints"] == 0
        assert light_payload["imported"]["artifacts"] >= 4
        assert light_payload["run"]["checkpoints"] == []

        # Invalid uploads are rejected with 400 and Chinese messages.
        not_zip = client.post(
            "/api/runs/import-bundle",
            files={"file": ("bad.zip", b"not a zip", "application/zip")},
        )
        assert not_zip.status_code == 400
        assert "ZIP" in not_zip.json()["detail"]

        empty_buffer = io.BytesIO()
        with zipfile.ZipFile(empty_buffer, "w") as archive:
            archive.writestr("notes.txt", "hello")
        missing_manifest = client.post(
            "/api/runs/import-bundle",
            files={"file": ("no-manifest.zip", empty_buffer.getvalue(), "application/zip")},
        )
        assert missing_manifest.status_code == 400
        assert "manifest" in missing_manifest.json()["detail"]

        traversal_buffer = io.BytesIO()
        with zipfile.ZipFile(traversal_buffer, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"schema_version": 1, "run": {"name": "evil"}}),
            )
            archive.writestr("../evil.txt", "escape")
        traversal = client.post(
            "/api/runs/import-bundle",
            files={"file": ("evil.zip", traversal_buffer.getvalue(), "application/zip")},
        )
        assert traversal.status_code == 400
        assert "非法压缩包路径" in traversal.json()["detail"]

        bad_schema_buffer = io.BytesIO()
        with zipfile.ZipFile(bad_schema_buffer, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "run": {"name": "bad"}}),
            )
        bad_schema = client.post(
            "/api/runs/import-bundle",
            files={"file": ("schema.zip", bad_schema_buffer.getvalue(), "application/zip")},
        )
        assert bad_schema.status_code == 400
        assert "schema_version" in bad_schema.json()["detail"]

        manifest_path_buffer = io.BytesIO()
        with zipfile.ZipFile(manifest_path_buffer, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schema_version": 1,
                        "run": {"name": "bad path"},
                        "artifacts": [
                            {"kind": "other", "name": "x", "archive_path": "../evil.txt"}
                        ],
                    }
                ),
            )
        bad_path = client.post(
            "/api/runs/import-bundle",
            files={"file": ("path.zip", manifest_path_buffer.getvalue(), "application/zip")},
        )
        assert bad_path.status_code == 400
        assert "非法压缩包路径" in bad_path.json()["detail"]


def test_benchmark_groups_by_version_split_and_protocol(
    isolated_platform, synthetic_dataset
):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app
    from hsi_platform.services.benchmarks import build_benchmark
    from hsi_platform.services.records import set_run_summary

    res = _prepare_resources(synthetic_dataset)
    session = get_session_factory()()
    try:
        from hsi_platform.models import DatasetVersion, Split

        split_one = session.get(Split, res["split_id"])
        split_two = create_split_record(
            session,
            session.get(DatasetVersion, res["version_id"]),
            {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 9, "use_train_as_val": False},
        )
        session.flush()
        same_split_runs = [
            _create_completed_run(
                session,
                model_id=res["mlp_id"],
                version_id=res["version_id"],
                split_id=res["split_id"],
                name=f"mlp split1 {index}",
                oa=80.0 + index * 10,
                aa=70.0,
                kappa=60.0,
                seed=index + 1,
            )
            for index in range(2)
        ]
        other_split_run = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=split_two.id,
            name="mlp split2",
            oa=60.0,
            aa=55.0,
            kappa=50.0,
        )
        val_train_run = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="mlp val-is-train",
            oa=99.0,
            aa=99.0,
            kappa=99.0,
        )
        set_run_summary(
            session,
            val_train_run,
            epochs_ran=1,
            selection_mode="final",
            val_is_train=True,
            model_kind="torch",
            metrics_source="native_trainer",
        )
        imported_tagged = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="imported tagged",
            oa=100.0,
            tags=["imported-bundle"],
        )
        imported_runtime = _create_completed_run(
            session,
            model_id=res["mlp_id"],
            version_id=res["version_id"],
            split_id=res["split_id"],
            name="imported runtime",
            oa=100.0,
        )
        set_run_params(
            session,
            imported_runtime,
            "runtime",
            {"source_bundle": {"model": {"slug": "mlp"}}},
        )
        session.commit()
        assert split_one is not None
        assert imported_tagged.id and imported_runtime.id
    finally:
        session.close()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.get(
            "/api/benchmarks",
            params={"dataset_slug": res["dataset_slug"], "metric": "oa"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        cells = [cell for cell in data["cells"] if cell["model_id"] == res["mlp_id"]]
        assert len(cells) == 3
        by_key = {
            (cell["split_fingerprint"], cell["val_is_train"]): cell
            for cell in cells
        }
        base_cell = by_key[(res["split_fingerprint"], False)]
        assert base_cell["dataset_version_id"] == res["version_id"]
        assert base_cell["dataset_version"] == 1
        assert base_cell["split_method"] == "ratio"
        assert base_cell["protocol"] == "ratio|val_is_train=0"
        assert base_cell["runs_count"] == 2
        assert base_cell["mean"] == pytest.approx(85.0)
        val_cell = by_key[(res["split_fingerprint"], True)]
        assert val_cell["protocol"] == "ratio|val_is_train=1"
        assert val_cell["runs_count"] == 1
        assert val_cell["mean"] == pytest.approx(99.0)
        other_cells = [
            cell for cell in cells if cell["split_fingerprint"] not in {res["split_fingerprint"]}
        ]
        assert len(other_cells) == 1
        assert other_cells[0]["runs_count"] == 1
        assert other_cells[0]["mean"] == pytest.approx(60.0)
        assert data["summary"]["runs_count"] == 4
        ranking = data["ranking"]
        mlp_ranking = next(row for row in ranking if row["model_id"] == res["mlp_id"])
        assert mlp_ranking["datasets_count"] == 1
        assert mlp_ranking["runs_count"] == 4
        assert mlp_ranking["mixed_protocols"] is True

    session = get_session_factory()()
    try:
        filtered = build_benchmark(
            session,
            dataset_version_id=res["version_id"],
            split_fingerprint=res["split_fingerprint"],
            protocol="ratio|val_is_train=0",
        )
        assert [cell["mean"] for cell in filtered["cells"]] == [pytest.approx(85.0)]
        assert filtered["filters"]["protocol"] == "ratio|val_is_train=0"
        no_protocol = build_benchmark(session, protocol="ratio|val_is_train=1")
        assert [cell["mean"] for cell in no_protocol["cells"]] == [pytest.approx(99.0)]
    finally:
        session.close()
