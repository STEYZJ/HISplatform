"""平台 MCP 工具服务（Streamable HTTP JSON-RPC）。

外部 Agent（用户自行安装的 Orca / Claude Code / Codex / OpenCode 等）使用
个人 API Token（需 read / write / agent 权限）通过 ``POST /api/mcp`` 调用。

工具覆盖平台全部功能：
- 常用领域操作提供语义化工具（数据集、模型、实验、基准、论文、系统、用户等）；
- 提供 ``list_platform_api_endpoints`` / ``describe_platform_api_operation`` 与
  ``platform_api_request`` 通用调用，覆盖全部 ``/api/**`` REST 操作（含文件上传、
  管理接口及未来新增接口）；
- 所有调用在平台进程内转发到既有 REST API，因此完整复用角色权限、配额、限流
  与审计；大文件流式下载（/api/files、SSE events、完整 bundle）不经过 MCP 缓冲，
  请使用 SDK/CLI 或直接 REST。
"""

from __future__ import annotations

import base64
import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any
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
_EVENTS_PATH_RE = re.compile(r"^/api/runs/[^/]+/events$")
_FILE_STREAM_RE = re.compile(r"^/api/files/[^/]+(?:/download)?$")
_BUNDLE_PATH_RE = re.compile(r"^/api/runs/[^/]+/bundle$")

MAX_BINARY_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_UPLOAD_BYTES_PER_FILE = 64 * 1024 * 1024
MAX_UPLOAD_BYTES_TOTAL = 96 * 1024 * 1024

_FILE_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "filename": {
            "type": "string",
            "description": "上传文件名（含扩展名，如 cube.mat / model.zip / paper.pdf）",
        },
        "content_base64": {
            "type": "string",
            "description": "文件内容 Base64；大型文件建议使用 SDK/CLI 或直接 REST 上传",
        },
        "content_type": {
            "type": "string",
            "description": "可选 MIME 类型，默认 application/octet-stream",
        },
    },
    "required": ["filename", "content_base64"],
    "additionalProperties": False,
}


class ToolInputError(ValueError):
    """工具参数不合法。"""


class UnknownToolError(LookupError):
    """MCP 工具名不存在。"""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    method: str
    path: str
    body: bool = False
    multipart: bool = False
    binary: bool = False
    text: bool = False


@dataclass
class ResolvedTool:
    spec: ToolSpec
    input_schema: dict[str, Any]
    path_params: tuple[str, ...] = ()
    query_keys: tuple[str, ...] = ()
    file_fields: dict[str, str] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.spec.name

    def public_payload(self) -> dict[str, Any]:
        return {
            "name": self.spec.name,
            "description": self.spec.description,
            "inputSchema": self.input_schema,
        }


def _object_schema(
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    *,
    additional: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": additional,
    }
    if required:
        schema["required"] = required
    return schema


_ID = {"type": "integer", "minimum": 1}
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


def _t(
    name: str,
    description: str,
    method: str,
    path: str,
    *,
    body: bool = False,
    multipart: bool = False,
    binary: bool = False,
    text: bool = False,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        method=method,
        path=path,
        body=body,
        multipart=multipart,
        binary=binary,
        text=text,
    )


# 少数以 dict 作为请求体的端点 OpenAPI 无字段信息，这里补全 schema 便于 Agent 正确调用。
BODY_SCHEMA_OVERRIDES: dict[str, dict[str, Any]] = {
    "update_llm_config": {
        "properties": {
            "provider": {
                "type": "string",
                "description": "服务商：deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom",
            },
            "base_url": {"type": "string", "description": "OpenAI/上游兼容 Base URL（可留空使用默认）"},
            "model": {"type": "string", "description": "模型名称"},
            "api_key": {"type": "string", "description": "上游 API Key；留空保留旧 Key（切换服务商/Base URL 时必须重填）"},
            "currency": {"type": "string", "description": "计费币种，例如 CNY/USD"},
            "input_price_per_million": {"type": "number", "minimum": 0},
            "output_price_per_million": {"type": "number", "minimum": 0},
            "monthly_budget": {"type": "number", "minimum": 0, "description": "0 表示不限制"},
            "enabled": {"type": "boolean"},
        },
        "required": ["provider", "model"],
        "additionalProperties": False,
    },
    "create_chat_session": {
        "properties": {
            "title": {"type": "string", "description": "可选会话标题"},
        },
        "additionalProperties": False,
    },
    "send_chat_message": {
        "properties": {
            "content": {"type": "string", "description": "发送给平台智能体的文本消息"},
        },
        "required": ["content"],
        "additionalProperties": False,
    },
}

