#!/usr/bin/env python3
"""HISplatform 轻量 Python SDK 与命令行工具。

仅依赖标准库与 httpx。既可作为库使用，也可直接运行：

    python sdk/hsi_client.py health
    python sdk/hsi_client.py runs list --status completed
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8010"
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


class HSIClientError(Exception):
    """HTTP / 网络 / 等待超时等 SDK 错误。"""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.detail = detail

    def __str__(self) -> str:
        return self.message


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    cleaned = {key: value for key, value in params.items() if value is not None}
    return cleaned or None


def _format_detail(detail: Any) -> str:
    if detail is None:
        return ""
    if isinstance(detail, str):
        return detail
    try:
        return json.dumps(detail, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(detail)


def _extract_detail(response: httpx.Response) -> Any:
    try:
        payload = response.json()
    except (ValueError, TypeError):
        text = response.text or ""
        return text[:1000] if text else None
    if isinstance(payload, dict) and "detail" in payload:
        return payload["detail"]
    return payload


class HSIClient:
    """HISplatform REST API 客户端。"""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        resolved_base = (
            base_url
            or os.environ.get("HISPLATFORM_BASE_URL")
            or DEFAULT_BASE_URL
        )
        self.base_url = str(resolved_base).rstrip("/")
        if token:
            resolved_token = token
        else:
            resolved_token = (
                os.environ.get("HISPLATFORM_TOKEN")
                or os.environ.get("API_TOKEN")
                or ""
            )
        self.token = resolved_token or None
        self.timeout = timeout
        if http_client is not None:
            self._client = http_client
        else:
            headers = {"Accept": "application/json"}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            kwargs: dict[str, Any] = {
                "base_url": self.base_url,
                "headers": headers,
                "timeout": timeout,
            }
            if transport is not None:
                kwargs["transport"] = transport
            self._client = httpx.Client(**kwargs)

    # ------------------------------------------------------------------ low level
    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise HSIClientError(
                f"请求失败: {type(exc).__name__}: {exc}",
                status_code=None,
                detail=str(exc),
            ) from exc
        if response.status_code >= 400:
            detail = _extract_detail(response)
            message = f"HTTP {response.status_code}"
            detail_text = _format_detail(detail)
            if detail_text:
                message = f"{message}: {detail_text}"
            raise HSIClientError(
                message,
                status_code=response.status_code,
                detail=detail,
            )
        return response

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise HSIClientError(
                "服务端响应不是有效的 JSON",
                status_code=response.status_code,
                detail=(response.text or "")[:500],
            ) from exc

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> "HSIClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------ endpoints
    def health(self) -> dict[str, Any]:
        return self._json(self._request("GET", "/api/health"))

    def me(self) -> dict[str, Any]:
        return self._json(self._request("GET", "/api/auth/me"))

    def list_models(self) -> Any:
        return self._json(self._request("GET", "/api/models"))

    def list_datasets(self) -> Any:
        return self._json(self._request("GET", "/api/datasets"))

    def list_runs(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._json(
            self._request("GET", "/api/runs", params=_clean_params(params))
        )

    def get_run(self, run_id: int | str) -> dict[str, Any]:
        return self._json(self._request("GET", f"/api/runs/{run_id}"))

    def upload_dataset(
        self,
        name: str,
        paths: Any,
        slug: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(paths, (str, os.PathLike)):
            path_list = [paths]
        else:
            path_list = list(paths)
        if not path_list:
            raise HSIClientError("paths 不能为空")
        data: dict[str, Any] = {"name": name}
        if slug:
            data["slug"] = slug
        try:
            with ExitStack() as stack:
                files = []
                for item in path_list:
                    path = Path(item)
                    handle = stack.enter_context(open(path, "rb"))
                    files.append(
                        ("files", (path.name, handle, "application/octet-stream"))
                    )
                response = self._request(
                    "POST", "/api/datasets/upload", data=data, files=files
                )
        except OSError as exc:
            raise HSIClientError(f"无法读取上传文件: {exc}", detail=str(exc)) from exc
        return self._json(response)

    def create_run(
        self, payload: dict[str, Any] | None = None, **fields: Any
    ) -> dict[str, Any]:
        body = dict(payload or {})
        body.update(fields)
        return self._json(self._request("POST", "/api/runs", json=body))

    def submit_sweep(
        self, payload: dict[str, Any] | None = None, **fields: Any
    ) -> dict[str, Any]:
        body = dict(payload or {})
        body.update(fields)
        return self._json(self._request("POST", "/api/runs/sweep", json=body))

    def wait_run(
        self,
        run_id: int | str,
        timeout: float = 600.0,
        poll: float = 2.0,
    ) -> dict[str, Any]:
        poll_interval = max(0.0, float(poll))
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            run = self.get_run(run_id)
            status = ""
            if isinstance(run, dict):
                status = str(run.get("status") or "").lower()
            if status in TERMINAL_STATUSES:
                return run
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HSIClientError(
                    f"等待实验 {run_id} 超时（最后状态: {status or 'unknown'}）",
                    status_code=None,
                    detail={"run_id": run_id, "status": status},
                )
            time.sleep(min(poll_interval, remaining) if poll_interval > 0 else 0.0)

    def get_benchmarks(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._json(
            self._request("GET", "/api/benchmarks", params=_clean_params(params))
        )

    def download_benchmark_export(
        self,
        format: str = "csv",
        params: dict[str, Any] | None = None,
        dest: str | os.PathLike | None = None,
    ) -> bytes | Path:
        query: dict[str, Any] = dict(params or {})
        query["format"] = format
        response = self._request(
            "GET", "/api/benchmarks/export", params=_clean_params(query)
        )
        content = response.content
        if dest is not None:
            target = Path(dest)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            return target
        return content

    def download_run_bundle(
        self,
        run_id: int | str,
        dest: str | os.PathLike,
        include_checkpoints: bool = True,
        *,
        include_artifacts: bool | None = None,
        light: bool | None = None,
    ) -> Path:
        params: dict[str, Any] = {"include_checkpoints": bool(include_checkpoints)}
        if include_artifacts is not None:
            params["include_artifacts"] = bool(include_artifacts)
        if light is not None:
            params["light"] = bool(light)
        response = self._request(
            "GET", f"/api/runs/{run_id}/bundle", params=params
        )
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(response.content)
        return target

    def import_run_bundle(self, path: str | os.PathLike) -> dict[str, Any]:
        source = Path(path)
        try:
            with open(source, "rb") as handle:
                response = self._request(
                    "POST",
                    "/api/runs/import-bundle",
                    files={"file": (source.name, handle, "application/zip")},
                )
        except OSError as exc:
            raise HSIClientError(f"无法读取实验包: {exc}", detail=str(exc)) from exc
        return self._json(response)


# ---------------------------------------------------------------------- CLI


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-url", default=argparse.SUPPRESS)
    parser.add_argument("--token", default=argparse.SUPPRESS)
    parser.add_argument("--http-timeout", type=float, default=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hsi-client",
        description="HISplatform Python SDK / 命令行客户端",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("HISPLATFORM_BASE_URL") or DEFAULT_BASE_URL,
        help="平台地址（默认 http://127.0.0.1:8010 或 HISPLATFORM_BASE_URL）",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="个人 API Token（默认读取 HISPLATFORM_TOKEN / API_TOKEN）",
    )
    parser.add_argument(
        "--http-timeout",
        type=float,
        default=30.0,
        help="单次 HTTP 请求超时秒数（默认 30）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    health_parser = sub.add_parser("health", help="检查平台健康状态")
    _add_common_options(health_parser)
    me_parser = sub.add_parser("me", help="查看当前登录用户")
    _add_common_options(me_parser)
    models_parser = sub.add_parser("models", help="列出模型")
    _add_common_options(models_parser)

    # runs
    runs_parser = sub.add_parser("runs", help="实验查询/等待")
    _add_common_options(runs_parser)
    runs_sub = runs_parser.add_subparsers(dest="runs_command", required=True)
    runs_list = runs_sub.add_parser("list", help="列出实验")
    _add_common_options(runs_list)
    runs_list.add_argument("--status")
    runs_list.add_argument("--model-id", type=int)
    runs_list.add_argument("--dataset-id", type=int)
    runs_list.add_argument("--stage")
    runs_list.add_argument("--kind")
    runs_list.add_argument("--q")
    runs_list.add_argument("--seed", type=int)
    runs_list.add_argument("--limit", type=int)
    runs_list.add_argument("--offset", type=int)
    runs_list.add_argument("--sort-by")
    runs_list.add_argument("--sort-dir")
    runs_get = runs_sub.add_parser("get", help="查看实验详情")
    _add_common_options(runs_get)
    runs_get.add_argument("run_id", type=int)
    runs_wait = runs_sub.add_parser("wait", help="等待实验结束")
    _add_common_options(runs_wait)
    runs_wait.add_argument("run_id", type=int)
    runs_wait.add_argument("--timeout", type=float, default=600.0)
    runs_wait.add_argument("--poll", type=float, default=2.0)

    # datasets
    datasets_parser = sub.add_parser("datasets", help="数据集操作")
    _add_common_options(datasets_parser)
    datasets_sub = datasets_parser.add_subparsers(
        dest="datasets_command", required=True
    )
    datasets_list = datasets_sub.add_parser("list", help="列出数据集")
    _add_common_options(datasets_list)
    datasets_upload = datasets_sub.add_parser("upload", help="上传数据集")
    _add_common_options(datasets_upload)
    datasets_upload.add_argument("--name", required=True)
    datasets_upload.add_argument("--files", nargs="+", action="extend", required=True)
    datasets_upload.add_argument("--slug")

    # benchmarks
    benchmarks = sub.add_parser("benchmarks", help="基准矩阵与导出")
    _add_common_options(benchmarks)
    benchmarks.add_argument("--format", choices=["csv", "markdown", "latex"])
    benchmarks.add_argument("--output", "-o")
    benchmarks.add_argument("--metric", choices=["oa", "aa", "kappa"], default="oa")
    benchmarks.add_argument("--model-family")
    benchmarks.add_argument("--source-type")
    benchmarks.add_argument("--dataset-slug")
    benchmarks.add_argument("--stage")
    benchmarks.add_argument("--since")
    benchmarks.add_argument("--until")
    benchmarks.add_argument("--min-runs", type=int)
    benchmarks.add_argument("--q")

    # bundle
    bundle = sub.add_parser("bundle", help="实验包导出/导入")
    _add_common_options(bundle)
    bundle_sub = bundle.add_subparsers(dest="bundle_command", required=True)
    bundle_download = bundle_sub.add_parser("download", help="下载实验包")
    _add_common_options(bundle_download)
    bundle_download.add_argument("run_id", type=int)
    bundle_download.add_argument("--output", "-o", required=True)
    bundle_download.add_argument("--no-checkpoints", action="store_true")
    bundle_import = bundle_sub.add_parser("import", help="导入实验包")
    _add_common_options(bundle_import)
    bundle_import.add_argument("path")

    return parser


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _run_command(client: HSIClient, args: argparse.Namespace) -> int:
    command = args.command
    if command == "health":
        _print_json(client.health())
        return 0
    if command == "me":
        _print_json(client.me())
        return 0
    if command == "models":
        _print_json(client.list_models())
        return 0
    if command == "runs":
        if args.runs_command == "list":
            params = {
                "status": args.status,
                "model_id": args.model_id,
                "dataset_id": args.dataset_id,
                "stage": args.stage,
                "kind": args.kind,
                "q": args.q,
                "seed": args.seed,
                "limit": args.limit,
                "offset": args.offset,
                "sort_by": args.sort_by,
                "sort_dir": args.sort_dir,
            }
            _print_json(client.list_runs(params))
            return 0
        if args.runs_command == "get":
            _print_json(client.get_run(args.run_id))
            return 0
        if args.runs_command == "wait":
            run = client.wait_run(
                args.run_id, timeout=args.timeout, poll=args.poll
            )
            _print_json(run)
            return 0
    if command == "datasets":
        if args.datasets_command == "list":
            _print_json(client.list_datasets())
            return 0
        if args.datasets_command == "upload":
            result = client.upload_dataset(
                args.name, args.files, slug=args.slug
            )
            _print_json(result)
            return 0
    if command == "benchmarks":
        params = {
            "metric": args.metric,
            "model_family": args.model_family,
            "source_type": args.source_type,
            "dataset_slug": args.dataset_slug,
            "stage": args.stage,
            "since": args.since,
            "until": args.until,
            "min_runs": args.min_runs,
            "q": args.q,
        }
        if args.format or args.output:
            fmt = args.format or "csv"
            content = client.download_benchmark_export(
                fmt, params, dest=args.output
            )
            if args.output:
                _print_json(
                    {
                        "ok": True,
                        "format": fmt,
                        "output": str(Path(args.output)),
                        "bytes": len(content) if isinstance(content, bytes) else None,
                    }
                )
            else:
                if isinstance(content, bytes):
                    sys.stdout.write(content.decode("utf-8", errors="replace"))
                else:
                    sys.stdout.write(str(content))
                if not str(content).endswith("\n"):
                    sys.stdout.write("\n")
            return 0
        _print_json(client.get_benchmarks(params))
        return 0
    if command == "bundle":
        if args.bundle_command == "download":
            target = client.download_run_bundle(
                args.run_id,
                args.output,
                include_checkpoints=not args.no_checkpoints,
            )
            _print_json(
                {
                    "ok": True,
                    "output": str(target),
                    "bytes": target.stat().st_size if target.exists() else None,
                }
            )
            return 0
        if args.bundle_command == "import":
            _print_json(client.import_run_bundle(args.path))
            return 0
    raise HSIClientError(f"未知命令: {command}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    client: HSIClient | None = None
    try:
        client = HSIClient(
            base_url=args.base_url,
            token=args.token,
            timeout=float(args.http_timeout),
        )
        return _run_command(client, args)
    except HSIClientError as exc:
        _print_error(exc)
        return 1
    finally:
        if client is not None:
            client.close()


def _print_error(exc: HSIClientError) -> None:
    payload = {
        "error": str(exc),
        "status_code": exc.status_code,
        "detail": exc.detail,
    }
    print(json.dumps(payload, ensure_ascii=False, default=str), file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
