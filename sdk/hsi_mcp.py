#!/usr/bin/env python3
"""HISplatform MCP stdio 桥接。

面向只支持 stdio MCP 的客户端（Claude Desktop / Codex / 部分 Orca 配置等）：
本地启动后把每行 JSON-RPC 请求原样转发到平台的 ``POST /api/mcp``（需个人
API Token，权限范围包含 read/write/agent），再把响应写回 stdout。

仅依赖 Python 标准库：

    HISPLATFORM_BASE_URL=https://hsi.example.com \
    HISPLATFORM_TOKEN=hsi_pat_xxx \
    python sdk/hsi_mcp.py

也支持 --base-url / --token 参数，以及 HSI_API_URL / HSI_API_TOKEN 环境变量。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:8010"


def resolve_base_url(value: str | None = None) -> str:
    raw = (
        value
        or os.environ.get("HISPLATFORM_BASE_URL")
        or os.environ.get("HSI_API_URL")
        or DEFAULT_BASE_URL
    )
    return str(raw).strip().rstrip("/")


def resolve_token(value: str | None = None) -> str:
    return str(
        value
        or os.environ.get("HISPLATFORM_TOKEN")
        or os.environ.get("HSI_API_TOKEN")
        or os.environ.get("API_TOKEN")
        or ""
    ).strip()


def _error_payload(message: str, request_id: Any = None, code: int = -32000) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _detail_from_body(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return raw.decode("utf-8", errors="replace")[:500]
    if isinstance(payload, dict):
        if isinstance(payload.get("error"), dict):
            return str(payload["error"].get("message") or "")
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if detail is not None:
            try:
                return json.dumps(detail, ensure_ascii=False)
            except (TypeError, ValueError):
                return str(detail)
    return ""


class PlatformMcpBridge:
    """把 MCP stdio JSON-RPC 转发到平台 HTTP MCP 端点。"""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float = 300.0,
        opener=None,
    ) -> None:
        self.base_url = resolve_base_url(base_url)
        self.token = resolve_token(token)
        self.timeout = max(1.0, float(timeout))
        self.opener = opener or urllib.request.urlopen

    @property
    def endpoint(self) -> str:
        return f"{self.base_url}/api/mcp"

    def forward(self, message: Any) -> tuple[int, bytes]:
        data = json.dumps(message, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "hisplatform-mcp-stdio/0.1",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(
            self.endpoint, data=data, headers=headers, method="POST"
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = int(getattr(response, "status", 200) or 200)
                raw = response.read()
                return status, raw
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            except Exception:
                raw = b""
            return int(exc.code), raw
        except Exception as exc:
            raise RuntimeError(f"无法连接平台 MCP 端点: {exc}") from exc

    def handle_line(self, line: str) -> str | None:
        text = (line or "").strip()
        if not text:
            return None
        try:
            message = json.loads(text)
        except ValueError as exc:
            return json.dumps(
                _error_payload(f"Parse error: {exc}", None, -32700),
                ensure_ascii=False,
            )
        request_id = message.get("id") if isinstance(message, dict) else None
        try:
            status, raw = self.forward(message)
        except RuntimeError as exc:
            if isinstance(message, dict) and "id" not in message:
                return None
            return json.dumps(
                _error_payload(str(exc), request_id), ensure_ascii=False
            )
        if status == 202 and not raw.strip():
            return None
        if status >= 400:
            if isinstance(message, dict) and "id" not in message:
                return None
            detail = _detail_from_body(raw)
            message_text = f"平台 MCP HTTP {status}"
            if detail:
                message_text += f": {detail}"
            return json.dumps(
                _error_payload(message_text, request_id), ensure_ascii=False
            )
        body = raw.decode("utf-8", errors="replace").strip()
        return body or None

    def run(self, stdin=None, stdout=None) -> int:
        source = stdin or sys.stdin
        sink = stdout or sys.stdout
        for line in source:
            output = self.handle_line(line)
            if output:
                sink.write(output.rstrip("\n") + "\n")
                sink.flush()
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hsi-mcp",
        description="HISplatform MCP stdio 桥接（转发到平台 /api/mcp）",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="平台地址（默认 HISPLATFORM_BASE_URL / HSI_API_URL / http://127.0.0.1:8010）",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="个人 API Token（默认 HISPLATFORM_TOKEN / HSI_API_TOKEN / API_TOKEN）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="单次转发超时秒数（默认 300）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    bridge = PlatformMcpBridge(
        base_url=args.base_url, token=args.token, timeout=args.timeout
    )
    return bridge.run()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
