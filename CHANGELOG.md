# 更新日志

本项目的所有重要变更都记录在此文件中，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

## [Unreleased]

### 新增

- 平台原生智能体对话与后台任务个人 API 走账：新增个人会话/消息（`agent_chat_sessions`、`agent_chat_messages`）与 JSON-Action 工具循环（`list_files`/`read_file`/`write_file`/`run_cli`/`finish`，仅允许仓库内相对路径并拒绝 `.git`/`.env*`/数据库/密钥等敏感文件；聊天场景只读，后台任务写入限白名单目录）；新增 `GET/POST /api/agent/chat/sessions`、`DELETE /api/agent/chat/sessions/{id}`、`GET/POST /api/agent/chat/sessions/{id}/messages`。后台自动任务创建者配置并启用个人 API 时优先使用平台原生个人 API 执行并独立记入个人账本，否则回退 ZCode 自动任务；Orca 内嵌客户端仍为管理员维护的共享运行时，不使用平台个人账本。前端 Agent 页新增默认「平台智能体」分段，并保留 Orca 与「个人 API 与走账」（外部 Agent 接入加入第四个分段「外部 Agent」，见下）。
- 外部 Agent 接入（自装 Agent、MCP 与个人模型网关）：用户可在自己电脑安装 Orca、Claude Code、Codex、OpenCode 等 Agent，通过个人 API Token 操作平台，服务器无需为每个用户运行 Agent 运行时。新增平台 MCP 服务端 `POST /api/mcp`（Streamable HTTP JSON-RPC 2.0，支持协议 `2024-11-05`/`2025-03-26`/`2025-06-18`，`initialize`、`notifications/*`、`ping`、`tools/list`、`tools/call`、批量请求；121 个语义化工具（输入 schema 由 OpenAPI 自动生成，覆盖全部业务域）+ 3 个通用工具（`list_platform_api_endpoints`、`describe_platform_api_operation`、`platform_api_request`，可发现并调用任意 `/api/**` REST，支持 query/JSON/multipart Base64 文件上传），进程内 `httpx.ASGITransport` 转发复用角色/配额/限流/审计，返回 `content` + `structuredContent`，错误 `isError: true`，未知工具 `-32602`；SSE events、`/api/files` 大文件流与完整大 bundle 明确保留 SDK/CLI/REST 传输通道）；新增零第三方依赖 stdio 桥接 `sdk/hsi_mcp.py`（按行转发 JSON-RPC 到 `/api/mcp`，支持 `HISPLATFORM_BASE_URL`/`HSI_API_URL`、`HISPLATFORM_TOKEN`/`HSI_API_TOKEN`/`API_TOKEN` 与 `--base-url`/`--token`/`--timeout`）。新增个人 OpenAI 兼容模型网关 `GET /api/agent/gateway/v1/models` 与 `POST /api/agent/gateway/v1/chat/completions`：使用用户保存的 `UserLLMConfig`、仅 OpenAI 兼容服务商、模型名强制使用个人配置、支持 `tools`/`tool_choice` 与 SSE 流式、解析/估算 usage 并写入 `agent_usage_events`（`gateway.chat`/`gateway.chat.stream`）、保守预算预留/释放（402）、OpenAI 风格错误（400/402/502）与密钥脱敏；流式由 `GatewayStream`/`BackgroundTasks` 保证结束/断流记账与预算释放。新增 `GET /api/agent/external/config`（仅编辑者，返回不含密钥的网关/MCP/scope 配置）。新增前端 `ExternalAgentPanel` 与 `frontend/lib/external-agent.ts`（含测试），Agent 页调整为「平台智能体」「外部 Agent」「Orca 智能体」「个人 API 与走账」四个分段；新增 `docs/external-agent.md`。
- Token scope 管理：`api_tokens.scopes` 仅允许 `read`/`write`/`agent`，创建时接受数组或逗号字符串并校验规范化（默认 `read,write`，空/非法 400）；Token 创建面板新增「外部 Agent 接入（读写 + 模型网关）」`read,write,agent` 与「只读查询」`read` 预设，API/前端类型同步。
- 个人模型 API 配置与独立走账：每个用户可配置自己的模型服务商（deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom）、Base URL、模型与 API Key（Fernet 加密保存，仅返回 `****abcd` 掩码），按个人参考单价估算费用并记录独立用量账本与月度预算（超预算返回 402）；管理员可查看全平台走账总览。新增 `GET/PUT/DELETE /api/agent/llm/config`、`POST /api/agent/llm/config/test`、`GET /api/agent/llm/usage`、`GET /api/agent/llm/billing`。
- 流程智能体：论文详情支持 AI 校对/补全（只填空字段与建议标签，不覆盖已有内容、不改 status/title/notes），数据集、模型、实验详情支持 AI 诊断/分析；每次调用以个人 API 执行、写入 `AgentTask` 与 `agent_usage_events` 个人账本；新增 `POST /api/agent/workflows/{paper,dataset,model,run}/{id}`。
- 认证与接入：TOTP MFA（`POST /api/auth/mfa/setup|enable|disable`，登录支持 MFA/恢复码，需二次验证返回 401 + `X-MFA-Required: 1`）；可选 OIDC 单点登录（discovery、PKCE、JWT 验签，`GET /api/auth/oidc/status|login|callback`，回调路径 `/api/auth/oidc/callback`）；个人 API Token（`hsi_pat_...`，仅保存 SHA-256 摘要与前缀，支持 scope/过期/撤销，`GET/POST/DELETE /api/auth/tokens`）；实验完成/失败/取消通知（用户级 Webhook 与 SMTP 邮件，`GET/PUT /api/auth/notifications`）。
- 实验对比与复现：基准矩阵与排行榜（`GET /api/benchmarks`、`GET /api/benchmarks/leaderboard`、`GET /api/benchmarks/export?format=csv|markdown|latex`）与前端 `/benchmark` 页面；参数扫描（`POST /api/runs/sweep`）；实验包导出/导入与环境快照（`GET /api/runs/{id}/bundle`、`POST /api/runs/import-bundle`，训练器输出 `environment.json`）。
- 结果可视化：分类图 GeoTIFF（`GET /api/runs/{id}/classification-map.tif`）、像元光谱曲线（`GET /api/dataset-versions/{id}/pixel-spectrum`）、split 空间分布图（`GET /api/dataset-versions/{id}/split-map.png`），以及前端 ClassificationMapViewer/SpectralCurvePanel/SplitMapCard。
- SDK/CLI 与 API 版本化：新增 `sdk/hsi_client.py`、`sdk/README.md`（仅依赖标准库与 `httpx`，支持 health、runs、datasets upload、benchmarks 导出、bundle 下载/导入）；新增 `/api/v1/...` 透明别名与 `X-API-Version: v1` 响应头，原 `/api/...` 保持兼容。
- 独立 Worker 与扩展部署：新增 `python -m hsi_platform.worker`（调度器、自动任务、保留清理、告警检查，通过 `var/worker.lock` 文件锁互斥）、`HISPLATFORM_EMBEDDED_SCHEDULER=false` 拆分 API 内置调度器、`deploy/install-systemd.sh --with-worker`、Worker systemd 单元与 API drop-in、`deploy/nginx/hisplatform-lb.conf.in` 和 `docs/scaling.md`（多节点 LB、PostgreSQL 可选 `psycopg[binary]` extra）。
- 对象存储静态加密：AES-256-GCM 分块流式加密（`HISENC1` 格式，兼容历史明文对象），`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` 默认开启；密钥来自 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`，为空时生成 `var/storage-encryption.key`（600）。
- 服务器部署模板与文档：`deploy/`（systemd 服务、每日备份 timer、nginx/TLS 示例、logrotate、安装脚本）与 `docs/deployment.md`；`scripts/start.sh` 日志改为追加。
- 安全与可观测性：安全响应头（CSP/HSTS/X-Frame-Options 等，`/orca*` 跳过 CSP）、可信代理、请求 ID、结构化日志、Prometheus `/metrics`、`/api/health/detailed`、告警 Webhook、客户端错误上报（`POST /api/client-errors` 与前端 ErrorBoundary）、`/api/system` 安全状态与 warnings。
- 通用 API 限流（general/heavy/upload 桶）、用户存储配额（`HISPLATFORM_USER_STORAGE_QUOTA_GB`，超限 413）与每用户活动实验并发配额（`HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`，超限 429）；新增 `GET /api/auth/quota`。
- CI/CD 与质量：后端覆盖率门槛（`--cov-fail-under=55`）、Playwright 冒烟测试 job、CodeQL + Dependency Review、Dependabot、tag 发布工作流；新增 `cryptography>=42` 与 `pytest-cov>=5.0` 依赖；前端新增 `@vitest/coverage-v8` 与 `npm run test:coverage`（语句/函数/行 85%、分支 75% 阈值）并接入 CI。

### 变更

- Agent 页由三个分段调整为四个分段（「平台智能体」默认、「外部 Agent」、「Orca 智能体」、「个人 API 与走账」）；「Orca 智能体」仍为管理员在服务器上维护的共享运行时（独立账号/计费），外部 Agent 使用个人 Token、MCP 与个人账本。
- 个人 API 与 Token 接入调整：`require_user` 对 Token 按请求方法强制 `read`（GET/HEAD/OPTIONS）或 `write`（其他方法，`/api/mcp` 由工具级处理），新增 `require_agent_scope` 校验真实账号 ID + `agent` scope；旧 `read,write` Token 仍可用于普通 API/SDK/CLI，但调用 MCP/网关需重新创建含 `agent` 的 Token。外部模型网关仅支持 OpenAI 兼容服务商（Anthropic/Google 不转换，可让 Agent 直连自己的账号并只用 MCP）。
- 默认模型运行时由 `host` 改为 `docker`（外部模型默认沙箱运行，`host` 作为受信任环境回退）；`.env.example` 补充对象存储加密、独立调度、OIDC/MFA/SMTP 与密钥备份说明。
- 备份脚本支持 `HISPLATFORM_BACKUP_BASE` 与 `--keep N` 保留轮转；`scripts/start.sh` 日志改为追加并配套 logrotate。
- 目录整理：`docker/model-runner` 移至 `deploy/docker/model-runner`，新增 `deploy/`、`sdk/`、`docs/scaling.md` 与 `scripts/README.md`。
- 前端页面按路由懒加载并拆分共享依赖 chunk（react-vendor/react-aria/recharts 等）；新增 ErrorBoundary 与全局 `error`/`unhandledrejection` 上报（10 秒去重、每页上限 20）。
- 第二轮测试补充（agent_llm、observability、rate_limit、quotas、备份脚本等）已并入当前测试集；最新统计见下方「测试」小节。

### 安全

- 外部 Agent 权限隔离：`/api/mcp` 与模型网关要求真实账号 + `agent` scope；MCP 外层不套用编辑写中间件，由工具转发到既有 REST API 复用角色（viewer 只读）、存储/并发配额、限流与审计，不暴露数据库或服务器文件；外部配置/模型网关拒绝 viewer 且不返回 API Key/密文；网关与账本日志/错误脱敏上游 API Key，支持 `request_id`、`usage_estimated` 等元数据；Token scope 空/非法拒绝。
- 登录限流改为 `(IP, 用户名)` / 全局用户名 / 全局 IP 三桶，修复内存淘汰绕过；限制登录输入长度。
- 认证加固：TOTP 恢复码一次性消费；OIDC 使用 PKCE、HMAC state cookie 与 JWT 验签（RS256/384/512、ES256/384）；个人 API Token 仅保存 SHA-256 摘要与前缀并支持撤销与过期。
- 对象存储静态加密：AES-256-GCM 分块流式（`HISENC1`，块序号 AAD 防重排/截断），密钥可来自环境或 `var/storage-encryption.key`；密钥丢失将无法解密已有对象，需与数据库备份分开保存；备份产物为解密后的明文，依赖备份盘加密保护。
- 备份/恢复脚本防止危险目标覆盖、恢复前校验与回滚、权限收紧（700/600）。
- 外部推理标签严格校验、拒绝陈旧输出、隔离敏感环境变量与相对路径脱敏。
- 依赖与迁移：Alembic 迁移 0001-0005（个人 API/走账、平台智能体会话、MFA/OIDC 字段、API Token/通知）；ORM 业务表 47 张（SQLite 含 `alembic_version` 共 48 张）；API Key/MFA 密钥使用 Fernet 加密保存（密钥来自 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`），日志与接口不回传明文。

