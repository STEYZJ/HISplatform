from __future__ import annotations

from types import SimpleNamespace

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def test_paper_library_upload_and_manage(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        payload = client.get("/api/papers").json()
        assert payload["items"] == []
        assert payload["stats"]["total"] == 0

        response = client.post(
            "/api/papers/upload",
            data={
                "authors": "Vaswani et al.",
                "venue": "NeurIPS",
                "year": "2017",
                "tags": "Transformer, NLP",
                "status": "reading",
            },
            files={"file": ("attention_is_all_you_need.pdf", PDF_BYTES, "application/pdf")},
        )
        assert response.status_code == 200, response.text
        paper = response.json()
        assert paper["title"] == "attention is all you need"
        assert paper["status"] == "reading"
        assert set(paper["tags"]) == {"Transformer", "NLP"}
        assert paper["file_url"].startswith("/api/files/")
        assert paper["size"] == len(PDF_BYTES)

        streamed = client.get(paper["file_url"])
        assert streamed.status_code == 200
        assert streamed.content == PDF_BYTES

        assert client.get("/api/papers?status=reading").json()["total"] == 1
        assert client.get("/api/papers?status=read").json()["total"] == 0
        assert client.get("/api/papers?tag=Transformer").json()["total"] == 1
        assert client.get("/api/papers?q=vaswani").json()["total"] == 1
        assert client.get("/api/papers?q=no-such-paper").json()["total"] == 0

        updated = client.patch(
            f"/api/papers/{paper['id']}",
            json={
                "status": "read",
                "favorite": True,
                "notes": "复现要点：多头注意力",
                "tags": ["Transformer", "HSI"],
                "year": None,
            },
        )
        assert updated.status_code == 200, updated.text
        detail = updated.json()
        assert detail["status"] == "read"
        assert detail["favorite"] is True
        assert detail["notes"] == "复现要点：多头注意力"
        assert detail["year"] is None
        assert set(detail["tags"]) == {"Transformer", "HSI"}

        stats = client.get("/api/papers").json()["stats"]
        assert stats == {"total": 1, "unread": 0, "reading": 0, "read": 1, "favorite": 1}

        search = client.get("/api/search?q=attention").json()
        assert any(item["id"] == paper["id"] for item in search["papers"])

        removed = client.delete(f"/api/papers/{paper['id']}")
        assert removed.status_code == 200
        assert client.get("/api/papers").json()["total"] == 0
        assert client.get(paper["file_url"]).status_code == 404


def test_paper_upload_rejects_non_pdf(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 400
        assert "PDF" in response.json()["detail"]


def test_import_local_literature(isolated_platform, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app
    import hsi_platform.services.papers as papers_service

    data_dir = tmp_path / "data"
    literature = data_dir / "literature"
    literature.mkdir(parents=True)
    (literature / "cnn3d.pdf").write_bytes(PDF_BYTES)
    monkeypatch.setattr(papers_service, "get_settings", lambda: SimpleNamespace(data_dir=data_dir))

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post("/api/papers/import-local")
        assert first.status_code == 200, first.text
        result = first.json()
        assert result["imported"] == 1
        assert result["skipped"] == 0

        items = client.get("/api/papers").json()["items"]
        assert items[0]["title"] == "3-D Deep Learning Approach for Remote Sensing Image Classification"
        assert items[0]["venue"] == "IEEE Transactions on Geoscience and Remote Sensing"
        assert items[0]["year"] == 2018

        second = client.post("/api/papers/import-local")
        assert second.json()["imported"] == 0
        assert second.json()["skipped"] == 1


def test_import_local_parses_filename_and_dedupes_title(isolated_platform, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app
    import hsi_platform.services.papers as papers_service

    data_dir = tmp_path / "data"
    literature = data_dir / "literature"
    literature.mkdir(parents=True)
    (literature / "Smith 等 - 2021 - A Novel Hyperspectral Method for Testing.pdf").write_bytes(PDF_BYTES)
    (literature / "Smith 等 - 2021 - A_Novel_Hyperspectral_Method_for_Testing.pdf").write_bytes(PDF_BYTES + b"copy")
    monkeypatch.setattr(papers_service, "get_settings", lambda: SimpleNamespace(data_dir=data_dir))

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        result = client.post("/api/papers/import-local").json()
        assert result["imported"] == 1
        assert result["skipped"] == 1

        items = client.get("/api/papers").json()["items"]
        assert len(items) == 1
        assert items[0]["title"] == "A Novel Hyperspectral Method for Testing"
        assert items[0]["authors"] == "Smith et al."
        assert items[0]["year"] == 2021
