from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

SDK_DIR = Path(__file__).resolve().parents[1] / "sdk"
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

import hsi_client  # noqa: E402
from hsi_client import HSIClient, HSIClientError  # noqa: E402


def _client(handler, token: str | None = None, **kwargs) -> HSIClient:
    return HSIClient(
        base_url="http://api.test",
        token=token,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_basic_endpoints_headers_and_params():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/api/health":
            return httpx.Response(200, json={"ok": True, "version": "0.1.0"})
        if path == "/api/auth/me":
            return httpx.Response(200, json={"user": {"username": "alice"}})
        if path == "/api/models":
            return httpx.Response(200, json=[{"id": 1, "slug": "mlp"}])
        if path == "/api/datasets":
            return httpx.Response(200, json=[{"id": 2, "slug": "toy"}])
        if path == "/api/runs":
            return httpx.Response(200, json={"items": [], "total": 0})
        if path == "/api/runs/42":
            return httpx.Response(200, json={"id": 42, "status": "completed"})
        return httpx.Response(404, json={"detail": "not found"})

    with _client(handler, token="hsi_pat_test") as client:
        assert client.health()["ok"] is True
        assert client.me()["user"]["username"] == "alice"
        assert client.list_models()[0]["slug"] == "mlp"
        assert client.list_datasets()[0]["slug"] == "toy"
        assert client.list_runs({"status": "completed", "limit": 5, "model_id": None}) == {
            "items": [],
            "total": 0,
        }
        assert client.get_run(42)["status"] == "completed"

    assert all(r.headers.get("authorization") == "Bearer hsi_pat_test" for r in requests)
    runs_params = requests[4].url.params
    assert runs_params["status"] == "completed"
    assert runs_params["limit"] == "5"
    assert "model_id" not in runs_params
    assert requests[5].url.path == "/api/runs/42"


def test_env_token_resolution(monkeypatch):
    monkeypatch.delenv("HISPLATFORM_TOKEN", raising=False)
    monkeypatch.delenv("API_TOKEN", raising=False)
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"ok": True})

    # No token -> no Authorization header.
    with _client(handler) as client:
        client.health()
    assert seen[-1] is None

    monkeypatch.setenv("HISPLATFORM_TOKEN", "hsi_pat_env")
    with _client(handler) as client:
        assert client.token == "hsi_pat_env"
        client.health()
    assert seen[-1] == "Bearer hsi_pat_env"

    # Explicit token wins over environment.
    with _client(handler, token="hsi_pat_explicit") as client:
        client.health()
    assert seen[-1] == "Bearer hsi_pat_explicit"

    # API_TOKEN fallback.
    monkeypatch.delenv("HISPLATFORM_TOKEN")
    monkeypatch.setenv("API_TOKEN", "hsi_pat_alt")
    with _client(handler) as client:
        client.health()
    assert seen[-1] == "Bearer hsi_pat_alt"


def test_upload_dataset_multipart(tmp_path):
    file_a = tmp_path / "toy_cube.mat"
    file_b = tmp_path / "toy_gt.mat"
    file_a.write_bytes(b"HELLO-CUBE")
    file_b.write_bytes(b"HELLO-GT")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["content_type"] = request.headers.get("content-type", "")
        captured["body"] = request.content
        return httpx.Response(200, json={"id": 7, "slug": "toy-api"})

    with _client(handler, token="t") as client:
        result = client.upload_dataset("Toy API", [file_a, file_b], slug="toy-api")
    assert result["id"] == 7
    assert captured["path"] == "/api/datasets/upload"
    assert captured["content_type"].startswith("multipart/form-data")
    body = captured["body"]
    assert b'name="name"' in body and b"Toy API" in body
    assert b'name="slug"' in body and b"toy-api" in body
    assert b'filename="toy_cube.mat"' in body and b"HELLO-CUBE" in body
    assert b'filename="toy_gt.mat"' in body and b"HELLO-GT" in body

    # A single path string is accepted as well.
    def single_handler(request: httpx.Request) -> httpx.Response:
        assert b'filename="toy_cube.mat"' in request.content
        return httpx.Response(200, json={"id": 8})

    with _client(single_handler) as client:
        assert client.upload_dataset("Toy", str(file_a))["id"] == 8


