# 125 外部 Agent 接入：个人 Token 权限、模型网关与 MCP 工具

## 上一步是什么

124 号日志完成了上一轮的收尾：更新了中英文 README、架构/部署/备份/扩展文档、环境快照与变更日志，记录了后端 214 / 前端 148 个测试和 UI 冒烟结果，并把功能代码、文档与日志推送到 `feat/server-production`（最新提交 `9efa25f`）。

随后用户指出一个使用方式问题：内嵌 Orca 仍是服务器上的共享运行时，使用 Orca 自己的账号与模型配置，不进入平台个人账本；用户希望**让使用者自己安装 Agent，费用走用户自己的账，同时安装的 Agent 能够操作平台**。因此本轮从 `feat/server-production` 新建任务分支 `feat/external-agent-gateway`，实现“外部 Agent 接入”。

## 这一步干了什么

### 1. API Token 权限范围（read / write / agent）

- `backend/hsi_platform/services/auth.py`：
  - 新增 `VALID_TOKEN_SCOPES = ("read", "write", "agent")`、默认 `read,write`；新增 `parse_token_scopes` / `normalize_token_scopes`（去重、排序、拒绝未知/空 scope）；
  - 拆分 `_resolve_api_token`，在 `current_user` 中记录请求态 `api_token_scopes` / `api_token_id`；
  - `require_user` 对 API Token 强制按方法校验：GET/HEAD/OPTIONS 需要 `read`，其他方法需要 `write`（`/api/mcp` 由工具级 scope/角色处理，不在此处要求 write）；
  - 新增 `require_agent_scope`：需要真实多用户账号 ID，且 token 含 `agent` scope；供 MCP、模型网关与外部配置接口使用。
- `backend/hsi_platform/api/auth.py`：`TokenCreatePayload` 支持 `scopes`（数组或逗号字符串），创建时校验并规范化；非法/空值返回 400；返回值包含 scopes。
- 前端 `ApiTokensPanel` 新增权限范围选择预设：SDK/CLI（`read,write`）、外部 Agent 接入（`read,write,agent`）、只读查询（`read`），并补充说明；旧 `read,write` Token 仍可用于普通 API/SDK/CLI，但调用 MCP/网关需新建含 `agent` 的 Token。

### 2. 外部 Agent 个人模型网关（OpenAI 兼容，独立走账）

- 新增 `backend/hsi_platform/services/agent/llm_gateway.py`：
  - 使用用户 `UserLLMConfig` 中 Fernet 加密保存的个人 API Key 与模型调用上游，只支持 `api_style=openai` 的服务商（DeepSeek/OpenAI/Qwen/Moonshot/Zhipu/自定义 OpenAI 兼容）；Anthropic/Google 返回明确 400 提示（可让 Agent 直连自己的账号，仅用 MCP 工具）。
  - 请求强制使用个人配置模型（忽略外部传入的任意 `model`，避免绕过计费口径），透传 `messages`、`tools`、`tool_choice` 等字段。
  - 支持非流式与 SSE 流式响应；流式通过 `GatewayStream` 原样转发 `data:` 行并保证关闭上游、释放预算、写入账本。
  - 复用个人账本与预算机制：`llm_client.py` 新增 `reserve_gateway_budget` / `release_gateway_budget` / `record_gateway_usage`，以保守 token 上界预留、并发安全释放；解析上游 `usage`，缺失时按字符数估算；写入 `agent_usage_events`（operation `gateway.chat` / `gateway.chat.stream`，meta 记录 `requested_model`、`usage_estimated`、`latency_ms`）；失败也写入 failed 账本并脱敏错误文本中的上游 Key。
  - 预算超出返回 402；上游失败 502；错误体为 OpenAI 风格 `{"error":{"message","type","code"}}`。
- `backend/hsi_platform/api/agent.py` 新增：
  - `GET /api/agent/gateway/v1/models`；
  - `POST /api/agent/gateway/v1/chat/completions`（stream=true 返回 `text/event-stream`，附 `BackgroundTasks` 兜底 `stream.close`）；
  - `GET /api/agent/external/config`（仅编辑者，返回不含密钥的网关/MCP 接入信息与不可用原因）。
  - 依赖 `_external_agent_user`：要求 `agent` scope、真实账号且拒绝 viewer。

