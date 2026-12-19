# 外部 Agent 接入：自装 Agent、个人走账与平台操作

本文档说明如何让用户在自己电脑或任意机器上安装并使用自己的 Agent（Orca、Claude Code、Codex、OpenCode、ZCode 或其他支持 MCP / OpenAI 兼容接口的客户端），同时满足：

1. **用户自己安装 Agent**：平台服务器不需要为每个用户运行 Agent 运行时，也不绑定某个 Agent 产品；
2. **走用户的账**：可以使用用户自己配置的模型服务商账号（由该服务商向用户计费），也可以把 Agent 的模型地址指向平台**个人模型网关**，由平台使用该用户保存的 API Key 调用并记入该用户的个人账本与月度预算；
3. **Agent 能操作平台**：通过平台 **MCP 工具**（Streamable HTTP 或本地 stdio 桥接）以个人 API Token 所属用户的身份受控查询/创建实验、发起 Sweep、查基准、管理论文等。

> 内嵌 Orca 页签仍保留为管理员在服务器上维护的共享运行时，其内部账号与模型计费由 Orca 自己管理、不计入平台个人账本；共享 Orca 的接口、代理与 WebSocket 仅管理员可用（前端 Orca 页签也只对管理员显示），MCP 的 Orca 工具同样仅管理员可调用。需要“每个用户自带 Agent + 用户个人账本”的场景请使用本页说明的「外部 Agent」页签。

## 1. 架构

```text
用户电脑（自装 Agent：Orca / Claude Code / Codex / OpenCode / ...）
  │
  ├─ 模型调用（可选两种方式）
  │    ① 直接用 Agent 自己的模型账号/API Key（账单在模型服务商侧，归该用户）
  │    ② 指向平台 OpenAI 兼容网关：
  │       OPENAI_BASE_URL=https://<平台域名>/api/agent/gateway/v1
  │       OPENAI_API_KEY=hsi_pat_...   （个人 API Token，不是上游 Key）
  │       └─→ 平台 /api/agent/gateway/v1/chat/completions
  │             └─ 使用该用户 UserLLMConfig 中保存的 API Key/模型
  │                写入 agent_usage_events 个人账本、受月度预算约束
  │
  └─ 操作平台（MCP 工具 / SDK）
        ├─ 远程 Streamable HTTP：POST https://<平台域名>/api/mcp
        └─ 本地 stdio 桥接：python sdk/hsi_mcp.py（零第三方依赖）
              │
              └─→ 平台以个人 API Token 鉴权：
                    read / write / agent scope + 用户角色（viewer 只读）
                    + 存储/并发配额 + 限流 + 审计日志
```

平台只负责暴露受控接口，不运行用户 Agent 的进程；MCP 工具调用会转发到平台既有 REST API，因此复用全部权限、配额和审计逻辑。

## 2. 前置步骤

### 2.1 登录独立账号并配置个人 API

1. 使用自己的用户名登录 HISplatform（外部 Agent 需要一个有账号 ID 的用户，不能使用本地免登录模式）。
2. 打开「智能体 → 个人 API 与走账」，配置服务商、Base URL、模型与 API Key（只读用户不能使用外部 Agent 接入）。
3. 如果希望使用**平台模型网关**计费，请选择 OpenAI 兼容服务商（`deepseek` / `openai` / `qwen` / `moonshot` / `zhipu` / `custom`）；Anthropic / Google 等非 OpenAI 协议暂不支持网关透传，可让 Agent 直接使用用户自己的账号，仅接入 MCP 工具。

### 2.2 创建外部 Agent Token

进入「账户设置 → API Token」，新建 Token 时权限范围选择 **外部 Agent 接入（读写 + 模型网关）**，生成 `read,write,agent` 三个 scope：

| scope | 作用 |
| --- | --- |
| `read` | 读取平台数据（GET/HEAD 接口、MCP 只读工具） |
| `write` | 创建/修改平台数据（POST/PATCH/DELETE；仍受用户角色限制，viewer 不可写） |
| `agent` | 调用 `/api/mcp` 与 `/api/agent/gateway/v1/*`；缺少该 scope 时这些端点返回 403 |

Token 明文只显示一次，格式 `hsi_pat_...`，数据库只保存 SHA-256 摘要与前缀。旧版本创建的 `read,write` Token 仍可用于普通 API 与 SDK/CLI，但调用 MCP/网关需要重新创建带 `agent` 的 Token。可随时在账户设置撤销，撤销后立即失效。

