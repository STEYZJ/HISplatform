# 外部 Agent 接入：自装 Agent、个人走账与平台操作

本文档说明如何让用户在自己电脑或任意机器上安装并使用自己的 Agent（Orca、Claude Code、Codex、OpenCode、ZCode 或其他支持 MCP / OpenAI 兼容接口的客户端），同时满足：

1. **用户自己安装 Agent**：平台服务器不需要为每个用户运行 Agent 运行时，也不绑定某个 Agent 产品；
2. **走用户的账**：可以使用用户自己配置的模型服务商账号（由该服务商向用户计费），也可以把 Agent 的模型地址指向平台**个人模型网关**，由平台使用该用户保存的 API Key 调用并记入该用户的个人账本与月度预算；
3. **Agent 能操作平台**：通过平台 **MCP 工具**（Streamable HTTP 或本地 stdio 桥接）以个人 API Token 所属用户的身份受控查询/创建实验、发起 Sweep、查基准、管理论文等。

> 内嵌 Orca 页签仍保留为管理员在服务器上维护的共享运行时，其内部账号与模型计费由 Orca 自己管理、不计入平台个人账本。需要“每个用户自带 Agent + 用户个人账本”的场景请使用本页说明的「外部 Agent」页签。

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

### 3.3 可用工具

| 工具 | 说明 | 最低权限 |
| --- | --- | --- |
| `platform_overview` | 平台概览统计（数据集/模型/实验/论文） | `read` + `agent` |
| `list_datasets` / `get_dataset` | 数据集列表与详情 | `read` + `agent` |
| `list_models` / `get_model` | 模型列表与详情 | `read` + `agent` |
| `list_splits` / `create_split` | 查看/创建数据集版本划分 | 读/写 + `agent` |
| `list_runs` / `get_run` | 实验列表/详情 | `read` + `agent` |
| `get_run_metrics` / `get_run_logs` | 逐 epoch 指标与日志 | `read` + `agent` |
| `create_run` | 创建训练实验（参数与 `POST /api/runs` 一致） | `write` + 编辑角色 + 配额 |
| `create_sweep` | 参数网格批量实验 | `write` + 编辑角色 |
| `cancel_run` / `retry_run` | 取消/重试实验 | `write` + 编辑角色 |
| `get_benchmarks` / `get_leaderboard` | 基准矩阵与排行榜 | `read` + `agent` |
| `list_papers` / `get_paper` / `update_paper` | 论文检索、详情、元数据/标签更新 | 读/写 + `agent` |

工具返回 MCP `content`（JSON 文本）与 `structuredContent`（对象或 `{"items": [...]}`）。平台接口返回 4xx/5xx 时工具结果标记 `isError: true` 并包含 HTTP 状态与去重后的错误详情；未知工具返回 JSON-RPC `-32602`。

### 3.4 权限与审计

- Token 以所属用户身份执行：viewer Token 即使带 `write` scope，写工具仍被角色规则拒绝；admin/researcher 可写。
- 写操作仍受每用户存储配额、活跃实验并发配额、通用 API 限流与数据校验约束，与浏览器操作完全一致。
- 所有工具调用会进入平台审计日志（记录用户/Token、接口、结果与耗时）；工具在平台进程内转发到 REST 接口，不暴露数据库或服务器文件。
- 若用户停用、Token 撤销或过期，MCP 与网关立即失效。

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
- 月度预算检查与平台原生智能体共用保守预估 + 并发预留机制；超预算返回 HTTP 402 与 OpenAI 风格错误体 `{"error":{"message":...,"type":"insufficient_quota","code":"insufficient_quota"}}`。上游失败返回 502（`type: upstream_error`），同样记录失败账本与耗时。
- 目前网关只支持 `api_style=openai` 的服务商；Anthropic/Google 协议不转换。使用这些服务商时，让 Agent 直接配置自己的上游 API（费用由模型服务商向用户计费），MCP 工具仍可正常使用。
- **直连模式说明**：如果 Agent 直接使用自己的模型中转/API Key，而不指向平台网关，模型费用发生在用户自己的服务商账户，平台不会知道具体 token 数，也不会写入 `agent_usage_events`；平台仍通过 MCP Token 记录工具调用与审计。

## 5. 在 Orca / Claude Code / Codex / OpenCode 中的配置思路

- 任何支持 MCP 的 Agent：按第 3 节添加 `hisplatform` MCP server；在 Agent 中直接提问，例如“列出平台数据和模型，找一个兼容组合提交 3 个学习率的 sweep，完成后汇总基准结果”。
- 支持自定义 OpenAI 兼容 base URL 的 Agent：把 base URL 指向平台网关并按第 4 节设置环境变量/配置，即可使用个人账本；否则在 Agent 中登录自己的模型服务商账号即可（直连模式）。
- 如果客户端要求配置工作区配置文件（如项目的 MCP 配置/环境变量），请放在用户自己的机器或工作目录，不要把包含 `hsi_pat_...` 的配置提交到 Git。
- 内嵌 Orca 页签：由服务器上的共享 Orca 运行时提供（`docs/deployment.md`），会话/终端/账号均归 Orca 管理，不使用平台个人 Token/账本；如果不需要服务器端共享 Orca，可保持 `HISPLATFORM_AGENT_ORCA_MODE=off` 或关闭自动启动，让用户完全使用自己安装的 Agent。

## 6. 排障

| 现象 | 原因与处理 |
| --- | --- |
| MCP 返回 403 `API Token 缺少 agent 权限` | Token 创建时未选择「外部 Agent 接入」，请新建 `read,write,agent` Token 并替换配置 |
| MCP 返回 403 `只读用户不能修改平台数据` / Tool 结果 `isError` | 用户角色是 viewer，写工具被拒绝；请提升角色或只使用读工具 |
| 网关返回 400 `OpenAI 兼容` | 个人 API 服务商不是 OpenAI 兼容协议；切换服务商，或让 Agent 直连自己的 API 账号只用 MCP |
| 网关返回 402 | 个人月度预算不足或已超限；请在个人 API 与走账中调整模型/预算/价格或等待下月 |
| 网关返回 400 `尚未配置个人 LLM API` | 先在「智能体 → 个人 API 与走账」保存并启用个人 API 配置 |
| stdio 桥接没有输出/退出 | 检查 `HISPLATFORM_BASE_URL` 可达、Token 有效、Python 版本 ≥3.10；桥接错误会以 JSON-RPC error 输出到 stdout，连接失败提示 `无法连接平台 MCP 端点` |
| 内嵌 Orca 对话没有计入个人账本 | 这是设计边界：内嵌 Orca 是共享运行时；请改用「外部 Agent」或「平台智能体」页签 |
