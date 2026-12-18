from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _patch_quota_settings(monkeypatch, *, quota_gb=0.0, max_active_runs=0):
    from hsi_platform.services import quotas

    monkeypatch.setattr(
        quotas,
        "get_settings",
        lambda: SimpleNamespace(
            user_storage_quota_gb=quota_gb,
            max_active_runs_per_user=max_active_runs,
        ),
    )


def _add_file(session, key: str, size: int):
    from hsi_platform.models import FileRecord

    record = FileRecord(
        sha256=f"sha256-{key}",
        object_key=key,
        filename=key,
        size=size,
    )
    session.add(record)
    session.flush()
    return record


def test_quota_bytes_handles_unlimited_and_positive():
    from hsi_platform.services.quotas import quota_bytes

    assert quota_bytes(SimpleNamespace(user_storage_quota_gb=0)) == 0
    assert quota_bytes(SimpleNamespace(user_storage_quota_gb=-1)) == 0
    assert quota_bytes(SimpleNamespace(user_storage_quota_gb=None)) == 0
    assert quota_bytes(SimpleNamespace(user_storage_quota_gb="bad")) == 0
    assert quota_bytes(SimpleNamespace()) == 0
    assert quota_bytes(SimpleNamespace(user_storage_quota_gb=1.5)) == int(1.5 * 1024**3)


