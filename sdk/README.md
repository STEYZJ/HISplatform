# HISplatform Python SDK / CLI 与外部 Agent 接入

轻量客户端（`HSIClient`/CLI），只依赖标准库与 `httpx`，适用于脚本批量提交实验、下载基准导出、导出/导入实验包等场景；另附带零第三方依赖的 MCP stdio 桥接 `sdk/hsi_mcp.py`，以及个人 OpenAI 兼容模型网关配置示例。用户自装 Agent 的完整说明见 [`docs/external-agent.md`](../docs/external-agent.md)。

## 1. 创建个人 API Token

Token 只在创建时返回一次明文（格式 `hsi_pat_...`），平台仅保存 SHA-256 摘要与 `token_prefix`，之后无法再次查看明文。

### 1.1 Token scopes

API Token 的 `scopes` 只允许 `read`、`write`、`agent`，创建时可传数组或逗号分隔字符串，平台会校验并规范化保存；省略时默认 `read,write`，空或非法值返回 400。

| scope | 作用 |
| --- | --- |
| `read` | 读取平台数据：GET/HEAD/OPTIONS 接口与 MCP 只读工具 |
| `write` | 创建/修改数据：POST/PUT/PATCH/DELETE 接口与 MCP 写工具（仍受用户角色限制，viewer 不可写） |
| `agent` | 调用平台 MCP（`POST /api/mcp`）、个人模型网关（`/api/agent/gateway/v1/*`）与外部 Agent 配置（`GET /api/agent/external/config`，另需编辑者） |

页面创建面板提供预设：「SDK / CLI（读写）」→ `read,write`；「外部 Agent 接入（读写 + 模型网关）」→ `read,write,agent`；「只读查询」→ `read`。旧的 `read,write` Token 仍可用于普通 API 与 SDK/CLI，但调用 MCP/网关会返回 403，需要新建含 `agent` 的 Token。

- 页面方式：登录平台 → 账户设置 → 个人 API Token → 新建，选择 scope 预设，复制保存返回的 Token。
- 命令行方式（使用登录后的 Cookie 或已有 Token；下列示例显式指定 `scopes`）：

```bash
curl -s -X POST http://127.0.0.1:8010/api/auth/tokens \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $HISPLATFORM_TOKEN" \
  -d '{"name":"my-cli","expires_days":90,"scopes":["read","write"]}'
```

首次可使用用户名密码登录并保存 Cookie：

```bash
curl -s -c cookie.txt -X POST http://127.0.0.1:8010/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"你的密码"}'
curl -s -b cookie.txt -X POST http://127.0.0.1:8010/api/auth/tokens \
  -H "Content-Type: application/json" \
  -d '{"name":"my-cli","expires_days":90,"scopes":["read","write"]}'
# 外部 Agent 接入（MCP + 模型网关）Token：
curl -s -b cookie.txt -X POST http://127.0.0.1:8010/api/auth/tokens \
  -H "Content-Type: application/json" \
  -d '{"name":"my-agent","expires_days":90,"scopes":"read,write,agent"}'
```

Token 支持 `Authorization: Bearer hsi_pat_...` 访问受保护 API；`require_user` 对 GET/HEAD/OPTIONS 要求 `read`、其他方法要求 `write`（`/api/mcp` 由工具级 scope/角色处理）；`require_agent_scope` 要求真实账号 ID 与 `agent` scope。viewer 角色的 Token 仍受只读限制（写接口返回 403），模型网关与外部配置仅编辑者可用。可在 `GET /api/auth/tokens` 查看前缀/scope/最近使用时间，通过 `DELETE /api/auth/tokens/{id}` 撤销。Token 明文不要提交到仓库或共享配置。

## 2. CLI 用法