### 3. 平台 MCP 服务端 + stdio 桥接

- 新增 `backend/hsi_platform/api/mcp.py`，`POST /api/mcp` 实现 Streamable HTTP JSON-RPC 2.0 MCP 服务：
  - 支持 `initialize`（协议版本 `2024-11-05`/`2025-03-26`/`2025-06-18`，回显客户端版本）、`notifications/*`（202 空响应）、`ping`、`tools/list`、`tools/call`、批量请求；无效 JSON 返回 `-32700`，未知方法 `-32601`，未知工具/参数 `-32602` 或工具 `isError`。
  - 提供 20 个工具：`platform_overview`、`list_datasets`、`get_dataset`、`list_models`、`get_model`、`list_splits`、`create_split`、`list_runs`、`get_run`、`get_run_metrics`、`get_run_logs`、`create_run`、`create_sweep`、`cancel_run`、`retry_run`、`get_benchmarks`、`get_leaderboard`、`list_papers`、`get_paper`、`update_paper`。
  - 工具通过 `httpx.ASGITransport(app=request.app)` 在进程内转发到既有 REST API，携带原请求的 `Authorization`/`Cookie`，完整复用用户角色（viewer 只读）、存储/并发配额、通用限流与审计日志；路径 ID 严格校验正整数，未知参数拒绝；返回 `content` JSON 文本和 `structuredContent`（对象或 `{"items":[...]}`）。
  - 外层路由不套 `require_editor_for_write`（允许 viewer 调只读工具），由 `require_agent_scope` 与各工具的内部接口检查 scope/角色。
- `backend/hsi_platform/main.py` 注册 MCP router（不经过编辑者写依赖）。
- 新增 `sdk/hsi_mcp.py`：零第三方依赖（仅标准库）的 MCP stdio 桥接，逐行读取 JSON-RPC 并转发到 `POST {base}/api/mcp`，写回 stdout；支持 `HISPLATFORM_BASE_URL`/`HSI_API_URL`、`HISPLATFORM_TOKEN`/`HSI_API_TOKEN`/`API_TOKEN` 及 `--base-url`/`--token`/`--timeout`；错误转为 JSON-RPC error，不输出 Token。

### 4. 前端「外部 Agent」接入面板与 Agent 页四分段

- 新增 `frontend/src/components/agent/ExternalAgentPanel.tsx`：
  - 展示接入流程：创建外部 Agent Token → 连接 MCP（远程 HTTP JSON 与本地 stdio JSON 配置，含复制按钮）→ 可选 OpenAI 兼容模型网关（Base URL、模型、环境变量片段与复制）。
  - 显示个人 API/网关状态、不可用原因与去配置入口；说明权限、账本/预算、直连模式边界、Token 安全与内嵌 Orca 共享运行时区别；本地免登录/只读角色显示对应提示。
- 新增 `frontend/lib/external-agent.ts`（URL 构造、scope 解析、MCP HTTP/stdio 配置、网关环境变量生成）与 `external-agent.test.ts`（7 个用例）。
- `frontend/pages/Agent.tsx` 增加第四个分段「外部 Agent」（与平台智能体、Orca 智能体、个人 API 与走账并列，默认仍是平台智能体）；请求 `GET /api/agent/external/config`（无账号 ID 时禁用）。
- `frontend/lib/api.ts` / `types.ts` 增加 `ExternalAgentConfig`、`ApiTokenCreatePayload.scopes` 与 `agentExternalConfig()`。
- 更新 `docs/external-agent.md` 完整接入文档，并同步 README 中英文、架构、部署、扩展、SDK README、CHANGELOG、environment.txt 与 `.env.example` 注释（说明外部 Agent 无需服务器端新增环境变量或运行时）。

### 5. 边界与兼容性说明