def test_user_storage_usage_dedupes_and_breaks_down(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import (
        Artifact,
        Checkpoint,
        Dataset,
        DatasetFile,
        DatasetVersion,
        Paper,
        Run,
        Split,
        User,
    )
    from hsi_platform.services import quotas

    session = get_session_factory()()
    try:
        alice = User(username="alice", display_name="Alice", password_hash="x", role="researcher", is_active=True)
        bob = User(username="bob", display_name="Bob", password_hash="x", role="researcher", is_active=True)
        session.add_all([alice, bob])
        session.flush()

        # Dataset files + split file (shared file ids must only count once).
        dataset = Dataset(slug="alice-ds", name="Alice DS", owner_id=alice.id)
        session.add(dataset)
        session.flush()
        version_one = DatasetVersion(dataset_id=dataset.id, version=1)
        version_two = DatasetVersion(dataset_id=dataset.id, version=2)
        session.add_all([version_one, version_two])
        session.flush()
        ds_file = _add_file(session, "datasets/alice/cube.mat", 100)
        split_file = _add_file(session, "datasets/alice/split.json", 50)
        session.add_all([
            DatasetFile(
                version_id=version_one.id,
                file_id=ds_file.id,
                role="cube",
                relative_path="cube.mat",
            ),
            DatasetFile(
                version_id=version_two.id,
                file_id=ds_file.id,
                role="cube",
                relative_path="cube.mat",
            ),
            Split(
                dataset_version_id=version_one.id,
                name="split-a",
                method="ratio",
                fingerprint="fp-a",
                file_id=split_file.id,
            ),
            Split(
                dataset_version_id=version_one.id,
                name="split-b",
                method="ratio",
                fingerprint="fp-b",
                file_id=ds_file.id,
            ),
        ])

        bob_dataset = Dataset(slug="bob-ds", name="Bob DS", owner_id=bob.id)
        session.add(bob_dataset)
        session.flush()
        bob_version = DatasetVersion(dataset_id=bob_dataset.id, version=1)
        session.add(bob_version)
        session.flush()
        bob_ds_file = _add_file(session, "datasets/bob/cube.mat", 999)
        session.add(
            DatasetFile(
                version_id=bob_version.id,
                file_id=bob_ds_file.id,
                role="cube",
                relative_path="cube.mat",
            )
        )

        # Run artifacts + checkpoints (duplicate artifact references are deduped).
        run = Run(name="alice run", kind="train", owner_id=alice.id, status="completed")
        bob_run = Run(name="bob run", kind="train", owner_id=bob.id, status="completed")
        session.add_all([run, bob_run])
        session.flush()
        artifact_file = _add_file(session, "runs/alice/map.png", 200)
        checkpoint_file = _add_file(session, "runs/alice/best.pt", 300)
        bob_run_file = _add_file(session, "runs/bob/log.txt", 777)
        session.add_all([
            Artifact(run_id=run.id, file_id=artifact_file.id, kind="classification_map", name="map"),
            Artifact(run_id=run.id, file_id=artifact_file.id, kind="other", name="duplicate"),
            Checkpoint(run_id=run.id, file_id=checkpoint_file.id, epoch=1, is_best=True),
            Artifact(run_id=bob_run.id, file_id=bob_run_file.id, kind="log", name="log"),
        ])

        # Papers: owned, unowned, and one sharing a dataset file to test global dedupe.
        paper_file = _add_file(session, "papers/alice.pdf", 400)
        unowned_paper_file = _add_file(session, "papers/unowned.pdf", 40)
        session.add_all([
            Paper(title="Alice paper", owner_id=alice.id, file_id=paper_file.id),
            Paper(title="Shared file paper", owner_id=alice.id, file_id=ds_file.id),
            Paper(title="Unowned paper", owner_id=None, file_id=unowned_paper_file.id),
        ])

        # Unowned legacy dataset/run: counted only for local auth_disabled mode.
        legacy_dataset = Dataset(slug="legacy-ds", name="Legacy DS", owner_id=None)
        session.add(legacy_dataset)
        session.flush()
        legacy_version = DatasetVersion(dataset_id=legacy_dataset.id, version=1)
        session.add(legacy_version)
        session.flush()
        legacy_ds_file = _add_file(session, "datasets/legacy/cube.mat", 10)
        session.add(
            DatasetFile(
                version_id=legacy_version.id,
                file_id=legacy_ds_file.id,
                role="cube",
                relative_path="cube.mat",
            )
        )
        legacy_run = Run(name="legacy run", kind="train", owner_id=None, status="completed")
        session.add(legacy_run)
        session.flush()
        legacy_run_file = _add_file(session, "runs/legacy/log.txt", 20)
        session.add(Artifact(run_id=legacy_run.id, file_id=legacy_run_file.id, kind="log", name="log"))
        session.commit()

        alice_usage = quotas.user_storage_usage(session, alice.id)
        assert alice_usage["user_id"] == alice.id
        assert alice_usage["breakdown"] == {
            "datasets_bytes": 150,
            "runs_bytes": 500,
            "papers_bytes": 400,
            "other_bytes": 0,
        }
        assert alice_usage["total_bytes"] == 1050
        assert alice_usage["quota_bytes"] == 0
        assert alice_usage["unlimited"] is True
        assert alice_usage["remaining_bytes"] is None

        bob_usage = quotas.user_storage_usage(session, bob.id)
        assert bob_usage["breakdown"]["datasets_bytes"] == 999
        assert bob_usage["breakdown"]["runs_bytes"] == 777
        assert bob_usage["breakdown"]["papers_bytes"] == 0
        assert bob_usage["total_bytes"] == 1776

        local_usage = quotas.user_storage_usage(session, None)
        assert local_usage["user_id"] is None
        assert local_usage["breakdown"] == {
            "datasets_bytes": 10,
            "runs_bytes": 20,
            "papers_bytes": 40,
            "other_bytes": 0,
        }
        assert local_usage["total_bytes"] == 70
    finally:
        session.close()


def test_user_storage_usage_reports_quota_and_remaining(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Paper
    from hsi_platform.services import quotas

    session = get_session_factory()()
    try:
        record = _add_file(session, "papers/one.pdf", 300)
        session.add(Paper(title="One", owner_id=None, file_id=record.id))
        session.commit()

        # 1/1024 GB == 1 MB, exact in binary.
        quota_gb = 1 / 1024
        usage = quotas.user_storage_usage(
            session, None, settings=SimpleNamespace(user_storage_quota_gb=quota_gb)
        )
        quota = int(quota_gb * 1024**3)
        assert usage["quota_bytes"] == quota
        assert usage["unlimited"] is False
        assert usage["remaining_bytes"] == quota - 300
        assert usage["total_bytes"] == 300
    finally:
        session.close()


def test_ensure_storage_quota_limit_and_unlimited(isolated_platform):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Paper
    from hsi_platform.services import quotas

    session = get_session_factory()()
    try:
        record = _add_file(session, "papers/local.pdf", 900)
        session.add(Paper(title="Local", owner_id=None, file_id=record.id))
        session.commit()

        local_user = SimpleNamespace(id=None)
        # 0.001 GB is about 1 MB, so 900 + 200 bytes is still under the limit.
        quotas.ensure_storage_quota(
            session,
            local_user,
            200,
            settings=SimpleNamespace(user_storage_quota_gb=0.001),
        )

        # A tiny quota forces the 413 path deterministically.
        tiny = SimpleNamespace(user_storage_quota_gb=1000 / 1024**3)
        quotas.ensure_storage_quota(session, local_user, 100, settings=tiny)
        with pytest.raises(HTTPException) as exc:
            quotas.ensure_storage_quota(session, local_user, 101, settings=tiny)
        assert exc.value.status_code == 413
        detail = exc.value.detail
        assert "存储配额不足" in detail
        assert "已使用" in detail
        assert "HISPLATFORM_USER_STORAGE_QUOTA_GB" in detail
        assert "MB" in detail and "GB" in detail

        # Zero / negative quota disables enforcement.
        quotas.ensure_storage_quota(
            session,
            local_user,
            10**12,
            settings=SimpleNamespace(user_storage_quota_gb=0),
        )
        quotas.ensure_storage_quota(
            session,
            local_user,
            10**12,
            settings=SimpleNamespace(user_storage_quota_gb=-1),
        )
    finally:
        session.close()


def test_ensure_storage_quota_rejects_over_limit(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services import quotas

    session = get_session_factory()()
    try:
        monkeypatch.setattr(quotas, "quota_bytes", lambda *args, **kwargs: 100)
        user = SimpleNamespace(id=None)
        quotas.ensure_storage_quota(session, user, 100)
        with pytest.raises(HTTPException) as exc:
            quotas.ensure_storage_quota(session, user, 101)
        assert exc.value.status_code == 413

        monkeypatch.setattr(quotas, "quota_bytes", lambda *args, **kwargs: 0)
        quotas.ensure_storage_quota(session, user, 10**9)
    finally:
        session.close()


def test_dataset_upload_quota_rejection_leaves_no_records_or_files(
    isolated_platform, synthetic_dataset, monkeypatch
):
    from fastapi.testclient import TestClient

    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import Dataset, DatasetFile, DatasetVersion, FileRecord
    from hsi_platform.services import quotas

    monkeypatch.setattr(quotas, "quota_bytes", lambda *args, **kwargs: 100)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/datasets/upload",
            data={"name": "Quota Toy", "slug": "quota-toy"},
            files=[
                (
                    "files",
                    ("toy_cube.mat", (synthetic_dataset / "toy_cube.mat").read_bytes(), "application/octet-stream"),
                ),
                (
                    "files",
                    ("toy_gt.mat", (synthetic_dataset / "toy_gt.mat").read_bytes(), "application/octet-stream"),
                ),
            ],
        )
        assert response.status_code == 413, response.text
        assert "存储配额不足" in response.json()["detail"]

    session = get_session_factory()()
    try:
        assert int(session.scalar(select(func.count(Dataset.id))) or 0) == 0
        assert int(session.scalar(select(func.count(DatasetVersion.id))) or 0) == 0
        assert int(session.scalar(select(func.count(DatasetFile.id))) or 0) == 0
        assert int(session.scalar(select(func.count(FileRecord.id))) or 0) == 0
    finally:
        session.close()

    objects_dir = isolated_platform / "var" / "objects"
    if objects_dir.exists():
        assert not [path for path in objects_dir.rglob("*") if path.is_file()]
    temp_dir = isolated_platform / "data" / "tmp"
    if temp_dir.exists():
        assert not list(temp_dir.iterdir())


def test_paper_upload_quota_rejection_leaves_no_records_or_temp(
    isolated_platform, monkeypatch
):
    from fastapi.testclient import TestClient

    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import FileRecord, Paper
    from hsi_platform.services import quotas

    monkeypatch.setattr(quotas, "quota_bytes", lambda *args, **kwargs: 50)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            data={"title": "Quota Paper"},
            files={"file": ("quota.pdf", PDF_BYTES, "application/pdf")},
        )
        assert response.status_code == 413, response.text
        assert "存储配额不足" in response.json()["detail"]

    session = get_session_factory()()
    try:
        assert int(session.scalar(select(func.count(Paper.id))) or 0) == 0
        assert int(session.scalar(select(func.count(FileRecord.id))) or 0) == 0
    finally:
        session.close()

    objects_dir = isolated_platform / "var" / "objects"
    if objects_dir.exists():
        assert not [path for path in objects_dir.rglob("*") if path.is_file()]
    temp_dir = isolated_platform / "data" / "tmp"
    if temp_dir.exists():
        assert not list(temp_dir.iterdir())


def test_paper_archive_upload_quota_rejection_cleans_temp(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.db import get_session_factory
    from hsi_platform.main import create_app
    from hsi_platform.models import FileRecord, Paper
    from hsi_platform.services import quotas

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("papers/a.pdf", PDF_BYTES)
    monkeypatch.setattr(quotas, "quota_bytes", lambda *args, **kwargs: 10)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload-archive",
            files={"file": ("papers.zip", buffer.getvalue(), "application/zip")},
        )
        assert response.status_code == 413, response.text
        assert "存储配额不足" in response.json()["detail"]

    session = get_session_factory()()
    try:
        assert int(session.scalar(select(func.count(Paper.id))) or 0) == 0
        assert int(session.scalar(select(func.count(FileRecord.id))) or 0) == 0
    finally:
        session.close()

    objects_dir = isolated_platform / "var" / "objects"
    if objects_dir.exists():
        assert not [path for path in objects_dir.rglob("*") if path.is_file()]
    temp_dir = isolated_platform / "data" / "tmp"
    if temp_dir.exists():
        assert not list(temp_dir.iterdir())


def test_auth_quota_endpoint_local_user(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        initial = client.get("/api/auth/quota")
        assert initial.status_code == 200, initial.text
        payload = initial.json()
        assert payload["user_id"] is None
        assert payload["total_bytes"] == 0
        assert payload["quota_bytes"] == 0
        assert payload["remaining_bytes"] is None
        assert payload["unlimited"] is True
        assert set(payload["breakdown"]) >= {
            "datasets_bytes",
            "runs_bytes",
            "papers_bytes",
        }

        uploaded = client.post(
            "/api/papers/upload",
            data={"title": "Quota Local Paper"},
            files={"file": ("local.pdf", PDF_BYTES, "application/pdf")},
        )
        assert uploaded.status_code == 200, uploaded.text
        current = client.get("/api/auth/quota")
        assert current.status_code == 200, current.text
        current_payload = current.json()
        assert current_payload["total_bytes"] == len(PDF_BYTES)
        assert current_payload["breakdown"]["papers_bytes"] == len(PDF_BYTES)


def test_auth_quota_admin_can_query_other_user(isolated_platform, monkeypatch):
    from fastapi.testclient import TestClient

    from hsi_platform.config import reset_settings_cache
    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import FileRecord, Paper
    from hsi_platform.services.auth import reset_login_limiter

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_login_limiter()
    reset_settings_cache()
    try:
        app = create_app(start_scheduler=False)
        with TestClient(app) as client:
            setup = client.post(
                "/api/auth/setup",
                json={"username": "admin", "display_name": "Admin", "password": "StrongPass123!"},
            )
            assert setup.status_code == 200, setup.text
            admin_id = setup.json()["user"]["id"]
            created = client.post(
                "/api/users",
                json={
                    "username": "bob",
                    "display_name": "Bob",
                    "password": "StrongPass123!",
                    "role": "researcher",
                },
            )
            assert created.status_code == 200, created.text
            bob_id = created.json()["user"]["id"]
            with session_scope() as session:
                record = FileRecord(
                    sha256="bob-sha",
                    object_key="papers/bob.pdf",
                    filename="bob.pdf",
                    size=1234,
                )
                session.add(record)
                session.flush()
                session.add(Paper(title="Bob paper", owner_id=bob_id, file_id=record.id))

            admin_usage = client.get("/api/auth/quota")
            assert admin_usage.status_code == 200, admin_usage.text
            assert admin_usage.json()["user_id"] == admin_id
            assert admin_usage.json()["total_bytes"] == 0

            bob_usage = client.get("/api/auth/quota", params={"user_id": bob_id})
            assert bob_usage.status_code == 200, bob_usage.text
            payload = bob_usage.json()
            assert payload["user_id"] == bob_id
            assert payload["total_bytes"] == 1234
            assert payload["breakdown"]["papers_bytes"] == 1234

            missing = client.get("/api/auth/quota", params={"user_id": 999999})
            assert missing.status_code == 404
    finally:
        reset_login_limiter()
        reset_settings_cache()


def _prepare_run_resources(synthetic_dataset):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import ModelRegistry
    from hsi_platform.services.dataset_ingest import ingest_dataset_dir
    from hsi_platform.services.model_registry import sync_all_models
    from hsi_platform.services.splits import create_split_record

    session = get_session_factory()()
    try:
        sync_all_models(session)
        version = ingest_dataset_dir(session, synthetic_dataset, slug="QuotaToy", name="QuotaToy")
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
        model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
        return version.id, split.id, model.id
    finally:
        session.close()


def test_run_concurrency_limit_create_retry_and_inference(
    isolated_platform, synthetic_dataset, monkeypatch
):
    from fastapi.testclient import TestClient

    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import Checkpoint, FileRecord, Run, RunGroup, utcnow

    version_id, split_id, model_id = _prepare_run_resources(synthetic_dataset)
    _patch_quota_settings(monkeypatch, max_active_runs=2)
    payload = {
        "dataset_version_id": version_id,
        "split_id": split_id,
        "model_id": model_id,
        "params": {"epochs": 1, "batch_size": 8, "lr": 0.01},
        "seed": 42,
        "device": "cpu",
        "repeats": 1,
    }
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        too_many = client.post("/api/runs", json={**payload, "repeats": 3})
        assert too_many.status_code == 429, too_many.text
        assert "活动实验数已达上限（0/2）" in too_many.json()["detail"]
        assert "HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER" in too_many.json()["detail"]
        with session_scope() as session:
            assert int(session.scalar(select(func.count(Run.id))) or 0) == 0
            assert int(session.scalar(select(func.count(RunGroup.id))) or 0) == 0

        created = client.post("/api/runs", json={**payload, "repeats": 2})
        assert created.status_code == 200, created.text
        created_runs = created.json()["runs"]
        assert len(created_runs) == 2

        blocked = client.post("/api/runs", json={**payload, "repeats": 1})
        assert blocked.status_code == 429, blocked.text
        assert "活动实验数已达上限（2/2）" in blocked.json()["detail"]
        with session_scope() as session:
            assert int(session.scalar(select(func.count(Run.id))) or 0) == 2
            assert int(session.scalar(select(func.count(RunGroup.id))) or 0) == 1

        retry = client.post(f"/api/runs/{created_runs[0]['id']}/retry")
        assert retry.status_code == 429, retry.text
        assert "活动实验数已达上限（2/2）" in retry.json()["detail"]

        # Mark one run completed with a checkpoint, leaving one active run.
        with session_scope() as session:
            parent = session.get(Run, created_runs[0]["id"])
            parent.status = "completed"
            parent.finished_at = utcnow()
            record = FileRecord(
                sha256="checkpoint-sha",
                object_key="runs/checkpoint.pt",
                filename="checkpoint.pt",
                size=10,
            )
            session.add(record)
            session.flush()
            session.add(
                Checkpoint(run_id=parent.id, file_id=record.id, epoch=1, is_best=True)
            )

        _patch_quota_settings(monkeypatch, max_active_runs=1)
        inference = client.post(f"/api/runs/{created_runs[0]['id']}/inference", json={})
        assert inference.status_code == 429, inference.text
        assert "活动实验数已达上限（1/1）" in inference.json()["detail"]
        with session_scope() as session:
            assert int(session.scalar(select(func.count(Run.id))) or 0) == 2