# 语义化工具目录：覆盖平台全部业务域。输入 schema 由 OpenAPI 自动生成，
# 保证字段/约束与真实接口一致。
TOOL_SPECS: tuple[ToolSpec, ...] = (
    # ---------------------------------------------------------------- 平台/系统
    _t("platform_overview", "查看平台概览：数据、模型、实验、论文等统计信息。", "GET", "/api/agent/overview"),
    _t("get_dashboard", "查看仪表盘：统计、近期/运行中/最佳实验、GPU 与存储状态。", "GET", "/api/dashboard"),
    _t("get_platform_health", "查看智能体健康检查信息。", "GET", "/api/agent/health"),
    _t("get_detailed_health", "查看详细健康检查（数据库、对象存储、调度器、磁盘/GPU 等）。", "GET", "/api/health/detailed"),
    _t("get_system_info", "查看系统信息：版本、数量统计、存储、GPU、配置与安全姿态。", "GET", "/api/system"),
    _t("get_storage", "查看对象存储与磁盘存储用量。", "GET", "/api/storage"),
    _t("list_gpus", "查看 GPU 列表与显存/利用率/温度。", "GET", "/api/gpus"),
    _t("get_gpu_detail", "查看单个 GPU 详情（含占用进程与关联实验）。", "GET", "/api/gpus/{index}"),
    _t("list_tmux_sessions", "查看训练 tmux 会话列表。", "GET", "/api/system/tmux"),
    _t("get_training_schema", "查看原生模型训练参数 schema、指标与实验状态列表。", "GET", "/api/meta/training-schema"),
    _t("global_search", "全局搜索数据集、模型、实验、论文等（必填 q）。", "GET", "/api/search"),
    _t("get_settings", "查看平台设置与设置项 schema（管理员）。", "GET", "/api/settings"),
    _t("update_settings", "更新平台设置（管理员）。请先调用 get_settings 查看 values 与 schema（键名和取值范围）。", "PATCH", "/api/settings", body=True),
    _t("list_audit_logs", "查询审计日志（管理员），支持关键词/操作者/方法/结果/日期与分页。", "GET", "/api/audit-logs"),
    # ---------------------------------------------------------------- 数据集/划分
    _t("list_datasets", "列出平台中的高光谱数据集（含版本与类别概要）。", "GET", "/api/datasets"),
    _t("get_dataset", "查看指定数据集详情。", "GET", "/api/datasets/{dataset_id}"),
    _t("update_dataset", "修改数据集名称、描述、类别名、备注、默认 patch 大小。", "PATCH", "/api/datasets/{dataset_id}", body=True),
    _t("delete_dataset", "删除数据集（受角色/关联数据约束）。", "DELETE", "/api/datasets/{dataset_id}"),
    _t("ingest_datasets", "从服务器本地数据源目录扫描并导入数据集（可指定 source_root）。", "POST", "/api/datasets/ingest", body=True),
    _t(
        "upload_dataset",
        "上传数据集文件（.mat/.npy/.npz/.tif/压缩包等）并创建新版本。files 为 [{filename, content_base64, content_type?}] 数组；大文件请用 SDK/CLI 或 REST。",
        "POST",
        "/api/datasets/upload",
        multipart=True,
    ),
    _t("list_dataset_versions", "列出指定数据集的全部版本。", "GET", "/api/datasets/{dataset_id}/versions"),
    _t("get_dataset_version", "查看指定数据集版本详情（形状、波段、类别、文件等）。", "GET", "/api/dataset-versions/{version_id}"),
    _t("list_dataset_version_files", "列出指定数据集版本的文件清单。", "GET", "/api/dataset-versions/{version_id}/files"),
    _t("list_splits", "列出指定数据集版本已有的 train/val/test 划分。", "GET", "/api/dataset-versions/{version_id}/splits"),
    _t("create_split", "为数据集版本创建划分（字段与 POST /api/dataset-versions/{version_id}/splits 一致）。", "POST", "/api/dataset-versions/{version_id}/splits", body=True),
    _t("delete_split", "删除指定 split。", "DELETE", "/api/splits/{split_id}"),
    _t("list_split_presets", "列出数据集/模型对应的 split 预设。", "GET", "/api/split-presets"),
    _t("create_split_preset", "创建 split 预设（name、method、比例/数量、seed 等）。", "POST", "/api/split-presets", body=True),
    _t("delete_split_preset", "删除 split 预设。", "DELETE", "/api/split-presets/{preset_id}"),
    _t("get_pixel_spectrum", "查询数据集版本指定像元 (x, y) 的光谱曲线。", "GET", "/api/dataset-versions/{version_id}/pixel-spectrum"),
    _t("get_split_map", "生成并返回数据集版本的 split 空间分布图（PNG，Base64/MCP image）。", "GET", "/api/dataset-versions/{version_id}/split-map.png", binary=True),
    # ---------------------------------------------------------------- 模型/资产
    _t("list_models", "列出平台注册的模型（原生模型与外部适配器）及其参数能力。", "GET", "/api/models"),
    _t("get_model", "查看指定模型详情。", "GET", "/api/models/{model_id}"),
    _t("sync_models", "同步模型注册表（扫描 adapters 等）。", "POST", "/api/models/sync"),
    _t("delete_model", "删除指定模型（受管理员/关联数据约束）。", "DELETE", "/api/models/{model_id}"),
    _t("doctor_model", "运行指定模型的环境/依赖/适配器诊断。", "POST", "/api/models/{model_id}/doctor"),
    _t(
        "import_model_package",
        "导入模型包 zip（file 为 {filename, content_base64, content_type?}；大文件请用 SDK/CLI 或 REST）。",
        "POST",
        "/api/models/import-package",
        multipart=True,
    ),
    _t("list_model_assets", "列出模型资产（可按模型/基座/数据集/阶段/日期/关键词筛选）。", "GET", "/api/model-assets"),
    _t("list_model_asset_groups", "按基座模型/数据集等聚合查看模型资产分组。", "GET", "/api/model-assets/groups"),
    _t("get_model_asset", "查看指定模型资产详情。", "GET", "/api/model-assets/{asset_id}"),
    _t("update_model_asset", "修改模型资产名称/备注。", "PATCH", "/api/model-assets/{asset_id}", body=True),
    _t("delete_model_asset", "删除指定模型资产。", "DELETE", "/api/model-assets/{asset_id}"),
    # ---------------------------------------------------------------- 实验/对比/基准
    _t("list_runs", "列出实验运行记录，支持状态、模型、数据集、版本、分组、阶段、关键词、日期、排序与分页筛选。", "GET", "/api/runs"),
    _t("get_run", "查看单个实验运行的配置、状态与指标摘要。", "GET", "/api/runs/{run_id}"),
    _t("get_run_metrics", "查看单次实验的逐 epoch 指标序列。", "GET", "/api/runs/{run_id}/metrics"),
    _t("get_run_logs", "读取单次实验的训练日志末尾内容。", "GET", "/api/runs/{run_id}/logs"),
    _t(
        "create_run",
        "创建训练实验（字段与 POST /api/runs 一致，支持单次/多 seed/自动 split）。需要 write 权限并受角色/配额约束。",
        "POST",
        "/api/runs",
        body=True,
    ),
    _t(
        "create_sweep",
        "按参数网格创建批量实验（POST /api/runs/sweep）。sweep 为 {参数名: [取值...]}，split_id 可省略自动创建默认划分。",
        "POST",
        "/api/runs/sweep",
        body=True,
    ),
    _t("cancel_run", "请求取消排队中或运行中的实验。需要 write 权限。", "POST", "/api/runs/{run_id}/cancel"),
    _t("retry_run", "基于已有实验创建重试运行。需要 write 权限。", "POST", "/api/runs/{run_id}/retry"),
    _t("delete_run", "删除指定实验运行及其产物（不可恢复）。需要 write 权限。", "DELETE", "/api/runs/{run_id}"),
    _t("batch_delete_runs", "批量删除实验运行（ids 列表）。需要 write 权限。", "POST", "/api/runs/batch-delete", body=True),
    _t("create_inference_run", "用已有实验的模型/checkpoint 发起推理实验（dataset_version_id、checkpoint_id 等可选）。", "POST", "/api/runs/{run_id}/inference", body=True),
    _t(
        "download_run_bundle",
        "导出并返回实验包 zip（Base64）。为安全默认且仅支持不含 checkpoint/artifacts 的轻量包；完整实验包请用 SDK/CLI 或 REST GET /api/runs/{id}/bundle。",
        "GET",
        "/api/runs/{run_id}/bundle",
        binary=True,
    ),
    _t(
        "import_run_bundle",
        "导入实验包 zip（file 为 {filename, content_base64, content_type?}；大文件请用 SDK/CLI 或 REST）。",
        "POST",
        "/api/runs/import-bundle",
        multipart=True,
    ),
    _t("get_classification_map_tif", "导出并返回实验分类结果 GeoTIFF（Base64）。", "GET", "/api/runs/{run_id}/classification-map.tif", binary=True),
    _t("list_groups", "列出实验组（多 seed/多数据集分组）。", "GET", "/api/groups"),
    _t("get_group", "查看实验组详情。", "GET", "/api/groups/{group_id}"),
    _t("delete_group", "删除实验组。", "DELETE", "/api/groups/{group_id}"),
    _t("list_comparisons", "列出已保存的实验对比。", "GET", "/api/comparisons"),
    _t("preview_comparison", "预览实验对比（run_ids/group_ids 与选项，不保存）。", "POST", "/api/comparisons/preview", body=True),
    _t("save_comparison", "保存实验对比（name、run_ids/group_ids、options、notes）。", "POST", "/api/comparisons", body=True),
    _t("get_comparison", "查看已保存的实验对比详情。", "GET", "/api/comparisons/{comparison_id}"),
    _t("delete_comparison", "删除已保存的实验对比。", "DELETE", "/api/comparisons/{comparison_id}"),
    _t("export_comparison", "导出已保存的实验对比（format 如 json/csv/markdown）。", "GET", "/api/comparisons/{comparison_id}/export", text=True),
    _t("get_benchmarks", "查看数据集版本 × 模型聚合基准矩阵。", "GET", "/api/benchmarks"),
    _t("get_leaderboard", "查看按指标排序的模型排行榜。", "GET", "/api/benchmarks/leaderboard"),
    _t("export_benchmarks", "导出基准矩阵文本（format=csv|markdown|latex，可按相同筛选条件）。", "GET", "/api/benchmarks/export", text=True),
    # ---------------------------------------------------------------- 论文/知识
    _t("list_papers", "检索论文库，支持关键词、阅读状态、标签、期刊、年份、分区、收藏等筛选。", "GET", "/api/papers"),
    _t("get_paper", "查看单篇论文的元数据、摘要、标签与内容摘要。", "GET", "/api/papers/{paper_id}"),
    _t("update_paper", "更新论文元数据/状态/标签（仅传入需要修改的字段；需要 write 权限）。", "PATCH", "/api/papers/{paper_id}", body=True),
    _t("delete_paper", "删除论文及其 PDF 文件。需要 write 权限。", "DELETE", "/api/papers/{paper_id}"),
    _t(
        "upload_paper",
        "上传单篇 PDF 论文（file 为 {filename, content_base64}；其他元数据表单项可选）。",
        "POST",
        "/api/papers/upload",
        multipart=True,
    ),
    _t(
        "upload_paper_archive",
        "上传论文压缩包（zip/tar/tar.gz，file 为 {filename, content_base64}）并批量入库。",
        "POST",
        "/api/papers/upload-archive",
        multipart=True,
    ),
    _t(
        "inspect_paper",
        "识别 PDF 元数据而不入库（file 为 {filename, content_base64}）。",
        "POST",
        "/api/papers/inspect",
        multipart=True,
    ),
    _t("import_local_papers", "从本地文献目录导入论文（需服务器上存在 data/literature 等文件）。", "POST", "/api/papers/import-local"),
    _t("enrich_paper", "补全单篇论文的缺失元数据（authors/venue/year/doi/abstract 等）。", "POST", "/api/papers/{paper_id}/enrich"),
    _t("paper_duplicates", "查看论文库中的重复项。", "GET", "/api/papers/duplicates"),
    _t("knowledge_graph", "获取论文知识图谱（节点与边）。", "GET", "/api/knowledge/graph"),
    _t("export_obsidian", "导出论文 Obsidian vault zip（Base64）。", "GET", "/api/knowledge/obsidian", binary=True),
    _t("get_file_meta", "查看对象文件元数据（不下载文件内容）。", "GET", "/api/files/{file_id}/meta"),
    _t("download_file", "下载对象文件内容（Base64/图片）。先检查文件大小，超过 8 MB 会拒绝并提示改用 SDK/CLI 或 REST。", "GET", "/api/files/{file_id}", binary=True),
    # ---------------------------------------------------------------- 个人/用户/Token
    _t("get_my_profile", "查看当前登录用户资料。", "GET", "/api/auth/me"),
    _t("update_my_profile", "更新当前用户昵称或密码。", "PATCH", "/api/auth/me", body=True),
    _t("get_my_quota", "查看当前用户存储/并发配额；管理员可传 user_id 查看他人。", "GET", "/api/auth/quota"),
    _t("list_team", "查看团队成员列表。", "GET", "/api/auth/team"),
    _t("get_notification_settings", "查看当前用户的实验通知设置。", "GET", "/api/auth/notifications"),
    _t("update_notification_settings", "更新当前用户的实验完成/失败通知设置（webhook/email/开关）。", "PUT", "/api/auth/notifications", body=True),
    _t("list_api_tokens", "查看当前用户的个人 API Token 列表（不返回明文）。", "GET", "/api/auth/tokens"),
    _t("create_api_token", "创建个人 API Token（返回一次明文；可指定 name、expires_days、scopes）。", "POST", "/api/auth/tokens", body=True),
    _t("revoke_api_token", "撤销当前用户的指定 API Token。", "DELETE", "/api/auth/tokens/{token_id}"),
    _t("list_users", "列出平台用户（管理员）。", "GET", "/api/users"),
    _t("create_user", "创建平台用户（管理员；username/display_name/password/role）。", "POST", "/api/users", body=True),
    _t("update_user", "修改用户资料/角色/启用状态/重置密码（管理员）。", "PATCH", "/api/users/{user_id}", body=True),
    _t("get_external_agent_config", "查看当前用户外部 Agent 接入配置与模型网关可用状态（不含密钥）。", "GET", "/api/agent/external/config"),
    # ---------------------------------------------------------------- 个人 API/工作流/智能体
    _t("get_llm_config", "查看当前用户的个人 LLM API 配置（Key 仅掩码）。", "GET", "/api/agent/llm/config"),
    _t("update_llm_config", "保存/更新当前用户的个人 LLM API 配置（provider/model/api_key/价格/预算等）。", "PUT", "/api/agent/llm/config", body=True),
    _t("delete_llm_config", "删除当前用户的个人 LLM API 配置。", "DELETE", "/api/agent/llm/config"),
    _t("test_llm_config", "测试当前用户个人 LLM API 连通性。", "POST", "/api/agent/llm/config/test"),
    _t("get_llm_usage", "查看当前用户个人 LLM 用量与账本明细。", "GET", "/api/agent/llm/usage"),
    _t("get_llm_billing", "查看全平台 LLM 走账总览（管理员）。", "GET", "/api/agent/llm/billing"),
    _t("list_agent_tasks", "列出智能体后台任务（自动任务/工作流）。", "GET", "/api/agent/tasks"),
    _t("retry_agent_task", "重试指定智能体后台任务。", "POST", "/api/agent/tasks/{task_id}/retry"),
    _t("workflow_paper", "运行论文 AI 工作流（校对/补全元数据与标签；apply 控制是否应用）。", "POST", "/api/agent/workflows/paper/{paper_id}"),
    _t("workflow_dataset", "运行数据集 AI 诊断工作流。", "POST", "/api/agent/workflows/dataset/{dataset_id}"),
    _t("workflow_model", "运行模型 AI 诊断工作流。", "POST", "/api/agent/workflows/model/{model_id}"),
    _t("workflow_run", "运行实验 AI 分析工作流。", "POST", "/api/agent/workflows/run/{run_id}"),
    _t("adapt_literature", "触发文献自动补全任务（all_missing/limit/online）。", "POST", "/api/agent/adapt/literature", body=True),
    _t("adapt_paper", "对单篇论文触发自动补全。", "POST", "/api/agent/adapt/paper/{paper_id}"),
    _t("adapt_dataset", "对数据集触发适配桥接（target_id/model_id/alias/online）。", "POST", "/api/agent/adapt/dataset", body=True),
    _t("adapt_model", "对模型包/适配器触发自动适配（target_id/model_id/alias/online）。", "POST", "/api/agent/adapt/model", body=True),
    _t("list_chat_sessions", "查看当前用户的平台原生智能体会话列表。", "GET", "/api/agent/chat/sessions"),
    _t("create_chat_session", "创建平台原生智能体会话。", "POST", "/api/agent/chat/sessions", body=True),
    _t("delete_chat_session", "删除平台原生智能体会话。", "DELETE", "/api/agent/chat/sessions/{session_id}"),
    _t("get_chat_messages", "查看平台原生智能体会话消息。", "GET", "/api/agent/chat/sessions/{session_id}/messages"),
    _t("send_chat_message", "向平台原生智能体会话发送消息（使用当前用户个人 API 记账）。", "POST", "/api/agent/chat/sessions/{session_id}/messages", body=True),
    _t("get_orca_status", "查看内嵌 Orca 运行时状态与可用性。", "GET", "/api/agent/orca/status"),
    _t("orca_setup", "注册当前仓库为 Orca 工作区（内嵌 Orca 共享运行时）。", "POST", "/api/agent/orca/setup"),
    _t("orca_start", "启动内嵌 Orca 运行时。", "POST", "/api/agent/orca/start"),
    _t("orca_stop", "停止平台管理的 Orca 运行时。", "POST", "/api/agent/orca/stop"),
    _t("get_orca_web", "获取内嵌 Orca Web 客户端配对链接。", "GET", "/api/agent/orca/web"),
)

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}


