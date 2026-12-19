from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from ...config import get_settings
from ...db import get_session_factory
from ...models import AgentTask, utcnow
from ..app_settings import get_setting
from .task_specs import build_spec

KNOWN_ZCODE = Path.home() / ".zcode" / "server" / "bin" / "zcode"
_CURRENT_LOCK = threading.Lock()
_CURRENT_PROCESS: subprocess.Popen | None = None

_SENSITIVE_ENV_MARKERS = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "ACCESS_KEY",
    "PRIVATE_KEY",
    "API_KEY",
    "CREDENTIAL",
    "ENCRYPTION_KEY",
)
_SENSITIVE_ENV_EXACT = frozenset(
    {
        "HISPLATFORM_ALERT_WEBHOOK_URL",
        "HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "DEEPSEEK_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "STORAGE_ENCRYPTION_KEY",
        "SMTP_PASSWORD",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "OIDC_CLIENT_SECRET",
    }
)


def sanitized_subprocess_env() -> dict[str, str]:
    """Return a copy of os.environ without platform credentials/secrets.

    Used for both ZCode background tasks and the managed Orca runtime so a
    compromised or untrusted agent/terminal cannot read API keys, object store
    credentials, SMTP/OIDC secrets or encryption keys from the parent process.
    """
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = str(key).upper()
        if upper in _SENSITIVE_ENV_EXACT:
            continue
        if any(marker in upper for marker in _SENSITIVE_ENV_MARKERS):
            continue
        env[key] = value
    return env


def zcode_binary() -> str | None:
    settings = get_settings()
    configured = (settings.agent_zcode_bin or "").strip()
    if configured:
        path = Path(os.path.expanduser(os.path.expandvars(configured)))
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        found = shutil.which(configured)
        if found:
            return found
    if KNOWN_ZCODE.is_file():
        return str(KNOWN_ZCODE)
    return shutil.which("zcode")


def task_dir(task_id: int) -> Path:
    path = get_settings().work_dir / "agent" / "tasks" / str(task_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _parse_result(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _last_json_text(log_path: Path) -> str:
    if not log_path.is_file():
        return ""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    # ZCode --json prints one pretty-printed result object after optional
    # Node warnings. Try the largest JSON object starting at a line brace.
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            data, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            for key in ("response", "result", "text", "content", "message"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    for line in reversed(text.splitlines()[-200:]):
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            for key in ("response", "result", "text", "content", "message"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def run_task(task_id: int) -> dict[str, Any]:
    """Run one AgentTask through ZCode; return the task result payload."""
    settings = get_settings()
    Session = get_session_factory()
    with Session() as session:
        task = session.get(AgentTask, task_id)
        if task is None:
            raise ValueError("任务不存在")
        binary = zcode_binary()
        if not binary:
            raise RuntimeError("未找到 ZCode；请配置 HISPLATFORM_AGENT_ZCODE_BIN")
        spec = build_spec(task)
        directory = task_dir(task_id)
        spec_path = directory / "spec.md"
        spec_path.write_text(spec, encoding="utf-8")
        (directory / "context.json").write_text(
            json.dumps(
                {
                    "task_id": task.id,
                    "kind": task.kind,
                    "target_type": task.target_type,
                    "target_id": task.target_id,
                    "title": task.title,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        mode = str(get_setting(session, "autopilot.zcode_mode"))
        timeout = int(get_setting(session, "autopilot.task_timeout_sec"))
        model = str(get_setting(session, "autopilot.zcode_model") or "").strip()
        workspace = str(settings.root_dir)
        log_path = directory / "agent.log"
        command = [
            binary,
            "-p",
            f"Read and execute the task spec at {spec_path}",
            "--cwd",
            workspace,
            "--json",
            "--mode",
            mode,
            "--locale",
            "zh-CN",
        ]
        env = sanitized_subprocess_env()
        env["PYTHONPATH"] = os.pathsep.join(
            [str(settings.root_dir / "backend"), env.get("PYTHONPATH", "")]
        ).strip(os.pathsep)
        env["HISPLATFORM_AGENT_TASK_ID"] = str(task_id)
        env["HISPLATFORM_AGENT_TASK_DIR"] = str(directory)
        env["NO_COLOR"] = "1"
        # Orca/IDE terminals may export dev-time Node options; the packaged
        # ZCode headless entry must not try to load TypeScript sources.
        env.pop("NODE_OPTIONS", None)
        env.pop("TS_NODE_PROJECT", None)
        env["NODE_ENV"] = "production"
        if model:
            # ZCode versions that support model selection read this env.
            env["ZCODE_MODEL"] = model
        started = time.time()
        with open(log_path, "ab", buffering=0) as log:
            process = subprocess.Popen(
                command,
                cwd=workspace,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            global _CURRENT_PROCESS
            with _CURRENT_LOCK:
                _CURRENT_PROCESS = process
            try:
                process.wait(timeout=max(60, timeout))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                raise RuntimeError(f"ZCode 任务超时（{timeout}s）")
        with _CURRENT_LOCK:
            _CURRENT_PROCESS = None
        duration = round(time.time() - started, 1)
        result_path = directory / "result.json"
        result = _parse_result(result_path)
        if result:
            result.setdefault("duration_sec", duration)
            result.setdefault("log", str(log_path))
            result.setdefault("agent", "zcode")
            if process.returncode != 0 and result.get("status") != "failed":
                result["status"] = "failed"
                result.setdefault("error", f"ZCode 退出码 {process.returncode}")
            return result
        text = _last_json_text(log_path)
        if process.returncode == 0 and text:
            return {
                "status": "succeeded",
                "summary": text[:4000],
                "changed": {},
                "duration_sec": duration,
                "log": str(log_path),
                "agent": "zcode",
            }
        raise RuntimeError(
            f"ZCode 任务失败（退出码 {process.returncode}），未生成 result.json；日志：{log_path}"
        )


def cancel_current() -> None:
    """Terminate the currently running ZCode task on platform shutdown."""
    with _CURRENT_LOCK:
        process = _CURRENT_PROCESS
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