## 3. 连接平台 MCP 工具

外部 Agent 可以通过两种方式连接同一个 `/api/mcp` 服务端（JSON-RPC 2.0，协议版本 2025-06-18 / 2025-03-26 / 2024-11-05）：

### 3.1 远程 Streamable HTTP（推荐，支持远程 MCP 的客户端）

```json
{
  "mcpServers": {
    "hisplatform": {
      "url": "https://<平台域名>/api/mcp",
      "headers": {
        "Authorization": "Bearer hsi_pat_你的个人Token"
      }
    }
  }
}
```

以 Claude Code 为例（具体参数以你的客户端版本为准）：

```bash
claude mcp add --transport http hisplatform https://<平台域名>/api/mcp \
  --header "Authorization: Bearer hsi_pat_..."
```

平台对外提供 HTTPS 时应保证反向代理关闭响应缓冲（`docs/deployment.md` 的模板已配置 `proxy_buffering off`），并允许 `POST /api/mcp` 与 `/api/agent/gateway/v1/*`。

### 3.2 本地 stdio 桥接（仅支持 stdio 的客户端）

仓库自带零依赖桥接脚本 `sdk/hsi_mcp.py`，把 MCP stdio（按行 JSON-RPC）转发到平台 `/api/mcp`：

```json
{
  "mcpServers": {
    "hisplatform": {
      "command": "python",
      "args": ["/path/to/HISplatform/sdk/hsi_mcp.py"],
      "env": {
        "HISPLATFORM_BASE_URL": "https://<平台域名>",
        "HISPLATFORM_TOKEN": "hsi_pat_你的个人Token"
      }
    }
  }
}
```

也可以直接在前台运行测试：

```bash
HISPLATFORM_BASE_URL=https://<平台域名> HISPLATFORM_TOKEN=hsi_pat_... python sdk/hsi_mcp.py
```

支持环境变量 `HISPLATFORM_BASE_URL` / `HSI_API_URL` 与 `HISPLATFORM_TOKEN` / `HSI_API_TOKEN` / `API_TOKEN`，也支持 `--base-url` / `--token` / `--timeout` 参数；脚本只使用 Python 标准库，不打印任何 Token。

### 3.3 工具覆盖范围：平台全部功能

MCP 目前提供 **121 个语义化工具 + 3 个通用工具**；语义化工具的输入 schema 由平台 OpenAPI 自动生成（含字段类型、必填项、枚举、范围约束与说明），与真实 REST 接口保持一致：

| 功能域 | 工具示例（完整列表见 `tools/list` 或 `list_platform_api_endpoints`） |
| --- | --- |
| 平台/系统 | `platform_overview`、`get_dashboard`、`get_platform_health`、`get_detailed_health`、`get_system_info`、`get_storage`、`list_gpus`、`get_gpu_detail`、`list_tmux_sessions`、`get_training_schema`、`global_search`、`get_settings`、`update_settings`、`list_audit_logs` |
| 数据集/划分/可视化 | `list_datasets`、`get_dataset`、`update_dataset`、`delete_dataset`、`ingest_datasets`、`upload_dataset`、`list_dataset_versions`、`get_dataset_version`、`list_dataset_version_files`、`list_splits`、`create_split`、`delete_split`、`list_split_presets`、`create_split_preset`、`delete_split_preset`、`get_pixel_spectrum`、`get_split_map` |
| 模型/模型资产 | `list_models`、`get_model`、`sync_models`、`delete_model`、`doctor_model`、`import_model_package`、`list_model_assets`、`list_model_asset_groups`、`get_model_asset`、`update_model_asset`、`delete_model_asset` |
| 实验/对比/基准 | `list_runs`、`get_run`、`get_run_metrics`、`get_run_logs`、`create_run`、`create_sweep`、`cancel_run`、`retry_run`、`delete_run`、`batch_delete_runs`、`create_inference_run`、`download_run_bundle`、`import_run_bundle`、`get_classification_map_tif`、`list_groups`、`get_group`、`delete_group`、`list_comparisons`、`preview_comparison`、`save_comparison`、`get_comparison`、`delete_comparison`、`export_comparison`、`get_benchmarks`、`get_leaderboard`、`export_benchmarks` |
| 论文/知识/文件 | `list_papers`、`get_paper`、`update_paper`、`delete_paper`、`upload_paper`、`upload_paper_archive`、`inspect_paper`、`import_local_papers`、`enrich_paper`、`paper_duplicates`、`knowledge_graph`、`export_obsidian`、`get_file_meta`、`download_file` |
| 用户/个人配置 | `get_my_profile`、`update_my_profile`、`get_my_quota`、`list_team`、`get_notification_settings`、`update_notification_settings`、`list_api_tokens`、`create_api_token`、`revoke_api_token`、`list_users`、`create_user`、`update_user`、`get_external_agent_config` |
| 个人 API/智能体 | `get_llm_config`、`update_llm_config`、`delete_llm_config`、`test_llm_config`、`get_llm_usage`、`get_llm_billing`、`list_agent_tasks`、`retry_agent_task`（仅任务创建者或管理员）、`workflow_paper`/`dataset`/`model`/`run`、`adapt_literature`/`paper`/`dataset`/`model`、聊天会话工具、Orca 工具 `get_orca_status`/`orca_setup`/`orca_start`/`orca_stop`/`get_orca_web`（仅管理员） |

