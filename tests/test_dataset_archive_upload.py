from __future__ import annotations

import io
import tarfile
import zipfile

import pytest


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _targz_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _upload(client, name: str, slug: str, filename: str, payload: bytes, media_type: str):
    return client.post(
        "/api/datasets/upload",
        data={"name": name, "slug": slug},
        files=[("files", (filename, payload, media_type))],
    )


def test_zip_upload_extracts_and_unwraps_top_folder(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    payload = _zip_bytes(
        {
            "WHU-Hi-HanChuan/": b"",
            "WHU-Hi-HanChuan/toy_cube.mat": (synthetic_dataset / "toy_cube.mat").read_bytes(),
            "WHU-Hi-HanChuan/toy_gt.mat": (synthetic_dataset / "toy_gt.mat").read_bytes(),
            "WHU-Hi-HanChuan/__MACOSX/._toy_cube.mat": b"junk",
        }
    )
    with TestClient(create_app(start_scheduler=False)) as client:
        response = _upload(client, "Toy Zip", "toy-zip", "dataset.zip", payload, "application/zip")
        assert response.status_code == 200, response.text
        dataset = response.json()
        version = dataset["latest_version"]
        assert version["classes"] == 4
        assert version["shape"] == [24, 24, 20]

        files = client.get(f"/api/dataset-versions/{version['id']}/files").json()
        relative = {item["relative_path"] for item in files}
        assert "toy_cube.mat" in relative
        assert "toy_gt.mat" in relative
        roles = {item["relative_path"]: item["role"] for item in files}
        assert roles["toy_cube.mat"] == "cube"
        assert roles["toy_gt.mat"] == "gt"


def test_targz_upload_extracts(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    payload = _targz_bytes(
        {
            "Toy/toy_cube.mat": (synthetic_dataset / "toy_cube.mat").read_bytes(),
            "Toy/toy_gt.mat": (synthetic_dataset / "toy_gt.mat").read_bytes(),
        }
    )
    with TestClient(create_app(start_scheduler=False)) as client:
        response = _upload(client, "Toy Tar", "toy-tar", "dataset.tar.gz", payload, "application/gzip")
        assert response.status_code == 200, response.text
        assert response.json()["latest_version"]["classes"] == 4


def test_zip_upload_keeps_nested_directories(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    payload = _zip_bytes(
        {
            "Big/level1/level2/train/toy_cube.mat": (synthetic_dataset / "toy_cube.mat").read_bytes(),
            "Big/level1/level2/test/toy_gt.mat": (synthetic_dataset / "toy_gt.mat").read_bytes(),
        }
    )
    with TestClient(create_app(start_scheduler=False)) as client:
        response = _upload(client, "Nested Zip", "nested-zip", "nested.zip", payload, "application/zip")
        assert response.status_code == 200, response.text
        version = response.json()["latest_version"]
        assert version["classes"] == 4
        assert version["shape"] == [24, 24, 20]

        files = client.get(f"/api/dataset-versions/{version['id']}/files").json()
        roles = {item["relative_path"]: item["role"] for item in files}
        # The single top-level folder chain is unwrapped, deeper branches stay.
        assert roles["train/toy_cube.mat"] == "cube"
        assert roles["test/toy_gt.mat"] == "gt"


def test_zip_upload_rejects_path_traversal(isolated_platform, synthetic_dataset):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    payload = _zip_bytes(
        {
            "../evil.mat": (synthetic_dataset / "toy_cube.mat").read_bytes(),
            "toy_gt.mat": (synthetic_dataset / "toy_gt.mat").read_bytes(),
        }
    )
    with TestClient(create_app(start_scheduler=False)) as client:
        response = _upload(client, "Evil", "evil", "evil.zip", payload, "application/zip")
        assert response.status_code == 400, response.text
        assert "非法压缩包路径" in response.text


def test_zip_upload_rejects_empty_archive(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    payload = _zip_bytes({"README.md": b"no data here"})
    with TestClient(create_app(start_scheduler=False)) as client:
        response = _upload(client, "Empty", "empty", "empty.zip", payload, "application/zip")
        assert response.status_code == 400, response.text
        assert "没有可识别的数据文件" in response.text


def test_archive_size_limit_is_five_gb(tmp_path):
    from hsi_platform.services.dataset_archives import (
        MAX_ARCHIVE_BYTES,
        MAX_EXTRACTED_BYTES,
        extract_dataset_archive,
    )

    assert MAX_ARCHIVE_BYTES == 5 * 1024**3
    assert MAX_EXTRACTED_BYTES == 20 * 1024**3

    oversized = tmp_path / "oversized.zip"
    with open(oversized, "wb") as handle:
        handle.truncate(MAX_ARCHIVE_BYTES + 1)
    with pytest.raises(ValueError, match="5 GB"):
        extract_dataset_archive(oversized, tmp_path / "oversized-out")

    # Exactly 5 GB passes the size gate; it fails later as an unreadable ZIP.
    at_limit = tmp_path / "at-limit.zip"
    with open(at_limit, "wb") as handle:
        handle.truncate(MAX_ARCHIVE_BYTES)
    with pytest.raises(ValueError, match="无法读取压缩包"):
        extract_dataset_archive(at_limit, tmp_path / "at-limit-out")
