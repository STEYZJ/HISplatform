"""平台 MCP 工具服务（Streamable HTTP JSON-RPC）。

外部 Agent（用户自行安装的 Orca / Claude Code / Codex / OpenCode 等）使用
个人 API Token（需 read / write / agent 权限）通过 ``POST /api/mcp`` 调用。
工具在平台进程内转发到既有 REST API，因此完整复用角色权限（viewer 只读）、
租户配额、通用限流与审计日志；模型调用仍由用户自装 Agent 自行处理，若需平台
个人账本计费则改用 ``/api/agent/gateway/v1`` OpenAI 兼容网关。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from ..config import get_settings
from ..services.auth import require_agent_scope

router = APIRouter(tags=["agent"])

SUPPORTED_PROTOCOL_VERSIONS = (
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
)
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[-1]
_PATH_PARAM_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class ToolInputError(ValueError):
    """工具参数不合法。"""


class UnknownToolError(LookupError):
    """MCP 工具名不存在。"""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    method: str
    path: str
    query_keys: tuple[str, ...] = ()
    body: bool = False

    def public_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


def _object_schema(
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


_ID = {"type": "integer", "minimum": 1}

_RUN_FILTER_QUERY = (
    "status",
    "model_id",
    "dataset_id",
    "stage",
    "kind",
    "q",
    "seed",
    "limit",
    "offset",
    "sort_by",
    "sort_dir",
)
_BENCHMARK_QUERY = (
    "model_family",
    "source_type",
    "dataset_slug",
    "stage",
    "since",
    "until",
    "min_runs",
    "metric",
    "q",
)

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="platform_overview",
        description="查看平台概览：数据、模型、实验、论文等统计信息。",
        input_schema=_object_schema(),
        method="GET",
        path="/api/agent/overview",
    ),
    ToolSpec(
        name="list_datasets",
        description="列出平台中的高光谱数据集（含版本与类别概要）。",
        input_schema=_object_schema(),
        method="GET",
        path="/api/datasets",
    ),
    ToolSpec(
        name="get_dataset",
        description="查看指定数据集详情。",
        input_schema=_object_schema({"dataset_id": _ID}, ["dataset_id"]),
        method="GET",
        path="/api/datasets/{dataset_id}",
    ),
    ToolSpec(
        name="list_models",
        description="列出平台注册的模型（原生模型与外部适配器）及其参数能力。",
        input_schema=_object_schema(),
        method="GET",
        path="/api/models",
    ),
    ToolSpec(
        name="get_model",
        description="查看指定模型详情。",
        input_schema=_object_schema({"model_id": _ID}, ["model_id"]),
        method="GET",
        path="/api/models/{model_id}",
    ),
    ToolSpec(
        name="list_splits",
        description="列出指定数据集版本已有的 train/val/test 划分。",
        input_schema=_object_schema(
            {"dataset_version_id": _ID}, ["dataset_version_id"]
        ),
        method="GET",
        path="/api/dataset-versions/{dataset_version_id}/splits",
    ),
    ToolSpec(
        name="create_split",
        description="为数据集版本创建划分；参数与 POST /api/dataset-versions/{id}/splits 一致（method、seed、各 split 比例/数量等）。",
        input_schema=_object_schema(
            {
                "dataset_version_id": _ID,
                "method": {"type": "string"},
                "seed": {"type": "integer"},
                "train_ratio": {"type": "number"},
                "val_ratio": {"type": "number"},
                "test_ratio": {"type": "number"},
                "train_count_per_class": {"type": "integer"},
                "val_count_per_class": {"type": "integer"},
                "test_count_per_class": {"type": "integer"},
                "use_train_as_val": {"type": "boolean"},
                "sample_size": {"type": "integer"},
                "name": {"type": "string"},
                "train_counts": {"type": "object"},
                "val_counts": {"type": "object"},
                "test_counts": {"type": "object"},
            },
            ["dataset_version_id"],
        ),
        method="POST",
        path="/api/dataset-versions/{dataset_version_id}/splits",
        body=True,
    ),
    ToolSpec(
        name="list_runs",
        description="列出实验运行记录，可按状态、模型、数据集、阶段、关键词筛选并分页。",
        input_schema=_object_schema(
            {
                "status": {"type": "string"},
                "model_id": {"type": "integer"},
                "dataset_id": {"type": "integer"},
                "stage": {"type": "string"},
                "kind": {"type": "string"},
                "q": {"type": "string"},
                "seed": {"type": "integer"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "offset": {"type": "integer", "minimum": 0},
                "sort_by": {"type": "string"},
                "sort_dir": {"type": "string"},
            }
        ),
        method="GET",
        path="/api/runs",
        query_keys=_RUN_FILTER_QUERY,
    ),
    ToolSpec(
        name="get_run",
        description="查看单个实验运行的配置、状态与指标摘要。",
        input_schema=_object_schema({"run_id": _ID}, ["run_id"]),
        method="GET",
        path="/api/runs/{run_id}",
    ),
    ToolSpec(
        name="get_run_metrics",
        description="查看单次实验的逐 epoch 指标序列。",
        input_schema=_object_schema({"run_id": _ID}, ["run_id"]),
        method="GET",
        path="/api/runs/{run_id}/metrics",
    ),
    ToolSpec(
        name="get_run_logs",
        description="读取单次实验的训练日志末尾内容。",
        input_schema=_object_schema(
            {
                "run_id": _ID,
                "tail": {"type": "integer", "minimum": 100, "maximum": 2000000},
            },
            ["run_id"],
        ),
        method="GET",
        path="/api/runs/{run_id}/logs",
        query_keys=("tail",),
    ),
    ToolSpec(
        name="create_run",
        description="创建训练实验（POST /api/runs）。需要 write 权限；受用户配额、数据集/模型兼容性和个人角色权限约束。",
        input_schema=_object_schema(
            {
                "dataset_version_id": _ID,
                "model_id": _ID,
                "split_id": _ID,
                "split_config": {"type": "object"},
                "params": {"type": "object"},
                "seed": {"type": "integer"},
                "device": {"type": "string"},
                "stage": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string"},
                "name": {"type": "string"},
                "repeats": {"type": "integer", "minimum": 1, "maximum": 32},
                "seeds": {"type": "array", "items": {"type": "integer"}},
            },
            ["dataset_version_id", "model_id"],
        ),
        method="POST",
        path="/api/runs",
        body=True,
    ),
    ToolSpec(
        name="create_sweep",
        description="按参数网格创建批量实验（POST /api/runs/sweep）。sweep 为 {参数名: [取值...]}，可使用 split_id 或自动默认划分。",
        input_schema=_object_schema(
            {
                "model_id": _ID,
                "dataset_version_id": _ID,
                "split_id": _ID,
                "params": {"type": "object"},
                "sweep": {"type": "object"},
                "seeds": {"type": "array", "items": {"type": "integer"}},
                "seed": {"type": "integer"},
                "repeats": {"type": "integer", "minimum": 1, "maximum": 32},
                "device": {"type": "string"},
                "stage": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string"},
            },
            ["model_id", "dataset_version_id", "sweep"],
        ),
        method="POST",
        path="/api/runs/sweep",
        body=True,
    ),
    ToolSpec(
        name="cancel_run",
        description="请求取消排队中或运行中的实验。需要 write 权限。",
        input_schema=_object_schema({"run_id": _ID}, ["run_id"]),
        method="POST",
        path="/api/runs/{run_id}/cancel",
    ),
    ToolSpec(
        name="retry_run",
        description="基于已有实验创建重试运行。需要 write 权限。",
        input_schema=_object_schema({"run_id": _ID}, ["run_id"]),
        method="POST",
        path="/api/runs/{run_id}/retry",
    ),
    ToolSpec(
        name="get_benchmarks",
        description="查看数据集版本 × 模型聚合基准矩阵。",
        input_schema=_object_schema(
            {
                "model_family": {"type": "string"},
                "source_type": {"type": "string"},
                "dataset_slug": {"type": "string"},
                "stage": {"type": "string"},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "min_runs": {"type": "integer", "minimum": 1},
                "metric": {"type": "string", "enum": ["oa", "aa", "kappa"]},
                "q": {"type": "string"},
            }
        ),
        method="GET",
        path="/api/benchmarks",
        query_keys=_BENCHMARK_QUERY,
    ),
    ToolSpec(
        name="get_leaderboard",
        description="查看按指标排序的模型排行榜。",
        input_schema=_object_schema(
            {
                "model_family": {"type": "string"},
                "source_type": {"type": "string"},
                "dataset_slug": {"type": "string"},
                "stage": {"type": "string"},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "min_runs": {"type": "integer", "minimum": 1},
                "metric": {"type": "string", "enum": ["oa", "aa", "kappa"]},
                "q": {"type": "string"},
            }
        ),
        method="GET",
        path="/api/benchmarks/leaderboard",
        query_keys=_BENCHMARK_QUERY,
    ),
    ToolSpec(
        name="list_papers",
        description="检索论文库，支持关键词、阅读状态、标签、期刊、年份、分区、收藏等筛选。",
        input_schema=_object_schema(
            {
                "q": {"type": "string"},
                "status": {"type": "string"},
                "tag": {"type": "string"},
                "venue": {"type": "string"},
                "year": {"type": "integer"},
                "partition": {"type": "string"},
                "keyword": {"type": "string"},
                "favorite": {"type": "boolean"},
                "sort": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0},
            }
        ),
        method="GET",
        path="/api/papers",
        query_keys=(
            "q",
            "status",
            "tag",
            "venue",
            "year",
            "partition",
            "keyword",
            "favorite",
            "sort",
            "limit",
            "offset",
        ),
    ),
    ToolSpec(
        name="get_paper",
        description="查看单篇论文的元数据、摘要、标签与内容摘要。",
        input_schema=_object_schema({"paper_id": _ID}, ["paper_id"]),
        method="GET",
        path="/api/papers/{paper_id}",
    ),
    ToolSpec(
        name="update_paper",
        description="更新论文元数据/状态/标签（仅传入需要修改的字段）。需要 write 权限。",
        input_schema=_object_schema(
            {
                "paper_id": _ID,
                "title": {"type": "string"},
                "authors": {"type": "string"},
                "venue": {"type": "string"},
                "year": {"type": "integer"},
                "doi": {"type": "string"},
                "url": {"type": "string"},
                "abstract": {"type": "string"},
                "notes": {"type": "string"},
                "status": {"type": "string", "enum": ["unread", "reading", "read"]},
                "favorite": {"type": "boolean"},
                "partition": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            ["paper_id"],
        ),
        method="PATCH",
        path="/api/papers/{paper_id}",
        body=True,
    ),
)

TOOLS = {spec.name: spec for spec in TOOL_SPECS}


def _jsonrpc_result(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _jsonrpc_error(
    request_id: Any, code: int, message: str, data: Any | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _require_int(args: dict[str, Any], key: str) -> int:
    value = args.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolInputError(f"参数 {key} 必须是正整数")
    if value < 1:
        raise ToolInputError(f"参数 {key} 必须是正整数")
    return int(value)


def _query_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict, tuple, set)):
        raise ToolInputError("查询参数不能是数组或对象")
    return value


def _build_tool_call(
    spec: ToolSpec, args: Any
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolInputError("arguments 必须是 JSON 对象")
    allowed_keys = set(spec.input_schema.get("properties", {}).keys())
    unknown = sorted(set(args) - allowed_keys)
    if unknown:
        raise ToolInputError("未知参数: " + ", ".join(unknown))
    path_names = _PATH_PARAM_RE.findall(spec.path)
    path_values: dict[str, int] = {}
    for name in path_names:
        path_values[name] = _require_int(args, name)
    path = spec.path
    for name, value in path_values.items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))

    params: dict[str, Any] | None = None
    if spec.query_keys:
        params = {}
        for key in spec.query_keys:
            if key in args and args[key] is not None:
                params[key] = _query_value(args[key])
        if not params:
            params = None

    body: dict[str, Any] | None = None
    if spec.body:
        body = {
            key: value
            for key, value in args.items()
            if key not in path_names and value is not None
        }
    return path, params, body


async def _call_internal(
    request: Request,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    headers = {"accept": "application/json"}
    for header in ("authorization", "cookie"):
        value = request.headers.get(header)
        if value:
            headers[header] = value
    transport_kwargs: dict[str, Any] = {"app": request.app}
    try:
        transport = httpx.ASGITransport(**transport_kwargs, client=("127.0.0.1", 12345))
    except TypeError:  # older httpx without client kwarg
        transport = httpx.ASGITransport(**transport_kwargs)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://internal", timeout=120.0
    ) as client:
        return await client.request(
            method, path, params=params, json=body, headers=headers
        )


def _error_text(response: httpx.Response) -> str:
    text = ""
    try:
        payload = response.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        detail = payload.get("detail", payload)
        if isinstance(detail, str):
            text = detail
        else:
            try:
                text = json.dumps(detail, ensure_ascii=False, default=str)
            except Exception:
                text = str(detail)
    if not text:
        try:
            text = str(response.text or "")
        except Exception:
            text = ""
    text = " ".join(text.split())
    if len(text) > 1500:
        text = text[:1499] + "…"
    return text or f"平台接口返回 HTTP {response.status_code}"


async def _invoke_tool(
    request: Request, name: str, args: Any
) -> dict[str, Any]:
    spec = TOOLS.get(name)
    if spec is None:
        raise UnknownToolError(name)
    path, params, body = _build_tool_call(spec, args)
    response = await _call_internal(request, spec.method, path, params=params, body=body)
    if response.status_code >= 400:
        message = _error_text(response)
        return {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": f"HTTP {response.status_code}: {message}",
                }
            ],
        }
    data: Any = {}
    if response.content:
        try:
            data = response.json()
        except ValueError:
            data = {"text": response.text}
    result: dict[str, Any] = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(data, ensure_ascii=False, default=str),
            }
        ]
    }
    if isinstance(data, dict):
        result["structuredContent"] = data
    elif isinstance(data, list):
        result["structuredContent"] = {"items": data}
    return result


def _protocol_version(value: Any) -> str:
    requested = str(value or "").strip()
    if requested and len(requested) <= 64:
        return requested
    return LATEST_PROTOCOL_VERSION


async def _handle_rpc(request: Request, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _jsonrpc_error(None, -32600, "Invalid Request")
    request_id = message.get("id")
    has_id = "id" in message
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return _jsonrpc_error(request_id, -32600, "Invalid Request")

    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        version = _protocol_version(params.get("protocolVersion"))
        return _jsonrpc_result(
            request_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "HISplatform",
                    "version": get_settings().app_version,
                },
                "instructions": (
                    "HISplatform 高光谱分类实验平台工具。每次工具调用都以当前个人 API Token "
                    "所属用户的身份执行：viewer 只读，researcher/admin 可创建实验/模板/划分等；"
                    "写操作需要 Token 含 write 权限，调用本端点需要 agent 权限。"
                    "模型费用由你运行的 Agent 自行承担；如需计入平台个人账本，可将 "
                    "OpenAI 兼容模型基址指向 /api/agent/gateway/v1。"
                ),
            },
        )
    if method == "ping":
        return _jsonrpc_result(request_id, {})
    if method == "tools/list":
        return _jsonrpc_result(
            request_id,
            {"tools": [spec.public_payload() for spec in TOOL_SPECS]},
        )
    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return _jsonrpc_error(request_id, -32602, "Invalid params")
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _jsonrpc_error(request_id, -32602, "缺少工具名")
        arguments = params.get("arguments", {})
        try:
            result = await _invoke_tool(request, name, arguments)
        except UnknownToolError:
            return _jsonrpc_error(request_id, -32602, f"未知工具: {name}")
        except ToolInputError as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": str(exc)}],
                },
            }
        return _jsonrpc_result(request_id, result)
    if not has_id:
        return None
    return _jsonrpc_error(request_id, -32601, f"Method not found: {method}")


@router.post("/api/mcp")
async def mcp_endpoint(
    request: Request,
    _user=Depends(require_agent_scope),
):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_jsonrpc_error(None, -32700, "Parse error: 请求体不是有效 JSON"),
        )
    if isinstance(body, list):
        responses: list[dict[str, Any]] = []
        for message in body:
            response = await _handle_rpc(request, message)
            if response is not None:
                responses.append(response)
        if not responses:
            return Response(status_code=202)
        return JSONResponse(content=responses)
    response = await _handle_rpc(request, body)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(content=response)
