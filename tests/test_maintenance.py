from __future__ import annotations

from sqlalchemy import select


def test_consistency_report_clean(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.models import Paper
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.maintenance import consistency_report
    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()
    with session_scope() as session:
        record = put_bytes_as_file(
            session,
            "papers/clean.pdf",
            b"%PDF-1.4 clean",
            "clean.pdf",
            store=store,
        )
        session.add(Paper(title="Clean baseline", file_id=record.id))
        session.flush()
        report = consistency_report(session, store)

    assert report["ok"] is True
    assert report["file_record_count"] == 1
    assert report["missing_object_count"] == 0
    assert report["missing_objects"] == {"total": 0, "samples": []}
    assert report["orphan_object_count"] == 0
    assert report["orphan_objects"]["available"] is True
    assert report["unreferenced_file_record_count"] == 0
    assert report["unmanaged_tables"] == []
    assert report["summary"] == {
        "file_record_count": 1,
        "object_count": 1,
        "missing_object_count": 0,
        "orphan_object_count": 0,
        "unreferenced_file_record_count": 0,
        "unmanaged_table_count": 0,
    }


def test_consistency_report_missing_object(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.models import Paper
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.maintenance import consistency_report
    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()
    with session_scope() as session:
        record = put_bytes_as_file(
            session,
            "papers/missing.pdf",
            b"%PDF-1.4 missing",
            "missing.pdf",
            store=store,
        )
        record_id = record.id
        session.add(Paper(title="Missing object paper", file_id=record.id))
        session.flush()
        store.delete("papers/missing.pdf")

        report = consistency_report(session, store)

    assert report["ok"] is False
    assert report["file_record_count"] == 1
    assert report["missing_object_count"] == 1
    assert report["missing_objects"]["total"] == 1
    samples = report["missing_objects"]["samples"]
    assert len(samples) == 1
    assert samples[0] == {
        "id": record_id,
        "object_key": "papers/missing.pdf",
        "filename": "missing.pdf",
        "size": len(b"%PDF-1.4 missing"),
    }
    assert report["unreferenced_file_record_count"] == 0


def test_consistency_report_orphan_objects_and_truncation(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.services.maintenance import SAMPLE_LIMIT, consistency_report
    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()
    for index in range(SAMPLE_LIMIT + 5):
        store.put_bytes(f"stray/orphan_{index:03d}.bin", b"x")

    with session_scope() as session:
        report = consistency_report(session, store)

    assert report["orphan_object_count"] == SAMPLE_LIMIT + 5
    assert report["orphan_objects"]["total"] == SAMPLE_LIMIT + 5
    assert len(report["orphan_objects"]["samples"]) == SAMPLE_LIMIT
    assert report["orphan_objects"]["available"] is True
    # Orphan objects alone are warnings; ok only tracks missing/unreferenced/unmanaged.
    assert report["ok"] is True


def test_consistency_report_unmanaged_table(isolated_platform):
    from hsi_platform.db import get_engine, session_scope
    from hsi_platform.services.maintenance import consistency_report

    engine = get_engine()
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE legacy_x (id INTEGER PRIMARY KEY)")

    with session_scope() as session:
        report = consistency_report(session)

    assert "legacy_x" in report["unmanaged_tables"]
    assert "alembic_version" not in report["unmanaged_tables"]
    assert report["summary"]["unmanaged_table_count"] == len(report["unmanaged_tables"])
    assert report["ok"] is False


def test_unreferenced_file_records_and_repair(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.models import FileRecord, Paper
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.maintenance import (
        consistency_report,
        repair_missing_unreferenced,
    )
    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()
    with session_scope() as session:
        unreferenced_missing = put_bytes_as_file(
            session,
            "tmp/unreferenced_missing.bin",
            b"missing object",
            "unreferenced_missing.bin",
            store=store,
        )
        unreferenced_existing = put_bytes_as_file(
            session,
            "tmp/unreferenced_existing.bin",
            b"still here",
            "unreferenced_existing.bin",
            store=store,
        )
        referenced_missing = put_bytes_as_file(
            session,
            "tmp/referenced_missing.bin",
            b"referenced object",
            "referenced_missing.bin",
            store=store,
        )
        session.add(Paper(title="Referenced file", file_id=referenced_missing.id))
        session.flush()

        target_id = unreferenced_missing.id
        existing_id = unreferenced_existing.id
        referenced_id = referenced_missing.id

        store.delete("tmp/unreferenced_missing.bin")
        store.delete("tmp/referenced_missing.bin")
        store.put_bytes("stray/keep.bin", b"orphan stays")

        report = consistency_report(session, store)
        assert report["missing_object_count"] == 2
        assert report["unreferenced_file_record_count"] == 2
        unreferenced_ids = {
            item["id"] for item in report["unreferenced_file_records"]["samples"]
        }
        assert unreferenced_ids == {target_id, existing_id}
        assert report["ok"] is False

        preview = repair_missing_unreferenced(session, store, dry_run=True)
        assert preview["dry_run"] is True
        assert preview["candidate_ids"] == [target_id]
        assert preview["would_delete_ids"] == [target_id]
        assert preview["deleted_ids"] == []
        assert preview["deleted_count"] == 0
        assert session.get(FileRecord, target_id) is not None

        fixed = repair_missing_unreferenced(session, store, dry_run=False)
        assert fixed["dry_run"] is False
        assert fixed["candidate_ids"] == [target_id]
        assert fixed["deleted_ids"] == [target_id]
        assert fixed["deleted_count"] == 1

        assert session.get(FileRecord, target_id) is None
        assert session.get(FileRecord, existing_id) is not None
        assert session.get(FileRecord, referenced_id) is not None
        # Objects are never deleted by repair.
        assert store.exists("tmp/unreferenced_existing.bin")
        assert store.exists("stray/keep.bin")

        after = consistency_report(session, store)
        assert after["missing_object_count"] == 1
        assert after["unreferenced_file_record_count"] == 1
        assert after["orphan_object_count"] == 1


def test_delete_dataset_hard_delete_cleans_file_records(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import FileRecord
    from hsi_platform.services.maintenance import consistency_report
    from hsi_platform.services.object_store import get_object_store

    app = create_app(start_scheduler=False)
    store = get_object_store()
    with TestClient(app) as client:
        files = [
            (
                "files",
                (
                    "toy_cube.mat",
                    (synthetic_dataset / "toy_cube.mat").read_bytes(),
                    "application/octet-stream",
                ),
            ),
            (
                "files",
                (
                    "toy_gt.mat",
                    (synthetic_dataset / "toy_gt.mat").read_bytes(),
                    "application/octet-stream",
                ),
            ),
        ]
        response = client.post(
            "/api/datasets/upload",
            data={"name": "Maintenance Delete Dataset", "slug": "maintenance-delete"},
            files=files,
        )
        assert response.status_code == 200, response.text
        dataset_id = response.json()["id"]

        with session_scope() as session:
            records = session.scalars(select(FileRecord)).all()
            record_ids = [record.id for record in records]
            object_keys = [record.object_key for record in records]
            assert record_ids

        response = client.delete(f"/api/datasets/{dataset_id}")
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == "deleted"

        with session_scope() as session:
            remaining = session.scalars(
                select(FileRecord).where(FileRecord.id.in_(record_ids))
            ).all()
            assert remaining == []
            report = consistency_report(session, store)

    assert report["file_record_count"] == 0
    assert report["unreferenced_file_record_count"] == 0
    assert report["missing_object_count"] == 0
    assert all(not store.exists(key) for key in object_keys)


def test_local_object_store_list_keys_filters_symlinks_and_temp_files(isolated_platform):
    import os

    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()
    root = store.root
    (root / "a.bin").write_bytes(b"a")
    nested = root / "nested"
    nested.mkdir()
    (nested / "b.bin").write_bytes(b"b")
    (root / "leftover.tmp").write_bytes(b"tmp")
    (root / "leftover.part").write_bytes(b"part")
    outside = isolated_platform / "outside.bin"
    outside.write_bytes(b"out")
    os.symlink(outside, root / "link.bin")
    os.symlink(outside.parent, root / "linkdir")

    assert store.list_keys() == ["a.bin", "nested/b.bin"]


def test_local_object_store_exists_does_not_swallow_permission_errors(
    isolated_platform, monkeypatch
):
    import pytest

    from hsi_platform.services.object_store import get_object_store

    store = get_object_store()

    def boom(_key):
        raise PermissionError("denied")

    monkeypatch.setattr(store, "_path", boom)
    with pytest.raises(PermissionError):
        store.exists("a.bin")


def test_consistency_report_object_store_error_is_not_missing(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.models import FileRecord
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.maintenance import (
        consistency_report,
        repair_missing_unreferenced,
    )
    from hsi_platform.services.object_store import ObjectStore, get_object_store

    class FailingExistsStore(ObjectStore):
        backend_name = "fake"

        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def exists(self, key):
            raise RuntimeError("minio unavailable")

        def list_keys(self):
            return self.inner.list_keys()

    inner = get_object_store()
    failing = FailingExistsStore(inner)
    with session_scope() as session:
        record = put_bytes_as_file(
            session,
            "papers/error.pdf",
            b"%PDF error",
            "error.pdf",
            store=inner,
        )
        session.flush()

        report = consistency_report(session, failing)
        assert report["ok"] is False
        assert report["missing_object_count"] == 0
        assert "minio unavailable" in report["object_store_error"]
        assert report["object_store_errors"]["total"] == 1
        assert report["objects_listing_available"] is False
        assert report["orphan_object_count"] is None
        assert report["orphan_objects"]["available"] is False

        preview = repair_missing_unreferenced(session, failing, dry_run=True)
        assert preview["refused"] is True
        assert preview["candidate_ids"] == []
        fixed = repair_missing_unreferenced(session, failing, dry_run=False)
        assert fixed["refused"] is True
        assert fixed["deleted_ids"] == []
        assert session.get(FileRecord, record.id) is not None


def test_consistency_report_listing_unavailable_marks_not_ok(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.services.maintenance import consistency_report
    from hsi_platform.services.object_store import ObjectStore, get_object_store

    class NoListStore(ObjectStore):
        backend_name = "fake"

        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def exists(self, key):
            return self.inner.exists(key)

        def list_keys(self):
            raise NotImplementedError("no listing")

    store = NoListStore(get_object_store())
    with session_scope() as session:
        report = consistency_report(session, store)

    assert report["ok"] is False
    assert report["objects_listing_available"] is False
    assert report["orphan_object_count"] is None
    assert report["orphan_objects"]["available"] is False
    assert "list_keys" in report["orphan_objects"]["error"]


def test_repair_intersection_and_recheck_errors_are_refused(isolated_platform):
    from hsi_platform.db import session_scope
    from hsi_platform.models import FileRecord
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.maintenance import repair_missing_unreferenced
    from hsi_platform.services.object_store import ObjectStore, get_object_store

    class ToggleStore(ObjectStore):
        backend_name = "fake"

        def __init__(self, inner):
            super().__init__()
            self.inner = inner
            self.fail = False

        def exists(self, key):
            if self.fail:
                raise RuntimeError("transient backend error")
            return self.inner.exists(key)

        def list_keys(self):
            return self.inner.list_keys()

    inner = get_object_store()
    toggle = ToggleStore(inner)
    with session_scope() as session:
        first = put_bytes_as_file(session, "tmp/first.bin", b"1", "first.bin", store=inner)
        second = put_bytes_as_file(
            session, "tmp/second.bin", b"2", "second.bin", store=inner
        )
        inner.delete("tmp/first.bin")
        inner.delete("tmp/second.bin")

        preview = repair_missing_unreferenced(session, toggle, dry_run=True)
        assert preview["candidate_ids"] == [first.id, second.id]

        # Intersection with a dry-run subset must be respected.
        subset = repair_missing_unreferenced(
            session, toggle, dry_run=False, allowed_ids=[second.id]
        )
        assert subset["deleted_ids"] == [second.id]
        assert session.get(FileRecord, first.id) is not None

        # A transient backend error during the pre-delete recheck refuses the
        # whole operation and leaves the remaining row intact.
        toggle.fail = True
        refused = repair_missing_unreferenced(
            session, toggle, dry_run=False, allowed_ids=[first.id]
        )
        assert refused["refused"] is True
        assert refused["deleted_ids"] == []
        assert session.get(FileRecord, first.id) is not None
        toggle.fail = False

        # If an object reappears between dry-run and repair it is skipped.
        inner.put_bytes("tmp/first.bin", b"1")
        result = repair_missing_unreferenced(
            session, toggle, dry_run=False, allowed_ids=[first.id]
        )
        assert result["refused"] is False
        assert result["deleted_ids"] == []
        assert session.get(FileRecord, first.id) is not None


def test_check_consistency_cli_refuses_minio_fallback(isolated_platform, monkeypatch):
    import importlib.util
    from pathlib import Path

    from hsi_platform.config import get_settings
    from hsi_platform.services.object_store import LocalObjectStore

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "check_consistency.py"
    spec = importlib.util.spec_from_file_location("check_consistency_script", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    settings = get_settings()
    fallback = LocalObjectStore(settings.local_objects_dir)
    fallback.status = {"backend": "local-fallback", "ready": True, "detail": "down"}
    monkeypatch.setattr(settings, "storage_backend", "minio")
    monkeypatch.setattr(module, "get_object_store", lambda: fallback)

    assert module.main(["--json"]) == 2


def test_check_consistency_cli_fix_refused_on_store_error(
    isolated_platform, monkeypatch
):
    import importlib.util
    from pathlib import Path

    from hsi_platform.config import get_settings
    from hsi_platform.db import session_scope
    from hsi_platform.models import FileRecord
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.object_store import ObjectStore, get_object_store

    class FailingExistsStore(ObjectStore):
        backend_name = "local"

        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def exists(self, key):
            raise RuntimeError("backend down")

        def list_keys(self):
            return self.inner.list_keys()

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "check_consistency.py"
    spec = importlib.util.spec_from_file_location(
        "check_consistency_script_fix", script_path
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    inner = get_object_store()
    failing = FailingExistsStore(inner)
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(module, "get_object_store", lambda: failing)

    with session_scope() as session:
        record = put_bytes_as_file(
            session, "tmp/keep.bin", b"keep", "keep.bin", store=inner
        )
        record_id = record.id

    assert module.main(["--fix", "--json"]) == 2
    with session_scope() as session:
        assert session.get(FileRecord, record_id) is not None