- **模型网关**仅实现 OpenAI Chat Completions 兼容（`/models`、`/chat/completions`），不支持 Anthropic/Google 协议转换，也不提供 `/responses` 或 embeddings 端点；使用非 OpenAI 兼容服务商时，可让用户自装 Agent 直接使用自己的模型账号（费用在服务商侧归用户），平台只提供 MCP 工具与审计。
- **直连模式**（Agent 用自己的 API Key、不走平台网关）下，平台无法得知具体模型 token，不写入 `agent_usage_events`；MCP 工具调用仍记录审计。
- **内嵌 Orca** 仍是管理员维护的服务器共享运行时，账号/模型配置/计费归 Orca；用户自装 Orca（或 Claude Code/Codex/OpenCode 等）在自己的电脑上通过 HTTPS 连接平台 MCP + 可选网关，无需服务器为每个用户运行 Agent；如不需要共享 Orca 可设置 `HISPLATFORM_AGENT_ORCA_MODE=off`。
- MCP 当前提供 20 个平台操作工具，不包含管理员用户管理/系统设置；stdio 桥接需要用户机器上有 Python 与仓库脚本，或直接使用远程 HTTP MCP；认证使用个人 API Token Bearer，不含 OAuth 动态客户端注册。
- 数据库结构未变更（仍为迁移 `0001`-`0005`、47 张 ORM 表 / 48 张 SQLite 表）；OpenAPI 快照更新为 118 paths / 187340 bytes。

## 为什么这么干

用户想要的是“Agent 由使用者自己安装、费用按用户走、但能操作平台”。如果继续依赖服务器端共享 Orca，无法做到按用户账号/API Key 独立走账，也不方便用户使用自己喜欢的 Agent。因此平台把接入层标准化：

1. **身份与权限**：用带 scope 的个人 API Token 绑定平台账号，Agent 的操作等同于该用户，受角色、配额、限流与审计约束；
2. **模型计费**：平台提供 OpenAI 兼容网关复用用户已配置的个人 API Key 与账本/预算，同时允许用户自装 Agent 直接使用自己的模型账号；
3. **平台操作**：通过标准 MCP（远程 HTTP + 零依赖 stdio 桥接）把平台查询/提交实验/Sweep/基准/论文等能力提供给任意 Agent，且工具内部复用既有 REST 业务逻辑，避免重复实现和权限旁路。

## 效果怎么样

- 后端：36 个测试文件、**221** 个 pytest 用例全部通过；新增 `tests/test_external_agent.py` 7 项覆盖 Token scope 校验与执行、外部配置权限、网关非流式/流式/预算/非 OpenAI 拒绝/上游失败脱敏与账本、MCP 协议/工具转发/角色与 scope 限制、stdio 桥接。
- 前端：`npm run lint` 0 errors / 0 warnings；13 个测试文件 **155** 个用例通过；`npm run test:coverage` 通过（94.68% statements / 87.83% branches / 97.85% functions / 95.68% lines）；`npm run build` 通过。
- OpenAPI：`scripts/export_openapi.py --check` 通过，118 paths / 187340 bytes；`test_openapi_contract.py` 通过。
- UI：临时隔离 auth-disabled 服务上运行 `frontend/scripts/ui-smoke.mjs`，22 个页面/场景无 console/page/request/英文泄漏错误；另用 Playwright 验证点击「外部 Agent」分段能正确切换到外部接入面板（本地模式显示登录提示），临时产物与端口进程已清理。
- 兼容性：旧 `read,write` Token 的普通 API/SDK/CLI 行为不变（专属测试通过）；只有 MCP 与模型网关要求新的 `agent` scope；数据库无新迁移。

## 下一步要干什么

1. 将本轮代码、文档与日志提交并推送到任务分支 `feat/external-agent-gateway`（其中代码提交 `7ba5286`、文档提交 `5d873a2`）。
2. 在部署环境按 `docs/external-agent.md` 让用户在自己的设备上配置自装 Agent（MCP HTTP 或 `sdk/hsi_mcp.py`，以及可选个人模型网关），验证 HTTPS 反向代理下的流式响应与 Token/scope 流程；如完全改用用户自装 Agent，可关闭服务器端内嵌 Orca 自动启动。
3. 后续可选：网关增加 Anthropic `/v1/messages` / OpenAI Responses 协议适配、MCP OAuth 动态注册、更多平台工具（数据集上传、实验包导入/导出等）以及按 Agent 的调用审计视图。