def _custom_schemas() -> dict[str, dict[str, Any]]:
    return {
        "list_platform_api_endpoints": _object_schema(
            {
                "q": {
                    "type": "string",
                    "description": "可选关键词过滤（匹配路径、方法、摘要）",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 500,
                    "description": "最多返回条数（默认 200）",
                },
            }
        ),
        "describe_platform_api_operation": _object_schema(
            {
                "method": {
                    "type": "string",
                    "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                },
                "path": {
                    "type": "string",
                    "description": "OpenAPI 路径模板，例如 /api/runs/{run_id}",
                },
            },
            ["method", "path"],
        ),
        "platform_api_request": _object_schema(
            {
                "method": {
                    "type": "string",
                    "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                    "description": "HTTP 方法",
                },
                "path": {
                    "type": "string",
                    "description": "以 /api/ 开头的平台 REST 路径（可含查询参数请放 query）",
                },
                "query": {
                    "type": "object",
                    "additionalProperties": True,
                    "description": "查询参数对象",
                },
                "body": {
                    "type": "object",
                    "additionalProperties": True,
                    "description": "JSON 请求体对象",
                },
                "form": {
                    "type": "object",
                    "additionalProperties": True,
                    "description": "multipart/form-data 文本字段",
                },
                "files": {
                    "type": "array",
                    "description": "multipart 文件列表，每项 {field, filename, content_base64, content_type?}",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string"},
                            "filename": {"type": "string"},
                            "content_base64": {"type": "string"},
                            "content_type": {"type": "string"},
                        },
                        "required": ["field", "filename", "content_base64"],
                        "additionalProperties": False,
                    },
                },
            },
            ["method", "path"],
        ),
    }


