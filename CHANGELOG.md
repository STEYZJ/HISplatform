# 更新日志

本项目的所有重要变更都记录在此文件中，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

## [Unreleased]

### 平台完备性修复（评估正确性、安全与前端闭环）

#### 新增

- 评测正确性与可复现：原生训练（PyTorch/SVM）的 min-max 与 PCA 仅基于 train split 标注像元拟合，完整变换写入 checkpoint、`config.json`、`summary.json` 与 `environment.json`；推理从 checkpoint 加载变换并校验输入/输出波段数，旧 checkpoint 无变换时回退旧行为并在 summary/preprocessing 标记 `legacy_refit`/`legacy_warning`；测试集仅在最终模型上评估一次（`history.jsonl` 追加 `final_test` 点），验证集仍逐 epoch 评估；AA 仅平均 support>0 的类别。
- 非连续 GT 类别编号支持：以数据集版本 `class_counts` 键（缺失时回退 GT 唯一正值）建立排序后的原始类别 ID → 连续内部索引映射（无迁移）；ingest/train/inference/metrics/外部推理对齐 `class_names` 与混淆矩阵，`/api/datasets/{id}` PATCH 类别名与 `class_counts` 同步；新增测试覆盖 `{1,2,5}` 等非连续编号。
- 推理评测范围显式化：`InferenceRequest` 增加可选 `split_id`（须属于目标数据集版本）。提供 `split_id` 时仅在该 split 的 test 像元计算标准指标并保存 `evaluation_scope=test_split`、`split_id`、`split_fingerprint`、`test_samples`，持久化标准 test 指标与 `metrics_json`；未提供时 `evaluation_scope=full_scene`，仅把全图参考指标保存到 summary 的 `full_scene_metrics`，不写标准 test 指标/`metrics_json`，也不进入对比或排行榜。原生与外部推理语义一致。
- 安全反序列化：PyTorch checkpoint 使用 `torch.load(..., weights_only=True)` 加载；SVM joblib 推理在反序列化前拒绝导入实验包/不可信 run 或非原生模型来源的 checkpoint（`imported-bundle`、`source_bundle`、导入 metrics 等标记）。
- 基准矩阵协议隔离：基准单元按「模型 + 数据集版本 + split 指纹 + 协议（`split_method|val_is_train`）」分组，单元暴露 `dataset_version_id`、`dataset_version`、`split_fingerprint`、`split_method`、`val_is_train`、`protocol`，排行榜标注 `protocols`/`mixed_protocols`；排除带 `imported-bundle` 标签、`source_bundle` runtime 参数或导入 metrics 来源的 run；`GET /api/benchmarks`、`/leaderboard`、`/export` 新增 `dataset_version_id`、`split_fingerprint`、`split_method`、`protocol`、`val_is_train` 查询过滤。
- 安全与运维：新增 `/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`（ready 检查 DB 查询与对象存储，失败返回 503，不泄露内部错误/密钥；`include_in_schema=False`）；`/api/health` 保持兼容，`/api/health/detailed` 增加 `status`（`ok`/`degraded`）；备份脚本交叉校验数据库 `files.object_key` 与对象索引，缺失引用对象时失败且不生成 manifest；恢复脚本拒绝活跃 Worker 锁/进程/PID 及 `queued/starting/running/cancelling` run，并在修改前完成校验；本地对象恢复使用暂存目录校验后原子切换，失败不修改现有对象；恢复前对象快照失败在修改数据库前中止，MinIO 恢复失败尽力用快照回滚对象并回滚数据库（可能残留新写入的孤儿对象）；systemd 模板（API/Worker/备份及 drop-in）增加 `UMask=0077`，安装脚本收紧 `.env`、`var/` 状态目录、日志、备份、数据库与密钥文件权限；发布工作流新增依赖测试/安全检查门禁（OpenAPI 快照检查 + pytest）后才构建发布。
- 模型包与运行隔离：模型包导入与 doctor 端点仅管理员可用，已存在同 slug 包/导入适配器返回 409 且不覆盖；doctor 仅允许点分 Python 模块标识符 `doctor.imports`，在 `python -I` 隔离子进程、净化环境变量、临时 cwd/HOME 中执行且不注入包路径/`PYTHONPATH`；Docker 外部模型运行时不再挂载整个仓库或使用 `--ipc=host`，仅挂载模型源码只读、数据只读、sandbox 链接只读与 run 工作目录读写，并启用 `--network=none`、`--ipc=private`、`--cap-drop=ALL`、`--security-opt=no-new-privileges`、`--read-only`、tmpfs `/tmp`、pids 限制，同时过滤 `docker_extra_args` 中的危险参数。
- 权限与 Agent 隔离：共享 Orca 的状态/配对/启停接口、`/orca` 代理与 WebSocket 仅管理员可用（researcher 返回 403/WS 1008），MCP 的 Orca 工具随之仅管理员可用；前端不再向非管理员显示/启用 Orca 页签；个人 API 配置、工作流、平台智能体会话与外部 Agent 接入仍对编辑者开放；`retry_agent_task` 仅任务创建者或管理员可调用（否则 403）；平台原生智能体默认拒绝访问 `var/`（仅放行 `var/model_packages` 与任务工作目录）以及 `.key/.pem/.p12/.pfx/.jks/.env/secret/credential/.ssh/.aws/.kube` 等敏感路径/文件名；聊天/默认场景 CLI 严格只读（`overview`/`health`；`models list|analyze`；`datasets list|compatibility`；`papers missing|context`），后台任务按类型仅开放受控写入子命令（literature: `papers enrich|apply` 且 `--fields` 仅内联 JSON；model_import/dataset_script: `models doctor --slug`；dataset_bridge: `datasets bridge` 校验 ID/slug）；ZCode 与共享 Orca 启动子进程使用净化环境变量，移除 token/secret/password/key 等凭据。
- 认证与通知加固：OIDC 仅在 `email_verified is True` 时按邮箱绑定已有账号并保存邮箱；移除用户名/preferred_username 自动绑定；已绑定的 `sub` 继续复用；未验证邮箱不写入/不绑定已有账号。密码修改、MFA 启用/停用、管理员重置密码撤销该用户其他会话（保留当前会话）。通知 Webhook URL 校验拒绝凭据、解析后指向 loopback/私网/链路本地/保留/组播/未指定地址的主机，支持显式环境变量白名单 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR）且发送时禁用重定向（`follow_redirects=False`）；账号通知设置校验复用同一逻辑。文件内联响应仅允许安全图片类型/PDF/纯文本，HTML/SVG/JS/未知类型强制附件 + `application/octet-stream` + `X-Content-Type-Options: nosniff`，文件名清洗防响应头注入；审计 detail 查询参数脱敏 token/api_key/password 等敏感键，审计总数改用 SQL `count()`。
- 后台任务与调度可靠性：`AgentTaskWorker` 原子抢占 `queued -> running`（`attempts` 递增）；重启时 `running` 且 `attempts < 2` 的任务重新排队，达到上限标记 `failed`（防止崩溃循环）；`RunScheduler` 以条件 UPDATE 将 `queued -> starting` 并在 spawn 前提交，runner/取消/删除按状态条件更新，避免快速结束的 run 被覆盖回 `running`；runs 列表使用 `selectinload` 降低 N+1；原生训练参数服务端校验；数据集入库/读取拒绝 GT 与 cube 空间尺寸不一致；数据集物化缓存校验 manifest、文件大小与 SHA-256；软删除数据集/模型返回 404；比较接口校验并去重 run/group ID；仪表盘活动日期查询按 SQLite/PostgreSQL 方言适配；LLM 预算检查+预留在同一锁内原子完成，chat 与 gateway 共用，且无论记账是否失败都在 `finally` 释放预留；`HISPLATFORM_AGENT_SECRET_KEY` 纳入 Settings（支持 `.env`/直接 uvicorn，进程环境变量优先）。
- 前端闭环：Compare 页面支持 `runs` 与 `groups` 参数、实验组选择/预览、错误/加载态、保存对比面板（列表/查看/删除/JSON/CSV/Markdown 导出/填写名称备注保存当前对比）；`ParamField` 保留数字字符串草稿（`0.0005`、小数、清空、负数）并处理 `min/max/step` 与错误提示，NewRun 校验 seed/repeats 与 split 比例/固定数量；全站页面接入统一 `ErrorState`，写操作补充 busy/错误处理与权限守卫；Settings 按后端 schema 动态渲染全部设置项（含 `off`）；DatasetDetail 支持版本切换、数据集编辑弹窗、split 预设选择/保存/删除与分割表单校验；Models/ModelDetail 提供 doctor 结果弹窗；ModelAssets 支持详情与名称/备注编辑；Agent 支持 `?tab=` 深链且 Orca 分段仅管理员可见/可用；Benchmark 改用 DateRangePicker；新增纯模块 `lib/compare.ts`、`lib/params.ts` 与对应测试及 `src/components/compare|datasets|models` 组件。
- 新增环境变量 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（通知 Webhook 内网目标显式白名单）；`HISPLATFORM_AGENT_SECRET_KEY` 已由 Settings 读取（仍以进程环境变量优先）。