```bash
# 基础配置：--token 或环境变量 HISPLATFORM_TOKEN / API_TOKEN
export HISPLATFORM_TOKEN="hsi_pat_..."
export HISPLATFORM_BASE_URL="http://127.0.0.1:8010"   # 可选

python sdk/hsi_client.py health
python sdk/hsi_client.py runs list --status completed --limit 20
python sdk/hsi_client.py runs get 12
python sdk/hsi_client.py runs wait 12 --timeout 3600 --poll 5
python sdk/hsi_client.py datasets upload --name "Toy" --slug toy --files data/dataset/Toy/toy_cube.mat data/dataset/Toy/toy_gt.mat
python sdk/hsi_client.py benchmarks --format csv --output benchmark.csv
python sdk/hsi_client.py benchmarks --metric kappa --dataset-slug toy
python sdk/hsi_client.py bundle download 12 --output run-12-bundle.zip
python sdk/hsi_client.py bundle import run-12-bundle.zip
```

通用参数：`--base-url`（默认 `http://127.0.0.1:8010`）、`--token`、`--http-timeout`（默认 30 秒）。输出为 JSON（便于 `jq` 等脚本处理）；benchmarks 指定 `--format` 且未指定 `--output` 时输出导出的文本内容。CLI 错误以 JSON 写入 stderr 并返回非零退出码。

## 3. Python 示例

```python
from sdk.hsi_client import HSIClient, HSIClientError

with HSIClient(base_url="http://127.0.0.1:8010", token="hsi_pat_xxx") as client:
    print(client.health())
    models = client.list_models()
    datasets = client.list_datasets()
    runs = client.list_runs({"status": "completed", "limit": 10})

    dataset = client.upload_dataset("Toy", ["data/dataset/Toy/toy_cube.mat", "data/dataset/Toy/toy_gt.mat"])

    # 提交实验（字段与 POST /api/runs 一致）
    run = client.create_run(
        dataset_version_id=1,
        split_id=1,
        model_id=1,
        params={"epochs": 5, "lr": 0.01},
        seed=42,
        device="cpu",
    )
    finished = client.wait_run(run.get("id"), timeout=3600, poll=5)

    # Sweep 参数组合
    client.submit_sweep(
        model_id=1,
        dataset_version_id=1,
        split_id=1,
        sweep={"lr": [0.01, 0.001]},
    )

    # 基准导出与实验包
    client.download_benchmark_export("csv", {"metric": "oa"}, dest="benchmark.csv")
    client.download_run_bundle(1, "run-1-bundle.zip", include_checkpoints=True)
    client.import_run_bundle("run-1-bundle.zip")
```

也可以直接用环境变量初始化：`HSIClient()` 会读取 `HISPLATFORM_TOKEN`（或 `API_TOKEN`）与 `HISPLATFORM_BASE_URL`。

推理实验可通过 REST/通用调用创建：`POST /api/runs/{run_id}/inference`，请求体可选 `split_id`（需属于目标数据集版本）。指定 `split_id` 时只在对应 split 的 test 像元上计算指标并持久化标准 test 指标（`evaluation_scope=test_split`、`split_fingerprint`、`test_samples`）；省略时 `evaluation_scope=full_scene`，全图参考指标只保存在 summary 的 `full_scene_metrics`，不写入标准 test 指标、对比或排行榜。

## 4. 错误码与超时

- `HSIClientError` 包含 `message`、`status_code`、`detail` 三个属性。
  - HTTP 4xx/5xx：`status_code` 为响应状态码，`detail` 为服务端 `detail` 字段（如 401 未登录/Token 失效、403 权限不足、404 不存在、422 参数校验失败）。
  - 网络连接失败：`status_code=None`，`message` 说明请求失败原因。
  - `wait_run` 超时：`status_code=None`，`detail` 包含最后状态；可增大 `timeout` 或稍后重试。
- 单次请求默认超时 30 秒，可通过 `HSIClient(timeout=...)` 或 CLI `--http-timeout` 调整；`wait_run` 的 `timeout` 是整体等待上限，`poll` 是轮询间隔。
- 服务端密码/SMTP 凭据/Token 明文不会回显或写入日志；请通过环境变量或本机受限文件保存 Token，不要把 Token 提交到仓库。


## 5. MCP stdio 桥接（仅 stdio 客户端）