### 修复

- 外部 Agent 配置查询在本地免登录模式（无账号 ID）下禁用，前端「外部 Agent」分段显示需要登录多账号提示，避免无意义 400 查询；SSE 流式网关在客户端提前断开/上游异常时通过 `GatewayStream` 与 `BackgroundTasks` 保证只记录一次账本并释放预算；外部配置响应不包含任何密钥。
- 修复 UI 冒烟 `/agent` 在本地免登录模式（`HISPLATFORM_AUTH_DISABLED=1` 或本地用户无账号 ID）下的 400 控制台错误：`PlatformChatPanel` 在 `user.id` 为空时不发起会话/消息查询，改为显示本地模式需要登录独立账号的提示；个人 API 配置查询也按账号 ID 门控。
- 可信代理按 `X-Forwarded-For` 从右向左跳过可信代理解析真实客户端 IP，修复客户端伪造最左侧条目绕过限流/审计 IP 的问题；`X-Forwarded-Proto` 仅在可信 peer 下采信。
- 个人 API：切换服务商或 Base URL 必须重新填写 API Key（避免旧 Key 发送到新地址）；Base URL 拒绝 loopback/私网/链路本地/保留地址（SSRF 防护，可用 `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` 显式放行本地网关）及 query/fragment；预算检查加入保守预估与并发预留；模型包解压增加总量与解压过程上限；配额检查前移并校验数据集版本归属。
- `/metrics` 仅接受 `Authorization: Bearer`（移除 `?token=` 避免令牌进入日志），路径指标限制基数；`/api/health/detailed` 脱敏错误详情并纳入通用限流；客户端错误上报增加每 IP 限额；CSP 跳过 `/api/docs` 兼容 Swagger UI。
- 前端 Agent 分段切换保持 Orca iframe 挂载避免复用已消耗的配对 token；结果弹窗补充 `succeeded` 状态；错误上报移除 URL query/hash 并对对象字段脱敏。
- `scripts/start.sh` 日志追加并关闭 uvicorn 自带访问日志（避免重复与 query 泄露）；端口默认统一为 8010；备份 `--keep` 仅清理基准目录内时间戳目录。
- 修复 `cleanup_orphan_files([])` 可能触发全库清理的隐患。
- 修复测试隔离环境变量，测试不再写入真实 `data/tmp`。
- 修复中文/残留英文 UI 文案与过期文档描述。