#### 变更

- 评测语义收紧：训练测试集不再逐 epoch 评估（兼容参数 `test_every` 保留但不再驱动 test 评估），test 仅在最终模型评估一次；AA 仅统计有样本类别；外部/原生推理未指定 `split_id` 时不再把全图指标写入标准 test 指标。
- 基准排行榜按数据集版本/split 指纹/协议上下文排名，不再把不同版本、不同划分或 `val_is_train` 协议混在一起比较；`datasets_count` 按去重数据集计数。
- 旧版无变换 checkpoint 推理仍可用，但 summary 会带 `legacy_refit`/`legacy_warning` 提醒不可与训练指标严格比较。
- 前端模型库 doctor/模型包导入入口仍可见，但后端仅管理员可执行（非管理员 403）；共享 Orca 仅管理员。

#### 安全

- 模型包导入/doctor 权限提升为管理员，避免不可信包/代码在主机环境执行；doctor 导入检查隔离并拒绝包内本地模块；保留 409 防覆盖。
- Docker 模型沙箱最小挂载、断网、私有 IPC、只读根文件系统、丢弃全部 capabilities、no-new-privileges、tmpfs 与 pids 限制；禁止 adapter 通过 `docker_extra_args` 覆盖隔离参数。
- Webhook SSRF 防护（DNS 解析后检查所有地址 + 禁止重定向 + 可选白名单）；文件响应统一安全类型/附件/nosniff/文件名清洗；OIDC 仅可信邮箱绑定、移除用户名自动绑定；密码/MFA 变更撤销其他会话；Orca 共享运行时/代理仅管理员；平台原生智能体敏感路径与 CLI 只读/按任务受控写白名单；ZCode/Orca 子进程环境脱敏；LLM 预算原子预留与失败释放；审计查询参数脱敏。
- PyTorch `weights_only=True` 与 SVM joblib 来源可信校验，降低恶意 checkpoint 反序列化执行风险。

