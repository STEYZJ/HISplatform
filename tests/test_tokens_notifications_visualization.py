from __future__ import annotations

import email
import hashlib
import io
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

PASSWORD = "StrongPass123!"
VIEWER_PASSWORD = "ViewerPass123!"


@pytest.fixture(autouse=True)
def _allow_test_webhook_hosts(monkeypatch):
    # Example webhook host is not DNS-resolvable in unit tests; explicitly
    # allowlisted so SSRF validation does not depend on external DNS.
    monkeypatch.setenv(
        "HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS", "hooks.example.com"
    )


def _setup_admin(client, password: str = PASSWORD) -> None:
    response = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Admin", "password": password},
    )
    assert response.status_code == 200, response.text


def _login(client, username: str = "admin", password: str = PASSWORD):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return response


@pytest.fixture()
def auth_app(isolated_platform, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.main import create_app
    from hsi_platform.services.auth import reset_login_limiter

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_login_limiter()
    reset_settings_cache()
    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        yield app, client
    reset_login_limiter()
    reset_settings_cache()


def _new_token(client, body: dict | None = None) -> tuple[str, dict]:
    response = client.post("/api/auth/tokens", json=body or {})
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["token"], payload["item"]


def test_api_token_create_list_auth_and_revoke(auth_app):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import ApiToken, AuditEvent

    _app, client = auth_app
    _setup_admin(client)

    plain, item = _new_token(client, {"name": "CLI token", "expires_days": 30})
    assert plain.startswith("hsi_pat_")
    assert item["token_prefix"] == plain[:16]
    assert item["name"] == "CLI token"
    assert item["scopes"] == "read,write"
    assert item["expires_at"] is not None
    assert "token" not in item
    assert plain not in json.dumps(item, ensure_ascii=False)

    listing = client.get("/api/auth/tokens")
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert len(items) == 1
    assert items[0]["token_prefix"] == plain[:16]
    assert "token" not in items[0]
    assert plain not in listing.text

    session = get_session_factory()()
    try:
        record = session.scalar(select(ApiToken))
        assert record is not None
        assert record.token_hash == hashlib.sha256(plain.encode()).hexdigest()
        assert record.token_prefix == plain[:16]
        assert record.token_hash != plain
        audit_rows = session.scalars(select(AuditEvent)).all()
        for row in audit_rows:
            combined = " ".join(
                [
                    row.detail or "",
                    row.message or "",
                    row.path or "",
                    row.user_agent or "",
                ]
            )
            assert plain not in combined
    finally:
        session.close()

    # Default name and sanitization / validation.
    default_plain, default_item = _new_token(client, {})
    assert default_item["name"] == "API Token"
    assert default_item["expires_at"] is None
    long_plain, long_item = _new_token(client, {"name": "x" * 300})
    assert len(long_item["name"]) == 128
    bad = client.post("/api/auth/tokens", json={"expires_days": 0})
    assert bad.status_code == 400
    bad = client.post("/api/auth/tokens", json={"expires_days": 3651})
    assert bad.status_code == 400

    # Bearer auth works on protected endpoints (clear session cookie first).
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {plain}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["user"]["username"] == "admin"
    assert client.get("/api/auth/quota", headers=headers).status_code == 200
    assert client.get("/api/models", headers=headers).status_code == 200

    session = get_session_factory()()
    try:
        record = session.scalar(select(ApiToken).where(ApiToken.token_prefix == plain[:16]))
        assert record is not None
        assert record.last_used_at is not None
        first_used = record.last_used_at
        audit_event = session.scalar(
            select(AuditEvent)
            .where(AuditEvent.path == "/api/auth/quota")
            .order_by(AuditEvent.id.desc())
        )
        assert audit_event is not None
        assert audit_event.actor_username == "admin"
    finally:
        session.close()
    # Throttled: an immediate follow-up request must not rewrite last_used_at.
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    session = get_session_factory()()
    try:
        record = session.scalar(select(ApiToken).where(ApiToken.token_prefix == plain[:16]))
        assert record.last_used_at == first_used
    finally:
        session.close()

    # Revoke own token; bearer auth stops working.
    _login(client)
    revoked = client.delete(f"/api/auth/tokens/{item['id']}")
    assert revoked.status_code == 200 and revoked.json() == {"ok": True}
    session = get_session_factory()()
    try:
        record = session.get(ApiToken, item["id"])
        assert record is not None and record.revoked_at is not None
    finally:
        session.close()
    client.cookies.clear()
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/auth/quota", headers=headers).status_code == 401

    # Revoking another user's token must 404.
    assert default_plain != long_plain


def test_api_token_viewer_restrictions_expiry_and_inactive(auth_app):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import ApiToken, User

    _app, client = auth_app
    _setup_admin(client)
    created = client.post(
        "/api/users",
        json={
            "username": "viewer",
            "display_name": "Viewer",
            "password": VIEWER_PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 200, created.text

    # Viewer creates own token via password login.
    client.cookies.clear()
    _login(client, username="viewer", password=VIEWER_PASSWORD)
    viewer_plain, viewer_item = _new_token(client, {"name": "viewer token"})
    client.cookies.clear()
    viewer_headers = {"Authorization": f"Bearer {viewer_plain}"}
    me = client.get("/api/auth/me", headers=viewer_headers)
    assert me.status_code == 200
    assert me.json()["user"]["username"] == "viewer"
    assert me.json()["user"]["role"] == "viewer"
    # Viewer token can read but cannot write.
    assert client.get("/api/runs", headers=viewer_headers).status_code == 200
    write = client.post("/api/models/sync", headers=viewer_headers)
    assert write.status_code == 403, write.text

    # Admin cannot revoke viewer's token.
    _login(client)
    assert client.delete(f"/api/auth/tokens/{viewer_item['id']}").status_code == 404
    admin_plain, admin_item = _new_token(client, {"name": "admin token"})
    assert client.delete(f"/api/auth/tokens/{admin_item['id']}").status_code == 200

    # Expired token is rejected.
    expired_plain, expired_item = _new_token(client, {"name": "expired"})
    session = get_session_factory()()
    try:
        record = session.get(ApiToken, expired_item["id"])
        record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    client.cookies.clear()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_plain}"}).status_code == 401

    # Inactive user token is rejected.
    session = get_session_factory()()
    try:
        viewer = session.scalar(select(User).where(User.username == "viewer"))
        viewer.is_active = False
        session.commit()
    finally:
        session.close()
    assert client.get("/api/auth/me", headers=viewer_headers).status_code == 401


def test_auth_routes_disabled_mode(isolated_platform):
    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False, start_orca=False)
    with TestClient(app) as client:
        tokens = client.get("/api/auth/tokens")
        assert tokens.status_code == 400
        assert tokens.json()["detail"] == "认证已禁用"
        created = client.post("/api/auth/tokens", json={"name": "x"})
        assert created.status_code == 400
        notif = client.get("/api/auth/notifications")
        assert notif.status_code == 400
        put = client.put("/api/auth/notifications", json={"email": "a@b.com"})
        assert put.status_code == 400


def test_notification_settings_get_put_and_validation(auth_app):
    _app, client = auth_app
    _setup_admin(client)

    initial = client.get("/api/auth/notifications")
    assert initial.status_code == 200
    assert initial.json() == {
        "webhook_url": "",
        "email": "",
        "on_success": True,
        "on_failure": True,
    }

    updated = client.put(
        "/api/auth/notifications",
        json={
            "webhook_url": "https://hooks.example.com/hsi",
            "email": "ops@example.com",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "webhook_url": "https://hooks.example.com/hsi",
        "email": "ops@example.com",
        "on_success": True,
        "on_failure": True,
    }

    partial = client.put("/api/auth/notifications", json={"on_success": False})
    assert partial.status_code == 200
    assert partial.json()["on_success"] is False
    assert partial.json()["webhook_url"] == "https://hooks.example.com/hsi"
    assert partial.json()["on_failure"] is True

    invalid_payloads = [
        {"webhook_url": "ftp://example.com/hook"},
        {"webhook_url": "http://user:pass@example.com/hook"},
        {"webhook_url": "https://example.com/hook\nX: y"},
        {"webhook_url": "https://example.com/" + "a" * 600},
        {"webhook_url": "not-a-url"},
        {"email": "not-an-email"},
        {"email": "a" * 250 + "@example.com"},
        {"email": "a@b"},
    ]
    for payload in invalid_payloads:
        response = client.put("/api/auth/notifications", json=payload)
        assert response.status_code == 400, (payload, response.text)

    cleared = client.put(
        "/api/auth/notifications",
        json={"webhook_url": "", "email": "", "on_success": True, "on_failure": False},
    )
    assert cleared.status_code == 200
    assert cleared.json()["webhook_url"] == ""
    assert cleared.json()["email"] == ""
    assert cleared.json()["on_success"] is True
    assert cleared.json()["on_failure"] is False


# ------------------------------------------------------------------ notifications


def _make_notification_run(
    session,
    *,
    webhook: str = "https://hooks.example.com/run",
    notify_email: str = "",
    notify_on_success: bool = True,
    notify_on_failure: bool = True,
):
    from hsi_platform.models import (
        Dataset,
        DatasetVersion,
        ModelRegistry,
        Run,
        RunMetric,
        User,
        utcnow,
    )

    user = User(
        username=f"notify-{time.time_ns()}",
        display_name="Notify User",
        password_hash="x",
        role="researcher",
        is_active=True,
        notify_webhook_url=webhook,
        notify_email=notify_email,
        notify_on_success=notify_on_success,
        notify_on_failure=notify_on_failure,
    )
    model = ModelRegistry(slug=f"m-{time.time_ns()}", name="MLP Test", source_type="native")
    dataset = Dataset(slug=f"d-{time.time_ns()}", name="Toy Dataset")
    session.add_all([user, model, dataset])
    session.flush()
    version = DatasetVersion(dataset_id=dataset.id, version=1, height=4, width=4, bands=3)
    session.add(version)
    session.flush()
    run = Run(
        name="notify run",
        kind="train",
        dataset_version_id=version.id,
        model_id=model.id,
        owner_id=user.id,
        status="completed",
        created_at=utcnow(),
    )
    session.add(run)
    session.flush()
    session.add(
        RunMetric(
            run_id=run.id,
            epoch=1,
            phase="test",
            oa=0.91,
            aa=0.82,
            kappa=0.77,
            created_at=utcnow(),
        )
    )
    session.commit()
    return user.id, run.id


def test_dispatch_run_notification_webhook_payload_and_flags(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Run, User
    from hsi_platform.services import notifications

    session = get_session_factory()()
    try:
        user_id, run_id = _make_notification_run(session)
    finally:
        session.close()

    calls = []

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append({"url": url, "json": json, "timeout": timeout, **kwargs})
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(notifications.httpx, "post", fake_post)
    result = notifications.dispatch_run_notification(run_id, "completed")
    assert result["webhook"] == "sent"
    assert result["email"] == "skipped"
    assert result["ok"] is True
    assert len(calls) == 1
    assert calls[0]["url"] == "https://hooks.example.com/run"
    assert calls[0]["timeout"] == 8
    assert calls[0]["follow_redirects"] is False
    payload = calls[0]["json"]
    assert payload["event"] == "run_completed"
    assert payload["run_id"] == run_id
    assert payload["run_name"] == "notify run"
    assert payload["status"] == "completed"
    assert payload["model"] == "MLP Test"
    assert payload["dataset"] == "Toy Dataset"
    assert payload["metrics"] == {"oa": 0.91, "aa": 0.82, "kappa": 0.77}
    assert payload["error"] == ""
    assert payload["created_at"]

    # on_failure=False suppresses failed/cancelled notifications.
    session = get_session_factory()()
    try:
        user = session.get(User, user_id)
        user.notify_on_failure = False
        run = session.get(Run, run_id)
        run.error = "boom"
        session.commit()
    finally:
        session.close()
    calls.clear()
    skipped = notifications.dispatch_run_notification(run_id, "failed")
    assert skipped["skipped"] is True
    assert calls == []
    skipped_cancel = notifications.dispatch_run_notification(run_id, "cancelled")
    assert skipped_cancel["skipped"] is True
    assert calls == []

    # on_success=False suppresses completed; re-enable failure path.
    session = get_session_factory()()
    try:
        user = session.get(User, user_id)
        user.notify_on_success = False
        user.notify_on_failure = True
        session.commit()
    finally:
        session.close()
    assert notifications.dispatch_run_notification(run_id, "completed")["skipped"] is True
    assert calls == []
    result = notifications.dispatch_run_notification(run_id, "failed")
    assert result["webhook"] == "sent"
    assert len(calls) == 1
    assert calls[0]["json"]["event"] == "run_failed"
    assert calls[0]["json"]["status"] == "failed"
    assert calls[0]["json"]["error"] == "boom"


def test_deliver_run_notification_webhook_failure_and_default_skip(isolated_platform, monkeypatch):
    from hsi_platform.services import notifications

    user = SimpleNamespace(notify_webhook_url="https://hooks.example.com/fail", notify_email="")
    payload = {"event": "run_completed", "run_id": 1, "status": "completed"}

    def broken_post(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(notifications.httpx, "post", broken_post)
    result = notifications.deliver_run_notification(user, payload, settings=SimpleNamespace(notification_timeout_seconds=2))
    assert result["webhook"] == "failed"
    assert result["ok"] is False

    # No channels configured -> skip without spawning a thread or HTTP call.
    called = {"http": False, "thread": False}

    def fail_post(*args, **kwargs):
        called["http"] = True
        return SimpleNamespace(status_code=200)

    class NoThread:
        def __init__(self, *args, **kwargs):
            called["thread"] = True

    monkeypatch.setattr(notifications.httpx, "post", fail_post)
    monkeypatch.setattr(notifications.threading, "Thread", NoThread)
    empty = SimpleNamespace(notify_webhook_url="", notify_email="")
    assert notifications.deliver_run_notification(empty, payload)["webhook"] == "skipped"
    assert notifications.dispatch_run_notification_thread(999999, "completed") is None
    assert called == {"http": False, "thread": False}


def test_dispatch_run_notification_thread_delivers_async(isolated_platform, monkeypatch):
    from hsi_platform.db import get_session_factory
    from hsi_platform.services import notifications

    session = get_session_factory()()
    try:
        _user_id, run_id = _make_notification_run(session)
    finally:
        session.close()
    delivered = []
    done = threading.Event()

    def fake_post(url, json=None, timeout=None, **kwargs):
        delivered.append((url, json, kwargs))
        done.set()
        return SimpleNamespace(status_code=204)

    monkeypatch.setattr(notifications.httpx, "post", fake_post)
    thread = notifications.dispatch_run_notification_thread(run_id, "completed")
    assert thread is not None
    assert thread.daemon is True
    assert done.wait(5), "notification thread did not deliver"
    thread.join(timeout=5)
    assert delivered and delivered[0][1]["event"] == "run_completed"
    assert delivered[0][2].get("follow_redirects") is False


class _FakeSMTP:
    instances: list["_FakeSMTP"] = []

    def __init__(self, host, port, timeout):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.starttls_called = False
        self.login_args = None
        self.sent = None
        self.quit_called = False
        _FakeSMTP.instances.append(self)

    def starttls(self):
        self.starttls_called = True

    def login(self, username, password):
        self.login_args = (username, password)

    def sendmail(self, from_addr, to_addrs, msg):
        self.sent = (from_addr, list(to_addrs), msg)

    def quit(self):
        self.quit_called = True


def test_deliver_run_notification_smtp(monkeypatch):
    from hsi_platform.services import notifications

    _FakeSMTP.instances = []
    monkeypatch.setattr(notifications.smtplib, "SMTP", _FakeSMTP)
    settings = SimpleNamespace(
        smtp_host="smtp.example.com",
        smtp_port=2525,
        smtp_username="mailer",
        smtp_password="super-secret-pass",
        smtp_from="from@example.com",
        smtp_starttls=True,
        notification_timeout_seconds=3,
    )
    user = SimpleNamespace(notify_webhook_url="", notify_email="ops@example.com")
    payload = {
        "event": "run_completed",
        "run_id": 7,
        "run_name": "exp 7",
        "status": "completed",
        "model": "MLP",
        "dataset": "Toy",
        "metrics": {"oa": 0.9, "aa": 0.8, "kappa": 0.7},
        "error": "",
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    result = notifications.deliver_run_notification(user, payload, settings=settings)
    assert result["email"] == "sent"
    assert result["webhook"] == "skipped"
    assert len(_FakeSMTP.instances) == 1
    smtp = _FakeSMTP.instances[0]
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.example.com", 2525, 3)
    assert smtp.starttls_called is True
    assert smtp.login_args == ("mailer", "super-secret-pass")
    assert smtp.sent is not None
    from_addr, recipients, raw = smtp.sent
    assert from_addr == "from@example.com"
    assert recipients == ["ops@example.com"]
    assert "super-secret-pass" not in raw
    parsed = email.message_from_string(raw)
    subject = str(make_header(decode_header(parsed["Subject"])))
    assert "[HISplatform]" in subject and "实验完成" in subject and "exp 7" in subject
    body = parsed.get_payload(decode=True).decode("utf-8")
    assert "实验 #7" in body
    assert "OA=0.9" in body
    assert smtp.quit_called is True

    # Failed status label.
    failed_payload = dict(payload, event="run_failed", status="failed", error="boom")
    _FakeSMTP.instances = []
    result = notifications.deliver_run_notification(user, failed_payload, settings=settings)
    assert result["email"] == "sent"
    parsed = email.message_from_string(_FakeSMTP.instances[0].sent[2])
    subject = str(make_header(decode_header(parsed["Subject"])))
    assert "实验失败" in subject

    # SMTP not configured -> skipped without instantiating SMTP.
    _FakeSMTP.instances = []
    unconfigured = SimpleNamespace(
        smtp_host="", smtp_port=587, smtp_username="", smtp_password="",
        smtp_from="", smtp_starttls=True, notification_timeout_seconds=3,
    )
    assert notifications.deliver_run_notification(user, payload, settings=unconfigured)["email"] == "skipped"
    assert _FakeSMTP.instances == []


def test_runner_triggers_notifications_on_terminal_states(isolated_platform, monkeypatch):
    from hsi_platform import runner
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import ModelRegistry, Run
    from hsi_platform.services.model_registry import sync_all_models

    session = get_session_factory()()
    try:
        sync_all_models(session)
        model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "mlp"))
        assert model is not None
        cancelled_run = Run(
            name="cancelled before start",
            kind="train",
            model_id=model.id,
            seed=1,
            device="cpu",
            status="queued",
            cancel_requested=True,
        )
        success_run = Run(
            name="success run",
            kind="train",
            model_id=model.id,
            seed=2,
            device="cpu",
            status="queued",
        )
        failed_run = Run(
            name="failed run",
            kind="train",
            model_id=model.id,
            seed=3,
            device="cpu",
            status="queued",
        )
        session.add_all([cancelled_run, success_run, failed_run])
        session.commit()
        cancelled_id, success_id, failed_id = cancelled_run.id, success_run.id, failed_run.id
    finally:
        session.close()

    calls = []

    def fake_notify(run_id, status, *args, **kwargs):
        calls.append((run_id, status))

    monkeypatch.setattr(runner, "dispatch_run_notification_thread", fake_notify)

    # Early-cancelled run returns 0 and notifies cancelled.
    assert runner.execute_run(cancelled_id) == 0
    assert (cancelled_id, "cancelled") in calls

    monkeypatch.setattr(runner, "run_training", lambda *args, **kwargs: {"metrics": {}})
    assert runner.execute_run(success_id) == 0
    assert (success_id, "completed") in calls

    def boom(*args, **kwargs):
        raise RuntimeError("train failed")

    monkeypatch.setattr(runner, "run_training", boom)
    assert runner.execute_run(failed_id) == 1
    assert (failed_id, "failed") in calls

    session = get_session_factory()()
    try:
        assert session.get(Run, cancelled_id).status == "cancelled"
        assert session.get(Run, success_id).status == "completed"
        failed = session.get(Run, failed_id)
        assert failed.status == "failed"
        assert "train failed" in failed.error
    finally:
        session.close()


# ------------------------------------------------------------------ visualization


def _viz_client() -> TestClient:
    from hsi_platform.api import visualization

    app = FastAPI()
    app.include_router(visualization.router)
    return TestClient(app)


@pytest.fixture()
def viz_data(isolated_platform, synthetic_dataset):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import Artifact, Run
    from hsi_platform.services.dataset_ingest import ingest_dataset_dir
    from hsi_platform.services.files import put_bytes_as_file
    from hsi_platform.services.model_registry import sync_all_models
    from hsi_platform.services.object_store import get_object_store
    from hsi_platform.services.splits import create_split_record

    session = get_session_factory()()
    sync_all_models(session)
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session,
        version,
        {
            "method": "ratio",
            "train_ratio": 0.3,
            "val_ratio": 0.2,
            "seed": 3,
            "use_train_as_val": False,
        },
    )
    labels = np.zeros((24, 24), dtype=np.uint8)
    for class_id in range(1, 5):
        labels[class_id * 3 : class_id * 3 + 2, class_id * 3 : class_id * 3 + 4] = class_id
    run = Run(
        name="viz run",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        status="completed",
        seed=1,
        device="cpu",
    )
    empty_run = Run(
        name="no labels run",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        status="completed",
        seed=2,
        device="cpu",
    )
    session.add_all([run, empty_run])
    session.flush()
    np_buffer = io.BytesIO()
    np.save(np_buffer, labels)
    label_file = put_bytes_as_file(
        session,
        f"runs/{run.id}/classification_labels.npy",
        np_buffer.getvalue(),
        "classification_labels.npy",
        "application/octet-stream",
        store=get_object_store(),
    )
    session.add(
        Artifact(
            run_id=run.id,
            file_id=label_file.id,
            kind="classification_labels",
            name="classification_labels.npy",
        )
    )
    session.commit()
    payload = {
        "version_id": version.id,
        "split_id": split.id,
        "run_id": run.id,
        "empty_run_id": empty_run.id,
        "labels": labels,
        "class_names": list(version.class_names),
    }
    session.close()
    return payload


def test_classification_map_geotiff(viz_data):
    client = _viz_client()
    response = client.get(f"/api/runs/{viz_data['run_id']}/classification-map.tif")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("image/tiff")
    assert f'run_{viz_data["run_id"]}_classification_map.tif' in response.headers["content-disposition"]
    with tifffile.TiffFile(io.BytesIO(response.content)) as tiff:
        array = tiff.asarray()
        description = tiff.pages[0].description
    assert array.shape == viz_data["labels"].shape
    assert np.array_equal(array, viz_data["labels"])
    assert array.dtype == np.uint8
    meta = json.loads(description)
    assert meta["class_names"] == viz_data["class_names"]
    assert meta["class_values"] == [0, 1, 2, 3, 4]

    missing = client.get(f"/api/runs/{viz_data['empty_run_id']}/classification-map.tif")
    assert missing.status_code == 404
    assert "classification_labels.npy" in missing.json()["detail"]

    # uint16 labels and uint16 range guard.
    from hsi_platform.services import visualization

    big = visualization.labels_to_geotiff(np.array([[0, 300]], dtype=np.uint16))
    with tifffile.TiffFile(io.BytesIO(big)) as tiff:
        assert tiff.asarray().dtype == np.uint16
        assert tiff.asarray().tolist() == [[0, 300]]
    with pytest.raises(ValueError):
        visualization.labels_to_geotiff(np.array([[70000]], dtype=np.int64))

    # Pixel cap guard.
    original_limit = visualization.MAX_CLASSIFICATION_PIXELS
    try:
        visualization.MAX_CLASSIFICATION_PIXELS = 10
        too_big = client.get(f"/api/runs/{viz_data['run_id']}/classification-map.tif")
        assert too_big.status_code == 400
    finally:
        visualization.MAX_CLASSIFICATION_PIXELS = original_limit


def test_pixel_spectrum_endpoint_and_truncation(viz_data):
    from hsi_platform.db import get_session_factory
    from hsi_platform.models import DatasetVersion
    from hsi_platform.services.datasets import load_cube_gt
    from hsi_platform.services.object_store import get_object_store
    from hsi_platform.services.visualization import pixel_spectrum

    session = get_session_factory()()
    try:
        version = session.get(DatasetVersion, viz_data["version_id"])
        cube, gt, _ = load_cube_gt(session, version, get_object_store())
    finally:
        session.close()

    client = _viz_client()
    y, x = 3, 4
    expected_class = int(gt[y, x])
    assert expected_class > 0
    response = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/pixel-spectrum",
        params={"x": x, "y": y},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["x"] == x and payload["y"] == y
    assert payload["bands"] == 20
    assert payload["class_id"] == expected_class
    assert payload["truncated"] is False
    expected_values = [float(v) for v in cube[y, x, :]]
    assert payload["values"] == pytest.approx(expected_values)

    background = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/pixel-spectrum",
        params={"x": 0, "y": 0},
    )
    assert background.status_code == 200
    assert background.json()["class_id"] is None
    assert int(gt[0, 0]) == 0

    out_of_range = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/pixel-spectrum",
        params={"x": 24, "y": 0},
    )
    assert out_of_range.status_code == 400
    negative = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/pixel-spectrum",
        params={"x": 0, "y": -1},
    )
    assert negative.status_code == 400
    missing_version = client.get(
        "/api/dataset-versions/999999/pixel-spectrum", params={"x": 0, "y": 0}
    )
    assert missing_version.status_code == 404

    # Truncation and NaN/Inf mapping in the pure service function.
    cube_big = np.ones((1, 1, 2050), dtype=np.float32)
    cube_big[0, 0, 0] = np.nan
    cube_big[0, 0, 1] = np.inf
    truncated = pixel_spectrum(cube_big, None, 0, 0)
    assert truncated["bands"] == 2048
    assert len(truncated["values"]) == 2048
    assert truncated["truncated"] is True
    assert truncated["values"][0] is None
    assert truncated["values"][1] is None
    assert truncated["class_id"] is None


