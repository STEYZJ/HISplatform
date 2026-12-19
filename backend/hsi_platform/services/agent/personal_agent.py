"""个人 LLM API 驱动的智能体运行时：工具循环、后台任务与平台聊天会话。"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...db import get_session_factory
from ...models import (
    AgentChatMessage,
    AgentChatSession,
    AgentTask,
    utcnow,
)
from . import llm_client
from .llm_client import LLMBudgetExceeded, LLMConfigError, LLMUpstreamError
from .llm_config import get_config
from .task_specs import build_spec

# 每次 LLM 调用最大输出 token 与工具循环步数。
DEFAULT_MAX_STEPS = 8
DEFAULT_MAX_TOKENS = 2000
DEFAULT_TEMPERATURE = 0.2

MAX_LIST_ENTRIES = 200
READ_FILE_MAX_CHARS = 20000
TOOL_RESULT_MAX_CHARS = 12000
WRITE_FILE_MAX_BYTES = 500 * 1024
CLI_TIMEOUT_SEC = 120
CLI_MAX_ARGS = 20
CLI_MAX_ARG_CHARS = 500
CLI_OUTPUT_MAX_CHARS = 12000
CLI_ALLOWED_COMMANDS = frozenset({"models", "datasets", "papers", "overview", "health"})
# 只读 CLI 子命令白名单：聊天与后台任务都只能查询，不允许修改平台数据。
CLI_ALLOWED_SUBCOMMANDS: dict[str, frozenset[str]] = {
    "overview": frozenset(),
    "health": frozenset(),
    "models": frozenset({"list", "analyze"}),
    "datasets": frozenset({"list", "compatibility"}),
    "papers": frozenset({"missing", "context"}),
}
# 后台自动任务仅在明确的任务类型下允许对应受控写入子命令；普通聊天/未指定任务保持只读。
TASK_CLI_WRITE_SUBCOMMANDS: dict[str, dict[str, frozenset[str]]] = {
    "literature": {"papers": frozenset({"enrich", "apply"})},
    "model_import": {"models": frozenset({"doctor"})},
    "dataset_script": {"models": frozenset({"doctor"})},
    "dataset_bridge": {"datasets": frozenset({"bridge"})},
}
_CLI_ID_RE = re.compile(r"^[0-9]{1,12}$")
_CLI_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

DEFAULT_WRITE_SUBDIRS = ("adapters", "vendor/models", "var/model_packages")

# 兼容测试对 personal_agent.chat_completion 或 llm_client.chat_completion 的 monkeypatch。
_ORIGINAL_CHAT_COMPLETION = llm_client.chat_completion
chat_completion = _ORIGINAL_CHAT_COMPLETION


def _call_chat_completion(*args, **kwargs):
    func = chat_completion
    if func is _ORIGINAL_CHAT_COMPLETION:
        func = llm_client.chat_completion
    return func(*args, **kwargs)


class AgentChatNotFound(LookupError):
    """聊天会话不存在或不属于当前用户（API 映射为 404）。"""


class ToolSecurityError(ValueError):
    """工具路径或命令违反安全限制。"""


TOOL_PROTOCOL = """可用工具协议（每次只输出一个 JSON 对象，不要输出 Markdown 代码块或任何额外说明）：
- {"action":"list_files","path":"相对路径"}：列出目录内容（最多 200 条，返回相对路径/大小/类型）。
- {"action":"read_file","path":"相对路径"}：读取文本文件前 20000 字符。
- {"action":"write_file","path":"相对路径","content":"..."}：写入文件（仅后台任务且仅限白名单目录，聊天场景禁止）。
- {"action":"run_cli","args":["models","list"]}：运行只读平台 CLI：overview/health；models list|analyze；datasets list|compatibility；papers missing|context。禁止 doctor/sync/apply/enrich/bridge 等写入或可执行子命令。
- {"action":"finish","status":"succeeded|failed","summary":"...","changed":{...},"error":""}：结束并返回结果。
路径必须为仓库内相对路径；禁止 ..、绝对路径、符号链接逃逸与 .git/.env*/*.db*/密钥等敏感文件；var/ 仅允许任务工作目录与 var/model_packages。"""

CHAT_SYSTEM_PROMPT = (
    "你是 HISplatform 平台内嵌智能体，帮助用户理解和管理高光谱遥感实验平台。\n"
    "规则：\n"
    "1. 使用中文回答，简明直接。\n"
    "2. 绝不输出、读取或泄露任何 API Key、token、密码或密钥文件内容。\n"
    "3. 聊天场景严格只读：可以列出文件、读取仓库文本文件、运行只读 CLI，不能写文件或修改平台数据。\n"
    "4. 不要直接修改 SQLite 数据库，也不要启动训练任务；禁止执行 models doctor/sync、"
    "papers apply/enrich、datasets bridge 等写入子命令。\n"
    "5. 不需要工具时可以直接用中文纯文本回答；需要工具时每次只输出一个 JSON 动作对象。\n\n"
    + TOOL_PROTOCOL
)

TASK_SYSTEM_PROMPT = (
    "你是 HISplatform 的后台自动任务执行器，运行在仓库根目录，使用平台配置的个人 LLM API 执行任务。\n"
    "规则：\n"
    "1. 只处理本任务指定的对象，不要改动无关数据。\n"
    "2. 不要直接改 SQLite；所有平台读写都通过 run_cli 执行 "
    "`PYTHONPATH=backend python -m hsi_platform.cli <command> ...`。\n"
    "3. 不要启动训练任务。\n"
    "4. 不要输出、写入或提交任何 token、密钥、密码。\n"
    "5. 完成后必须调用 finish，返回 status/summary/changed/error；changed 记录实际修改的文件或字段，"
    "不得声称未完成的工作，平台会据此写入 result.json。\n\n"
    + TOOL_PROTOCOL
)


def _root_dir(root_dir: Path | str | None = None) -> Path:
    if root_dir is not None:
        return Path(root_dir).resolve(strict=False)
    return get_settings().root_dir.resolve(strict=False)


def _is_within(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _truncate_text(value: Any, limit: int) -> str:
    text = str(value or "")
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return text[:1]
    return text[: limit - 1] + "…"


_VAR_ALLOWED_PREFIXES = (
    ("model_packages",),
    ("work", "agent", "tasks"),
)
_SENSITIVE_FILE_NAMES = frozenset(
    {
        "id_rsa",
        "id_ed25519",
        "authorized_keys",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "credentials",
        "secrets",
        ".ssh",
        ".aws",
        ".kube",
        ".docker",
    }
)
_SENSITIVE_SUFFIXES = (".key", ".pem", ".p12", ".pfx", ".jks", ".kdbx", ".env")


def _is_sensitive_relative(relative: str) -> bool:
    """判断仓库内相对路径是否属于禁止读写的敏感路径。

    ``var/`` 是平台运行时状态（数据库、加密密钥、对象存储、备份、缓存、日志），
    默认整体禁止访问；仅放开任务工作目录 ``var/work/agent/tasks`` 与导入模型包
    ``var/model_packages``。同时禁止仓库任意位置的 ``.git``、``.env*``、
    ``*.db*``、``*.key``/``*.pem`` 等密钥/凭据文件。
    """
    value = str(relative or "").replace("\\", "/").strip("/")
    if not value or value == ".":
        return False
    parts = [part for part in value.split("/") if part and part != "."]
    if not parts:
        return False
    lowered_parts = [part.lower() for part in parts]
    if lowered_parts[0] == "var":
        allowed = False
        for prefix in _VAR_ALLOWED_PREFIXES:
            if tuple(lowered_parts[1 : 1 + len(prefix)]) == prefix:
                allowed = True
                break
        if not allowed:
            return True
    for part in lowered_parts:
        if part == ".git":
            return True
        if part.startswith(".env"):
            return True
        if fnmatch.fnmatch(part, "*.db*"):
            return True
        if part.endswith(_SENSITIVE_SUFFIXES):
            return True
        if part in _SENSITIVE_FILE_NAMES:
            return True
        if part.startswith("storage-encryption") or part.startswith("agent-llm.key"):
            return True
        if any(
            token in part
            for token in ("secret", "credential", "apikey", "api_key", "auth_token")
        ):
            return True
    return False


def _normalize_relative_path(raw: Any, *, allow_empty: bool = False) -> str:
    if not isinstance(raw, str):
        raise ToolSecurityError("路径必须为字符串")
    value = raw.strip()
    if "\x00" in value:
        raise ToolSecurityError("路径不能包含空字符")
    if not value:
        if allow_empty:
            return "."
        raise ToolSecurityError("路径不能为空")
    if value.startswith(("/", "\\")) or Path(value).is_absolute():
        raise ToolSecurityError("只允许使用仓库内的相对路径")
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        raise ToolSecurityError("只允许使用仓库内的相对路径")
    if "\\" in value:
        raise ToolSecurityError("路径不能包含反斜杠")
    parts = value.split("/")
    if any(part == ".." for part in parts):
        raise ToolSecurityError("路径不能包含 ..")
    clean_parts = [part for part in parts if part not in {"", "."}]
    if not clean_parts:
        if allow_empty:
            return "."
        raise ToolSecurityError("路径不能为空")
    return "/".join(clean_parts)


def _resolve_allowed_roots(
    root: Path,
    roots: Sequence[Path | str] | None,
    default: Sequence[Path | str],
) -> list[Path]:
    candidates = list(default if roots is None else roots)
    resolved: list[Path] = []
    for item in candidates:
        candidate = Path(item)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate_resolved = candidate.resolve(strict=False)
        # 任何根目录都必须限制在仓库内，避免读取/写入仓库外文件。
        if not _is_within(candidate_resolved, root):
            continue
        if candidate_resolved not in resolved:
            resolved.append(candidate_resolved)
    return resolved


def _resolve_path(
    raw: Any,
    root: Path,
    allowed_roots: Sequence[Path],
    *,
    allow_empty: bool = False,
) -> tuple[Path, str]:
    relative = _normalize_relative_path(raw, allow_empty=allow_empty)
    if relative != "." and _is_sensitive_relative(relative):
        raise ToolSecurityError("不允许访问敏感路径")
    candidate = root if relative == "." else root / relative
    resolved = candidate.resolve(strict=False)
    if not _is_within(resolved, root):
        raise ToolSecurityError("路径超出仓库允许范围")
    if not any(_is_within(resolved, allowed) for allowed in allowed_roots):
        raise ToolSecurityError("路径不在允许访问的目录内")
    relative_resolved = (
        resolved.relative_to(root).as_posix() if resolved != root else "."
    )
    if relative_resolved != "." and _is_sensitive_relative(relative_resolved):
        raise ToolSecurityError("不允许访问敏感路径")
    return resolved, relative_resolved


def parse_json_action(raw: str) -> dict[str, Any] | None:
    """从模型文本中提取首个完整 JSON 对象；失败返回 None。"""
    text = str(raw or "")
    length = len(text)
    index = 0
    while index < length:
        start = text.find("{", index)
        if start < 0:
            return None
        depth = 0
        in_string = False
        escaped = False
        end = -1
        for pos in range(start, length):
            char = text[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = pos
                    break
        if end >= 0:
            candidate = text[start : end + 1]
            try:
                parsed = json.loads(candidate)
            except (json.JSONDecodeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                return parsed
        index = start + 1
    return None


def _empty_usage() -> dict[str, Any]:
    return {
        "provider": "",
        "model": "",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "input_cost": 0.0,
        "output_cost": 0.0,
        "total_cost": 0.0,
        "currency": "",
    }


def _merge_usage(total: dict[str, Any], completion: dict[str, Any]) -> None:
    step = completion.get("usage")
    if not isinstance(step, dict):
        step = {}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        try:
            total[key] += int(step.get(key) or 0)
        except (TypeError, ValueError):
            continue
    for key in ("input_cost", "output_cost", "total_cost"):
        try:
            total[key] += float(step.get(key) or 0.0)
        except (TypeError, ValueError):
            continue
    provider = step.get("provider") or completion.get("provider")
    if provider:
        total["provider"] = str(provider)
    model = step.get("model") or completion.get("model")
    if model:
        total["model"] = str(model)
    currency = step.get("currency")
    if currency:
        total["currency"] = str(currency)


def _summarize_arguments(action: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if action in {"list_files", "read_file"}:
        return {"path": _truncate_text(arguments.get("path", ""), 300)}
    if action == "write_file":
        content = arguments.get("content")
        return {
            "path": _truncate_text(arguments.get("path", ""), 300),
            "content_chars": len(content) if isinstance(content, str) else 0,
        }
    if action == "run_cli":
        raw_args = arguments.get("args")
        if isinstance(raw_args, list):
            return {
                "args": [_truncate_text(item, 120) for item in raw_args[:CLI_MAX_ARGS]]
            }
        return {"args": _truncate_text(raw_args, 300)}
    return {
        "raw": _truncate_text(
            json.dumps(arguments, ensure_ascii=False, default=str), 300
        )
    }


def _summarize_result(action: str, result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return _truncate_text(result, 240)
    if not result.get("ok", False):
        error = result.get("error") or result.get("stderr") or "执行失败"
        return _truncate_text(f"错误：{error}", 240)
    if action == "list_files":
        entries = result.get("entries")
        count = len(entries) if isinstance(entries, list) else 0
        suffix = "（已截断）" if result.get("truncated") else ""
        return f"列出 {count} 项{suffix}"
    if action == "read_file":
        suffix = "（已截断）" if result.get("truncated") else ""
        return f"读取 {int(result.get('chars') or 0)} 字符{suffix}"
    if action == "write_file":
        return f"写入 {int(result.get('bytes') or 0)} 字节"
    if action == "run_cli":
        return (
            f"退出码 {result.get('returncode')}，"
            f"stdout {len(str(result.get('stdout') or ''))} 字符，"
            f"stderr {len(str(result.get('stderr') or ''))} 字符"
        )
    return _truncate_text(json.dumps(result, ensure_ascii=False, default=str), 240)


def _operation_entry(
    step: int,
    action: str,
    arguments: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "step": int(step),
        "action": _truncate_text(action, 64),
        "args": _summarize_arguments(action, arguments),
        "ok": bool(isinstance(result, dict) and result.get("ok", False)),
        "summary": _summarize_result(action, result),
    }


def _read_allowed_roots(
    root: Path, allowed_read_roots: Sequence[Path | str] | None
) -> list[Path]:
    return _resolve_allowed_roots(root, allowed_read_roots, [root])


def _write_allowed_roots(
    root: Path,
    allowed_write_roots: Sequence[Path | str] | None,
    task_id: int | None = None,
) -> list[Path]:
    defaults: list[Path | str] = [root / sub for sub in DEFAULT_WRITE_SUBDIRS]
    if task_id is not None:
        work_dir = get_settings().work_dir
        defaults.append(work_dir / "agent" / "tasks" / str(task_id))
    return _resolve_allowed_roots(root, allowed_write_roots, defaults)


def _tool_list_files(
    arguments: dict[str, Any], root: Path, allowed_roots: list[Path]
) -> dict[str, Any]:
    resolved, relative = _resolve_path(
        arguments.get("path", "."), root, allowed_roots, allow_empty=True
    )
    if not resolved.exists():
        return {"ok": False, "error": "目录不存在"}
    if not resolved.is_dir():
        return {"ok": False, "error": "目标不是目录"}
    try:
        children = sorted(resolved.iterdir(), key=lambda item: item.name)
    except OSError as exc:
        return {"ok": False, "error": f"读取目录失败：{exc}"}
    entries: list[dict[str, Any]] = []
    truncated = False
    for child in children:
        try:
            child_relative = child.relative_to(root).as_posix()
        except ValueError:
            continue
        if _is_sensitive_relative(child_relative):
            continue
        try:
            child_resolved = child.resolve(strict=False)
        except OSError:
            continue
        if not _is_within(child_resolved, root):
            continue
        if not any(_is_within(child_resolved, allowed) for allowed in allowed_roots):
            continue
        resolved_relative = (
            child_resolved.relative_to(root).as_posix()
            if child_resolved != root
            else "."
        )
        if resolved_relative != "." and _is_sensitive_relative(resolved_relative):
            continue
        if len(entries) >= MAX_LIST_ENTRIES:
            truncated = True
            break
        try:
            if child_resolved.is_dir():
                kind = "dir"
                size = 0
            elif child_resolved.is_file():
                kind = "file"
                size = int(child_resolved.stat().st_size)
            else:
                kind = "other"
                size = 0
        except OSError:
            kind = "other"
            size = 0
        entries.append({"path": child_relative, "size": size, "type": kind})
    return {
        "ok": True,
        "path": relative,
        "entries": entries,
        "truncated": truncated,
    }


def _tool_read_file(
    arguments: dict[str, Any], root: Path, allowed_roots: list[Path]
) -> dict[str, Any]:
    resolved, relative = _resolve_path(arguments.get("path"), root, allowed_roots)
    if not resolved.exists():
        return {"ok": False, "error": "文件不存在"}
    if resolved.is_dir():
        return {"ok": False, "error": "目标是目录，请使用 list_files"}
    if not resolved.is_file():
        return {"ok": False, "error": "目标不是普通文件"}
    try:
        size = int(resolved.stat().st_size)
        with open(resolved, "r", encoding="utf-8") as handle:
            content = handle.read(READ_FILE_MAX_CHARS + 1)
    except UnicodeDecodeError:
        return {"ok": False, "error": "文件包含二进制或非 UTF-8 内容，无法作为文本读取"}
    except OSError as exc:
        return {"ok": False, "error": f"读取文件失败：{exc}"}
    if "\x00" in content:
        return {"ok": False, "error": "文件包含二进制内容，无法作为文本读取"}
    truncated = len(content) > READ_FILE_MAX_CHARS
    content = content[:READ_FILE_MAX_CHARS]
    return {
        "ok": True,
        "path": relative,
        "content": content,
        "chars": len(content),
        "size": size,
        "truncated": truncated,
    }


def _tool_write_file(
    arguments: dict[str, Any],
    root: Path,
    write_roots: list[Path],
    *,
    allow_write: bool,
) -> dict[str, Any]:
    if not allow_write:
        return {"ok": False, "error": "当前场景不允许写文件"}
    content = arguments.get("content")
    if not isinstance(content, str):
        return {"ok": False, "error": "content 必须为字符串"}
    if not write_roots:
        return {"ok": False, "error": "没有允许写入的目录"}
    data = content.encode("utf-8")
    if len(data) > WRITE_FILE_MAX_BYTES:
        return {
            "ok": False,
            "error": f"写入内容过大（最多 {WRITE_FILE_MAX_BYTES // 1024} KB）",
        }
    try:
        resolved, relative = _resolve_path(
            arguments.get("path"), root, write_roots
        )
    except ToolSecurityError as exc:
        return {"ok": False, "error": str(exc)}
    if resolved.exists() and resolved.is_dir():
        return {"ok": False, "error": "目标路径是目录"}
    parent = resolved.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        parent_resolved = parent.resolve(strict=False)
        if not _is_within(parent_resolved, root) or not any(
            _is_within(parent_resolved, allowed) for allowed in write_roots
        ):
            return {"ok": False, "error": "写入目录不在允许范围内"}
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{resolved.name}.", suffix=".tmp", dir=str(parent)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, resolved)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        return {"ok": False, "error": f"写入文件失败：{exc}"}
    return {"ok": True, "path": relative, "bytes": len(data)}


def _cli_parse_options(
    tokens: list[str], allowed: dict[str, str]
) -> tuple[dict[str, str], str]:
    """Parse read-only CLI options; values are limited to IDs/slugs/integers."""
    parsed: dict[str, str] = {}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not token.startswith("--"):
            return {}, f"不允许的 CLI 参数：{token}"
        if "=" in token:
            flag, value = token.split("=", 1)
            index += 1
        else:
            flag = token
            if index + 1 >= len(tokens):
                return {}, f"CLI 参数缺少取值：{flag}"
            value = tokens[index + 1]
            index += 2
        kind = allowed.get(flag)
        if kind is None:
            return {}, f"不允许的 CLI 参数：{flag}"
        if flag in parsed:
            return {}, f"CLI 参数重复：{flag}"
        if kind == "id":
            if not _CLI_ID_RE.fullmatch(value) or int(value) <= 0:
                return {}, f"{flag} 必须为正整数"
            parsed[flag] = str(int(value))
        elif kind == "limit":
            if not _CLI_ID_RE.fullmatch(value) or not (1 <= int(value) <= 1000):
                return {}, f"{flag} 必须为 1 到 1000 的整数"
            parsed[flag] = str(int(value))
        elif kind == "slug":
            if (
                not _CLI_SLUG_RE.fullmatch(value)
                or ".." in value
                or value.startswith("-")
            ):
                return {}, f"{flag} 取值无效"
            parsed[flag] = value
        elif kind == "json":
            if (
                len(value) > 4000
                or value.startswith("@")
                or not value.strip().startswith("{")
            ):
                return {}, f"{flag} 必须为内联 JSON 对象"
            try:
                parsed_json = json.loads(value)
            except (TypeError, ValueError):
                return {}, f"{flag} 不是有效 JSON"
            if not isinstance(parsed_json, dict):
                return {}, f"{flag} 必须是 JSON 对象"
            parsed[flag] = json.dumps(parsed_json, ensure_ascii=False)
        else:
            return {}, f"未知参数类型：{flag}"
    return parsed, ""


def _validate_cli_args(args: list[str], task_kind: str | None = None) -> str:
    command = args[0]
    extra_allowed = TASK_CLI_WRITE_SUBCOMMANDS.get(str(task_kind or ""), {})
    read_subs = CLI_ALLOWED_SUBCOMMANDS.get(command)
    task_subs = extra_allowed.get(command, frozenset()) if read_subs is not None else frozenset()
    if read_subs is None and not task_subs:
        return f"不允许运行 CLI 子命令：{command}"
    allowed_subs = frozenset(read_subs or frozenset()) | frozenset(task_subs)
    if not allowed_subs:
        if len(args) != 1:
            return f"{command} 不接受子命令或额外参数"
        return ""
    if len(args) < 2 or args[1] not in allowed_subs:
        subcommand = args[1] if len(args) > 1 else ""
        return f"不允许运行只读 CLI 之外的子命令：{command} {subcommand}".strip()
    sub = args[1]
    rest = args[2:]
    if sub in task_subs:
        if (command, sub) == ("papers", "enrich"):
            options, error = _cli_parse_options(rest, {"--id": "id"})
            if error:
                return error
            return "" if "--id" in options else "papers enrich 需要 --id"
        if (command, sub) == ("papers", "apply"):
            options, error = _cli_parse_options(
                rest, {"--id": "id", "--fields": "json"}
            )
            if error:
                return error
            if "--id" not in options or "--fields" not in options:
                return "papers apply 需要 --id 与 --fields"
            return ""
        if (command, sub) == ("models", "doctor"):
            options, error = _cli_parse_options(rest, {"--slug": "slug"})
            if error:
                return error
            return "" if "--slug" in options else "models doctor 需要 --slug"
        if (command, sub) == ("datasets", "bridge"):
            options, error = _cli_parse_options(
                rest,
                {
                    "--dataset-id": "id",
                    "--model-id": "id",
                    "--alias": "slug",
                },
            )
            if error:
                return error
            if "--dataset-id" not in options or "--model-id" not in options:
                return "datasets bridge 需要 --dataset-id 与 --model-id"
            return ""
        return f"不允许运行 CLI 子命令：{command} {sub}"
    if (command, sub) in {
        ("models", "list"),
        ("datasets", "list"),
    }:
        if rest:
            return f"{command} {sub} 不接受额外参数"
        return ""
    if (command, sub) == ("models", "analyze"):
        options, error = _cli_parse_options(rest, {"--id": "id", "--slug": "slug"})
        if error:
            return error
        if not options:
            return "models analyze 需要 --id 或 --slug"
        return ""
    if (command, sub) == ("datasets", "compatibility"):
        options, error = _cli_parse_options(rest, {"--id": "id"})
        if error:
            return error
        if "--id" not in options:
            return "datasets compatibility 需要 --id"
        return ""
    if (command, sub) == ("papers", "missing"):
        options, error = _cli_parse_options(rest, {"--limit": "limit"})
        return error
    if (command, sub) == ("papers", "context"):
        options, error = _cli_parse_options(rest, {"--id": "id"})
        if error:
            return error
        if "--id" not in options:
            return "papers context 需要 --id"
        return ""
    return f"不允许运行只读 CLI 之外的子命令：{command} {sub}"


def _tool_run_cli(
    arguments: dict[str, Any], root: Path, task_kind: str | None = None
) -> dict[str, Any]:
    args = arguments.get("args")
    if not isinstance(args, list) or not args:
        return {"ok": False, "error": "args 必须为非空字符串数组"}
    if len(args) > CLI_MAX_ARGS:
        return {"ok": False, "error": f"参数数量过多（最多 {CLI_MAX_ARGS} 个）"}
    for item in args:
        if not isinstance(item, str):
            return {"ok": False, "error": "所有参数必须为字符串"}
        if len(item) > CLI_MAX_ARG_CHARS:
            return {
                "ok": False,
                "error": f"单个参数过长（最多 {CLI_MAX_ARG_CHARS} 个字符）",
            }
        if any(char in item for char in ("\n", "\r", "\x00")):
            return {"ok": False, "error": "参数不能包含换行或空字符"}
    validation_error = _validate_cli_args(args, task_kind=task_kind)
    if validation_error:
        return {"ok": False, "error": validation_error}
    command = [sys.executable, "-m", "hsi_platform.cli", *args]
    env = dict(os.environ)
    existing_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root / "backend"), existing_path]
    ).strip(os.pathsep)
    env["NO_COLOR"] = "1"
    try:
        completed = subprocess.run(
            command,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CLI_TIMEOUT_SEC,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = _truncate_text(
            exc.stdout if isinstance(exc.stdout, str) else "",
            CLI_OUTPUT_MAX_CHARS,
        )
        stderr = _truncate_text(
            exc.stderr if isinstance(exc.stderr, str) else "",
            CLI_OUTPUT_MAX_CHARS,
        )
        return {
            "ok": False,
            "returncode": None,
            "stdout": stdout,
            "stderr": stderr,
            "error": f"命令执行超时（{CLI_TIMEOUT_SEC} 秒）",
        }
    except OSError as exc:
        return {"ok": False, "error": f"命令执行失败：{exc}"}
    stdout = _truncate_text(completed.stdout or "", CLI_OUTPUT_MAX_CHARS)
    stderr = _truncate_text(completed.stderr or "", CLI_OUTPUT_MAX_CHARS)
    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def execute_tool(
    action: str,
    arguments: dict[str, Any] | None,
    *,
    root_dir: Path | str | None = None,
    allow_write: bool = False,
    allowed_read_roots: Sequence[Path | str] | None = None,
    allowed_write_roots: Sequence[Path | str] | None = None,
    task_id: int | None = None,
    task_kind: str | None = None,
) -> dict[str, Any]:
    """执行单个 JSON-Action 工具；错误以 {"ok": false, "error": ...} 返回。"""
    if not isinstance(action, str) or not action.strip():
        return {"ok": False, "error": "缺少 action"}
    if not isinstance(arguments, dict):
        return {"ok": False, "error": "工具参数必须为 JSON 对象"}
    name = action.strip()
    root = _root_dir(root_dir)
    read_roots = _read_allowed_roots(root, allowed_read_roots)
    try:
        if name == "list_files":
            return _tool_list_files(arguments, root, read_roots)
        if name == "read_file":
            return _tool_read_file(arguments, root, read_roots)
        if name == "write_file":
            write_roots = _write_allowed_roots(
                root, allowed_write_roots, task_id=task_id
            )
            return _tool_write_file(
                arguments, root, write_roots, allow_write=allow_write
            )
        if name == "run_cli":
            return _tool_run_cli(arguments, root, task_kind=task_kind)
        if name == "finish":
            return {"ok": False, "error": "finish 只能由工具循环处理"}
        return {"ok": False, "error": f"不支持的动作：{name}"}
    except ToolSecurityError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # 工具异常反馈给模型，不中断循环
        return {"ok": False, "error": f"工具执行失败：{type(exc).__name__}: {exc}"}


def _finalize_finish(
    parsed: dict[str, Any],
    *,
    operations: list[dict[str, Any]],
    usage: dict[str, Any],
    provider: str,
    model: str,
    steps: int,
) -> dict[str, Any]:
    raw_status = str(parsed.get("status") or "").strip().lower()
    if raw_status in {"failed", "failure", "error"}:
        status = "failed"
    else:
        status = "succeeded"
    summary = parsed.get("summary")
    summary_text = str(summary) if summary is not None else ""
    changed = parsed.get("changed")
    changed_payload = changed if isinstance(changed, dict) else {}
    error = parsed.get("error")
    error_text = str(error) if error is not None else ""
    content = summary_text or (error_text if status == "failed" else "")
    result: dict[str, Any] = {
        "status": status,
        "summary": summary_text,
        "changed": changed_payload,
        "error": error_text,
        "content": content,
        "operations": operations,
        "usage": usage,
        "provider": provider,
        "model": model,
        "steps": steps,
    }
    needs_script = parsed.get("needs_script")
    if isinstance(needs_script, list):
        result["needs_script"] = needs_script
    return result


def run_tool_loop(
    session: Session,
    user_id: int | None,
    messages: list[dict[str, Any]],
    *,
    operation: str,
    task_id: int | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    allow_write: bool = False,
    allow_plain_text: bool = False,
    allowed_read_roots: Sequence[Path | str] | None = None,
    allowed_write_roots: Sequence[Path | str] | None = None,
    root_dir: Path | str | None = None,
    task_kind: str | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict[str, Any]:
    """运行通用 JSON-Action 工具循环，汇总用量与工具操作。"""
    steps_limit = max(1, int(max_steps))
    working: list[dict[str, str]] = []
    for item in messages or []:
        if isinstance(item, dict):
            working.append(
                {
                    "role": str(item.get("role", "user") or "user"),
                    "content": str(item.get("content", "") or ""),
                }
            )
        else:
            working.append({"role": "user", "content": str(item)})
    operations: list[dict[str, Any]] = []
    usage = _empty_usage()
    provider = ""
    model = ""
    steps = 0
    correction_used = False
    last_content = ""

    for step in range(1, steps_limit + 1):
        completion = _call_chat_completion(
            session,
            user_id,
            working,
            operation=operation,
            task_id=task_id,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        steps = step
        content = str((completion or {}).get("content") or "")
        last_content = content
        _merge_usage(usage, completion or {})
        provider = str((completion or {}).get("provider") or usage.get("provider") or provider)
        model = str((completion or {}).get("model") or usage.get("model") or model)
        parsed = parse_json_action(content)
        stripped = content.strip()
        if parsed is None:
            if allow_plain_text and stripped:
                return {
                    "status": "succeeded",
                    "summary": stripped,
                    "changed": {},
                    "error": "",
                    "content": stripped,
                    "operations": operations,
                    "usage": usage,
                    "provider": provider,
                    "model": model,
                    "steps": steps,
                }
            if not correction_used:
                correction_used = True
                working.append({"role": "assistant", "content": content})
                working.append(
                    {
                        "role": "user",
                        "content": "请只返回一个合法的 JSON 动作对象（包含 action 字段），"
                        "不要输出 Markdown 代码块或任何额外说明。",
                    }
                )
                continue
            return {
                "status": "failed",
                "summary": stripped[:2000],
                "changed": {},
                "error": "模型未返回合法 JSON 动作",
                "content": stripped[:2000],
                "operations": operations,
                "usage": usage,
                "provider": provider,
                "model": model,
                "steps": steps,
            }
        action = parsed.get("action")
        if not isinstance(action, str) or not action.strip():
            if not correction_used:
                correction_used = True
                working.append({"role": "assistant", "content": content})
                working.append(
                    {
                        "role": "user",
                        "content": "JSON 动作缺少 action 字段，请只返回一个合法的 JSON 动作对象。",
                    }
                )
                continue
            return {
                "status": "failed",
                "summary": stripped[:2000],
                "changed": {},
                "error": "模型未返回合法 JSON 动作",
                "content": stripped[:2000],
                "operations": operations,
                "usage": usage,
                "provider": provider,
                "model": model,
                "steps": steps,
            }
        action_name = action.strip()
        if action_name == "finish":
            return _finalize_finish(
                parsed,
                operations=operations,
                usage=usage,
                provider=provider,
                model=model,
                steps=steps,
            )
        tool_result = execute_tool(
            action_name,
            parsed,
            root_dir=root_dir,
            allow_write=allow_write,
            allowed_read_roots=allowed_read_roots,
            allowed_write_roots=allowed_write_roots,
            task_id=task_id,
            task_kind=task_kind,
        )
        operations.append(
            _operation_entry(step, action_name, parsed, tool_result)
        )
        working.append({"role": "assistant", "content": content})
        tool_text = "工具结果：" + json.dumps(
            tool_result, ensure_ascii=False, default=str
        )
        working.append(
            {
                "role": "user",
                "content": _truncate_text(tool_text, TOOL_RESULT_MAX_CHARS),
            }
        )
    return {
        "status": "failed",
        "summary": "",
        "changed": {},
        "error": f"工具调用超过最大步骤数（{steps_limit}）",
        "content": "",
        "operations": operations,
        "usage": usage,
        "provider": provider,
        "model": model,
        "steps": steps,
        "last_content": last_content,
    }


def _task_work_dir(task_id: int) -> Path:
    path = get_settings().work_dir / "agent" / "tasks" / str(task_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _relative_log_path(path: Path, root: Path) -> str:
    try:
        return path.resolve(strict=False).relative_to(root).as_posix()
    except ValueError:
        return path.name


def run_personal_task(task_id: int) -> dict[str, Any]:
    """用任务创建者的个人 LLM API 执行后台 AgentTask。"""
    Session = get_session_factory()
    started = time.time()
    with Session() as session:
        task = session.get(AgentTask, task_id)
        if task is None:
            raise ValueError("任务不存在")
        if task.created_by is None:
            raise ValueError("任务缺少创建用户，无法使用个人 LLM API")
        user_id = int(task.created_by)
        spec = build_spec(task)
        directory = _task_work_dir(task_id)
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
        root = _root_dir()
        task_directory = directory.resolve(strict=False)
        messages = [
            {"role": "system", "content": TASK_SYSTEM_PROMPT},
            {"role": "user", "content": spec},
        ]
        outcome = run_tool_loop(
            session,
            user_id,
            messages,
            operation=f"task:{task.kind}",
            task_id=task.id,
            max_steps=DEFAULT_MAX_STEPS,
            allow_write=True,
            allow_plain_text=False,
            allowed_read_roots=[root],
            allowed_write_roots=[
                root / "adapters",
                root / "vendor" / "models",
                root / "var" / "model_packages",
                task_directory,
            ],
            root_dir=root,
            task_kind=task.kind,
            temperature=DEFAULT_TEMPERATURE,
            max_tokens=DEFAULT_MAX_TOKENS,
        )
        duration = round(time.time() - started, 2)
        log_path = directory / "agent.log"
        log_rel = _relative_log_path(log_path, root)
        log_payload = {
            "agent": "personal-llm",
            "task_id": task.id,
            "kind": task.kind,
            "status": outcome.get("status"),
            "summary": _truncate_text(outcome.get("summary", ""), 2000),
            "operations": outcome.get("operations") or [],
            "usage": outcome.get("usage") or {},
        }
        log_path.write_text(
            json.dumps(log_payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        result: dict[str, Any] = {
            "status": outcome.get("status", "failed"),
            "summary": outcome.get("summary", ""),
            "changed": outcome.get("changed") or {},
            "error": outcome.get("error", ""),
            "agent": "personal-llm",
            "provider": outcome.get("provider", ""),
            "model": outcome.get("model", ""),
            "usage": outcome.get("usage") or {},
            "operations": outcome.get("operations") or [],
            "duration_sec": duration,
            "log": log_rel,
        }
        needs_script = outcome.get("needs_script")
        if needs_script is None:
            changed = outcome.get("changed")
            if isinstance(changed, dict) and isinstance(changed.get("needs_script"), list):
                needs_script = changed.get("needs_script")
        if isinstance(needs_script, list):
            result["needs_script"] = needs_script
        result_path = directory / "result.json"
        result_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return result


# ---------------------------------------------------------------------------
# 平台内嵌智能体聊天会话
# ---------------------------------------------------------------------------


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_stored_json(value: str | None, expected_type: type, default: Any) -> Any:
    try:
        parsed = json.loads(value or "")
    except (json.JSONDecodeError, ValueError, TypeError):
        return default
    if isinstance(parsed, expected_type):
        return parsed
    return default


def _message_payload(message: AgentChatMessage) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content or "",
        "operations": _parse_stored_json(message.operations_json, list, []),
        "usage": _parse_stored_json(message.usage_json, dict, {}),
        "created_at": _iso(message.created_at),
    }


def _session_payload(session: AgentChatSession, message_count: int) -> dict[str, Any]:
    return {
        "id": session.id,
        "title": session.title or "",
        "provider": session.provider or "",
        "model": session.model or "",
        "created_at": _iso(session.created_at),
        "updated_at": _iso(session.updated_at),
        "message_count": int(message_count),
    }


def _owned_chat_session(
    session: Session, user_id: int, session_id: int
) -> AgentChatSession:
    row = session.scalar(
        select(AgentChatSession).where(
            AgentChatSession.id == session_id,
            AgentChatSession.user_id == user_id,
        )
    )
    if row is None:
        raise AgentChatNotFound("会话不存在")
    return row


def _message_count(session: Session, session_id: int) -> int:
    return int(
        session.scalar(
            select(func.count(AgentChatMessage.id)).where(
                AgentChatMessage.session_id == session_id
            )
        )
        or 0
    )


def list_chat_sessions(
    session: Session, user_id: int, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    page_limit = max(1, min(int(limit), 200))
    page_offset = max(0, int(offset))
    total = int(
        session.scalar(
            select(func.count(AgentChatSession.id)).where(
                AgentChatSession.user_id == user_id
            )
        )
        or 0
    )
    rows = session.scalars(
        select(AgentChatSession)
        .where(AgentChatSession.user_id == user_id)
        .order_by(AgentChatSession.updated_at.desc(), AgentChatSession.id.desc())
        .offset(page_offset)
        .limit(page_limit)
    ).all()
    counts: dict[int, int] = {}
    if rows:
        ids = [row.id for row in rows]
        counts = {
            int(session_id): int(count or 0)
            for session_id, count in session.execute(
                select(
                    AgentChatMessage.session_id,
                    func.count(AgentChatMessage.id),
                )
                .where(AgentChatMessage.session_id.in_(ids))
                .group_by(AgentChatMessage.session_id)
            ).all()
        }
    return {
        "items": [
            _session_payload(row, counts.get(row.id, 0)) for row in rows
        ],
        "total": total,
    }


def create_chat_session(
    session: Session, user_id: int, title: str = ""
) -> dict[str, Any]:
    text = str(title or "").strip()
    if len(text) > 256:
        raise ValueError("会话标题过长（最多 256 个字符）")
    if not text:
        text = "新对话"
    config = get_config(session, user_id)
    now = utcnow()
    row = AgentChatSession(
        user_id=user_id,
        title=text,
        provider=(config.provider if config is not None else ""),
        model=(config.model if config is not None else ""),
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return _session_payload(row, 0)


def delete_chat_session(session: Session, user_id: int, session_id: int) -> None:
    row = _owned_chat_session(session, user_id, session_id)
    session.execute(
        delete(AgentChatMessage).where(
            AgentChatMessage.session_id == row.id
        )
    )
    session.delete(row)
    session.commit()


def get_chat_messages(
    session: Session, user_id: int, session_id: int
) -> dict[str, Any]:
    row = _owned_chat_session(session, user_id, session_id)
    messages = session.scalars(
        select(AgentChatMessage)
        .where(AgentChatMessage.session_id == row.id)
        .order_by(AgentChatMessage.id.asc())
    ).all()
    return {
        "session": _session_payload(row, len(messages)),
        "items": [_message_payload(message) for message in messages],
    }


def _chat_history_messages(
    session: Session, chat_session_id: int, max_count: int = 20, max_chars: int = 60000
) -> list[dict[str, str]]:
    rows = session.scalars(
        select(AgentChatMessage)
        .where(AgentChatMessage.session_id == chat_session_id)
        .order_by(AgentChatMessage.id.desc())
        .limit(max_count)
    ).all()
    history = [
        {"role": row.role, "content": row.content or ""}
        for row in reversed(rows)
        if row.role in {"user", "assistant"} and (row.content or "").strip()
    ]
    total_chars = sum(len(item["content"]) for item in history)
    while history and (len(history) > max_count or total_chars > max_chars):
        dropped = history.pop(0)
        total_chars -= len(dropped["content"])
    return history


def _chat_title(content: str) -> str:
    text = " ".join(str(content or "").split())
    return text[:40] if text else "新对话"


def send_chat_message(
    session: Session, user_id: int, session_id: int, content: str
) -> dict[str, Any]:
    if not isinstance(content, str):
        raise ValueError("消息内容必须为文本")
    text = content
    if not text.strip():
        raise ValueError("消息内容不能为空")
    if len(text) > 20000:
        raise ValueError("消息内容过长（最多 20000 个字符）")
    row = _owned_chat_session(session, user_id, session_id)
    history = _chat_history_messages(session, row.id)
    now = utcnow()
    if (row.title or "").strip() in {"", "新对话"}:
        row.title = _chat_title(text)
    row.updated_at = now
    user_message = AgentChatMessage(
        session_id=row.id,
        role="user",
        content=text,
        operations_json="[]",
        usage_json="{}",
        created_at=now,
    )
    session.add(user_message)
    # 先落库用户消息，后续 LLM 配置/预算/上游失败也不丢失用户输入。
    session.commit()
    session.refresh(user_message)
    messages = [
        {"role": "system", "content": CHAT_SYSTEM_PROMPT},
        *history,
        {"role": "user", "content": text},
    ]
    try:
        outcome = run_tool_loop(
            session,
            user_id,
            messages,
            operation="chat",
            task_id=None,
            max_steps=DEFAULT_MAX_STEPS,
            allow_write=False,
            allow_plain_text=True,
            allowed_read_roots=None,
            allowed_write_roots=None,
            temperature=DEFAULT_TEMPERATURE,
            max_tokens=DEFAULT_MAX_TOKENS,
        )
    except Exception:
        session.rollback()
        raise
    reply_content = str(outcome.get("content") or outcome.get("summary") or "")
    if not reply_content:
        if outcome.get("status") == "failed":
            reply_content = str(outcome.get("error") or "智能体未能完成回复")
        else:
            reply_content = "（模型未返回内容）"
    usage = outcome.get("usage") or {}
    operations = outcome.get("operations") or []
    provider = str(outcome.get("provider") or row.provider or "")
    model = str(outcome.get("model") or row.model or "")
    assistant_message = AgentChatMessage(
        session_id=row.id,
        role="assistant",
        content=reply_content,
        operations_json=json.dumps(operations, ensure_ascii=False, default=str),
        usage_json=json.dumps(usage, ensure_ascii=False, default=str),
        created_at=utcnow(),
    )
    session.add(assistant_message)
    row.provider = provider
    row.model = model
    row.updated_at = utcnow()
    session.commit()
    session.refresh(assistant_message)
    session.refresh(row)
    count = _message_count(session, row.id)
    return {
        "session": _session_payload(row, count),
        "user_message": _message_payload(user_message),
        "reply": _message_payload(assistant_message),
        "usage": usage,
    }