def test_create_run_submit_sweep_wait_run(monkeypatch):
    bodies: list[tuple[str, dict]] = []
    run_statuses = ["queued", "running", "completed"]
    sleep_calls: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/runs" and request.method == "POST":
            bodies.append((path, json.loads(request.content)))
            return httpx.Response(200, json={"runs": [{"id": 1}]})
        if path == "/api/runs/sweep":
            bodies.append((path, json.loads(request.content)))
            return httpx.Response(200, json={"runs": [{"id": 2}], "total": 1})
        if path == "/api/runs/9":
            status = run_statuses.pop(0) if len(run_statuses) > 1 else run_statuses[0]
            return httpx.Response(200, json={"id": 9, "status": status})
        return httpx.Response(404, json={"detail": "not found"})

    monkeypatch.setattr(hsi_client.time, "sleep", lambda seconds: sleep_calls.append(seconds))
    with _client(handler) as client:
        created = client.create_run(
            {
                "dataset_version_id": 1,
                "split_id": 2,
                "model_id": 3,
                "params": {"lr": 0.1},
            },
            seed=7,
        )
        assert created["runs"][0]["id"] == 1
        sweep = client.submit_sweep(
            model_id=3,
            dataset_version_id=1,
            split_id=2,
            sweep={"lr": [0.1, 0.01]},
            seeds=[1, 2],
        )
        assert sweep["total"] == 1
        waited = client.wait_run(9, timeout=10, poll=0.25)
    assert waited["status"] == "completed"
    assert bodies[0] == (
        "/api/runs",
        {
            "dataset_version_id": 1,
            "split_id": 2,
            "model_id": 3,
            "params": {"lr": 0.1},
            "seed": 7,
        },
    )
    assert bodies[1][0] == "/api/runs/sweep"
    assert bodies[1][1]["sweep"] == {"lr": [0.1, 0.01]}
    assert bodies[1][1]["seeds"] == [1, 2]
    assert sleep_calls == [0.25, 0.25]

    # Timeout raises HSIClientError with detail.
    def always_running(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 9, "status": "running"})

    with _client(always_running) as client:
        with pytest.raises(HSIClientError) as exc_info:
            client.wait_run(9, timeout=0, poll=0.01)
    exc = exc_info.value
    assert exc.status_code is None
    assert "超时" in str(exc)
    assert exc.detail["run_id"] == 9


def test_error_mapping():
    def not_found(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "Run not found"})

    with _client(not_found) as client:
        with pytest.raises(HSIClientError) as exc_info:
            client.get_run(123)
    exc = exc_info.value
    assert exc.status_code == 404
    assert exc.detail == "Run not found"
    assert "Run not found" in str(exc)
    assert "404" in str(exc)

    def validation_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": [{"loc": ["body"], "msg": "bad"}]})

    with _client(validation_error) as client:
        with pytest.raises(HSIClientError) as exc_info:
            client.create_run({"foo": 1})
    assert exc_info.value.status_code == 422
    assert isinstance(exc_info.value.detail, list)
    assert "bad" in str(exc_info.value)

    def network_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with _client(network_error) as client:
        with pytest.raises(HSIClientError) as exc_info:
            client.health()
    assert exc_info.value.status_code is None
    assert "请求失败" in str(exc_info.value)

    def bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>oops</html>")

    with _client(bad_json) as client:
        with pytest.raises(HSIClientError) as exc_info:
            client.health()
    assert "JSON" in str(exc_info.value)


def test_benchmarks_and_bundle_methods(tmp_path):
    requests: list[httpx.Request] = []
    zip_file = tmp_path / "upload.zip"
    zip_file.write_bytes(b"PK-UPLOAD-ZIP")

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/api/benchmarks":
            return httpx.Response(200, json={"ranking": [], "filters": {}})
        if path == "/api/benchmarks/export":
            return httpx.Response(200, content=b"model,oa\nmlp,0.9\n")
        if path == "/api/runs/5/bundle":
            return httpx.Response(200, content=b"PK-BUNDLE-DATA")
        if path == "/api/runs/import-bundle":
            return httpx.Response(200, json={"run": {"id": 9}, "imported": {}})
        return httpx.Response(404, json={"detail": "not found"})

    with _client(handler) as client:
        benchmarks = client.get_benchmarks({"metric": "oa", "min_runs": 2, "q": None})
        assert benchmarks["ranking"] == []
        raw = client.download_benchmark_export("csv", {"metric": "kappa", "q": None})
        assert raw == b"model,oa\nmlp,0.9\n"
        dest = tmp_path / "bench" / "out.csv"
        saved = client.download_benchmark_export("markdown", {"metric": "oa"}, dest=dest)
        assert saved == dest and dest.read_bytes() == raw

        bundle_dest = tmp_path / "bundles" / "run-5.zip"
        saved_bundle = client.download_run_bundle(5, bundle_dest, include_checkpoints=False)
        assert saved_bundle == bundle_dest
        assert bundle_dest.read_bytes() == b"PK-BUNDLE-DATA"
        imported = client.import_run_bundle(zip_file)
        assert imported["run"]["id"] == 9

    benchmark_params = requests[0].url.params
    assert benchmark_params["metric"] == "oa" and benchmark_params["min_runs"] == "2"
    assert "q" not in benchmark_params
    export_params = requests[1].url.params
    assert export_params["format"] == "csv" and export_params["metric"] == "kappa"
    assert requests[3].url.path == "/api/runs/5/bundle"
    assert requests[3].url.params["include_checkpoints"] == "false"
    import_request = requests[4]
    assert import_request.method == "POST"
    assert import_request.headers["content-type"].startswith("multipart/form-data")
    assert b'name="file"' in import_request.content
    assert b'filename="upload.zip"' in import_request.content
    assert b"PK-UPLOAD-ZIP" in import_request.content