CUSTOM_DESCRIPTIONS = {
    "list_platform_api_endpoints": "列出平台全部 /api REST 端点及对应 MCP 工具/排除原因，便于发现平台一切功能。",
    "describe_platform_api_operation": "查看某个 REST 操作的参数与请求体 schema（自动解析 OpenAPI 引用）。",
    "platform_api_request": "通用平台 REST 调用：以当前个人 API Token 身份调用任意 /api/** 端点（支持 JSON/query/multipart 上传），完整复用角色、scope、配额与审计。SSE events、/api/files 大文件流与完整 bundle 请用 SDK/CLI/REST。",
}


def _deepcopy_schema(value: Any) -> Any:
    return copy.deepcopy(value)


def _resolve_schema(
    node: Any,
    components: dict[str, Any],
    seen: frozenset[str] = frozenset(),
    depth: int = 0,
) -> Any:
    if depth > 12:
        return {}
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            name = ref.rsplit("/", 1)[-1]
            if name in seen:
                return {"type": "object"}
            target = components.get(name)
            if target is None:
                return {}
            return _resolve_schema(target, components, seen | {name}, depth + 1)
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in {"$defs", "definitions"}:
                continue
            out[key] = _resolve_schema(value, components, seen, depth + 1)
        return out
    if isinstance(node, list):
        return [_resolve_schema(item, components, seen, depth + 1) for item in node]
    return node


