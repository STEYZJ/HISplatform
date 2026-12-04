from __future__ import annotations

import io
import tarfile
import zipfile
from types import SimpleNamespace

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


def _text_pdf(text: str, marker: str = "") -> bytes:
    """Small valid one-page PDF whose text can be extracted by pdftotext."""
    lines = text.split("\n")
    stream_lines = ["BT /F1 12 Tf 72 720 Td"]
    for index, line in enumerate(lines):
        if index:
            stream_lines.append("0 -16 Td")
        stream_lines.append(f"({line}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines)
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    if marker:
        output.extend(f"% {marker}\n".encode())
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n{obj}\nendobj\n".encode())
    xref_position = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_position}\n%%EOF\n".encode()
    )
    return bytes(output)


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


def test_inspect_paper_metadata(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/inspect",
            files={
                "file": (
                    "Smith 等 - 2021 - A Novel Hyperspectral Method for Testing.pdf",
                    PDF_BYTES,
                    "application/pdf",
                )
            },
        )
        assert response.status_code == 200, response.text
        meta = response.json()
        assert meta["title"] == "A Novel Hyperspectral Method for Testing"
        assert meta["authors"] == "Smith et al."
        assert meta["year"] == 2021


def test_archive_upload_extracts_and_autofills(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        existing = client.post(
            "/api/papers/upload",
            data={"title": "Existing Paper", "authors": "A. Author", "year": "2020"},
            files={"file": ("existing.pdf", PDF_BYTES, "application/pdf")},
        )
        assert existing.status_code == 200, existing.text

        archive = _zip_bytes([
            ("papers/Smith 等 - 2021 - A Novel Hyperspectral Method for Testing.pdf", PDF_BYTES + b"smith"),
            ("papers/2025_ICML_Predictive_Dynamic_Fusion.pdf", PDF_BYTES + b"fusion"),
            ("notes/readme.txt", b"ignore me"),
            ("papers/duplicate.pdf", PDF_BYTES),
        ])
        response = client.post(
            "/api/papers/upload-archive",
            data={"tags": "lab, HSI", "status": "reading"},
            files={"file": ("papers.zip", archive, "application/zip")},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["imported"] == 2
        assert result["skipped"] == 1
        assert result["errors"] == []

        titles = {paper["title"] for paper in result["papers"]}
        assert "A Novel Hyperspectral Method for Testing" in titles
        assert "Predictive Dynamic Fusion" in titles
        for paper in result["papers"]:
            assert paper["status"] == "reading"
            assert set(paper["tags"]) == {"lab", "HSI"}

        stats = client.get("/api/papers").json()["stats"]
        assert stats["total"] == 3
        assert stats["reading"] == 2


def test_archive_upload_supports_targz(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("folder/Smith 等 - 2021 - A Novel Hyperspectral Method for Testing.pdf")
        info.size = len(PDF_BYTES)
        archive.addfile(info, io.BytesIO(PDF_BYTES))
    payload = buffer.getvalue()

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload-archive",
            files={"file": ("papers.tar.gz", payload, "application/gzip")},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["imported"] == 1
        assert result["papers"][0]["title"] == "A Novel Hyperspectral Method for Testing"


def test_archive_upload_rejects_path_traversal(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    archive = _zip_bytes([("../evil.pdf", PDF_BYTES)])
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload-archive",
            files={"file": ("bad.zip", archive, "application/zip")},
        )
        assert response.status_code == 400
        assert "非法" in response.json()["detail"]


def test_single_upload_autofills_blank_metadata(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            files={
                "file": (
                    "Smith 等 - 2021 - A Novel Hyperspectral Method for Testing.pdf",
                    PDF_BYTES,
                    "application/pdf",
                )
            },
        )
        assert response.status_code == 200, response.text
        paper = response.json()
        assert paper["title"] == "A Novel Hyperspectral Method for Testing"
        assert paper["authors"] == "Smith et al."
        assert paper["year"] == 2021


def test_partition_filters_and_facets(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        cases = [
            ("TGRS Paper", "IEEE Transactions on Geoscience and Remote Sensing", "2024", b"a"),
            ("Remote Sensing Paper", "Remote Sensing", "2023", b"b"),
            ("ICML Paper", "ICML", "2025", b"c"),
            ("Unknown Venue Paper", "Some Unknown Venue", "2022", b"d"),
        ]
        for title, venue, year, marker in cases:
            response = client.post(
                "/api/papers/upload",
                data={"title": title, "venue": venue, "year": year},
                files={"file": (f"{title}.pdf", PDF_BYTES + marker, "application/pdf")},
            )
            assert response.status_code == 200, response.text

        partitions = {
            paper["title"]: paper["partition"]
            for paper in client.get("/api/papers").json()["items"]
        }
        assert partitions["TGRS Paper"] == "1区"
        assert partitions["Remote Sensing Paper"] == "2区"
        assert partitions["ICML Paper"] == "会议"
        assert partitions["Unknown Venue Paper"] == ""

        assert client.get("/api/papers?partition=1区").json()["total"] == 1
        assert client.get("/api/papers?partition=会议").json()["total"] == 1
        none = client.get("/api/papers?partition=none").json()
        assert none["total"] == 1
        assert none["items"][0]["title"] == "Unknown Venue Paper"

        assert client.get("/api/papers?year=2023").json()["total"] == 1
        venue_filtered = client.get(
            "/api/papers", params={"venue": "Remote Sensing"}
        ).json()
        assert venue_filtered["total"] == 1
        assert venue_filtered["items"][0]["title"] == "Remote Sensing Paper"

        payload = client.get("/api/papers").json()
        assert any(item["name"] == "Remote Sensing" for item in payload["venues"])
        assert any(item["year"] == 2023 for item in payload["years"])
        assert {item["value"] for item in payload["partitions"]} >= {"1区", "2区", "会议", "none"}


def test_content_search_and_fuzzy_title(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import Paper, PaperContent

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            data={"title": "Hyperspectral Graph Learning", "venue": "Remote Sensing", "year": "2024"},
            files={"file": ("content.pdf", PDF_BYTES + b"content", "application/pdf")},
        )
        assert response.status_code == 200, response.text

        with session_scope() as session:
            paper = session.query(Paper).one()
            session.add(
                PaperContent(
                    paper_id=paper.id,
                    content="We propose a superpixel graph attention network for hyperspectral classification.",
                    char_count=90,
                )
            )

        content_hit = client.get("/api/papers", params={"q": "superpixel"}).json()
        assert content_hit["total"] == 1
        assert content_hit["items"][0]["title"] == "Hyperspectral Graph Learning"

        multi_token = client.get("/api/papers", params={"q": "graph attention"}).json()
        assert multi_token["total"] == 1

        fuzzy = client.get("/api/papers", params={"q": "hyperspectrl"}).json()
        assert fuzzy["total"] == 1
        assert fuzzy["items"][0]["title"] == "Hyperspectral Graph Learning"


def test_duplicate_papers_are_rejected(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/papers/upload",
            data={
                "title": "Deep Learning for Hyperspectral Image Classification",
                "doi": "10.1109/TGRS.2024.123",
            },
            files={"file": ("paper-a.pdf", PDF_BYTES + b"a", "application/pdf")},
        )
        assert first.status_code == 200, first.text

        same_title = client.post(
            "/api/papers/upload",
            data={"title": "Deep Learning for Hyperspectral Image Classification"},
            files={"file": ("paper-b.pdf", PDF_BYTES + b"b", "application/pdf")},
        )
        assert same_title.status_code == 409
        assert "已在库中" in same_title.json()["detail"]

        same_content = client.post(
            "/api/papers/upload",
            data={"title": "A Different Title"},
            files={"file": ("paper-c.pdf", PDF_BYTES + b"a", "application/pdf")},
        )
        assert same_content.status_code == 409

        same_doi = client.post(
            "/api/papers/upload",
            data={
                "title": "Another Different Title",
                "doi": "https://doi.org/10.1109/TGRS.2024.123",
            },
            files={"file": ("paper-d.pdf", PDF_BYTES + b"d", "application/pdf")},
        )
        assert same_doi.status_code == 409

        assert client.get("/api/papers").json()["total"] == 1

        second = client.post(
            "/api/papers/upload",
            data={"title": "Remote Sensing Review"},
            files={"file": ("paper-e.pdf", PDF_BYTES + b"e", "application/pdf")},
        )
        assert second.status_code == 200
        conflict = client.patch(
            f"/api/papers/{second.json()['id']}",
            json={"title": "Deep Learning for Hyperspectral Image Classification"},
        )
        assert conflict.status_code == 409


def test_archive_skips_fuzzy_duplicate(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/papers/upload",
            data={"title": "A Novel Hyperspectral Method for Testing"},
            files={"file": ("original.pdf", PDF_BYTES + b"original", "application/pdf")},
        )
        assert first.status_code == 200

        archive = _zip_bytes([
            (
                "papers/Smith 等 - 2021 - A Novel Hyperspectral Method for Testin.pdf",
                PDF_BYTES + b"near-duplicate",
            )
        ])
        response = client.post(
            "/api/papers/upload-archive",
            files={"file": ("duplicates.zip", archive, "application/zip")},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["imported"] == 0
        assert result["skipped"] == 1
        assert client.get("/api/papers").json()["total"] == 1


def test_text_fingerprint_normalization():
    from hsi_platform.services.papers import text_fingerprint

    body = "This paper studies hyperspectral image classification with graph attention. " * 5
    assert text_fingerprint(body) == text_fingerprint(body.upper())
    assert text_fingerprint("too short") == ""


def test_duplicate_by_pdf_text(isolated_platform):
    import shutil

    import pytest
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is required")

    text = "\n".join(["This paper studies hyperspectral image classification with graph attention."] * 5)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/papers/upload",
            data={"title": "First Paper"},
            files={"file": ("first.pdf", _text_pdf(text, "v1"), "application/pdf")},
        )
        assert first.status_code == 200, first.text

        second = client.post(
            "/api/papers/upload",
            data={"title": "Completely Different Title"},
            files={"file": ("second.pdf", _text_pdf(text, "v2"), "application/pdf")},
        )
        assert second.status_code == 409
        assert "已在库中" in second.json()["detail"]
        assert client.get("/api/papers").json()["total"] == 1


def test_duplicate_report_checks_content_doi_and_title(isolated_platform):
    import shutil

    import pytest
    from fastapi.testclient import TestClient

    from hsi_platform.db import session_scope
    from hsi_platform.main import create_app
    from hsi_platform.models import Paper
    from hsi_platform.services.papers import attach_paper_content

    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is required")

    text = "\n".join(["This paper studies hyperspectral image classification with graph attention."] * 5)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/papers/upload",
            data={"title": "Shared Title", "doi": "10.1000/duplicate"},
            files={"file": ("first.pdf", _text_pdf(text, "v1"), "application/pdf")},
        )
        assert first.status_code == 200, first.text

        with session_scope() as session:
            duplicate = Paper(title="Shared Title", doi="10.1000/duplicate", year=2024)
            session.add(duplicate)
            session.flush()
            attach_paper_content(session, duplicate, text)

        report = client.get("/api/papers/duplicates").json()
        kinds = {group["kind"] for group in report["groups"]}
        assert {"content", "doi", "title"} <= kinds
        assert report["group_count"] >= 3


def test_keyword_filter_facets_and_detail(isolated_platform):
    import shutil

    import pytest
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    if shutil.which("pdftotext") is None:
        pytest.skip("pdftotext is required")

    superpixel_text = "\n".join([
        "This paper proposes a superpixel graph attention network for hyperspectral classification."
    ] * 5)
    mamba_text = "\n".join([
        "This paper proposes a mamba state space model for remote sensing segmentation."
    ] * 5)

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/papers/upload",
            data={"title": "Superpixel Paper", "venue": "Remote Sensing", "year": "2024"},
            files={"file": ("superpixel.pdf", _text_pdf(superpixel_text, "s"), "application/pdf")},
        )
        assert first.status_code == 200, first.text
        second = client.post(
            "/api/papers/upload",
            data={"title": "Mamba Paper", "venue": "Remote Sensing", "year": "2025"},
            files={"file": ("mamba.pdf", _text_pdf(mamba_text, "m"), "application/pdf")},
        )
        assert second.status_code == 200, second.text

        searched = client.get("/api/papers", params={"q": "superpixel"}).json()
        assert searched["total"] == 1
        assert searched["items"][0]["title"] == "Superpixel Paper"

        filtered = client.get("/api/papers", params={"keyword": "superpixel"}).json()
        assert filtered["total"] == 1
        item = filtered["items"][0]
        assert item["title"] == "Superpixel Paper"
        assert "superpixel" in item["keywords"]
        assert any(facet["name"] == "superpixel" for facet in filtered["keywords"])

        detail = client.get(f"/api/papers/{item['id']}").json()
        assert "superpixel" in detail["keywords"]

        all_papers = client.get("/api/papers").json()
        assert all_papers["keywords"]


def test_upload_auto_enriches_metadata(isolated_platform, monkeypatch):
    """Enrichment is part of upload, not a separate manual action."""
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app
    from hsi_platform.services.agent import literature

    seen: list[tuple[int, object]] = []

    def fake_enrich(session, paper, online=None):
        seen.append((paper.id, online))
        paper.authors = "Auto Author"
        return {"paper_id": paper.id, "changed": {"authors": {"old": "", "new": "Auto Author"}}}

    monkeypatch.setattr(literature, "enrich_paper", fake_enrich)
    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post(
            "/api/papers/upload",
            data={"title": "Automatic Metadata", "status": "unread"},
            files={"file": ("auto.pdf", _text_pdf("Automatic Metadata"), "application/pdf")},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["authors"] == "Auto Author"
        assert payload["adaptation"]["changed"]["authors"]["new"] == "Auto Author"
        assert any(online is None for _paper_id, online in seen)
