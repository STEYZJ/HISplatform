from __future__ import annotations


def test_audit_logs_record_reads_and_writes(isolated_platform):
    from fastapi.testclient import TestClient

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        response = client.post("/api/models/sync")
        assert response.status_code == 200, response.text

        payload = client.get("/api/audit-logs", params={"q": "/api/models/sync"}).json()
        assert payload["total"] >= 1
        assert any(
            item["method"] == "POST" and item["path"] == "/api/models/sync"
            for item in payload["items"]
        )

        client.get("/api/models")
        client.get("/api/models")
        reads = client.get("/api/audit-logs", params={"q": "/api/models", "method": "GET"}).json()
        assert reads["total"] == 1
        assert reads["items"][0]["path"] == "/api/models"

        failed = client.get("/api/audit-logs", params={"result": "failed"}).json()
        assert failed["total"] == 0