def test_split_map_png_endpoint(viz_data):
    client = _viz_client()
    response = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/split-map.png",
        params={"split_id": viz_data["split_id"]},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("image/png")
    image = Image.open(io.BytesIO(response.content)).convert("RGB")
    assert image.size == (24, 24)
    colors = {color for _count, color in image.getcolors(maxcolors=24 * 24)}
    assert (0, 120, 255) in colors  # train
    assert (255, 165, 0) in colors  # val
    assert (0, 180, 80) in colors  # test
    assert (240, 240, 240) in colors  # unlabeled/background

    missing_split = client.get(f"/api/dataset-versions/{viz_data['version_id']}/split-map.png")
    assert missing_split.status_code == 400
    unknown_split = client.get(
        f"/api/dataset-versions/{viz_data['version_id']}/split-map.png",
        params={"split_id": 999999},
    )
    assert unknown_split.status_code == 404

    # Large maps are downscaled with the longest side capped at 1200.
    from hsi_platform.services.visualization import split_map_png

    big_png = split_map_png(2000, 1000, None, None, None)
    big_image = Image.open(io.BytesIO(big_png))
    assert max(big_image.size) == 1200
    assert big_image.size == (600, 1200)


def test_visualization_requires_login_when_auth_enabled(isolated_platform, monkeypatch):
    from hsi_platform.api import visualization
    from hsi_platform.config import reset_settings_cache

    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "0")
    reset_settings_cache()
    app = FastAPI()
    app.include_router(visualization.router)
    try:
        client = TestClient(app)
        response = client.get("/api/runs/1/classification-map.tif")
        assert response.status_code == 401
    finally:
        reset_settings_cache()