#### 修复

- 修复训练/推理预处理在测试像元上拟合导致的评测泄漏，修复推理在整图（含训练像元）计算可对比指标的问题。
- 修复非连续/非 1 起 GT 类别编号导致类别数、标签、类别名与混淆矩阵错位的问题；修复 GT/cube 空间尺寸不一致仍入库标 ready 的问题。
- 修复基准矩阵跨版本/跨 split/跨协议/导入实验混入的问题；修复中文/英文 README 与架构文档旧统计和旧边界描述。
- 修复调度器先 spawn 后提交状态、取消/重试/删除无条件写导致的竞态；修复 runs 列表 N+1、审计总数载入全量 ID、PG 仪表盘日期查询、缓存命中不校验清单/sha256、软删除资源仍可访问、比较重复 ID 500、原生参数无服务端校验、配额 TOCTOU（进程内锁）。
- 修复 Compare 实验组参数失效与保存对比不可用、数字参数输入丢小数点/清空变 0、页面缺少错误/权限/忙态、Settings 设置项缺失、DatasetDetail/Models/ModelAssets/Agent/Benchmark 交互缺口。
- 修复恢复脚本未检查 Worker/queued run、对象失败后数据库/对象不一致、备份可能成功但缺失数据库引用对象、MinIO 快照失败仍继续、安装权限过宽与发布前无测试门禁等问题。
- 修复 Webhook SSRF/重定向、文件存储型 XSS、OIDC 邮箱/用户名自动绑定、LLM 预算并发超卖/记账失败不释放、`.env` Agent 密钥在直接 uvicorn 下不生效等问题。

#### 测试

