from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ...config import get_settings
from ..app_settings import get_setting
from .providers import orca_binary, orca_state
from .zcode_runner import sanitized_subprocess_env

logger = logging.getLogger(__name__)

STATE_FILE = "orca-runtime.json"


def _state_path() -> Path:
    path = get_settings().work_dir / "agent" / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _load_state() -> dict:
    path = _state_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class OrcaRuntimeManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._process: subprocess.Popen | None = None
        self._phase = "idle"
        self._detail = ""
        self._state: dict = _load_state()

    def _snapshot(self) -> dict:
        state = self._state or _load_state()
        owned = bool(state.get("owned"))
        pid = state.get("pid")
        endpoint = state.get("endpoint") or "ws://127.0.0.1:6768"
        phase = self._phase
        if phase == "idle":
            phase = "ready" if state.get("runtime_id") and _pid_alive(pid) else "off"
        return {
            "phase": phase,
            "owned": owned,
            "managed_by": "platform" if owned else ("external" if phase == "ready" else "none"),
            "pid": pid,
            "runtime_id": state.get("runtime_id", ""),
            "endpoint": endpoint,
            "version": state.get("version", ""),
            "detail": self._detail or state.get("detail", ""),
            "profile": state.get("profile", ""),
        }

    def snapshot(self) -> dict:
        return self._snapshot()

    def start(self) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self._snapshot()
            self._phase = "checking"
            self._detail = "检测 Orca 运行时"
            self._thread = threading.Thread(
                target=self._start_worker, daemon=True, name="orca-runtime-start"
            )
            self._thread.start()
        return self._snapshot()

    def _start_worker(self) -> None:
        settings = get_settings()
        mode = (settings.agent_orca_mode or "auto").lower()
        if mode == "off":
            self._phase, self._detail = "off", "Orca 自动启动已关闭"
            return
        probe = orca_state(force=True)
        if probe.get("ready"):
            self._state = {
                "owned": False,
                "runtime_id": "",
                "endpoint": self._endpoint_from_probe(),
                "version": probe.get("version", ""),
                "detail": probe.get("detail", ""),
            }
            self._phase, self._detail = "ready", "已连接现有 Orca"
            return
        if mode == "attach":
            self._phase, self._detail = "off", "Orca 未运行（attach 模式不启动）"
            return
        binary = orca_binary()
        if not binary:
            self._phase, self._detail = "failed", "未找到 Orca 可执行文件"
            return
        profile = (settings.agent_orca_profile or "").strip()
        env = sanitized_subprocess_env()
        env["NO_COLOR"] = "1"
        if profile:
            env["ORCA_USER_DATA_PATH"] = profile
        command = [
            binary,
            "serve",
            "--bind",
            "127.0.0.1",
            "--pairing-address",
            "127.0.0.1",
            "--json",
        ]
        log_path = settings.log_dir / "orca-serve.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._phase = "starting"
        self._detail = "正在启动 Orca"
        try:
            process = subprocess.Popen(
                command,
                cwd=str(settings.root_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
                close_fds=True,
            )
        except Exception as exc:
            self._phase, self._detail = "failed", f"启动 Orca 失败: {exc}"
            return
        self._process = process
        ready = threading.Event()
        readiness: dict[str, Any] = {}
        tail: list[str] = []

        def reader() -> None:
            assert process.stdout is not None
            with open(log_path, "a", encoding="utf-8") as log:
                for line in process.stdout:
                    stripped = line.strip()
                    tail.append(stripped)
                    del tail[:-30]
                    if stripped.startswith("{"):
                        try:
                            data = json.loads(stripped)
                        except json.JSONDecodeError:
                            data = None
                        if isinstance(data, dict) and data.get("type") == "orca_server_ready":
                            readiness.update(data)
                            secret = ((data.get("pairing") or {}).get("url")) or ""
                            safe = {
                                key: value for key, value in data.items()
                                if key != "pairing"
                            }
                            log.write(json.dumps(safe, ensure_ascii=False) + "\n")
                            log.flush()
                            ready.set()
                            continue
                    log.write(stripped + "\n")
                    log.flush()

        threading.Thread(target=reader, daemon=True, name="orca-serve-reader").start()
        if not ready.wait(timeout=max(20, settings.agent_orca_start_timeout)):
            self._terminate_process(process)
            self._phase = "failed"
            self._detail = "Orca 启动超时: " + " | ".join(tail[-3:])
            return
        endpoint = (
            readiness.get("boundEndpoint")
            or readiness.get("endpoint")
            or "ws://127.0.0.1:6768"
        )
        runtime_id = str(readiness.get("runtimeId") or "")
        state = {
            "owned": True,
            "mode": mode,
            "profile": profile,
            "binary": binary,
            "workspace": str(settings.root_dir),
            "pid": process.pid,
            "endpoint": endpoint,
            "runtime_id": runtime_id,
            "version": (readiness.get("health") or {}).get("buildVersion", ""),
            "started_at": time.time(),
        }
        self._state = state
        _save_state(state)
        orca_state(force=True)
        self._phase = "ready"
        self._detail = "平台已启动 Orca"
        logger.info("Orca runtime started (pid=%s, endpoint=%s)", process.pid, endpoint)

    def _endpoint_from_probe(self) -> str:
        settings = get_settings()
        profile = Path(settings.agent_orca_profile or Path.home() / ".config" / "orca")
        runtime_file = profile / "orca-runtime.json"
        try:
            data = json.loads(runtime_file.read_text(encoding="utf-8"))
            for transport in data.get("transports") or []:
                if transport.get("kind") == "websocket" and transport.get("endpoint"):
                    return str(transport["endpoint"])
        except (OSError, json.JSONDecodeError):
            pass
        return "ws://127.0.0.1:6768"

    def _terminate_process(self, process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=max(20, get_settings().agent_orca_stop_timeout))
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def stop(self) -> dict:
        state = self._state or _load_state()
        with self._lock:
            process = self._process
            if process is not None:
                self._terminate_process(process)
                self._process = None
            elif state.get("owned") and _pid_alive(state.get("pid")):
                try:
                    os.killpg(int(state["pid"]), signal.SIGTERM)
                except (ProcessLookupError, PermissionError, ValueError):
                    pass
            self._state = dict(state)
            self._state["owned"] = False
            self._phase = "off"
            self._detail = "平台已停止 Orca"
            try:
                _state_path().unlink(missing_ok=True)
            except OSError:
                pass
            orca_state(force=True)
            return {"stopped": bool(state.get("owned")), "detail": self._detail}

    def effective_endpoint(self) -> tuple[str, str]:
        endpoint = self._snapshot().get("endpoint") or "ws://127.0.0.1:6768"
        parsed = urlparse(endpoint)
        host = parsed.hostname or "127.0.0.1"
        if host in {"0.0.0.0", "::"}:
            host = "127.0.0.1"
        port = parsed.port or 6768
        return f"http://{host}:{port}", f"ws://{host}:{port}/?orca-client=web"


_MANAGER = OrcaRuntimeManager()


def get_orca_manager() -> OrcaRuntimeManager:
    return _MANAGER