#### 通用发现与调用（覆盖全部 `/api/**` REST 端点）

即使未来新增接口，也可通过以下 3 个工具发现并正确调用平台的一切功能：

| 工具 | 说明 |
| --- | --- |
| `list_platform_api_endpoints` | 列出平台全部 `/api` REST 操作（method、path、summary、对应语义化工具、`via` 支持方式、传输排除原因），可传 `q` 关键词与 `limit` 过滤 |
| `describe_platform_api_operation` | 传入 `method` 与 OpenAPI `path`（如 `/api/datasets/{dataset_id}`），返回解析后的参数与请求体 schema（含 multipart 文件字段格式） |
| `platform_api_request` | 以当前个人 Token 身份调用任意 `/api/**` 端点；支持 `query` 查询参数、`body` JSON 请求体、`form` 表单字段与 `files`（`field`、`filename`、`content_base64`、`content_type`）multipart 上传 |

推荐流程：先 `list_platform_api_endpoints` 搜索操作 → `describe_platform_api_operation` 查看参数与请求 schema → 优先调用对应语义化工具，若该操作没有专用工具则用 `platform_api_request`。例如修改平台设置可先 `get_settings` 查看可用键与 schema，再调用 `update_settings` 或 `platform_api_request(PATCH, /api/settings, body=...)`；创建用户可用 `create_user` 或 `platform_api_request(POST, /api/users, body=...)`；补充尚未提供专用工具的认证/MFA/OIDC 状态等操作也可通过 `platform_api_request` 完成。

#### 传输边界（不是功能缺失）

以下端点因 MCP 请求/响应模型不适合大文件或长连接而做传输保护，相关功能仍可通过 SDK/CLI 或直接 REST（个人 Token）完成：

- `GET /api/runs/{run_id}/events`（SSE 长连接事件流）：使用 `get_run` / `get_run_logs` 轮询，或直接用 REST SSE 客户端订阅；
- `GET /api/files/{file_id}` 与 `.../download`（任意大小文件流）：MCP 提供 `download_file`（先校验元数据，单文件 ≤ 8 MB，返回 Base64/图片）与 `get_file_meta`；超过 8 MB 的文件请用 SDK/CLI 或 `Authorization: Bearer hsi_pat_...` 直接请求 REST；
- `GET /api/runs/{run_id}/bundle`（完整实验包可能包含大 checkpoint/artifacts）：MCP 使用 `download_run_bundle`（固定不含 checkpoint/artifacts 的轻量包，8 MB 响应上限；超限请用 SDK/CLI/REST）；`import_run_bundle` 支持 Base64 上传但单文件上限 64 MB；
- `POST /api/agent/gateway/v1/chat/completions`：这是给 Agent 作为模型端点直接调用的 OpenAI 兼容接口，不应再经 MCP 嵌套调用（`/models` 可通过通用接口读取）；
- `/api/mcp` 自身不允许递归调用；`/api/openapi.json` 与 `/api/docs` 请通过发现工具查看。