仓库自带 `sdk/hsi_mcp.py`，只使用 Python 标准库，不依赖 `httpx` 或第三方包。它按行读取 stdin 的 MCP JSON-RPC 消息，转发到平台 `POST {base}/api/mcp`（`Authorization: Bearer`），再把响应写到 stdout；适用于只支持 stdio 的 Agent（如部分 Claude Desktop/Codex/Orca 配置）。支持 Streamable HTTP 的客户端可直接配置 `https://<平台域名>/api/mcp`，无需桥接。

MCP 客户端配置示例（把 `<平台域名>` 与 Token 换成实际值，勿提交真实 Token）：

```json
{
  "mcpServers": {
    "hisplatform": {
      "command": "python",
      "args": ["sdk/hsi_mcp.py"],
      "env": {
        "HISPLATFORM_BASE_URL": "https://<平台域名>",
        "HISPLATFORM_TOKEN": "hsi_pat_你的个人Token"
      }
    }
  }
}
```

也可以用参数在前台运行：

```bash
python sdk/hsi_mcp.py --base-url https://<平台域名> --token hsi_pat_... --timeout 300
```

- 环境变量：`HISPLATFORM_BASE_URL`（或 `HSI_API_URL`，默认 `http://127.0.0.1:8010`）、`HISPLATFORM_TOKEN`（或 `HSI_API_TOKEN`/`API_TOKEN`）。
- 参数：`--base-url`、`--token`、`--timeout`（默认 300 秒）。
- 需要 Token 含 `read,write,agent` scope（或按只读需要 `read,agent`；MCP 端点必须 `agent`）；工具调用以 Token 所属用户身份执行，viewer 只能调用只读工具，写操作仍受角色/配额/限流约束并进入审计。未知工具返回 JSON-RPC `-32602`，工具目标接口错误返回 `isError: true`。
- 桥接不打印 Token；连接失败或 HTTP 4xx/5xx 会以 JSON-RPC error 输出到 stdout。详细工具列表见 [`docs/external-agent.md`](../docs/external-agent.md)。

## 6. 外部 Agent 个人模型网关（OpenAI 兼容，可选）

支持自定义 OpenAI 兼容 Base URL 的 Agent（Orca、Claude Code、Codex、OpenCode 等）可以把模型地址指向平台，由平台使用该用户在「智能体 → 个人 API 与走账」中保存并加密的 API Key/模型调用，并写入个人账本、受月度预算约束：

```bash
export OPENAI_BASE_URL="https://<平台域名>/api/agent/gateway/v1"
export OPENAI_API_KEY="hsi_pat_你的个人Token"   # 平台个人 Token，不是上游服务商 Key
export OPENAI_MODEL="<你个人配置的模型名>"
```

- 端点：`GET /api/agent/gateway/v1/models`（OpenAI `/v1/models` 兼容）与 `POST /api/agent/gateway/v1/chat/completions`（Chat Completions 兼容，支持 `messages`、`tools`、`tool_choice`、`temperature`、`max_tokens`/`max_completion_tokens`、`stream`）。
- 鉴权：个人 API Token 需含 `read`/`write` + `agent`（`GET` 需 `read`，`POST` 需 `write`，均需 `agent`；浏览器 Cookie 仅编辑者可用）；只读用户不能使用网关。
- 上游要求：仅支持 OpenAI 兼容服务商（`deepseek`/`openai`/`qwen`/`moonshot`/`zhipu`/`custom`）；Anthropic/Google 等协议不转换（可让 Agent 直接使用自己的 API 账号，仅通过 MCP 操作平台）。请求中的 `model` 会被替换为个人配置模型。
- 响应与账本：非流式与 SSE 流式响应均会解析或估算 token 用量，写入 `agent_usage_events`（`gateway.chat`/`gateway.chat.stream`），超预算返回 402；错误为 OpenAI 风格 `{"error":{"message","type","code"}}`（400 `invalid_request_error`、402 `insufficient_quota`、502 `upstream_error`）。
- 边界：不提供 `/responses` 或 embeddings 端点；若 Agent 直连自己的模型服务商账号（不指向本网关），模型费用在服务商侧结算，平台不记录该部分 token，只记录 MCP 工具调用/审计。完整说明与排障见 [`docs/external-agent.md`](../docs/external-agent.md)。
