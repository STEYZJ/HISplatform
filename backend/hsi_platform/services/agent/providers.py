from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ...config import get_settings

# Orca is the agent runtime. The platform does not implement its own agent
# loop, routing, chat UI or tool protocol: it only detects the local Orca
# runtime and hands the browser its own web client (full Orca functionality).
_ORCA_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()


def _expand(value: str) -> str:
    return os.path.expandvars(os.path.expanduser(value or ""))


def _which(value: str) -> str | None:
    value = _expand(value)
    if not value:
        return None
    if os.sep in value:
        return value if os.path.isfile(value) and os.access(value, os.X_OK) else None
    return shutil.which(value)


def orca_binary() -> str | None:
    settings = get_settings()
    configured = settings.agent_orca_bin
    # On Linux "orca" can resolve to the GNOME screen reader. Prefer the
    # Orca IDE CLI or an explicit path.
    if configured in {"", "orca"}:
        for candidate in ("orca-ide", str(Path.home() / ".local" / "bin" / "orca")):
            found = shutil.which(candidate) if os.sep not in candidate else (
                candidate if Path(candidate).is_file() and os.access(candidate, os.X_OK) else None
            )
            if found and Path(found).resolve() != Path("/usr/bin/orca"):
                return found
    found = shutil.which(configured)
    if found and Path(found).resolve() != Path("/usr/bin/orca"):
        return found
    path = Path(_expand(configured))
    if configured and path.is_file() and os.access(path, os.X_OK) and path.resolve() != Path("/usr/bin/orca"):
        return str(path)
    return None


def workspace_path(configured: str = "") -> str:
    settings = get_settings()
    value = configured or settings.agent_workspace
    if not value:
        return str(settings.root_dir)
    path = Path(_expand(value))
    if not path.is_absolute():
        path = settings.root_dir / path
    return str(path.resolve())


def _orca_json(binary: str, args: list[str], cwd: str, timeout: int = 10) -> dict:
    try:
        result = subprocess.run(
            [binary, *args, "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except Exception:
        return {}
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def orca_state(force: bool = False) -> dict:
    """Runtime, workspace and installed-agent state for the Orca web client."""
    binary = orca_binary()
    if not binary:
        return {
            "installed": False,
            "ready": False,
            "binary": "",
            "version": "",
            "workspace": "",
            "worktree_id": "",
            "agents": [],
            "detail": "未找到 Orca；请先从 https://orca.dev/download 安装，或在设置中配置 HISPLATFORM_AGENT_ORCA_BIN",
        }
    now = time.monotonic()
    cached = _ORCA_CACHE.get(binary)
    if cached and not force and now - cached[0] < 30:
        return cached[1]
    with _LOCK:
        cached = _ORCA_CACHE.get(binary)
        if cached and not force and time.monotonic() - cached[0] < 30:
            return cached[1]
        workspace = workspace_path()
        with ThreadPoolExecutor(max_workers=3) as pool:
            status_future = pool.submit(_orca_json, binary, ["status"], workspace)
            worktree_future = pool.submit(_orca_json, binary, ["worktree", "current"], workspace)
            agents_future = pool.submit(_orca_json, binary, ["agent", "installed"], workspace)
            status = status_future.result()
            worktree = worktree_future.result()
            agents_data = agents_future.result()
        runtime = ((status.get("result") or {}).get("runtime") or {})
        reachable = bool(runtime.get("reachable"))
        current = ((worktree.get("result") or {}).get("worktree") or {})
        agents = [
            {"id": item.get("id"), "name": item.get("name")}
            for item in ((agents_data.get("result") or {}).get("agents") or [])
            # ZCode's interactive TUI is broken in this build (loads a .ts
            # source); it works headlessly via `zcode -p` and is used by the
            # platform's automatic task worker instead.
            if item.get("id") and item.get("id") != "zcode"
        ]
        detail = "Orca 运行时未运行"
        if reachable and current.get("path"):
            detail = (
                "运行时 ready · 工作区 "
                f"{current.get('displayName') or current.get('branch') or current.get('path')}"
            )
        elif reachable:
            detail = (
                "运行时 ready，但当前仓库未注册为 Orca 工作区；"
                f"先运行 orca repo add --path {workspace}"
            )
        elif runtime.get("state"):
            detail = f"Orca 运行时状态: {runtime.get('state')}"
        state = {
            "installed": True,
            "ready": bool(reachable and current.get("path")),
            "binary": binary,
            "version": runtime.get("appVersion", ""),
            "workspace": current.get("path", ""),
            "worktree_id": current.get("id", ""),
            "agents": agents,
            "detail": detail,
        }
        _ORCA_CACHE[binary] = (time.monotonic(), state)
        return state


def orca_web_client(address: str = "") -> dict:
    """Return Orca's own web-client URL, including its one-time pairing data.

    The URL grants full Orca control, so callers must be authenticated editors.
    """
    binary = orca_binary()
    if not binary:
        raise ValueError("未找到 Orca；请先安装 Orca 并启动")
    state = orca_state(force=True)
    if not state.get("ready"):
        raise ValueError(state.get("detail") or "Orca 未就绪")
    address = (address or "").strip()
    if address in {"localhost", "testserver"} or not address:
        address = "127.0.0.1"
    if len(address) > 255:
        raise ValueError("非法地址")
    # Do not cache this URL: the pairing token is consumed by the web client,
    # so reusing it after a page refresh makes Orca reset the connection.
    data = _orca_json(
        binary,
        ["pair", "--address", address],
        workspace_path(),
        timeout=20,
    )
    result = data.get("result") or {}
    url = result.get("webClientUrl") or ""
    if not data.get("ok") or not url:
        message = (data.get("error") or {}).get("message") or "Orca 没有返回 Web 客户端地址"
        raise ValueError(str(message))
    return {
        "url": url,
        "endpoint": result.get("endpoint") or "",
        "device_id": result.get("deviceId") or "",
        "address": address,
        "version": state.get("version", ""),
        "agents": state.get("agents", []),
        "workspace": state.get("workspace", ""),
    }