其他二进制响应（如 `get_split_map`、`get_classification_map_tif`、`export_obsidian`、`download_run_bundle`）以 Base64 + 元数据返回（图片同时附带 MCP `image` 内容块），单次响应上限 8 MB；文件上传以 Base64 传递，单文件上限 64 MB、单次总上限 96 MB；更大文件请使用 `sdk/hsi_client.py` 或直接 REST。工具返回 MCP `content`（JSON 文本）与 `structuredContent`（对象或 `{"items": [...]}`）；平台接口返回 4xx/5xx 时工具结果标记 `isError: true` 并包含 HTTP 状态与去重后的错误详情；未知工具返回 JSON-RPC `-32602`。

### 3.4 权限与审计

- Token 以所属用户身份执行：viewer Token 即使带 `write` scope，写工具仍被角色规则拒绝；admin/researcher 可写；`get_settings`/`update_settings`/`list_users`/`create_user`/`update_user`/`list_audit_logs`/`get_llm_billing` 等管理员接口对非管理员返回 403 工具错误。
- 管理员专属工具：模型包导入（`import_model_package`）、模型 doctor（`doctor_model`）以及全部 Orca 工具（`get_orca_status`/`orca_setup`/`orca_start`/`orca_stop`/`get_orca_web`）仅管理员可用；共享 Orca 的 REST 接口、`/orca` 代理与 WebSocket 同样仅管理员（researcher 得到 403 或 WS 关闭码 1008），前端 Orca 页签只对管理员展示。模型包已存在同 slug 包或导入适配器时返回 409，不覆盖已有文件；doctor 仅接受点分模块名并在隔离子进程执行。
- `retry_agent_task` 仅任务创建者或管理员可调用：重试会使用原创建者的个人 LLM 配置并消耗其个人预算，其他编辑者调用返回 403 工具错误。
- 个人 API 配置、AI 工作流、平台智能体会话与外部 Agent 接入仍对编辑者（admin/researcher）开放；viewer 只读。
- 写操作仍受每用户存储配额、活跃实验并发配额、通用 API 限流与数据校验约束，与浏览器操作完全一致；`/api/runs/import-bundle` 计入 upload 限流桶，就绪/存活探针豁免限流。
- 所有工具调用会进入平台审计日志（记录用户/Token、接口、结果与耗时；审计 detail 中的 token/api_key/password 等查询参数会脱敏）；工具在平台进程内转发到 REST 接口，不暴露数据库或服务器文件；文件内容下载需要登录并经过安全 Content-Type/附件策略（HTML/SVG/JS 等强制下载）。
- 若用户停用、Token 撤销或过期，MCP 与网关立即失效。

### 3.5 共享 Orca 的管理员边界

平台内嵌的「Orca 智能体」是服务器上管理员维护的共享运行时，可以在服务器终端执行命令、访问工作区，因此其状态/配对/启停接口、`/orca/*` 代理与 `/orca/ws` WebSocket 全部要求管理员会话（非管理员 403，WebSocket 直接以 1008 关闭），前端仅管理员看到 Orca 页签。MCP 侧对应 Orca 工具也随之仅管理员可用；`get_settings` 等管理员工具同理。若普通研究员需要使用智能体，请使用「平台智能体」（个人 API 账本）、「外部 Agent」（个人 Token + MCP）或自行配置模型账号，不要共享管理员 Orca 凭据。

## 4. 个人模型网关（OpenAI 兼容，可选）

让外部 Agent 使用平台中保存的个人 API Key 并自动记账。把 Agent 的 OpenAI 兼容配置指向平台即可：

```bash
export OPENAI_BASE_URL="https://<平台域名>/api/agent/gateway/v1"
export OPENAI_API_KEY="hsi_pat_你的个人Token"
export OPENAI_MODEL="<你个人配置的模型名>"
```

端点：

- `GET /api/agent/gateway/v1/models`：返回当前个人配置的模型列表（OpenAI `/v1/models` 兼容）；
- `POST /api/agent/gateway/v1/chat/completions`：OpenAI Chat Completions 兼容代理，支持 `messages`、`tools`、`tool_choice`、`temperature`、`max_tokens`/`max_completion_tokens`、`stream` 等常见字段。

行为说明：