def _is_binary_schema(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    if schema.get("contentMediaType") or schema.get("format") == "binary":
        return True
    items = schema.get("items")
    return isinstance(items, dict) and _is_binary_schema(items)


def _transform_multipart_schema(
    schema: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    transformed = _deepcopy_schema(schema)
    file_fields: dict[str, str] = {}
    properties = transformed.get("properties")
    if not isinstance(properties, dict):
        return transformed, file_fields
    for name, prop in list(properties.items()):
        if not isinstance(prop, dict):
            continue
        if prop.get("type") == "array" and _is_binary_schema(prop.get("items")):
            file_fields[name] = "array"
            properties[name] = {
                "type": "array",
                "description": "文件列表：[{filename, content_base64, content_type?}]",
                "items": _deepcopy_schema(_FILE_ITEM_SCHEMA),
            }
        elif _is_binary_schema(prop):
            file_fields[name] = "single"
            properties[name] = _deepcopy_schema(_FILE_ITEM_SCHEMA)
    return transformed, file_fields


def _openapi_operation(
    openapi: dict[str, Any], method: str, path: str
) -> dict[str, Any] | None:
    operation = (openapi.get("paths") or {}).get(path)
    if not isinstance(operation, dict):
        return None
    return operation.get(method.lower())


def _build_resolved_tool(
    openapi: dict[str, Any], spec: ToolSpec
) -> ResolvedTool:
    components = ((openapi.get("components") or {}).get("schemas")) or {}
    operation = _openapi_operation(openapi, spec.method, spec.path)
    path_params = tuple(_PATH_PARAM_RE.findall(spec.path))
    properties: dict[str, Any] = {}
    required: list[str] = []
    query_keys: list[str] = []
    file_fields: dict[str, str] = {}
    additional = False

    if operation is None:
        raise ValueError(
            f"MCP 工具 {spec.name} 对应的 OpenAPI 操作不存在: {spec.method} {spec.path}"
        )

    for param in operation.get("parameters") or []:
        if not isinstance(param, dict):
            continue
        name = str(param.get("name") or "")
        if not name:
            continue
        schema = _resolve_schema(param.get("schema") or {}, components)
        if param.get("description"):
            schema.setdefault("description", str(param["description"]))
        if param.get("in") == "query":
            query_keys.append(name)
        properties[name] = schema
        if param.get("required") or param.get("in") == "path":
            if name not in required:
                required.append(name)

    if spec.body or spec.multipart:
        request_body = operation.get("requestBody") or {}
        content = request_body.get("content") or {}
        media_type = "multipart/form-data" if spec.multipart else "application/json"
        media = content.get(media_type)
        if media is None and content:
            media = next(iter(content.values()))
        media = media or {}
        body_schema = _resolve_schema(media.get("schema") or {}, components)
        override = BODY_SCHEMA_OVERRIDES.get(spec.name)
        if override:
            body_schema = _deepcopy_schema(override)
        if spec.multipart:
            body_schema, file_fields = _transform_multipart_schema(body_schema)
        body_properties = body_schema.get("properties")
        if isinstance(body_properties, dict):
            for name, schema in body_properties.items():
                properties[name] = schema
            for name in body_schema.get("required") or []:
                if name not in required:
                    required.append(name)
            additional = bool(body_schema.get("additionalProperties") is True)
        else:
            additional = True

    if spec.name == "download_run_bundle":
        properties["include_checkpoints"] = {
            "type": "boolean",
            "default": False,
            "description": "MCP 工具固定为 false；完整 checkpoint 请使用 SDK/CLI 或 REST",
        }
        properties["include_artifacts"] = {
            "type": "boolean",
            "default": False,
            "description": "MCP 工具固定为 false；完整产物请使用 SDK/CLI 或 REST",
        }
        properties["light"] = {
            "type": "boolean",
            "default": True,
            "description": "轻量实验包（默认 true）",
        }

    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": additional,
    }
    if required:
        input_schema["required"] = required
    return ResolvedTool(
        spec=spec,
        input_schema=input_schema,
        path_params=path_params,
        query_keys=tuple(query_keys),
        file_fields=file_fields,
    )


def _excluded_reason(path: str, method: str = "") -> str:
    method = method.upper()
    if path == "/api/mcp":
        return "MCP 端点自身，不能递归调用"
    if _EVENTS_PATH_RE.match(path):
        return "SSE 流式事件；MCP 请求无法保持流，请直接用 REST 客户端订阅或轮询 get_run/logs"
    if _FILE_STREAM_RE.match(path):
        return "可能是任意大小的文件流；MCP 请使用 download_file（≤8 MB）或 get_file_meta 查看元数据，大文件用 SDK/CLI 或直接 REST"
    if _BUNDLE_PATH_RE.match(path):
        return "完整实验包可能很大；MCP 请用 download_run_bundle（轻量），完整包使用 SDK/CLI 或 REST"
    if path == "/api/agent/gateway/v1/chat/completions" and method == "POST":
        return "这是 OpenAI 兼容模型网关接口，应由 Agent 作为模型端点直接调用，而不是通过 MCP 工具"
    if path in {"/api/openapi.json", "/api/docs"}:
        return "请使用 list_platform_api_endpoints / describe_platform_api_operation"
    return ""


def _build_catalog(app) -> dict[str, ResolvedTool]:
    openapi = app.openapi()
    catalog: dict[str, ResolvedTool] = {}
    for spec in TOOL_SPECS:
        resolved = _build_resolved_tool(openapi, spec)
        catalog[resolved.name] = resolved
    custom_schemas = _custom_schemas()
    for name, schema in custom_schemas.items():
        spec = ToolSpec(
            name=name,
            description=CUSTOM_DESCRIPTIONS[name],
            method="CUSTOM",
            path="",
        )
        catalog[name] = ResolvedTool(spec=spec, input_schema=schema)
    return catalog


def _catalog_for_request(request: Request) -> dict[str, ResolvedTool]:
    app = request.app
    cache = getattr(app.state, "_mcp_catalog", None)
    if cache is None:
        cache = _build_catalog(app)
        app.state._mcp_catalog = cache
    return cache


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
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolInputError(f"参数 {key} 必须是正整数")
    return int(value)


def _query_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return [_query_value(item) for item in value]
    if isinstance(value, dict):
        raise ToolInputError("查询参数不能是对象")
    return value


def _form_value(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    if isinstance(value, dict):
        raise ToolInputError("表单字段不能是对象")
    return value


def _decode_base64_payload(value: str, label: str) -> bytes:
    text = str(value or "").strip()
    if not text:
        raise ToolInputError(f"{label} 不能为空")
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    compact = re.sub(r"\s+", "", text)
    try:
        raw = base64.b64decode(compact, validate=True)
    except Exception as exc:
        raise ToolInputError(f"{label} 不是有效的 Base64") from exc
    if len(raw) > MAX_UPLOAD_BYTES_PER_FILE:
        raise ToolInputError(
            f"{label} 解码后超过 {MAX_UPLOAD_BYTES_PER_FILE // (1024 * 1024)} MB 上限；"
            "大文件请使用 SDK/CLI 或直接 REST 上传"
        )
    return raw


def _decode_file_object(value: Any, label: str) -> tuple[str, bytes, str]:
    if not isinstance(value, dict):
        raise ToolInputError(f"{label} 必须是对象 {{filename, content_base64}}")
    filename = str(value.get("filename") or "").strip()
    if not filename:
        raise ToolInputError(f"{label}.filename 不能为空")
    if "/" in filename or "\\" in filename or "\x00" in filename:
        raise ToolInputError(f"{label}.filename 不能包含路径分隔符")
    raw = _decode_base64_payload(str(value.get("content_base64") or ""), f"{label}.content_base64")
    content_type = str(value.get("content_type") or "application/octet-stream")[:128]
    return filename, raw, content_type


def _build_tool_call(
    resolved: ResolvedTool, args: Any
) -> tuple[str, dict[str, Any] | None, Any, dict[str, Any] | None, list[tuple[str, tuple[str, bytes, str]]] | None]:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolInputError("arguments 必须是 JSON 对象")
    schema = resolved.input_schema
    all_properties = schema.get("properties") or {}
    if schema.get("additionalProperties") is not True:
        unknown = sorted(set(args) - set(all_properties))
        if unknown:
            raise ToolInputError("未知参数: " + ", ".join(unknown))

    path_params = set(resolved.path_params)
    query_keys = set(resolved.query_keys)
    properties = all_properties

    path_values: dict[str, str] = {}
    for name in resolved.path_params:
        value = args.get(name)
        if value is None:
            raise ToolInputError(f"缺少路径参数 {name}")
        prop_schema = properties.get(name) if isinstance(properties.get(name), dict) else {}
        prop_type = prop_schema.get("type")
        if prop_type == "integer" or isinstance(value, int) and not isinstance(value, bool):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ToolInputError(f"参数 {name} 必须是正整数")
            path_values[name] = str(value)
        else:
            if isinstance(value, bool) or isinstance(value, (dict, list)):
                raise ToolInputError(f"参数 {name} 格式无效")
            text = str(value)
            if not text or "/" in text or "\\" in text or ".." in text:
                raise ToolInputError(f"参数 {name} 格式无效")
            path_values[name] = quote(text, safe="")

    path = resolved.spec.path
    for name, value in path_values.items():
        path = path.replace("{" + name + "}", value)

    params: dict[str, Any] | None = None
    if resolved.query_keys:
        params = {}
        for key in resolved.query_keys:
            if key in args and args[key] is not None:
                params[key] = _query_value(args[key])
        if not params:
            params = None

    spec = resolved.spec
    json_body: Any = None
    data: dict[str, Any] | None = None
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None

    if spec.multipart:
        data = {}
        files = []
        total_bytes = 0
        for key, value in args.items():
            if key in path_params or key in query_keys or value is None:
                continue
            if key in resolved.file_fields:
                mode = resolved.file_fields[key]
                items = value if mode == "array" else [value]
                if not isinstance(items, list):
                    raise ToolInputError(f"参数 {key} 必须是文件对象数组")
                if mode == "single" and not isinstance(value, dict):
                    raise ToolInputError(f"参数 {key} 必须是文件对象")
                for index, item in enumerate(items):
                    filename, raw, content_type = _decode_file_object(
                        item, f"{key}[{index}]" if mode == "array" else key
                    )
                    total_bytes += len(raw)
                    if total_bytes > MAX_UPLOAD_BYTES_TOTAL:
                        raise ToolInputError("单次上传总大小超过 96 MB 上限；请使用 SDK/CLI 或 REST")
                    files.append((key, (filename, raw, content_type)))
            else:
                data[key] = _form_value(value)
        if not files:
            raise ToolInputError("multipart 工具需要提供至少一个文件")
    elif spec.body:
        body = {
            key: value
            for key, value in args.items()
            if key not in path_params and key not in query_keys
        }
        json_body = body
    return path, params, json_body, data, files


async def _call_internal(
    request: Request,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    data: dict[str, Any] | None = None,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
) -> httpx.Response:
    headers = {"accept": "application/json, text/plain, */*"}
    for header in ("authorization", "cookie"):
        value = request.headers.get(header)
        if value:
            headers[header] = value
    transport_kwargs: dict[str, Any] = {"app": request.app}
    try:
        transport = httpx.ASGITransport(**transport_kwargs, client=("127.0.0.1", 12345))
    except TypeError:  # older httpx without client kwarg
        transport = httpx.ASGITransport(**transport_kwargs)
    kwargs: dict[str, Any] = {"params": params}
    if files is not None:
        kwargs["files"] = files
        if data:
            kwargs["data"] = data
    elif json_body is not None:
        kwargs["json"] = json_body
    elif data is not None:
        kwargs["data"] = data
    async with httpx.AsyncClient(
        transport=transport, base_url="http://internal", timeout=180.0
    ) as client:
        return await client.request(method, path, headers=headers, **kwargs)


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


def _is_json_content_type(content_type: str) -> bool:
    return content_type == "application/json" or content_type.endswith("+json")


def _binary_result(
    content: bytes, content_type: str, filename: str = ""
) -> dict[str, Any]:
    if len(content) > MAX_BINARY_RESPONSE_BYTES:
        raise ToolInputError(
            f"响应二进制大小 {len(content)} 字节超过 MCP {MAX_BINARY_RESPONSE_BYTES // (1024 * 1024)} MB 上限；"
            "请使用 SDK/CLI 或直接 REST 下载"
        )
    encoded = base64.b64encode(content).decode("ascii")
    meta = {
        "content_type": content_type,
        "size": len(content),
        "encoding": "base64",
        "filename": filename,
        "content_base64": encoded,
    }
    content_blocks: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(meta, ensure_ascii=False, default=str)}
    ]
    if content_type in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
        content_blocks.append(
            {"type": "image", "data": encoded, "mimeType": content_type}
        )
    return {"content": content_blocks, "structuredContent": meta}