- 后端 262 个 pytest 用例（37 个测试文件；新增 `tests/test_security_ops_hardening.py` 16 项，`tests/test_personal_agent.py` 新增 task-kind 受控 CLI 与重启重新排队/尝试上限测试，更新训练/数据集/基准/SVM/外部推理/备份/OIDC/审计测试；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断，不作为稳定通过依据）。
- 前端 15 个测试文件 172 个用例（新增 `frontend/lib/compare.test.ts`、`frontend/lib/params.test.ts` 等），`npm run test:coverage` 通过（语句/分支/函数/行 94.86/88.42/98.03/95.83），`npm run lint` 0 errors / 0 warnings、`npm run build` 通过；UI 冒烟 22 个页面/场景通过。
- OpenAPI 快照 118 paths / 193295 bytes（`InferenceRequest.split_id` 与基准过滤参数新增，健康就绪探针 `include_in_schema=False`）；Alembic 迁移仍为 0001-0005、ORM 47 张业务表（SQLite 48 张含 `alembic_version`）。
- 边界说明：主动学习、K-fold/空间交叉验证、不确定性/校准、预处理链（SNV/SG/MSC/波段选择）、外部适配器统一 split 对齐、断点续训等仍属后续功能路线图；当前仍为共享实验室工作区模型（资源团队共享、文件下载需登录、破坏性操作按已实现的管理员/owner 规则），MCP 大文件/SSE 传输边界保持不变。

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

- Agent 页由三个分段调整为四个分段（「平台智能体」默认、「外部 Agent」、「Orca 智能体」、「个人 API 与走账」）；「Orca 智能体」仍为仅管理员可用的服务器共享运行时（独立账号/计费），外部 Agent 使用个人 Token、MCP 与个人账本。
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

- 后端 262 个 pytest 用例（37 个测试文件；新增 `tests/test_security_ops_hardening.py` 16 项、`tests/test_personal_agent.py` task-kind 受控 CLI 与重启重新排队测试，更新训练/数据集/基准/SVM/外部推理/备份/OIDC/审计测试；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断）；前端 15 个测试文件 172 个用例（新增 `frontend/lib/compare.test.ts`、`frontend/lib/params.test.ts`），`npm run test:coverage` 通过 v8 覆盖率阈值（语句/分支/函数/行 94.86/88.42/98.03/95.83，门槛语句/函数/行 85%、分支 75%），`npm run lint` 0 errors / 0 warnings、`npm run build` 通过。
- OpenAPI 快照 118 paths（193295 bytes；新增 `InferenceRequest.split_id` 与基准过滤参数，健康就绪探针不进入 schema）；Alembic 迁移仍为 0001-0005（无新迁移）；ORM 业务表 47 张（SQLite 48 张含 `alembic_version`）；UI 冒烟 22 个页面/场景全部通过（含 `/benchmark`、`/agent`）。
- 边界说明：内嵌 Orca 页签仍由管理员维护的共享 Orca 运行时管理（仅管理员可用），不走平台个人 API 账本；外部 Agent 网关仅支持 OpenAI Chat Completions 兼容协议（不转换 Anthropic/Google，不提供 `/responses` 或 embeddings），Agent 直连自己的模型账号时平台不记录模型 token，MCP 通过 121 个语义化工具 + 通用 REST 发现/调用覆盖平台全部功能与管理员接口（按用户角色鉴权；Orca 工具仅管理员），仅 SSE 事件流、`/api/files` 大文件流与完整大实验包保留 SDK/CLI/REST 传输通道，stdio 桥接需用户机器有 Python 与仓库脚本，当前不支持 OAuth 动态客户端注册；数据库磁盘级静态加密依赖基础设施（LUKS/云盘加密），备份产物为明文；未启用数据库 RLS 多租户隔离，也未内置云自动伸缩或远程 GPU Worker 协议；真实外部 OIDC/SMTP、真实用户自装 Agent 端到端流程、多节点 systemd/nginx 正式安装与 PostgreSQL 迁移事务未在本机生产环境实跑验证（使用测试/临时隔离/渲染/模拟验证）。

## [0.1.0] - 2026-12-16

### 新增

- 高光谱图像分类实验平台初版：数据集入库与版本、多种 split 协议、原生模型训练与外部模型适配器、实验调度与对比中心、论文库与知识图谱、Orca 智能体内嵌、多用户权限与审计、对象存储、Alembic 迁移、备份/巡检/保留策略、CI 与前端单测。