- 鉴权使用个人 API Token（需要 `agent` scope，POST 还需要 `write` scope；cookie 登录也可在浏览器里调试）；上游调用使用该用户 `UserLLMConfig` 中加密保存的 API Key，Token 与上游 Key 都不会出现在响应或日志里。
- 请求中的 `model` 会被统一替换为该用户配置的模型（计费与价格按个人配置口径）；`/models` 返回配置模型名，Agent 配置模型名时填它即可。
- 支持 SSE 流式响应（原样转发 `data:` 事件）；非流式/流式结束后都会解析 `usage`（缺失时按字符数估算）并写入 `agent_usage_events`，`operation` 为 `gateway.chat` 或 `gateway.chat.stream`，`meta` 记录 `requested_model`、是否估算与耗时。
- 月度预算检查与平台原生智能体共用保守预估 + 并发预留机制，检查+预留在同一进程内锁中原子完成（所有成功/失败/异常路径均在 `finally` 释放预留，即使账本写入失败也不泄漏）；超预算返回 HTTP 402 与 OpenAI 风格错误体 `{"error":{"message":...,"type":"insufficient_quota","code":"insufficient_quota"}}`。上游失败返回 502（`type: upstream_error`），同样记录失败账本与耗时。
- 目前网关只支持 `api_style=openai` 的服务商；Anthropic/Google 协议不转换。使用这些服务商时，让 Agent 直接配置自己的上游 API（费用由模型服务商向用户计费），MCP 工具仍可正常使用。
- **直连模式说明**：如果 Agent 直接使用自己的模型中转/API Key，而不指向平台网关，模型费用发生在用户自己的服务商账户，平台不会知道具体 token 数，也不会写入 `agent_usage_events`；平台仍通过 MCP Token 记录工具调用与审计。

## 5. 在 Orca / Claude Code / Codex / OpenCode 中的配置思路

- 任何支持 MCP 的 Agent：按第 3 节添加 `hisplatform` MCP server；在 Agent 中直接提问，例如“列出平台数据和模型，找一个兼容组合提交 3 个学习率的 sweep，完成后汇总基准结果”。
- 支持自定义 OpenAI 兼容 base URL 的 Agent：把 base URL 指向平台网关并按第 4 节设置环境变量/配置，即可使用个人账本；否则在 Agent 中登录自己的模型服务商账号即可（直连模式）。
- 如果客户端要求配置工作区配置文件（如项目的 MCP 配置/环境变量），请放在用户自己的机器或工作目录，不要把包含 `hsi_pat_...` 的配置提交到 Git。
- 内嵌 Orca 页签：由服务器上的共享 Orca 运行时提供（`docs/deployment.md`），仅管理员可见/可用，会话/终端/账号均归 Orca 管理，不使用平台个人 Token/账本；如果不需要服务器端共享 Orca，可保持 `HISPLATFORM_AGENT_ORCA_MODE=off` 或关闭自动启动，让用户完全使用自己安装的 Agent。

## 6. 排障

| 现象 | 原因与处理 |
| --- | --- |
| MCP 返回 403 `API Token 缺少 agent 权限` | Token 创建时未选择「外部 Agent 接入」，请新建 `read,write,agent` Token 并替换配置 |
| MCP 返回 403 `只读用户不能修改平台数据` / Tool 结果 `isError` | 用户角色是 viewer，写工具被拒绝；请提升角色或只使用读工具 |
| 网关返回 400 `OpenAI 兼容` | 个人 API 服务商不是 OpenAI 兼容协议；切换服务商，或让 Agent 直连自己的 API 账号只用 MCP |
| 网关返回 402 | 个人月度预算不足或已超限；请在个人 API 与走账中调整模型/预算/价格或等待下月 |
| 网关返回 400 `尚未配置个人 LLM API` | 先在「智能体 → 个人 API 与走账」保存并启用个人 API 配置 |
| stdio 桥接没有输出/退出 | 检查 `HISPLATFORM_BASE_URL` 可达、Token 有效、Python 版本 ≥3.10；桥接错误会以 JSON-RPC error 输出到 stdout，连接失败提示 `无法连接平台 MCP 端点` |
| 内嵌 Orca 对话没有计入个人账本 | 这是设计边界：内嵌 Orca 是共享运行时且仅管理员可用；请改用「外部 Agent」或「平台智能体」页签 |
| Orca 工具/接口 403 或 WebSocket 被 1008 关闭 | 共享 Orca 仅管理员可用；普通研究员请使用「平台智能体」或「外部 Agent」接入自己安装的 Agent |
| 模型包导入 409 或 doctor 403 | 导入模型包与 doctor 仅管理员可用；同 slug 包/导入适配器已存在时返回 409，请先删除旧包或使用新 slug |
| 重试后台任务 403 | `retry_agent_task` 仅任务创建者或管理员可调用，避免他人消耗原创建者的个人 LLM 预算 |