def _format_response(
    response: httpx.Response, *, binary_hint: bool = False
) -> dict[str, Any]:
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
    content_type = (
        str(response.headers.get("content-type") or "")
        .split(";", 1)[0]
        .strip()
        .lower()
    )
    body = response.content or b""
    stripped = body.lstrip()
    looks_json = stripped.startswith((b"{", b"[")) if stripped else False
    if _is_json_content_type(content_type) or (
        not binary_hint
        and not content_type.startswith("text/")
        and looks_json
        and content_type not in {"application/zip", "image/tiff", "image/png"}
    ):
        try:
            data: Any = response.json() if body else {}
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
    if content_type.startswith("text/") or content_type in {
        "application/csv",
        "application/x-yaml",
        "application/x-tex",
        "application/markdown",
    }:
        text = response.text
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": {"content_type": content_type, "text": text},
        }
    disposition = response.headers.get("content-disposition") or ""
    filename = ""
    match = re.search(r'filename="?([^";]+)"?', disposition)
    if match:
        filename = match.group(1)
    return _binary_result(body, content_type or "application/octet-stream", filename)


async def _invoke_tool(
    request: Request, catalog: dict[str, ResolvedTool], name: str, args: Any
) -> dict[str, Any]:
    resolved = catalog.get(name)
    if resolved is None:
        raise UnknownToolError(name)
    if resolved.spec.method == "CUSTOM":
        return await _invoke_custom_tool(request, catalog, name, args)
    if resolved.spec.name == "download_file":
        if args is None:
            args = {}
        if not isinstance(args, dict) or "file_id" not in args:
            raise ToolInputError("缺少路径参数 file_id")
        file_id = _require_int({"file_id": args.get("file_id")}, "file_id")
        meta_response = await _call_internal(
            request, "GET", f"/api/files/{file_id}/meta"
        )
        if meta_response.status_code >= 400:
            return _format_response(meta_response)
        try:
            meta = meta_response.json()
        except Exception:
            meta = {}
        size = meta.get("size") if isinstance(meta, dict) else None
        if isinstance(size, int) and size > MAX_BINARY_RESPONSE_BYTES:
            raise ToolInputError(
                f"文件大小 {size} 字节超过 MCP {MAX_BINARY_RESPONSE_BYTES // (1024 * 1024)} MB 上限；"
                "请使用 SDK/CLI 或直接 REST GET /api/files/{file_id} 下载"
            )
    assert_resolved = resolved
    if assert_resolved.spec.name == "download_run_bundle":
        if args is None:
            args = {}
        if isinstance(args, dict):
            if args.get("include_checkpoints") is True or args.get("include_artifacts") is True:
                raise ToolInputError(
                    "MCP 的 download_run_bundle 不支持大文件 checkpoint/artifacts；"
                    "请将 include_checkpoints/include_artifacts 设为 false，或使用 SDK/CLI / REST"
                )
            args = {
                "include_checkpoints": False,
                "include_artifacts": False,
                "light": True,
                **({k: v for k, v in args.items() if k in {"run_id", "light"}}),
            }
    path, params, json_body, data, files = _build_tool_call(resolved, args)
    response = await _call_internal(
        request,
        resolved.spec.method,
        path,
        params=params,
        json_body=json_body,
        data=data,
        files=files,
    )
    return _format_response(response, binary_hint=resolved.spec.binary)