def test_cli_parser_parses_commands():
    parser = hsi_client.build_parser()

    args = parser.parse_args(
        [
            "--base-url",
            "http://cli.local",
            "--token",
            "hsi_pat_cli",
            "runs",
            "get",
            "3",
        ]
    )
    assert args.command == "runs" and args.runs_command == "get"
    assert args.run_id == 3
    assert args.base_url == "http://cli.local"
    assert args.token == "hsi_pat_cli"

    wait_args = parser.parse_args(["runs", "wait", "5", "--timeout", "12", "--poll", "0.5"])
    assert wait_args.timeout == 12 and wait_args.poll == 0.5

    upload_args = parser.parse_args(
        ["datasets", "upload", "--name", "Toy", "--files", "a.mat", "b.mat", "--slug", "toy"]
    )
    assert upload_args.name == "Toy"
    assert upload_args.files == ["a.mat", "b.mat"]
    assert upload_args.slug == "toy"

    bench_args = parser.parse_args(
        ["benchmarks", "--format", "csv", "--output", "bench.csv", "--metric", "kappa"]
    )
    assert bench_args.format == "csv" and bench_args.output == "bench.csv"
    assert bench_args.metric == "kappa"

    bundle_dl = parser.parse_args(["bundle", "download", "7", "--output", "run.zip"])
    assert bundle_dl.run_id == 7 and bundle_dl.output == "run.zip"
    bundle_import = parser.parse_args(["bundle", "import", "run.zip"])
    assert bundle_import.path == "run.zip"

    # Global options also work after the subcommand.
    health_args = parser.parse_args(["health", "--base-url", "http://after.local"])
    assert health_args.base_url == "http://after.local"


def test_cli_main_dispatches_and_handles_errors(tmp_path, monkeypatch, capsys):
    requests: list[httpx.Request] = []
    responses: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path in responses:
            return responses[path]
        if path == "/api/runs/3":
            return httpx.Response(200, json={"id": 3, "status": "completed"})
        if path == "/api/benchmarks/export":
            return httpx.Response(200, content=b"model,oa\nmlp,0.9\n")
        if path == "/api/runs/5/bundle":
            return httpx.Response(200, content=b"PK-DATA")
        if path == "/api/runs/import-bundle":
            return httpx.Response(200, json={"run": {"id": 11}})
        if path == "/api/datasets/upload":
            return httpx.Response(200, json={"id": 4})
        return httpx.Response(404, json={"detail": "not found"})

    real_client = hsi_client.HSIClient
    captured_init: dict = {}

    def fake_client(**kwargs):
        captured_init.update(kwargs)
        return real_client(
            base_url=kwargs.get("base_url"),
            token=kwargs.get("token"),
            timeout=kwargs.get("timeout", 30.0),
            transport=httpx.MockTransport(handler),
        )

    monkeypatch.setattr(hsi_client, "HSIClient", fake_client)

    rc = hsi_client.main(
        ["--base-url", "http://cli.local", "--token", "hsi_pat_cli", "runs", "get", "3"]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["id"] == 3
    assert captured_init["base_url"] == "http://cli.local"
    assert captured_init["token"] == "hsi_pat_cli"
    assert requests[-1].headers["authorization"] == "Bearer hsi_pat_cli"

    rc = hsi_client.main(["runs", "wait", "3", "--timeout", "5", "--poll", "0.1"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "completed"

    out_file = tmp_path / "bench.csv"
    rc = hsi_client.main(
        ["benchmarks", "--format", "csv", "--output", str(out_file), "--metric", "kappa"]
    )
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["output"] == str(out_file)
    assert out_file.read_bytes() == b"model,oa\nmlp,0.9\n"
    assert requests[-1].url.params["format"] == "csv"
    assert requests[-1].url.params["metric"] == "kappa"

    bundle_file = tmp_path / "run-5.zip"
    rc = hsi_client.main(["bundle", "download", "5", "--output", str(bundle_file), "--no-checkpoints"])
    assert rc == 0
    assert bundle_file.read_bytes() == b"PK-DATA"
    assert requests[-1].url.params["include_checkpoints"] == "false"
    assert json.loads(capsys.readouterr().out)["output"] == str(bundle_file)

    upload_file = tmp_path / "toy.mat"
    upload_file.write_bytes(b"MATDATA")
    rc = hsi_client.main(
        ["datasets", "upload", "--name", "Toy", "--files", str(upload_file)]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["id"] == 4
    assert b"MATDATA" in requests[-1].content

    import_file = tmp_path / "import.zip"
    import_file.write_bytes(b"PK-IMPORT")
    rc = hsi_client.main(["bundle", "import", str(import_file)])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["run"]["id"] == 11

    responses["/api/runs/404"] = httpx.Response(404, json={"detail": "Run not found"})
    rc = hsi_client.main(["runs", "get", "404"])
    assert rc == 1
    err = capsys.readouterr()
    payload = json.loads(err.err)
    assert payload["status_code"] == 404
    assert "Run not found" in payload["error"]