### 测试

- 后端 225 个 pytest 用例（在上一轮基础上新增 `tests/test_external_agent.py` 11 项：Token scope 校验与执行、外部配置权限、网关配置/非流式账本、预算/非 OpenAI 服务商、流式账本、MCP 协议/工具/角色限制、stdio 桥接、全量 MCP 目录与 OpenAPI 发现覆盖、跨领域只读工具、数据集上传/划分/光谱/split 图/实验/轻量 bundle 全链路、通用 platform_api_request 与角色/传输保护）；前端 13 个测试文件 155 个用例（新增 `frontend/lib/external-agent.test.ts` 7 项），`npm run test:coverage` 通过 v8 覆盖率阈值（语句/分支/函数/行 94.68/87.83/97.85/95.68，门槛语句/函数/行 85%、分支 75%），`npm run lint` 0 errors / 0 warnings、`npm run build` 通过。
- OpenAPI 快照 118 paths（187340 bytes，新增外部 Agent/MCP/网关端点）；Alembic 迁移仍为 0001-0005（复用既有 `api_tokens.scopes`，无新迁移）；ORM 业务表 47 张（SQLite 48 张含 `alembic_version`）；UI 冒烟 22 个页面/场景（含 `/benchmark`、`/agent`）。
- 边界说明：内嵌 Orca 页签仍由管理员维护的共享 Orca 运行时管理，不走平台个人 API 账本；外部 Agent 网关仅支持 OpenAI Chat Completions 兼容协议（不转换 Anthropic/Google，不提供 `/responses` 或 embeddings），Agent 直连自己的模型账号时平台不记录模型 token，MCP 通过 121 个语义化工具 + 通用 REST 发现/调用覆盖平台全部功能与管理员接口（按用户角色鉴权），仅 SSE 事件流、`/api/files` 大文件流与完整大实验包保留 SDK/CLI/REST 传输通道，stdio 桥接需用户机器有 Python 与仓库脚本，当前不支持 OAuth 动态客户端注册；数据库磁盘级静态加密依赖基础设施（LUKS/云盘加密），备份产物为明文；未启用数据库 RLS 多租户隔离，也未内置云自动伸缩或远程 GPU Worker 协议；真实外部 OIDC/SMTP、真实用户自装 Agent 端到端流程、多节点 systemd/nginx 正式安装与 PostgreSQL 迁移事务未在本机生产环境实跑验证（使用测试/临时隔离/渲染/模拟验证）。

## [0.1.0] - 2026-12-16

### 新增

- 高光谱图像分类实验平台初版：数据集入库与版本、多种 split 协议、原生模型训练与外部模型适配器、实验调度与对比中心、论文库与知识图谱、Orca 智能体内嵌、多用户权限与审计、对象存储、Alembic 迁移、备份/巡检/保留策略、CI 与前端单测。
