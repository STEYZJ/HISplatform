from __future__ import annotations

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _upload(client, *, title: str, authors: str, venue: str, year: str, tags: str, marker: bytes):
    return client.post(
        "/api/papers/upload",
        data={
            "title": title,
            "authors": authors,
            "venue": venue,
            "year": year,
            "tags": tags,
        },
        files={"file": (f"{title}.pdf", PDF_BYTES + marker, "application/pdf")},
    )


def test_knowledge_graph_nodes_and_cache(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = _upload(
            client,
            title="Graph Paper",
            authors="Alice Zhang, Bob Li",
            venue="Remote Sensing",
            year="2024",
            tags="graph, HSI",
            marker=b"a",
        )
        assert first.status_code == 200, first.text
        second = _upload(
            client,
            title="Mamba Paper",
            authors="Bob Li",
            venue="IEEE Transactions on Geoscience and Remote Sensing",
            year="2025",
            tags="mamba",
            marker=b"b",
        )
        assert second.status_code == 200, second.text

        payload = client.get("/api/knowledge/graph").json()
        assert payload["cached"] is False
        assert payload["stats"]["papers"] == 2
        assert payload["stats"]["authors"] == 2
        assert payload["stats"]["venues"] == 2
        assert payload["stats"]["tags"] == 3
        assert payload["stats"]["years"] == 2
        assert payload["stats"]["partitions"] == 2
        keywords = payload["stats"]["keywords"]
        assert keywords >= 1
        assert payload["stats"]["nodes"] == 13 + keywords
        assert payload["stats"]["edges"] == 12 + keywords

        node_ids = {node["id"] for node in payload["nodes"]}
        assert "paper:1" in node_ids
        assert "paper:2" in node_ids
        assert "author:alice zhang" in node_ids
        assert "author:bob li" in node_ids
        assert "venue:remote sensing" in node_ids
        assert "tag:graph" in node_ids
        assert "tag:hsi" in node_ids
        assert "tag:mamba" in node_ids
        assert "year:2024" in node_ids
        assert "partition:2区" in node_ids
        assert "partition:1区" in node_ids

        edge_types = {edge["type"] for edge in payload["edges"]}
        assert {"author", "venue", "tag", "year", "partition"} <= edge_types

        again = client.get("/api/knowledge/graph").json()
        assert again["cached"] is True

        paper_id = first.json()["id"]
        patched = client.patch(f"/api/papers/{paper_id}", json={"title": "Updated Graph Paper"})
        assert patched.status_code == 200

        updated = client.get("/api/knowledge/graph").json()
        assert updated["cached"] is False
        labels = {node["id"]: node["label"] for node in updated["nodes"]}
        assert labels[f"paper:{paper_id}"] == "Updated Graph Paper"

        third = _upload(
            client,
            title="Third Paper",
            authors="Carol Wu",
            venue="Remote Sensing",
            year="2024",
            tags="graph",
            marker=b"c",
        )
        assert third.status_code == 200
        grown = client.get("/api/knowledge/graph").json()
        assert grown["cached"] is False
        assert grown["stats"]["papers"] == 3

        removed = client.delete(f"/api/papers/{third.json()['id']}")
        assert removed.status_code == 200
        shrunk = client.get("/api/knowledge/graph").json()
        assert shrunk["cached"] is False
        assert shrunk["stats"]["papers"] == 2


def test_obsidian_vault_export(isolated_platform):
    import io
    import zipfile

    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        first = _upload(
            client,
            title="Graph Paper",
            authors="Alice Zhang, Bob Li",
            venue="Remote Sensing",
            year="2024",
            tags="graph, HSI",
            marker=b"a",
        )
        assert first.status_code == 200
        second = _upload(
            client,
            title="Mamba Paper",
            authors="Bob Li",
            venue="IEEE Transactions on Geoscience and Remote Sensing",
            year="2025",
            tags="mamba",
            marker=b"b",
        )
        assert second.status_code == 200

        response = client.get("/api/knowledge/obsidian")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/zip")
        assert "attachment" in response.headers["content-disposition"]

        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        assert "README.md" in names
        assert "知识库.md" in names
        assert "Papers/Graph Paper.md" in names
        assert "Papers/Mamba Paper.md" in names
        assert "Authors/Alice Zhang.md" in names
        assert "Authors/Bob Li.md" in names
        assert "Venues/Remote Sensing.md" in names
        assert "Tags/graph.md" in names
        assert "Tags/HSI.md" in names
        assert "Years/2024.md" in names
        assert "Partitions/2区.md" in names

        paper_note = archive.read("Papers/Graph Paper.md").decode("utf-8")
        assert "title: Graph Paper" in paper_note
        assert "type: paper" in paper_note
        assert "[[Authors/Alice Zhang]]" in paper_note
        assert "[[Venues/Remote Sensing]]" in paper_note
        assert "#论文库" in paper_note
        assert "#状态/unread" in paper_note

        author_note = archive.read("Authors/Alice Zhang.md").decode("utf-8")
        assert "[[Papers/Graph Paper" in author_note
        assert "paper_count: 1" in author_note

        index = archive.read("知识库.md").decode("utf-8")
        assert "[[Papers/Graph Paper" in index