def _normalize_api_path(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ToolInputError("path 必须是字符串")
    path = raw.strip()
    if not path or not path.startswith("/api/"):
        raise ToolInputError("path 必须以 /api/ 开头（仅支持平台 REST API）")
    if "?" in path or "#" in path or "\\" in path or "\x00" in path:
        raise ToolInputError("path 不能包含查询参数、片段、反斜杠或空字符；查询参数请放 query")
    if any(ord(ch) < 32 for ch in path):
        raise ToolInputError("path 不能包含控制字符")
    if path.startswith("/api/v1/") or path == "/api/v1":
        path = "/api" + path[len("/api/v1"):]
    if not path.startswith("/api/"):
        raise ToolInputError("path 必须以 /api/ 开头")
    segments = path.split("/")
    if any(seg in {"..", "."} for seg in segments):
        raise ToolInputError("path 不能包含 . 或 .. 段")
    if "//" in path:
        raise ToolInputError("path 不能包含连续斜杠")
    return path


def _api_endpoints(
    openapi: dict[str, Any],
) -> list[dict[str, Any]]:
    explicit = {(spec.method.upper(), spec.path): spec.name for spec in TOOL_SPECS}
    items: list[dict[str, Any]] = []
    for path in sorted(openapi.get("paths") or {}):
        if not path.startswith("/api/"):
            continue
        methods = openapi["paths"][path]
        if not isinstance(methods, dict):
            continue
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            operation = methods.get(method.lower())
            if not isinstance(operation, dict):
                continue
            reason = _excluded_reason(path, method)
            tool_name = explicit.get((method, path))
            item: dict[str, Any] = {
                "method": method,
                "path": path,
                "summary": str(operation.get("summary") or ""),
                "tool": tool_name,
                "via": "mcp_tool" if tool_name else ("platform_api_request" if not reason else None),
                "excluded_reason": reason,
            }
            description = str(operation.get("description") or "").strip()
            if description:
                item["description"] = description[:240]
            items.append(item)
    return items


async def _invoke_custom_tool(
    request: Request,
    catalog: dict[str, ResolvedTool],
    name: str,
    args: Any,
) -> dict[str, Any]:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolInputError("arguments 必须是 JSON 对象")
    openapi = request.app.openapi()
    if name == "list_platform_api_endpoints":
        unknown = set(args) - {"q", "limit"}
        if unknown:
            raise ToolInputError("未知参数: " + ", ".join(sorted(unknown)))
        q = str(args.get("q") or "").strip().lower()
        limit = args.get("limit", 200)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 500:
            raise ToolInputError("limit 必须是 1-500 的整数")
        items = _api_endpoints(openapi)
        if q:
            items = [
                item
                for item in items
                if q in item["path"].lower()
                or q in item["method"].lower()
                or q in item["summary"].lower()
                or q in (item.get("description") or "").lower()
                or q in str(item.get("tool") or "").lower()
            ]
        total = len(items)
        items = items[:limit]
        return _format_data({"total": total, "items": items})
    if name == "describe_platform_api_operation":
        unknown = set(args) - {"method", "path"}
        if unknown:
            raise ToolInputError("未知参数: " + ", ".join(sorted(unknown)))
        method = str(args.get("method") or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ToolInputError("method 必须是 GET/POST/PUT/PATCH/DELETE")
        path = _normalize_api_path(args.get("path"))
        operation = _openapi_operation(openapi, method, path)
        if operation is None:
            raise ToolInputError(f"未找到操作: {method} {path}")
        components = ((openapi.get("components") or {}).get("schemas")) or {}
        parameters = []
        for param in operation.get("parameters") or []:
            item = {
                "name": param.get("name"),
                "in": param.get("in"),
                "required": bool(param.get("required") or param.get("in") == "path"),
                "schema": _resolve_schema(param.get("schema") or {}, components),
            }
            if param.get("description"):
                item["description"] = param["description"]
            parameters.append(item)
        request_body = None
        if operation.get("requestBody"):
            content = (operation.get("requestBody") or {}).get("content") or {}
            request_body = {}
            for media_type, media in content.items():
                schema = _resolve_schema((media or {}).get("schema") or {}, components)
                if media_type.startswith("multipart/form-data"):
                    schema, _files = _transform_multipart_schema(schema)
                request_body[media_type] = schema
        by_op = {(spec.method.upper(), spec.path): spec for spec in TOOL_SPECS}
        tool_spec = by_op.get((method, path))
        excluded = _excluded_reason(path, method)
        return _format_data(
            {
                "method": method,
                "path": path,
                "summary": operation.get("summary") or "",
                "description": operation.get("description") or "",
                "mcp_tool": tool_spec.name if tool_spec else None,
                "tool_description": tool_spec.description if tool_spec else "",
                "via": (
                    "mcp_tool"
                    if tool_spec
                    else ("platform_api_request" if not excluded else None)
                ),
                "parameters": parameters,
                "request_body": request_body,
                "excluded_reason": excluded,
            }
        )
    if name == "platform_api_request":
        unknown = set(args) - {"method", "path", "query", "body", "form", "files"}
        if unknown:
            raise ToolInputError("未知参数: " + ", ".join(sorted(unknown)))
        method = str(args.get("method") or "").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ToolInputError("method 必须是 GET/POST/PUT/PATCH/DELETE")
        path = _normalize_api_path(args.get("path"))
        reason = _excluded_reason(path, method)
        if reason:
            raise ToolInputError(reason)
        query = args.get("query")
        if query is not None and not isinstance(query, dict):
            raise ToolInputError("query 必须是对象")
        body = args.get("body")
        if body is not None and not isinstance(body, dict):
            raise ToolInputError("body 必须是对象")
        form = args.get("form")
        if form is not None and not isinstance(form, dict):
            raise ToolInputError("form 必须是对象")
        files_arg = args.get("files")
        if files_arg is not None and not isinstance(files_arg, list):
            raise ToolInputError("files 必须是数组")
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None
        if files_arg:
            files = []
            total = 0
            for index, item in enumerate(files_arg):
                if not isinstance(item, dict):
                    raise ToolInputError(f"files[{index}] 必须是对象")
                field_name = str(item.get("field") or "").strip()
                if not field_name or any(ch in field_name for ch in '/\\"'):
                    raise ToolInputError(f"files[{index}].field 无效")
                filename, raw, ctype = _decode_file_object(item, f"files[{index}]")
                total += len(raw)
                if total > MAX_UPLOAD_BYTES_TOTAL:
                    raise ToolInputError("单次上传总大小超过 96 MB 上限；请使用 SDK/CLI 或 REST")
                files.append((field_name, (filename, raw, ctype)))
        data = None
        if files is not None or form:
            data = {key: _form_value(value) for key, value in (form or {}).items() if value is not None}
        json_body = None if files is not None or form else body
        params = (
            {key: _query_value(value) for key, value in query.items() if value is not None}
            if query
            else None
        )
        response = await _call_internal(
            request,
            method,
            path,
            params=params or None,
            json_body=json_body,
            data=data,
            files=files,
        )
        return _format_response(response)
    raise UnknownToolError(name)


def _format_data(data: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "content": [
            {"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}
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

    catalog = _catalog_for_request(request)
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
                    "HISplatform 高光谱分类实验平台工具，覆盖平台全部业务能力："
                    "数据集/版本/划分、模型/模型资产、实验/推理/实验包、基准/对比、论文/知识图谱、"
                    "系统/设置/用户/审计、个人 API/工作流与内嵌 Orca 等；"
                    "还可通过 list_platform_api_endpoints / describe_platform_api_operation / "
                    "platform_api_request 发现并调用任意 /api REST 操作。"
                    "所有调用以个人 API Token 所属用户的身份执行：viewer 只读，写操作需要 write scope；"
                    "调用 MCP 需要 agent scope。模型费用由你运行的 Agent 承担；如需计入平台个人账本，"
                    "可将 OpenAI 兼容模型基址指向 /api/agent/gateway/v1。"
                ),
            },
        )
    if method == "ping":
        return _jsonrpc_result(request_id, {})
    if method == "tools/list":
        return _jsonrpc_result(
            request_id,
            {"tools": [tool.public_payload() for tool in catalog.values()]},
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
            result = await _invoke_tool(request, catalog, name, arguments)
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
