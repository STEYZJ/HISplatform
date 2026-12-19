# HISplatform 架构设计

本文档描述 HISplatform 的运行时组件、数据流、数据库 3NF 设计、对象存储布局和当前边界。文档中的路径均相对于仓库根目录；只有 `~/miniconda3`、`~/.hsi-platform` 这类用户目录使用 `~` 表示，不写死机器相关的绝对路径。

## 1. 目标与范围

HISplatform 是一个面向高光谱图像（HSI）分类实验的本地实验平台，目标是把“数据集入库 → 划分训练/验证/测试 → 训练或调用外部模型 → 记录指标与产物 → 多实验对比”串成可复现的流程。

当前版本（0.1.0）的范围：

- 数据集管理：扫描项目内 `data/dataset/` 或通过页面上传，自动识别 cube 与 ground truth（GT），保存元数据、类别统计和预览图；外部原始数据集只在复制时读取。GT 与 cube 空间尺寸不一致在入库/读取阶段直接拒绝（不再带警告标 ready）；支持非连续/非 1 起 GT 类别编号（按排序后的原始类别 ID 映射到连续内部标签，`class_counts` 保留原始 ID）。
- 数据划分：逐类固定数量、逐类比例、论文 reference protocol、预定义 Train/Test 掩膜四种方式；split 以 `.npz` 保存到对象存储，并以指纹复用；split 标签统一映射为连续 0-based 内部索引（按数据集版本排序类别 ID），非连续 GT 编号同样适用。
- 原生模型训练与推理：SVM、MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；训练、指标、checkpoint、分类图由平台内置实现；PyTorch 模型与 SVM（joblib）均支持 checkpoint 推理，所有原生模型的 `capabilities.inference=true`。预处理（min-max/PCA）仅在 train split 标注像元上拟合并随 checkpoint/config/summary/environment 持久化；测试集仅在最终模型评估一次，验证集逐 epoch 评估；AA 仅平均 support>0 类别；推理可显式指定 `split_id` 计算标准 test 指标，否则仅输出全图参考指标；PyTorch checkpoint 以 `weights_only=True` 加载，SVM joblib 拒绝导入包/不可信来源。
- 外部模型适配框架：通过 `adapters/*.yml` 描述外部仓库的入口、参数、输出和结果解析方式，以子进程方式运行外部模型的 Python 环境。`adapters/` 已登记 19 个外部模型，均完成 PaviaU 1 epoch smoke；外部推理提供可选 `inference:` 扩展点，但现有适配器均未配置入口，需逐个适配和验证。
- 实验管理与分析：单次实验、多 seed 实验组、排队调度、GPU 选择、取消/重试、逐 epoch 指标、日志、产物和对比导出；基准矩阵/排行榜（`/api/benchmarks` 及 CSV/Markdown/LaTeX 导出，按模型+数据集版本+split 指纹+协议分组，排除导入实验并支持版本/指纹/方法/协议/`val_is_train` 过滤）、参数笛卡尔积扫描（`POST /api/runs/sweep`，自动创建 RunGroup；原生参数服务端校验）、实验包 zip 导出/导入（`/api/runs/{id}/bundle`、`/api/runs/import-bundle`，含 `environment.json` 环境快照）。调度器使用条件 UPDATE 抢占队列状态，取消/重试/删除均做状态条件保护；对比选择校验并去重 run/group ID。
- 可视化：分类图 GeoTIFF 标签导出（`/api/runs/{id}/classification-map.tif`）、像元光谱曲线（`/api/dataset-versions/{id}/pixel-spectrum`）、split 地图 PNG（`/api/dataset-versions/{id}/split-map.png`）以及前端缩放/平移/叠加查看器。
- 用户与权限：本地多用户账号（admin/researcher/viewer）、HttpOnly Cookie 会话、登录失败限流、密码提示和审计日志；TOTP MFA 与恢复码、OIDC SSO（PKCE/JWT 校验；仅 `email_verified=true` 才按邮箱绑定，不再按用户名自动绑定，未验证邮箱不保存）、个人 API Token（`hsi_pat_` 前缀、哈希存储、`read`/`write`/`agent` scope 校验规范化、默认 `read,write`、过期/撤销；GET/HEAD/OPTIONS 需要 `read`、其他方法需要 `write`，`/api/mcp` 由工具级 scope 处理，MCP/模型网关需要 `agent`）与按用户通知配置。密码修改/MFA 启用停用/管理员重置撤销其他会话（保留当前）；共享 Orca 仅管理员；审计查询参数脱敏敏感键。
- 个人 API 与独立走账：每用户可配置自己的 LLM 服务商/Base URL/模型/加密 API Key/参考单价/币种/月度预算，每次调用独立记入 `agent_usage_events`；管理员可查看全平台走账总览。该能力服务于平台原生智能体对话/后台任务、AI 流程工作流、`/api/agent/llm/*` 与外部 Agent 个人模型网关（仅 OpenAI 兼容服务商）。
- 平台原生智能体：内嵌平台智能体聊天与受控 JSON-Action 工具循环（`services/agent/personal_agent.py`）；后台自动任务优先使用创建者的个人 LLM 配置，否则回退 ZCode（任务队列原子抢占、重启时 attempts<2 重新排队/达到上限失败）；Orca 内嵌页签仍是仅管理员可用的共享运行时，其运行时账号不接入平台计费。
- 外部 Agent 接入：用户在自己电脑安装的 Agent（Orca/Claude Code/Codex/OpenCode 等）通过个人 API Token 访问平台；`POST /api/mcp` 提供 Streamable HTTP JSON-RPC 2.0 MCP 服务（121 个由 OpenAPI 自动生成 schema 的语义化工具 + 3 个通用发现/调用工具，覆盖全部 `/api` REST 操作），`sdk/hsi_mcp.py` 提供零第三方依赖 stdio 桥接；`/api/agent/gateway/v1/models` 与 `/api/agent/gateway/v1/chat/completions` 提供个人 OpenAI 兼容模型网关（用户 `UserLLMConfig`、SSE/工具透传、个人账本与月度预算；预算检查/预留与平台原生智能体共用同一进程内锁并在 finally 释放）；`GET /api/agent/external/config` 返回不含密钥的连接配置。共享 Orca 相关工具/接口仅管理员；模型包导入/doctor 仅管理员；`retry_agent_task` 仅任务创建者或管理员。详见 `docs/external-agent.md`。
- 流程智能体：论文 AI 校对/补全（只补空白字段与建议标签）、数据集诊断、模型诊断、实验分析；每次调用创建 `AgentTask` 并计入个人账本。
- 运行通知：runner 在 run 终态（completed/failed/cancelled）按用户配置触发 Webhook 与 SMTP 邮件通知；SMTP 服务器由平台级环境变量配置，发送失败不影响训练。
- 数据库迁移：Alembic 迁移 `0001`–`0005`：`0001` 基线 42 张 ORM 业务表，`0002` 新增 `user_llm_configs`、`agent_usage_events`，`0003` 新增 `agent_chat_sessions`、`agent_chat_messages`，`0004` 为 `users` 增加 MFA/OIDC 字段，`0005` 新增 `api_tokens` 与通知设置字段；共 47 张 ORM 业务表（SQLite 含 `alembic_version` 共 48 张表）。`init_db()` 兼容空库、旧库和已版本化数据库，并在基线/兼容路径后继续 `upgrade head`。
- 安全、可观测性与配额：安全响应头/CSP/HSTS、可信代理、通用 API 限流（`import-bundle` 计入 upload 桶，就绪/存活探针豁免）、用户存储配额与活动实验并发配额（进程内锁）；通知 Webhook SSRF 防护与可选白名单 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（禁用重定向）；文件响应安全类型/附件/`nosniff`；请求 ID、结构化 JSON 日志、Prometheus `/metrics`、`/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`（DB/对象存储异常返回 503、不泄露密钥）、`/api/health/detailed`（含 `status`）、告警 Webhook、客户端错误上报；API v1 别名（`/api/v1/...` 透明重写到 `/api/...`，响应头 `X-API-Version: v1`）。
- 存储分层与静态加密：SQLite 保存元数据、索引和指标；MinIO（S3 API）/本地对象存储保存数据集、split、checkpoint、分类图、日志等对象，写入默认经 `EncryptedObjectStore` 做 AES-256-GCM 分块（`HISENC1`）透明加密，兼容读取历史明文对象；本地磁盘保存可重建的缓存、工作目录和进程日志。
- 运维与部署：磁盘水位监控与告警、SQLite/对象存储备份与恢复（支持 `HISPLATFORM_BACKUP_BASE`/`--keep`；备份交叉校验 DB 引用对象；恢复拒绝 Worker 锁/进程/PID 与 `queued` run，本地对象暂存校验后原子切换，快照失败在改库前中止，MinIO 失败回滚 best-effort）、一致性巡检、保留策略清理；`deploy/` 提供 systemd（含可选独立 Worker unit/drop-in；API/Worker/备份均 `UMask=0077`）、备份 timer、nginx/TLS、负载均衡 nginx 模板、logrotate 模板与安装脚本（收紧 `.env`/状态目录/日志/备份/DB/密钥权限）；发布工作流内置测试门禁（OpenAPI 检查 + pytest）后才构建发布；默认仍为单机单 API 部署，独立 Worker/LB/PostgreSQL 扩展见 `docs/scaling.md`，服务器步骤见 `docs/deployment.md`。

不在当前范围：默认单机方案之外的多节点高可用与生产级多租户隔离（独立 Worker、负载均衡、PostgreSQL 仅为可选扩展模板，需按 `docs/scaling.md` 验证）、在线服务化推理、自动超参搜索，以及外部模型推理适配器的逐个实现与验证。

## 2. 总览

```mermaid
flowchart LR
    U[浏览器] --> FE[React SPA<br/>frontend<br/>懒加载 + ErrorBoundary]
    FE -->|/api 或 /api/v1 JSON| API[FastAPI<br/>backend/hsi_platform]
    API --> MW[中间件链<br/>API v1 别名/可观测性/安全头<br/>可信代理/CORS/限流/审计]
    API --> DB[(SQLite<br/>var/hsi.db)]
    API --> ENC[EncryptedObjectStore<br/>HISENC1 AES-256-GCM<br/>默认开启]
    ENC -->|S3 API / 本地文件| OBJ[(MinIO / var/objects<br/>bucket: hsi-platform)]
    API --> Q[RunScheduler + 后台任务<br/>默认 API 内嵌；可选独立 Worker<br/>var/worker.lock 互斥]
    Q --> RET[RetentionWorker/AI任务/AlertWorker<br/>启动后清理或周期检查]
    API --> LLM[个人 API/LLM 客户端<br/>用量账本/预算]
    API --> AG[平台原生智能体<br/>个人聊天/工具循环]
    API --> WF[流程智能体<br/>paper/dataset/model/run]
    API --> EXTAPI[外部 Agent 接入<br/>api/mcp.py + llm_gateway.py]
    API --> AN[基准矩阵/参数扫描/实验包/可视化]
    EXTAG[用户自装 Agent<br/>Orca/Claude Code/Codex/OpenCode] -->|POST /api/mcp| API
    EXTAG -->|/api/agent/gateway/v1/*| API
    AG --> LLM
    WF --> LLM
    EXTAPI --> LLM
    EXTAPI --> DB
    Q -->|spawn| RUN[runner 子进程<br/>python -m hsi_platform.runner]
    RUN --> NATIVE[原生训练/推理<br/>training/*]
    RUN --> EXT[外部适配器子进程<br/>services/runner_external.py]
    RUN --> NOTIF[运行通知服务<br/>Webhook / SMTP]
    NATIVE --> ENC
    EXT --> ENC
    NATIVE --> DB
    EXT --> DB
    API -->|SSE/轮询| FE
```

关键设计取舍：

1. **元数据与对象分离**：数据库只保存可查询的元数据、参数、指标和对象键；数组、图片、checkpoint、日志本体放对象存储。这样 SQLite 保持轻量，数据集和模型产物不进入 Git。
2. **API 与训练进程分离**：API 进程只负责入队、查询和调度；每个 run 由独立子进程执行，训练崩溃不会拖垮 API，也便于取消和限制 GPU。默认调度器/后台任务内嵌 API，也可通过独立 Worker 拆分（`python -m hsi_platform.worker`），两者用 `var/worker.lock` 互斥。
3. **原生与外部模型统一建模**：两类模型都进入 `models` 注册表，通过 `source_type` 区分；外部模型用 YAML 适配器描述命令行和结果格式，避免把外部仓库代码复制进平台。
4. **可复现优先**：split 有内容指纹；run 保存完整参数、split 指纹、随机种子、设备、选择模式和结果来源；多 seed 自动归组；实验包包含 manifest、产物/checkpoint 与环境快照 `environment.json`。
5. **本地优先**：默认只监听 `127.0.0.1`，MinIO、SQLite、conda 环境都在本机；没有引入额外的消息队列或数据库服务；独立 Worker、多 API/LB 与 PostgreSQL 属于可选扩展模板。
6. **透明加密与版本兼容**：对象存储默认通过 `EncryptedObjectStore` 做 AES-256-GCM 分块加密（`HISENC1`），兼容读取旧明文对象；HTTP 层提供 `/api/v1/...` 透明别名与 `X-API-Version: v1`，内部路由和 OpenAPI 仍以 `/api/...` 为准。

## 3. 运行时组件

### 3.1 前端

- 位置：`frontend`，React 19 + Vite 8 + TypeScript 7 + Tailwind CSS 4；组件使用 BoardUI 免费组件（源码位于 `frontend/components`，基于 React Aria Components），设计 token 在 `frontend/styles/globals.css`。
- 页面：`frontend/pages`，包含仪表盘、数据集/模型/资产、运行/新建运行（含参数扫描与实验包导入）、基准矩阵（`/benchmark`，日期筛选使用 BoardUI `DateRangePicker`）、对比（支持 `runs` 与 `groups` 参数、实验组选择/预览、已保存对比面板：列表/查看/删除/JSON/CSV/Markdown 导出/保存名称与备注）、智能体（四个分段：平台智能体/外部 Agent/Orca 智能体/个人 API 与走账；支持 `?tab=` 深链，Orca 分段仅管理员可见可用）、设置（按后端 schema 动态渲染全部平台设置项，含 `off` 选项）等；数据集详情支持多版本切换、编辑弹窗（名称/描述/备注/默认 patch/类别名）与 split 预设选择/保存/删除；模型列表/详情提供 doctor 结果弹窗；模型资产支持详情与名称/备注编辑。布局与页面框架：`frontend/src/layout/AppFrame.tsx`；图表、运行表格、分类图查看器、光谱曲线、split 地图、ExternalAgentPanel、MFA/API Token/通知设置、`ErrorState`、`SavedComparisonsPanel`、`DatasetEditDialog`、`ModelDoctorDialog` 组件：`frontend/src/components`。
- 纯函数与测试：`frontend/lib/compare.ts`（对比选择解析/校验/URL 参数）与 `frontend/lib/params.ts`（数字草稿解析、min/max/step、seed/repeats 与 split 比例/固定数量校验），配 `compare.test.ts`、`params.test.ts`；外部 Agent 配置片段生成与 scope 解析在 `frontend/lib/external-agent.ts`。`ParamField` 与 Settings 数字输入保留字符串草稿（`0.0005`、小数、清空、负数）并显示范围/步长错误；全站页面统一接入 `ErrorState`、写操作 busy/错误处理与权限守卫（如数据集上传、论文阅读状态）。
- 登录与账户：登录页支持 MFA 验证码/恢复码与 OIDC SSO 按钮；账户设置包含 MFA 管理、API Token 管理（scope 预设「SDK/CLI（读写）」「外部 Agent 接入（读写+模型网关）」「只读查询」）和运行通知设置（Webhook/SMTP 邮箱）。
- 开发模式：Vite 端口 5174，`frontend/vite.config.ts` 将 `/api` 代理到 `http://127.0.0.1:8010`。
- 生产模式：`npm run build` 输出 `frontend/dist`；FastAPI 在 `main.py` 中挂载 `/assets`，其余非 `/api` 路径回退到 `index.html`，由同一个 8010 端口提供页面和 API。页面路由通过 `React.lazy` 懒加载，Vite 构建按 `react-vendor`/`react-aria`/`recharts`/`icons`/`ai-sdk`/`motion` 等拆包（入口约 128.6KB，无 >500KB 警告）。
- 数据请求：`frontend/lib/api.ts` 封装 REST 请求；运行中的 run 通过 `/api/runs/{id}/events` 的 Server-Sent Events 接收状态和日志增量；Compare、Benchmark、Agent 等页面在加载/错误态使用统一错误组件与重试操作，写操作避免重复提交。
- 错误处理：`src/main.tsx` 用 `ErrorBoundary` 包裹应用，全局监听 `error`/`unhandledrejection`；`lib/error-reporting.ts` 向 `POST /api/client-errors` 上报（消息/堆栈/URL 截断、10 秒签名去重、每页最多 20 条，不读取 cookie/token/密码/请求头）。
- 验收：`frontend/scripts/ui-smoke.mjs` 使用 Playwright 检查页面、详情页、弹窗、移动端导航、console/page/request 错误和横向溢出；CI 的 E2E job 会在临时隔离后端上运行该冒烟脚本并上传 `var/ui-smoke`。

### 3.2 FastAPI 应用

入口：`backend/hsi_platform/main.py`。

启动时（lifespan）：

1. `init_db()` 建立 SQLite 引擎并运行 Alembic：空库直接 `upgrade head`；没有 `alembic_version` 但已有业务表的旧库先 `Base.metadata.create_all` + `_ensure_sqlite_columns` 补齐历史列，再 `stamp 0001` 并继续 `upgrade head`（当前 head 为 `0005`）；已有 `alembic_version` 的库执行 `upgrade head`。
2. 初始化对象存储；`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`（默认）时用 `EncryptedObjectStore` 包装底层本地/MinIO 存储；MinIO 不可用时回退到本地对象目录，并在系统信息中标记 `local-fallback`。
3. `sync_all_models()` 同步内置模型和 `adapters/` 下的外部适配器到 `models` 注册表，并初始化内置 split preset。
4. `start_scheduler=True` 且 `HISPLATFORM_EMBEDDED_SCHEDULER=true`（默认）时，先尝试获取 `var/worker.lock`；获取成功才启动 `RunScheduler`、`AgentTaskWorker`（仅在 autopilot 开启时，处理后台自动任务）、`RetentionWorker`（启动后立即执行一次保留策略，之后每 6 小时一次）和 `AlertWorker`（启动后立即检查一次，之后按 `HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS` 周期检查磁盘/对象存储/数据库），关闭时一起停止。若 `HISPLATFORM_EMBEDDED_SCHEDULER=false` 或锁已被独立 Worker 持有，则 API 不启动这些后台组件并记录 warning。`log_json` 配置在创建 app 时通过 `configure_logging()` 应用。

中间件链（外到内）：`ApiVersionAliasMiddleware`（HTTP 层把 `/api/v1` 与 `/api/v1/...` 重写到 `/api...`，并给响应补 `X-API-Version: v1`）→ `ObservabilityMiddleware`（请求 ID、可信代理真实 IP、安全响应头、访问日志、HTTP 指标、未捕获异常兜底）→ `CORSMiddleware`（默认 origins 为空）→ `RateLimitMiddleware`（通用 API 限流）→ 审计中间件 → 路由。

路由挂载：`observability`（`/metrics`、`/api/health/detailed`、`POST /api/client-errors`）、`auth`（含 MFA/OIDC/API Token/通知设置）、`orca_proxy`（共享 Orca 代理与 WebSocket，仅管理员）、`mcp`（`POST /api/mcp`），以及带写操作角色依赖的 `agent`、`system`、`datasets`、`models`、`runs`、`benchmarks`、`visualization`、`groups`、`model_assets`、`comparisons`、`papers`、`knowledge`、`files`、`search`、`split_presets`、`audit`。API 文档在 `/api/docs`；健康检查在 `main.py` 提供 `/api/health`（兼容轻量存活）、`/api/health/live` 与 `/livez`、`/api/health/ready` 与 `/readyz`（后四个 `include_in_schema=False`，就绪探针执行 DB 查询与对象存储健康检查，异常返回 503 且不泄露内部错误/密钥）。`/api/mcp` 不套用外层 `require_editor_for_write`，而是用 `require_agent_scope` 校验真实账号与 `agent` scope，并在工具转发到既有 REST 接口时复用目标接口的角色/配额/限流/审计；`agent.py` 另提供 `GET /api/agent/external/config`（仅编辑者）与 `/api/agent/gateway/v1/models`、`/chat/completions`；Orca 状态/配对/启停接口与 `/orca` 代理仅管理员，个人 API/工作流/聊天/外部配置仍对编辑者开放。`/api/models/import-package` 与 `/api/models/{id}/doctor` 仅管理员；模型/数据集软删除后查询返回 404。

默认配置来自 `backend/hsi_platform/config.py`，支持 `.env` 和 `HISPLATFORM_*` 环境变量。`scripts/start.sh` 会加载仓库根目录的 `.env`。代码、`scripts/start.sh` 与部署模板默认均为 8010 端口，本地 `.env` 可覆盖。服务器部署通常由 `deploy/systemd/hisplatform.service` 以 `--no-proxy-headers --no-access-log` 启动 uvicorn（访问日志由应用中间件输出，避免 uvicorn 重复记录 query），并依赖应用层 `HISPLATFORM_TRUSTED_PROXIES` 处理代理头。

### 3.3 数据库

- 默认 URL：`sqlite:///var/hsi.db`。
- 引擎参数：`check_same_thread=False`、30 秒连接超时、`pool_pre_ping`。
- 连接 PRAGMA：`foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout=30000`、`synchronous=NORMAL`。
- 会话：`session_scope()` 负责提交/回滚；FastAPI 依赖 `get_db()` 负责关闭会话；训练进程通过 `_commit()` 对 SQLite 短暂 busy 做重试。
- 迁移：`alembic.ini` + `migrations/`，当前 `0001`–`0005`：`0001` 基线创建 42 张 ORM 业务表及其索引；`0002_agent_llm` 幂等新增 `user_llm_configs`、`agent_usage_events`；`0003_personal_agent` 幂等新增 `agent_chat_sessions`、`agent_chat_messages`；`0004_auth_mfa_oidc` 为 `users` 增加 `email`、`oidc_subject`、`mfa_enabled`、`mfa_secret_encrypted`、`mfa_recovery_codes` 及两个索引；`0005_api_tokens_notifications` 新增 `api_tokens` 表并为 `users` 增加 `notify_webhook_url`、`notify_email`、`notify_on_success`、`notify_on_failure`。共 47 张 ORM 业务表，SQLite 连同 `alembic_version` 共 48 张表。`init_db()` 的三条路径见 3.2，旧库在 `stamp 0001` 后会继续 `upgrade head`；旧库补列逻辑位于 `db.py:_ensure_sqlite_columns()`，覆盖 `runs`、`datasets`、`models`、`papers`、`paper_contents`、`agent_tasks`、`audit_events` 等历史列。旧库中不属于 ORM 的遗留表（例如空表 `agent_sessions`、`agent_messages`）不会被删除，也不在 Alembic 基线中；`scripts/check_consistency.py` 会把它们列为 `unmanaged_tables`，需人工确认后处理。
- 数据保留：`services/retention.py` 提供可重复执行的清理函数：删除超过 `HISPLATFORM_AUDIT_RETENTION_DAYS`（默认 90 天）的 `audit_events`；删除 `data/tmp/` 下超过 `HISPLATFORM_TEMP_RETENTION_HOURS`（默认 24 小时）的文件和空目录（不跟随符号链接）；删除 `var/logs/` 下超过 `HISPLATFORM_LOG_RETENTION_DAYS`（默认 14 天）的旧文件（始终跳过 `api.log`、`minio.log`、`orca-serve.log` 和 `*.scheduler.log`）；删除终态 run（`completed`/`failed`/`cancelled`）超过保留期的 `var/work/run_<id>/` 目录（按 `finished_at` 与目录内最新 mtime 的较新值判断，默认跟随日志保留天数）；保留值 <=0 表示禁用该项清理。`RetentionWorker` 运行在当前持有 `var/worker.lock` 的调度器进程内（默认内嵌 API，或独立 Worker）；也可用 `python -m hsi_platform.cli prune [--dry-run] [--audit-days ...]` 手动执行或预览。

SQLite 适合单机、单写入者的本地实验平台。默认 `HISPLATFORM_MAX_CONCURRENT_RUNS=1`，避免多个训练进程同时写库造成锁竞争。

### 3.4 对象存储与静态加密

`services/object_store.py` 定义统一接口；底层有两个实现，外加一个透明加密包装：

- `MinioObjectStore`：通过 boto3 访问 S3 兼容接口，默认 `127.0.0.1:9000`，bucket `hsi-platform`，path-style 寻址，S3v4 签名。启动时 `head_bucket`，不存在则 `create_bucket`。
- `LocalObjectStore`：把对象写到 `var/objects/`，用于 `HISPLATFORM_STORAGE_BACKEND=local` 或 MinIO 不可用时的回退。
- `EncryptedObjectStore`：对底层存储的透明包装，`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`（默认）时启用。写入时把明文流式加密为 `HISENC1` 格式，读取时自动解密；读取无 `HISENC1` 魔数的历史明文对象时原样返回，保持向后兼容。对外返回的 `sha256`/`size` 都是**明文**的逻辑值与大小，`files` 表也保存明文索引；`stat()` 会对加密对象流式解密后计算明文 SHA-256。
- `HISENC1` 格式（`services/storage_crypto.py`）：7 字节魔数 `HISENC1` + 8 字节大端明文总长度 + 若干分块；每块为 4 字节大端密文长度 + 12 字节随机 nonce + AES-256-GCM 密文（含 16 字节 tag），分块大小 1 MiB，AAD 为分块序号字符串，防止重排/截断。密钥来自 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`（SHA-256 派生），未设置时自动生成/读取 `var/storage-encryption.key`（权限 `600`）。密钥丢失或与已有密文不匹配时读取会抛出 `StorageDecryptError`。启用加密时 `presigned_url()` 返回 `None`，因为预签名 URL 只能取到密文；对象读取需通过平台接口。
- 对象写入返回 `key`、`sha256`、`size`、`content_type`；`files` 表保存这些索引信息。
- `object_size(key)` 提供逻辑大小查询（加密包装会读取头部得到明文字节数，底层本地用 `stat`、MinIO 用 `head_object`），`list_keys()` 枚举全部对象键（本地递归 `rglob`，MinIO 用 `list_objects_v2` 分页）；两者供备份脚本、恢复脚本和一致性巡检使用。`backup_objects.py` 通过 `download_to()` 读取对象，因此启用加密时备份归档的是解密后的明文（详见 `docs/backup-restore.md`）。
- 读取通过 `GET /api/files/{file_id}` 流式返回，下载通过 `/api/files/{file_id}/download`：预览仅对安全被动类型（PNG/JPEG/GIF/WebP/PDF/纯文本）内联，HTML/SVG/JS/XML/未知类型强制 `Content-Disposition: attachment` 与 `application/octet-stream`，响应始终带 `X-Content-Type-Options: nosniff`，文件名清洗防止响应头注入；下载接口统一附件与安全 MIME 类型。相关常量/辅助函数位于 `services/files.py`。
- 论文库 PDF 写入 `papers/{uuid}.pdf`，`papers.file_id` 指向对应的 `files` 行；`data/literature/` 中的既有 PDF 可通过 `POST /api/papers/import-local` 导入对象存储。

### 3.5 调度器与 runner

`services/run_queue.py`：

- `RunScheduler` 是持有 `var/worker.lock` 的调度器进程内的守护线程（默认内嵌 API；拆分为独立 Worker 时由 `python -m hsi_platform.worker` 启动），每 2 秒轮询一次（`wake()` 可提前唤醒）。
- 只取 `status=queued` 且 `cancel_requested=false` 的最早 run；当前运行数达到 `max_concurrent_runs` 时不再启动新 run。
- 设备选择：`auto` 时读取 `nvidia-smi`，选择显存占用最少的 GPU，设置 `CUDA_VISIBLE_DEVICES`；`cpu` 强制 CPU；`cuda:N`/数字指定物理 GPU。
- **原子抢占**：启动前用条件 UPDATE 把 `queued -> starting` 并提交（同一事务写入 runtime 参数）；只有 rowcount=1 的调度器实例获得 claim，才继续 spawn，避免重复调度与取消竞争。spawn 完成后用条件 UPDATE 写入 `status=running`/pid/tmux（仅允许 `starting/running`），不会把快速结束的终态覆盖回 `running`。
- 启动命令：`python -m hsi_platform.runner --run-id <id>`，工作目录为仓库根目录；默认 `runner_mode=tmux` 且系统有 tmux 时在 `hsi-run-<id>` 会话中运行（断线不中断），否则使用独立进程组（`start_new_session=True`），便于整组取消。
- 取消：`cancel_run` 对 `queued` 使用条件 UPDATE 直接置 `cancelled`，否则仅对非终态设置 `cancel_requested`；调度器用条件 UPDATE 进入 `cancelling`、先 `SIGTERM`，8 秒后仍未退出则 `SIGKILL`，并用条件 UPDATE 置 `cancelled`；runner 在启动前/结束时也按状态条件更新，避免覆盖已终态 run。重试运行中/排队中的 run 返回 409。
- 删除：`services/run_deletion.py` 在删除前以 no-op 条件 UPDATE 锁定终态行，避免终态检查与删除之间的状态竞争。
- 启动时 `_reconcile()`：对 `starting/running/cancelling` 但 pid/tmux 会话不存在的 run 用条件 UPDATE 标记为 `failed` 或 `cancelled`，避免僵尸状态；`api/runs.py` 列表查询使用 `selectinload` 预取参数/标签/摘要/指标/混淆矩阵，减少 N+1。

`runner.py`：

- 打开 `var/work/run_<id>/train.log`，把 stdout/stderr 同时写入日志。
- 将 run 置为 `running`，记录 pid 和开始时间；若 run 已被并发置为终态（如快速完成/取消）则保留终态不被覆盖。
- 根据 `run.kind` 和模型 `source_type` 分派：
  - `kind=inference` + 原生模型 → `training/inference.py`（PyTorch checkpoint 或 SVM joblib）
  - `kind=inference` + 外部模型 → `services/runner_external.py:run_external_inference()`（适配器必须配置 `inference.entry`）
  - `kind=train` + 原生模型 → `training/trainer.py`
  - `kind=train` + 外部模型 → `services/runner_external.py:run_external_training()`
- 成功后置 `completed`，创建 `model_assets`（训练 run）、上传日志并记录耗时；异常时置 `failed` 或 `cancelled`，保存截断后的 traceback。
- 在终态 `completed`、`failed`、`cancelled` 调用 `services/notifications.py`（按用户设置发送 Webhook/SMTP，失败只记日志，不改变 run 结果，见 3.15）。
- 创建 run 时对原生模型执行 `schemas.validate_native_training_params()` 服务端校验（类型/范围/choices/有限数值），外部模型仍按适配器 schema 校验；扫描组合同样校验。

### 3.6 原生训练

`training/trainer.py`：

- 读取 `DatasetVersion`、`Split`、`ModelRegistry`，合并模型默认参数、run 的 model 段参数和 training 段参数；按 `class_counts` 键（缺失时回退 GT 唯一正值）解析排序后的原始类别 ID，并映射到连续内部索引 `0..K-1`，校验 GT/split 标签均在该范围内、无未知类别 ID。
- 从对象存储按需物化数据集到 `var/cache/datasets/v<version_id>/`；缓存命中前校验 `.materialized.json` 中 version/dataset ID、文件列表、角色、大小与 SHA-256，且逐个文件检查存在性/大小/SHA-256，任一不符清空缓存并重新物化；下载后校验 SHA-256 与大小。
- **训练集拟合预处理**：`fit_preprocessing()` 仅在 train split 标注像元的逐波段样本上拟合 min-max 参数与可选 PCA（whiten，`pca_components`）；完整变换（min-max mins/maxs、PCA mean/components/scale、`bands_in`/`bands_out`、`fit_on=train_split_labeled_pixels`、version）以 JSON/torch 安全的内建列表写入 checkpoint，并写入 `config.json`、`summary.json` 与 `environment.json` 的 `preprocessing` 元数据（`transform_metadata` 摘要）。
- patch 模式使用 reflect padding，按坐标抽取 `[C, H, W]` patch；训练集做 dihedral（旋转/翻转）增强。
- 模型：`training/native_models.py` 中的 MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；SVM 走 scikit-learn 分支。
- 训练：AdamW、CrossEntropyLoss（可选 label smoothing）、cosine/step/none 调度、AMP（仅 CUDA）、早停。
- 模型选择：存在独立验证集时按验证 OA 选 best epoch；验证集与训练集相同（`val_is_train=True`）或没有验证集时，不按测试集选模型，使用最后一个 epoch，并在 `run_summaries.selection_mode` 中记录（`final`）。
- **测试集只评估一次**：每个 epoch 只评估 train/val；训练结束后用 best 模型在 test split 上评估一次，结果写入 standard test 指标与 `history.jsonl` 的 `final_test=true` 点（top-level history 仍保留逐 epoch train/val 记录）。`test_every` 旧参数保留在 schema 中但不再驱动 test 逐 epoch 评估。
- 指标：OA、AA（仅对 support>0 的类别求平均，避免无样本类别拉低 AA）、Kappa（百分比）、逐类 accuracy/F1/support、混淆矩阵，类别顺序与排序后的原始类别 ID 对齐；每个 epoch 写 `run_metrics`，最终指标写 `run_metric_classes` 和 `run_confusion`。
- 产物：`best.pt`、`last.pt`（SVM 为 `best.joblib`）、`history.jsonl`、`config.json`、`summary.json`、`environment.json`（环境快照，含 `preprocessing` 与 `class_ids`，随实验包导出）、`classification_map.png`、`classification_labels.npy`、`confusion_matrix.png/json`。
- SVM 的 `best.joblib` 保存带元数据的字典（`model`、`model_kind=sklearn`、`model_slug`、`bands`、`bands_in`、`num_classes`、`class_ids`、`pca_components`、`preprocessing`、`preprocessing_version=2`、`preprocessing_fit=train_split_labeled_pixels`、`source=platform-native`、`seed`、`params`），训练结束时先 flush 待提交指标再写最终指标，确保逐类/混淆矩阵完整。
- 分类图默认只对 GT 标注像素预测，0 表示背景，类别编号从 1 开始显示（内部类别索引 +1）。

`training/inference.py`：

- 支持原生 PyTorch 模型 checkpoint 与 SVM joblib checkpoint。PyTorch 分支从对象存储下载 checkpoint，**以 `torch.load(..., weights_only=True)` 加载**（不支持的自定义对象/旧格式会明确失败），恢复模型结构、预处理变换、patch size 与参数；SVM 分支在 `joblib.load()` 前执行 `_assert_trusted_sklearn_checkpoint()`，拒绝带 `imported-bundle`/`imported` 标记、runtime `source_bundle` 或非原生模型来源的 checkpoint（joblib/pickle 可能执行代码）。
- 若 checkpoint 元数据存在 `preprocessing` 变换，则直接 `apply_preprocessing()`（校验输入/输出波段数、min-max/PCA 维度一致性，PCA 维数与 `pca_components` 冲突时拒绝）；新 checkpoint 不再在新数据上重新 fit。旧 checkpoint 缺少变换时保留旧行为（整幅 cube 重新拟合 min-max/PCA），summary 的 `preprocessing.source=legacy_refit`、`fit_on=full_cube_refit` 并带 `legacy_warning`，提示结果无法与训练指标严格比较；旧裸 SVM 仍可回溯 `pca_components_source`，无法确定时拒绝推理。始终校验 checkpoint 类别数与数据集类别数、`bands`/`bands_in` 与实际波段数一致、SVM `n_features_in_`。
- SVM 推理对整图（默认仅 GT>0 像素）按坐标分批构造 `spectra_features` 并预测，生成 `classification_labels.npy`、`classification_map.png` 和指标；标签 0 为背景、类别编号从 1 开始。
- **评测范围语义**（原生与外部推理一致）：运行配置的 `runtime.split_id`（由 `POST /api/runs/{id}/inference` 请求体可选 `split_id` 写入，须属于目标数据集版本）非空时，只在该 split 的 test 坐标/标签上计算指标，`evaluation_scope=test_split`，summary 记录 `split_id`、`split_fingerprint`、`test_samples`，并持久化标准 test 指标行与 `metrics_json`；未提供 `split_id` 时 `evaluation_scope=full_scene`，仅把全图参考指标写入 summary 的 `full_scene_metrics`，不保存标准 test 指标行、不生成/上传 `metrics_json`，也不参与对比/排行榜。推理标签通过排序类别 ID 映射计算真值，支持非连续 GT 编号。
- 对指定数据集版本做全场景（默认仅标注像素）预测，生成分类图、标签数组和（按上述规则）指标；创建一个 `kind=inference` 的新 run，保留 `parent_run_id` 和 `checkpoint_id`。
- 训练 run 完成后由 `services/model_assets.py` 自动创建 `model_assets` 记录；资产绑定 best checkpoint，可重命名/编辑备注，不允许覆盖旧资产；有资产的 run 删除前需先删除资产。

### 3.7 外部模型适配器

`services/adapters.py` 负责：

- 读取 `adapters/*.yml`，解析 `AdapterSpec`。
- 校验参数类型、范围、choices；根据 `dataset_flag`、`data_root_flag`、`seed_flag`、`split_seed_flag`、`extra_seed_args`、`device_flag`、`output_flag`、`run_id_flag` 和参数 schema 的 `cli` 拼接命令。
- Python 解释器：优先 `python_env`（解析为 `~/miniconda3/envs/<env>/bin/python`），否则使用 `python` 字段或 PATH 中的 `python`。
- `source_path` 相对路径按仓库根目录解析；外部模型统一指向 `vendor/models/compare/<repo>` 源码副本（由 `scripts/vendor_model_code.py` 从原仓库复制，不含数据/权重/输出），原仓库保持只读。`cwd_mode=sandbox` 时在 run 工作目录执行，`repo` 时在仓库副本目录执行。
- 设置 `HSI_DATA_ROOT`、`PYTHONPATH`、`PYTHONNOUSERSITE=1`、`MPLBACKEND=Agg`、`OMP_NUM_THREADS`；`data_root_flag` 会把物化数据根传给外部仓库。
- 逐行解析日志中的 epoch/loss/OA/AA/Kappa，写入 `run_metrics`。
- 训练结束后按 `result.glob` 找结果 JSON，按 `result.metrics` 的路径和 `scale` 解析指标；按 `artifacts[].glob` 收集产物并上传；checkpoint 类型同时写 `checkpoints` 表。
- `doctor()` 检查入口文件、Python 解释器和可选 imports，结果写入 `models.status/status_detail`；`POST /api/models/{id}/doctor` 与 `POST /api/models/import-package` 仅管理员可用。doctor 会校验 `doctor.imports` 只含合法点分 Python 模块标识符（拒绝路径/相对路径/分号等），在 `python -I` 隔离子进程中以净化后的最小环境（不继承 `PYTHONPATH`/平台密钥、临时 cwd 与 HOME）执行，不把模型包源码路径注入 `sys.path`，因此也不能导入包内本地模块。模型包导入时若 `var/model_packages/<slug>` 或 `adapters/imported_<slug>.yaml` 已存在则返回 409，拒绝覆盖。
- 外部推理扩展点：适配器 YAML 支持可选顶层 `inference:` 配置，字段包括 `entry`（必填）、`checkpoint_flag`（默认 `--checkpoint`）、可覆盖的 `dataset_flag`/`data_root_flag`/`seed_flag`/`device_flag`/`device_mode`/`output_flag`/`run_id_flag`/`output_subdir`、`fixed_args`、`labels_glob`（默认 `**/classification_labels.npy`）和 `map_glob`。`_normalized_capabilities()` 只有在 `inference.entry` 非空且未显式关闭时才把 `capabilities.inference` 置为 true；`services/adapters.py:build_inference_command()` 按该配置拼接命令（不自动传入训练 `param_schema`，需要额外参数时用 `inference.fixed_args`）。`services/runner_external.py:run_external_inference()` 下载 checkpoint、物化数据集、执行外部入口、读取二维标签图（也可回退为分类图）、校验形状、按排序类别 ID 映射 GT 并计算指标并上传产物；`runner.py` 按 `kind`+`source_type` 分派；`/api/runs/{id}/inference` 允许声明了推理能力的外部模型创建推理 run（请求体可选 `split_id`，评测范围语义与原生推理一致：有 `split_id` 才写标准 test 指标/`metrics_json`，否则仅 summary `full_scene_metrics` 参考）；`api/serializers.py` 在 run 的 `model` 字段中返回 `capabilities`。
- 当前 19 个适配器全部配置 `capabilities.inference: false` 且没有顶层 `inference:`（`inference.entry` 为空），因此 `capabilities.inference` 为 false，创建外部推理 run 会被拒绝；外部推理目前只是扩展点，需逐个适配器配置并在真实模型上验证。
- 容器运行时：默认 `HISPLATFORM_MODEL_RUNTIME=docker`（默认沙箱），外部命令被包装为 `docker run --rm --network=none --ipc=private --cap-drop=ALL --security-opt=no-new-privileges --read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g --pids-limit 512`（CUDA 时加 `--gpus all`，非 root `--user`），仅挂载模型源码只读、物化数据根只读、适配器 `sandbox_links` 只读与 run 工作目录读写，不再挂载整个仓库或使用 `--ipc=host`；`_safe_docker_extra_args()` 会过滤 `docker_extra_args` 中尝试覆盖卷/网络/IPC/权限/设备/环境变量等危险参数（如 `--privileged`、`-v`、`--network=host`）。镜像由 `scripts/build_model_image.sh` 基于本地 `ubuntu:24.04` + conda-pack 的 `Mamba_test` 环境构建；已在容器内验证 CUDA 可用。受信任环境可显式回退 `host`，但 `/api/system` 的 `security.warnings` 会提示 `host` 运行时风险。

当前 `adapters/` 有 19 个 YAML 适配器；上述框架支持 `python_env`、`data_root_flag`、`split_seed_flag`、`extra_seed_args`、`sandbox_links` 和 Docker 运行时。19 个外部模型均已完成真实 1 epoch smoke（PaviaU，详见 `docs/model-matrix.md`），但各仓库数据/输出差异大，仍需逐模型验证完整训练；外部推理入口尚未配置。

### 3.8 AI 智能体（平台原生、外部 Agent 与 Orca Web 客户端）

平台提供三条并行的智能体路径：平台原生个人智能体（受控聊天/工具循环，见 3.12）、用户自装外部 Agent（通过 MCP 与个人模型网关接入，见 3.19）与 Orca 嵌入式完整客户端；三者并列存在、互不替代。

- **Orca 内嵌客户端（仅管理员的共享运行时）**：Orca 是完整的 agent 开发环境，平台通过 `orca pair --json` 取得 Orca 自带的 `webClientUrl`，在「智能体 → Orca 智能体」页用 iframe 嵌入；仅管理员可见/可用（前端页签仅管理员显示，researcher/viewer 调 `/api/agent/orca/*` 或 `/orca/*` 返回 403，WebSocket `/orca/ws` 以 1008 关闭）。
- `services/agent/providers.py` 只做三件事：探测 Orca 二进制与运行时（`status` / `worktree current` / `agent installed`）、把当前仓库注册为 Orca 工作区（`repo add`）、生成带配对数据的 Orca Web URL（`pair --address`）。
- 会话、模型/CLI 路由（Claude、Codex、OpenCode 等）、工具调用、终端、worktree、权限、插件、自动化和移动端配对全部由 Orca 提供，平台不复制这些能力。
- Orca 作为手动智能体 UI 随平台启停；`services/agent/orca_runtime.py` attach-first，仅停止平台自己启动的实例；启动子进程使用 `zcode_runner.sanitized_subprocess_env()` 净化环境变量（移除 token/secret/password/key 等凭据）。
- `api/orca_proxy.py` 把 Orca 的静态资源和 WebSocket 同源代理到 `/orca/`：页面 `GET /orca/web-index.html`，资源 `GET /orca/assets/*`，连接 `WS /orca/ws`。配对码中的 endpoint 会被改写为平台同源地址，因此远程访问只需转发平台端口。
- 平台提供受控的业务 API：`/api/agent/adapt/literature`、`/api/agent/adapt/paper/{id}`、`/api/agent/adapt/dataset`、`/api/agent/adapt/model`，以及 `GET /api/agent/health`。Orca 内的 agent 可以通过这些 API 补全文献、生成数据集桥接、诊断适配器。
- **平台原生个人智能体**：`services/agent/personal_agent.py` 提供按用户隔离的聊天会话（`agent_chat_sessions`/`agent_chat_messages`）与 JSON-Action 工具循环（`list_files`、`read_file`、`write_file`、`run_cli`、`finish`）。聊天场景只读（禁止写文件）；后台任务允许写白名单目录 `adapters/`、`vendor/models/`、`var/model_packages/` 与任务目录 `var/work/agent/tasks/<id>/`（可读路径还仅允许 `var/model_packages` 与任务目录，整个 `var/` 其余内容拒绝访问）；路径限制在仓库内，拒绝 `.git`、`.env*`、`*.db*`、`.key/.pem/.p12/.pfx/.jks/.kdbx/.env`、`secret`/`credential`/`.ssh`/`.aws`/`.kube` 等敏感片段与符号链接逃逸。`run_cli` 不经过 shell、默认 120 秒超时：聊天与默认上下文严格只读，仅允许 `overview`/`health`（不带额外参数）、`models list|analyze`、`datasets list|compatibility`、`papers missing|context`；后台任务按 `task_kind` 额外允许受控写入子命令——`literature` 允许 `papers enrich --id` 与 `papers apply --id --fields <内联 JSON>`（拒绝 `@file`），`model_import`/`dataset_script` 允许 `models doctor --slug`，`dataset_bridge` 允许 `datasets bridge --dataset-id --model-id [--alias]`（校验正整数 ID 与安全 slug）。
- **后台自动任务与走账**：`services/agent/task_queue.py` 的 `AgentTaskWorker` 处理 `agent_tasks`；认领时用条件 UPDATE 原子抢占 `queued -> running` 并递增 `attempts`；启动/重启 `_reconcile()` 时，上一进程遗留的 `running` 任务若 `attempts < 2` 重新排队，达到上限则标记 `failed`（防止崩溃循环）。若任务创建者存在且启用了个人 LLM 配置，优先调用 `personal_agent.run_personal_task()` 使用创建者的个人 API 并计入其账本，否则回退 `services/agent/zcode_runner.py` 调 `zcode -p`（DeepSeek，子进程环境净化）；agent 通过 `hsi-cli`/平台服务层读写。设置页可按功能切回旧实现或关闭。`POST /api/agent/tasks/{id}/retry` 仅任务创建者或管理员可调用（否则 403），避免他人消耗原创建者的个人预算。
- **边界**：平台原生聊天、后台任务（个人 API 路径）、AI 工作流与外部 Agent 模型网关均使用个人 LLM 配置并计入 `agent_usage_events`；**Orca 内嵌客户端自身的对话仍通过服务器上的共享 Orca 运行时使用 Orca 配置的模型/CLI 路由，不读取个人 API 配置，也不计入 `agent_usage_events`**（Orca 运行时账号不由平台计费）。
- 安全边界：Orca 状态/配对/启停接口、`GET /api/agent/orca/web` 与 `/orca` 代理/WebSocket 仅管理员可用；平台原生智能体聊天接口、`/api/agent/external/config` 与外部 Agent 模型网关仅对编辑者（admin/researcher）开放；viewer 只读。MCP 端点对 viewer 开放只读工具（写工具被角色规则拒绝；Orca 工具/模型包导入与 doctor 仅管理员）。配对 URL 等价于 Orca 的完整控制权，不能写入日志或仓库。Orca 自身仍按它的权限模型控制终端和文件；个人 API 配置与 AI 工作流同样仅对编辑者开放。

### 3.9 认证、权限与审计

- 本地多用户：`users` / `user_sessions` 表；角色 `admin` / `researcher` / `viewer`；首次启动 `users` 为空时通过 `/api/auth/setup` 创建管理员。密码使用 PBKDF2-SHA256（200000 次迭代、随机盐）；会话 Cookie 为 HttpOnly、SameSite=Lax，默认 7 天（`HISPLATFORM_AUTH_SESSION_DAYS`、`HISPLATFORM_AUTH_COOKIE_SECURE`）。`users` 另保存 `email`、`oidc_subject`、MFA 字段与通知字段（见第 5.2 节）。
- 权限：除 `/api/health`、`/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`、`/api/health/detailed` 以及 `/api/auth/status`、`/api/auth/setup`、`/api/auth/login`、`/api/auth/logout`、`/api/auth/oidc/status`、`/api/auth/oidc/login`、`/api/auth/oidc/callback` 等公开/认证接口外，其余 `/api/*` 需要登录；写操作（非 GET/HEAD/OPTIONS）由后端校验角色，`viewer` 只读；用户管理接口 `/api/users`、模型包导入/doctor、共享 Orca 接口/代理仅管理员。测试可用 `HISPLATFORM_AUTH_DISABLED=1` 绕过认证（仅测试环境）。
- **MFA（TOTP + 恢复码）**：`users.mfa_enabled` 为真时登录需 `mfa_code` 或 `recovery_code`，未提供返回 401 且响应头 `X-MFA-Required: 1`。`POST /api/auth/mfa/setup` 生成 TOTP 密钥与 `otpauth://` URL（issuer 由 `HISPLATFORM_MFA_ISSUER` 配置，默认 `HISplatform`）；`POST /api/auth/mfa/enable` 校验 6 位验证码后生成 8 个一次性恢复码，数据库仅保存 SHA-256 哈希列表，并撤销该用户其他会话（保留当前会话）；`POST /api/auth/mfa/disable` 需密码并校验验证码或恢复码，成功/失败相应处理并撤销其他会话（保留当前会话）。修改密码（`PATCH /api/auth/me`）与管理员重置密码（`PATCH /api/users/{id}`）同样撤销该用户其他会话（管理员重置自己的密码时保留当前会话）。`mfa_secret_encrypted` 使用与个人 API Key 相同的 Fernet 加密辅助函数，密钥来自 `HISPLATFORM_AGENT_SECRET_KEY`（Settings/`.env` 或进程环境变量）或 `var/agent-llm.key`；密钥丢失时需用恢复码或管理员重置。TOTP 按 RFC 6238（HMAC-SHA1、6 位、30 秒周期，允许前后各 1 个时间窗）。
- **OIDC 单点登录**：由 `HISPLATFORM_OIDC_ENABLED`（默认 `false`）、`HISPLATFORM_OIDC_ISSUER`、`HISPLATFORM_OIDC_CLIENT_ID`、`HISPLATFORM_OIDC_CLIENT_SECRET`、`HISPLATFORM_OIDC_REDIRECT_URI` 等配置启用；`HISPLATFORM_OIDC_PROVIDER_NAME` 默认 `SSO`，`HISPLATFORM_OIDC_SCOPES` 默认 `openid profile email`。`GET /api/auth/oidc/login` 从 issuer 的 `.well-known/openid-configuration` 发现端点，使用 PKCE、state 与 nonce（密封在 HttpOnly state Cookie 中，路径 `/api/auth/oidc`、有效期 600 秒），跳转到提供方授权页；回调固定为 `https://<domain>/api/auth/oidc/callback`（需与提供方登记的 redirect URI 及 `HISPLATFORM_OIDC_REDIRECT_URI` 完全一致，部署在可信反向代理后还需正确配置 `HISPLATFORM_TRUSTED_PROXIES` 与 `HISPLATFORM_AUTH_COOKIE_SECURE`）。回调校验 state、用授权码换 token、验证 ID Token（JWKS 签名、iss/aud/exp/nonce，支持 RS256/384/512 与 ES256/384）。账号解析安全规则：已绑定 `oidc_subject` 优先且始终复用；仅当 `email_verified is True` 时才按邮箱匹配/绑定已有账号并存储邮箱（未验证邮箱不写入、不用于匹配），禁止按 username/preferred_username 自动绑定已有账号（用户名冲突时创建带唯一后缀的新账号）；按 `HISPLATFORM_OIDC_AUTO_CREATE_USERS=true` 自动创建（默认角色 `HISPLATFORM_OIDC_DEFAULT_ROLE=researcher`，`groups` 命中 `HISPLATFORM_OIDC_ADMIN_GROUP` 时映射 admin），成功创建本地会话并跳转首页，失败跳转 `/?oidc_error=...`。
- **个人 API Token**：`api_tokens` 表按用户保存多枚 Token；明文格式为 `hsi_pat_<随机串>`，只在创建响应中返回一次，数据库只保存 SHA-256 摘要 `token_hash` 与展示前缀 `token_prefix`。请求可用 `Authorization: Bearer <token>`（或 Cookie 会话）认证，作为当前用户参与角色权限校验（viewer 仍只读）；Token 有过期时间（创建可选 1–3650 天）、撤销时间（删除接口设置 `revoked_at`）与 `last_used_at`（60 秒节流更新），已过期、已撤销或用户停用即拒绝。`scopes` 字段已存在（无需新迁移），仅允许 `read`/`write`/`agent`，创建时接受列表或逗号字符串并校验规范化（空/非法 400，默认 `read,write`）；前端创建面板提供「外部 Agent 接入」`read,write,agent` 与「只读查询」`read` 预设。执行规则：`require_user` 对 GET/HEAD/OPTIONS 要求 `read`、其它方法要求 `write`（`/api/mcp` 例外，由工具级 scope/角色处理）；`require_agent_scope` 要求真实用户账号 ID 与 `agent` scope，`/api/mcp`、`/api/agent/gateway/v1/*`、`/api/agent/external/config` 使用该依赖（网关与外部配置再要求编辑者）；旧的 `read,write` Token 仍可用于普通 API 与 SDK/CLI，但调用 MCP/网关会返回 403。
- 登录限流：`services/auth.py` 的内存滑动窗口限流器维护 `(IP, 用户名)`、全局用户名、全局 IP 三个桶，默认 15 分钟内分别失败 5 / 5 / 20 次后锁定 15 分钟（`HISPLATFORM_LOGIN_MAX_FAILURES` / `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` / `HISPLATFORM_LOGIN_IP_MAX_FAILURES` / `HISPLATFORM_LOGIN_FAILURE_WINDOW_MINUTES` / `HISPLATFORM_LOGIN_LOCKOUT_MINUTES`）；超限时 `/api/auth/login` 返回 HTTP 429 和 `Retry-After` 秒数；成功登录清除 `(IP, 用户名)` 与用户名计数（保留 IP 桶）。清理只淘汰真正过期条目，不淘汰活跃失败/锁定条目；登录请求用户名/密码有长度上限；Uvicorn 启动带 `--no-proxy-headers` 防止本地 X-Forwarded-For 改写客户端 IP。限流状态在 API 进程内存中，重启会清空，不跨进程共享。
- 密码提示：`/api/auth/status` 返回 `password_hint`（“密码至少 8 位，建议 12 位以上并混合大小写字母、数字和符号”）；前端登录、创建管理员、我的账号和用户管理页面展示该提示。
- 会话活跃时间：`current_user()` 更新 `user_sessions.last_seen_at`，但按 `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS`（默认 300 秒）节流，并在端点执行前提交，避免长时间持有 SQLite 写锁。
- 配额查询：`GET /api/auth/quota` 需要登录，返回当前用户存储用量/配额/剩余/分类明细；管理员可通过 `user_id` 查询其他用户（不存在的用户返回 404）。配额检查与统计语义见 3.10。
- 审计：`api/audit.py` 通过中间件记录登录、退出、GET 数据读取和写操作；同一用户对同一路径/查询的 GET 在 5 分钟内合并；登录失败与限流拦截分别记录为 `login_failed` / `login_blocked`。审计详情中的 query 经 `redact_query()` 脱敏（token/access_token/api_key/apikey/key/password/passwd/secret/authorization 及含 secret/password/token/api_key 的键替换为 `***`），总数用 SQL `count()`；`/api/client-errors` 不在通用审计中间件中重复记录，而由接口自身写入 `kind=client_error` 审计（见 3.11）；`/api/health/detailed` 也不进审计。

### 3.10 安全响应头、可信代理、限流与配额

- **安全响应头**（`HISPLATFORM_SECURITY_HEADERS_ENABLED`，默认开启）：`X-Content-Type-Options: nosniff`、`X-Frame-Options: SAMEORIGIN`、`Referrer-Policy: strict-origin-when-cross-origin`、`Permissions-Policy: camera=(), microphone=(), geolocation=()`、`Cross-Origin-Opener-Policy: same-origin`，以及默认 CSP（`default-src 'self'` 等，可通过 `HISPLATFORM_CONTENT_SECURITY_POLICY` 覆盖）。`/orca` 与 `/orca/*` 路径自动跳过 CSP，避免破坏 Orca 内嵌客户端；HSTS（`max-age=31536000; includeSubDomains`）在请求 scheme 为 https 或 `X-Forwarded-Proto: https` 且 `HISPLATFORM_HSTS_ENABLED=true` 时下发。安全头由 ASGI send 包装器写入，不破坏 SSE。
- **CORS**：`HISPLATFORM_CORS_ORIGINS` 默认空数组，同源部署与 Vite 开发代理不需要 CORS；仅在显式配置 JSON 数组时开启（并启用 credentials），不要使用通配符。
- **可信代理**：`HISPLATFORM_TRUSTED_PROXIES` 为逗号分隔 IP/CIDR。`resolve_client_ip()` 仅在直连 peer 命中列表时信任转发头，按 `X-Forwarded-For` 从右向左跳过可信代理并取第一个非可信合法 IP（客户端伪造最左侧条目不会生效），否则回退 `X-Real-IP` 或直连地址；`X-Forwarded-Proto` 也只在可信 peer 下采信；解析结果写回 ASGI `scope["client"]`，因此限流、审计、客户端错误上报都看到真实客户端 IP。同机 nginx 部署应设为 `127.0.0.1`；uvicorn/systemd 使用 `--no-proxy-headers`，避免 uvicorn 在应用层之前自行改写。无效配置项会记录 warning 并忽略。
- **通用 API 限流**（`HISPLATFORM_RATE_LIMIT_ENABLED`，默认开启）：纯 ASGI `RateLimitMiddleware`，滑窗 60 秒、线程安全内存实现。桶：`general`（所有未豁免 `/api/*`，默认 600/min）、`heavy`（非 GET/HEAD/OPTIONS，默认 60/min）、`upload`（路径包含 `/upload`、`/upload-archive`、`/import-package`、`/import-bundle`、`/import-local`、`datasets/ingest`，默认 30/min）。同一请求可同时计入多个桶，任一超限返回 429 + `Retry-After` + `X-RateLimit-Limit/Remaining/Reset`。身份使用经可信代理解析后的客户端 IP（不信任未校验的 cookie/Bearer 字符串，防止随机 token 绕过）；容量满时淘汰最早键而不是 fail-open。`/api/health`、`/api/health/live`、`/api/health/ready`、`/api/auth/status`、`/api/auth/login`、`/api/auth/setup`、`/api/auth/logout` 与非 `/api` 路径（含 `/livez`、`/readyz`、`/metrics` 和静态资源）不消耗额度；`/api/health/detailed` 保留限流；SSE 按单请求计数。限流内部异常放行请求；限流状态在进程内存中，重启清空。
- **用户存储配额**（`HISPLATFORM_USER_STORAGE_QUOTA_GB`，0 不限）：`services/quotas.py` 按 owner 汇总 FileRecord 大小并全局去重（优先级 数据集文件/split → run 产物/checkpoint → 论文 PDF）：`Dataset.owner_id` 关联的 `DatasetFile.file_id`/`Split.file_id`、`Run.owner_id` 关联的 `Artifact.file_id`/`Checkpoint.file_id`、`Paper.owner_id` 关联的 `Paper.file_id`。在数据集上传/源目录入库、论文上传/压缩包/本地导入、模型包导入入口检查，超限返回 413 并附带已用/配额/本次需要信息；存储与活动 run 并发检查在进程内共享互斥锁，降低同进程并发竞态（多节点仍为每节点状态）。模型包解压到 `var/model_packages/` 不登记 FileRecord，因此只在入口做检查、暂不计入已用统计；无 owner 的历史共享数据不计入个人配额。`GET /api/auth/quota` 返回总用量、datasets/runs/papers/other 明细、quota/remaining/unlimited。
- **每用户活动实验并发**（`HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`，0 不限）：统计该 owner 的 `queued`/`starting`/`running`/`cancelling` run 数；批量创建（additional=seed 数）、retry、创建推理 run 前检查，超限返回 429。与全局 `HISPLATFORM_MAX_CONCURRENT_RUNS` 同时生效。
- **安全姿态**：`GET /api/system` 的 `security` 段返回 `api_host`、`auth_disabled`、`cookie_secure`、`security_headers_enabled`、`csp_enabled`、`hsts_enabled`、`trusted_proxies_configured`、`metrics_enabled`、`metrics_token_configured`、`rate_limit_enabled` 与 `warnings`；warnings 提示认证禁用、Cookie 未 Secure、监听 `0.0.0.0`/`::`、未配置 metrics token/可信代理、关闭限流或安全头、显式使用 `HISPLATFORM_MODEL_RUNTIME=host` 等风险（默认运行时为 `docker`）。

### 3.11 可观测性、健康检查与告警

- **请求 ID**：`X-Request-ID` 若客户端提供且满足 `[A-Za-z0-9._-]{1,64}` 则透传，否则生成 uuid4 hex；写入响应头与 contextvar，`/api/health`、`/api/health/live`、`/api/health/ready`、`/api/health/detailed`、`/api/client-errors` 响应 JSON 中返回 `request_id`；访问日志/JSON 日志/未捕获异常日志携带同一 request_id。
- **日志**：`configure_logging()` 在 `HISPLATFORM_LOG_JSON=true` 时为 `hsi_platform` 输出单行 JSON（timestamp/level/logger/message/request_id，可附加 fields/exception），并避免 root handler 重复输出；默认文本格式。访问日志由 `HISPLATFORM_ACCESS_LOG_ENABLED`（默认开启）控制，记录 method/path/status/duration/client_ip/request_id，**不记录 query string**（避免 token/搜索词泄漏）；`/api/health` 等探针请求也会产生访问日志。
- **Prometheus `/metrics`**：`HISPLATFORM_METRICS_ENABLED`（默认开启；关闭返回 404）；`HISPLATFORM_METRICS_TOKEN` 为空时仅允许回环来源（否则 403），非空时只接受 `Authorization: Bearer <token>`（否则 401，使用常量时间比较；不接受 `?token=`，避免令牌进入日志）；nginx 模板已将 `/metrics` 限制为 127.0.0.1/::1。路径指标只保留已知 `/api/<root>` 前缀，未知路径折叠为 `/api/:other` 并设上限；指标不依赖 `prometheus_client`，包含 `hsi_http_requests_total`、`hsi_http_request_duration_seconds_{sum,count}`（路径数字/UUID/长十六进制段归一化为 `:id`）、`hsi_uptime_seconds`、`hsi_process_resident_memory_bytes`、`hsi_db_available`、`hsi_db_runs{status}`、`hsi_storage_objects`、`hsi_storage_bytes`、`hsi_disk_free_bytes`、`hsi_disk_used_percent`、`hsi_disk_level{level}`、`hsi_object_store_ready`、`hsi_queue_running`、`hsi_queue_queued`；依赖失败时降级返回可用部分。
- **存活/就绪探针**：`GET /api/health/live`、`GET /livez` 进程存活即 200（`status=alive`）；`GET /api/health/ready`、`GET /readyz` 执行数据库 `SELECT 1` 与对象存储 `health().ready`，全部就绪返回 200（`status=ready`），否则返回 503（`status=not_ready`，`checks.database/object_store` 标记失败项），不泄露异常详情/连接串/密钥。两者 `include_in_schema=False`，不进入 OpenAPI、不消耗通用 API 限流；`GET /api/health` 保持兼容轻量存活。
- **详细健康**：`GET /api/health/detailed` 无需登录、始终 200，JSON 中 `ok` 表示整体状态并带 `status`（`ok`/`degraded`；DB 可用、对象存储 ready、磁盘非 critical、调度器正常时为 `ok`）；`checks` 含 database/object_store/scheduler（running/running_runs/queued_runs）/disk（level/percent_used/free_bytes/阈值）。
- **告警 Webhook**：`services/observability.py:AlertWorker` 运行在当前持有 `var/worker.lock` 的调度器进程内（默认 API 内嵌，或独立 Worker），启动后立即检查一次，之后每 `HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS`（默认 60 秒）检查；告警项为磁盘（warning/critical/检查失败）、对象存储未就绪、数据库连接失败。未设置 `HISPLATFORM_ALERT_WEBHOOK_URL` 时仅写 warning 日志；设置后对每个告警 POST JSON（type/level/title/message/timestamp/details，5 秒超时，非 2xx 或网络异常只记日志不重试），按 `type:level` 在 `HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS`（默认 300 秒）内节流。
- **客户端错误上报**：`POST /api/client-errors` 允许未登录访问，计入 general 限流桶；请求体 `message`（≤2000）、`stack`/`component_stack`（≤8000）、`url`（≤500）、`user_agent`（≤512），服务端按字段截断并保证审计 detail JSON ≤4000 字符，并对每 IP 单独限制 20 次/分钟；写入 `audit_events`，`kind=client_error`、`message=client_error`、`entity_type=client`，不经过通用审计中间件重复记录。前端 `ErrorBoundary` 捕获渲染异常，`installGlobalErrorReporting()` 监听 `error`/`unhandledrejection`，10 秒内相同签名（message+url+stack 前缀）去重、每页最多 20 条，忽略自动化浏览器与 ResizeObserver 已知噪声，发送失败静默处理。

### 3.12 个人 API、用量账本、平台原生智能体与流程智能体

- **配置表与密钥**：`user_llm_configs`（每用户 1 行）保存 provider/base_url/model/api_key_encrypted/api_key_last4/api_key_set_at/输入输出参考价/currency/monthly_budget/enabled。API Key 使用 `cryptography.fernet` 加密：`HISPLATFORM_AGENT_SECRET_KEY` 先取进程环境变量，其次 pydantic Settings（`.env`/EnvironmentFile，直接 uvicorn 也生效；环境变量优先），做 SHA-256 后 base64url 派生 Fernet key；均未设置时读取或生成 `var/agent-llm.key`（创建 `0600`，读取时尝试收紧权限）。接口响应只返回 `has_api_key` 与 `****abcd` 掩码，永不返回明文或密文；更新配置时同服务商且 Base URL 不变时 `api_key` 留空保留旧密文；切换服务商或 Base URL 必须重新填写 Key（防止旧 Key 被发送给新地址）；Base URL 默认拒绝 loopback/私网/链路本地/保留地址（防 SSRF，`HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` 白名单可放行本地网关）且拒绝 query/fragment；删除配置清除密钥但保留历史用量账本。密钥丢失/更换会导致旧密文解密失败（`API Key 解密失败，请重新保存配置`），MFA TOTP 密钥也使用同一 Fernet 密钥，因此需单独备份环境变量或 key 文件。
- **服务商与计价**：预设支持 deepseek、openai、anthropic、google、moonshot、qwen、zhipu、custom（OpenAI 兼容）；API 风格支持 OpenAI 兼容 `/chat/completions`、Anthropic `/v1/messages`（`x-api-key` + `anthropic-version`）、Google `:generateContent`（`?key=`）。参考价单位为每百万 token，优先使用用户配置价（输入或输出任一 >0 即视为已配置），否则匹配服务商预设（模型名精确/前缀/后缀），都未知则价格为 0 并在 meta 标记 `pricing_known=false`。Base URL 校验 http/https、长度与无内嵌凭据；模型/币种/预算/价格均有校验。
- **调用与账本**：`llm_client.chat_completion()` 校验 Base URL 安全策略并检查用户配置/启用/密钥/月度预算（按 UTC 自然月与配置币种汇总 `agent_usage_events.total_cost`；`_reserve_budget_atomic()` 在同一 `_budget_lock` 内完成“检查已用+预留+本次预估上限”与预留写入，平台聊天/工作流与外部 Agent 网关 `reserve_gateway_budget()` 共用该逻辑，避免并发超卖；不足抛 `LLMBudgetExceeded`，API 映射 402）；所有成功/失败路径都在 `finally` 释放预算预留（即使记账本身失败也不泄漏预留）；`_prepare_gateway`/客户端创建异常也会释放预留。发送请求并解析内容与 token 用量，缺失 token 时按字符数/4 估算并在 meta 标记 `usage_estimated=true`；每次成功或失败都独立 `commit` 一条 `agent_usage_events`（provider/model/operation/tokens/input_cost/output_cost/total_cost/currency/价格快照/status/error/request_id/meta），即使工作流后续回滚也保留扣费记录。错误文本会脱敏 API Key 与 query 中的 key；上游 HTTP >=400、非 JSON 或网络异常映射为 `LLMUpstreamError`（502），配置缺失/停用/解密失败映射 400，目标不存在映射 404。外部 Agent 模型网关（3.19）复用同一配置、密钥解密、计价与预算预留机制，`operation` 为 `gateway.chat`/`gateway.chat.stream`。
- **接口**：`GET/PUT/DELETE /api/agent/llm/config`、`POST /api/agent/llm/config/test`（用已保存配置发最小请求，operation=`config:test`，计入账本）、`GET /api/agent/llm/usage?month=YYYY-MM&limit=&offset=`（个人汇总/预算/明细）、`GET /api/agent/llm/billing?month=`（仅管理员，全用户汇总与总计，按币种分列）。认证禁用（user_id 为 None）返回 400，viewer 无权限，配置/用量仅本人。
- **平台原生智能体聊天与工具循环**：`services/agent/personal_agent.py` 通过 `/api/agent/chat/sessions`（列/建/删）、`/api/agent/chat/sessions/{id}/messages`（查/发）提供按用户隔离的对话，消息与操作/用量快照写入 `agent_chat_sessions`/`agent_chat_messages`。模型按 JSON-Action 协议逐步返回 `list_files`/`read_file`/`write_file`/`run_cli`/`finish`；聊天只读且不写文件；后台自动任务允许写白名单目录（`adapters/`、`vendor/models/`、`var/model_packages/`、任务目录）并受仓库内相对路径、敏感文件（`.git`、`.env*`、`*.db*`、`.key/.pem/.p12/.pfx/.jks/.kdbx/.env`、`secret`/`credential`/`.ssh`/`.aws`/`.kube` 等）、符号链接逃逸校验；`var/` 除 `var/model_packages` 与 `var/work/agent/tasks/<id>` 外整体拒绝访问。`run_cli` 以无 shell 子进程运行 `python -m hsi_platform.cli`，默认 120 秒超时、输出截断：聊天/默认只读白名单为 `overview`/`health`、`models list|analyze`、`datasets list|compatibility`、`papers missing|context`；后台任务按 `task_kind` 额外允许受控写入子命令（`literature`: `papers enrich|apply` 且 `--fields` 仅内联 JSON；`model_import`/`dataset_script`: `models doctor --slug`；`dataset_bridge`: `datasets bridge` 校验 ID/slug）。每次工具循环调用都记入用户账本；后台任务创建者启用个人 LLM 配置时走该配置，否则回退 ZCode（净化环境变量）；`retry_agent_task` 仅任务创建者或管理员。
- **流程工作流**：`POST /api/agent/workflows/paper/{id}?apply=true|false`、`/dataset/{id}`、`/model/{id}`、`/run/{id}`。每次调用创建 `AgentTask`（kind 分别 `llm_paper`/`llm_dataset`/`llm_model`/`llm_run`，status=running，成功后 succeeded 并写入 result_json/usage/provider/model/usage_event_id/latency_ms，失败置 failed 并记录 error），再调用 `chat_completion`，结果解析为 JSON（解析失败保留原文摘要并标记 `parse_error`）。论文工作流只补空白的 authors/venue/year/doi/abstract，并最多添加 5 个不重复的 suggested_tags；**不覆盖已有字段，不修改 status/title/notes/url**；`apply=false` 时只返回建议不写回。数据集/模型/实验工作流返回诊断/分析 JSON，不修改业务实体。前端在论文/数据集/模型/实验详情页分别提供「AI 校对/补全」「AI 诊断」「AI 诊断」「AI 分析」按钮与结果弹窗，错误提示会引导去「智能体 → 个人 API 与走账」配置或调整预算。
- **与 Orca/外部 Agent 的边界**：个人 API 和账本用于平台原生智能体对话、其后台任务（个人 API 路径）、平台流程智能体、`/api/agent/llm/*` 与外部 Agent 个人模型网关；Orca 内嵌客户端仍通过服务器上的共享 Orca 运行时提供完整会话/工具/终端能力（仅管理员可见/可用），Orca 对话使用 Orca 自身配置的模型，不读取个人 API，也不计入个人账本（Orca 运行时账号不由平台计费）；后台任务无可用个人 API 时回退 ZCode 执行。用户在自己电脑上安装的 Agent 使用个人 API Token 调用 MCP/网关，由平台按该 Token 所属用户鉴权与记账；不要将三者混同为同一套模型配置或账本。

### 3.13 备份、恢复与一致性巡检

- 备份：`scripts/backup.sh` 默认输出到 `<HISPLATFORM_BACKUP_BASE 或 var/backups>/<UTC时间戳>/`，包含 `hsi.db`（优先 `sqlite3 .backup`，失败回退 Python `sqlite3.backup`，并执行 `PRAGMA integrity_check`）、`objects/`（`scripts/backup_objects.py` 通过 `ObjectStore.list_keys()`/`object_size()`/`download_to()` 流式备份，本地与 MinIO 均可，并以 `objects_index.json` 记录逐对象 SHA-256 供增量校验）和 `manifest.json`（数据库大小/SHA-256、对象数/字节数、对象索引哈希、后端名称）。写 manifest 前会把备份库 `files.object_key` 集合与对象备份索引交叉校验：数据库引用了缺失对象时脚本以非 0 退出且不生成 manifest。启用对象存储加密时 `download_to()` 返回解密后的明文，因此 `objects/` 归档是明文（除非备份目标卷/磁盘本身加密）；`files` 与索引中的大小/SHA-256 也是明文逻辑值。`--keep N` / `HISPLATFORM_BACKUP_KEEP` 在成功后仅清理基准目录中严格匹配 `YYYYMMDDTHHMMSSZ` 的旧时间戳目录（跳过 `pre-restore-*`、手动目录、当前写入目标以及可能包含数据库/对象目录的候选；`N<=0` 禁用清理）；脚本拒绝 `--dest` 与数据库/对象目录重叠的危险路径，使用 `umask 077` 收紧权限；不含 `.env`、凭据、`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key` 或 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key`（两类密钥需单独备份）；配置为 MinIO 但回退 `local-fallback` 时拒绝继续。
- 恢复：`scripts/restore.sh <backup_dir> [--yes] [--force]` 在检测到 API 进程/PID、`uvicorn hsi_platform.main:app` 或 `python -m hsi_platform.worker` 进程、被持有的 Worker 文件锁（`var/worker.lock`，可用 `HISPLATFORM_WORKER_LOCK` 覆盖）、存活的 Worker PID 文件（`var/worker.pid`，可用 `HISPLATFORM_WORKER_PID_FILE` 覆盖）、活动 run（`queued`/`starting`/`running`/`cancelling`）或 `hsi-run*` tmux 会话时拒绝恢复（`--yes` 也不跳过）。恢复前校验 manifest、数据库 `integrity_check`/SHA-256、对象索引与对象数量/总字节；**在修改数据库前先快照当前对象**（本地硬链接/回退完整复制，MinIO 用 `backup_objects.py`），快照失败立即中止且不改库。数据库先复制到同目录临时文件并再次校验，再把当前库及 `-wal`/`-shm` 移入 `var/backups/pre-restore-<UTC时间戳>/` 回滚目录并原子替换。本地对象恢复到同级 `.objects.restore.*` 暂存目录（保留跳过逻辑），校验数量/大小/总字节后再原子切换（旧目录先移入 `pre-restore/objects-live-before-swap`），失败时现有对象不变并回滚数据库；MinIO 直接写入当前 bucket 并校验，失败时用 `<pre>/objects` 快照 `--force` 尽力回滚对象并回滚数据库（可能残留期间新写入的孤儿对象，但不破坏旧数据库一致性）。对象恢复通过当前 `ObjectStore` 写入（启用加密时对备份明文重新加密，支持 `--force` 按索引 SHA-256 校验重写）。若绕过脚本直接复用/读取已有加密对象而密钥缺失或不匹配，会因 `StorageDecryptError` 无法解密；历史明文对象仍可兼容读取。详细命令与 Cron 示例见 [docs/backup-restore.md](backup-restore.md)。
- 一致性巡检：`services/maintenance.py` + `scripts/check_consistency.py [--json] [--fix]` 检查缺失对象、孤儿对象（依赖 `list_keys()`）、未被引用的 FileRecord（引用表与 `services/files.py:cleanup_orphan_files` 保持一致：`Artifact`、`Checkpoint`、`DatasetFile`、`Paper`、`Split`）、以及 SQLite 中不属于 `Base.metadata` 的多余表（忽略 `alembic_version`、`sqlite_sequence`）。退出码 0 表示一致，1 表示发现问题或修复后仍有遗留，2 表示参数/环境/数据库错误。
- `--fix` 只删除“未被任何引用表引用且对象确实缺失”的 FileRecord：先 dry-run 打印候选 id 再删除；绝不删除对象文件、孤儿对象或多余表。删除数据集（硬删除）时 `api/datasets.py` 会在级联 flush 后调用 `cleanup_orphan_files` 清理关联的 FileRecord；`run_deletion.py` 也有同样清理。旧本地库中可能仍存在历史遗留空表（如 `agent_sessions`/`agent_messages`）、未引用且对象缺失的 FileRecord 或孤儿对象；这些不会被自动清除，巡检会报告，需人工确认或从备份恢复。

### 3.14 部署与目录整理

- `deploy/` 统一存放 Linux 部署资产：`deploy/systemd/hisplatform.service.in`（非 root 运行、`Restart=always`、`UMask=0077`、追加 `var/logs/api.log`、`NoNewPrivileges`/`ProtectSystem=full`/`ReadWritePaths=var data` 等加固；不使用 `PrivateTmp` 以保留共享 `/tmp` 给 tmux）、`hisplatform-worker.service.in`（独立 Worker，`ExecStart=@PYTHON@ -m hsi_platform.worker`、`UMask=0077`、追加 `var/logs/worker.log`、同样加固）、`hisplatform.service.d-worker.conf.in`（drop-in，把 API 的 `HISPLATFORM_EMBEDDED_SCHEDULER` 设为 `false` 并设 `UMask=0077`）、`hisplatform-backup.service.in`（oneshot，`UMask=0077`，执行 `scripts/backup.sh --keep N` 并传入 `HISPLATFORM_BACKUP_BASE`）、`hisplatform-backup.timer.in`（每日 03:30、`Persistent=true`、随机延迟 15 分钟）、`deploy/nginx/hisplatform.conf.in`（单机 80→443、TLS 1.2/1.3、`client_max_body_size 6g`、关闭请求/响应缓冲、SSE/WebSocket 升级头、`/metrics` 仅允许本机）、`deploy/nginx/hisplatform-lb.conf.in`（多 API 节点 LB 示例，`ip_hash` 粘滞、转发头与失败重试）、`deploy/logrotate/hisplatform.in`（`var/logs/*.log` size 20M rotate 14 copytruncate）。
- `deploy/install-systemd.sh` 渲染 `@ROOT@`/`@USER@`/`@PYTHON@`/`@HOST@`/`@PORT@`/`@SERVER_NAME@`/`@SSL_CERT@`/`@SSL_KEY@`/`@BACKUP_BASE@`/`@BACKUP_KEEP@` 占位符，支持 `--dry-run`、`--with-nginx`、`--with-worker`、`--server-name`、`--ssl-cert/--ssl-key`、`--python`、`--backup-base/--backup-keep`、`--user/--group`、`--no-start`、`--root`；`--with-worker` 额外安装 `hisplatform-worker.service` 与 `/etc/systemd/system/hisplatform.service.d/worker.conf` 并默认启动 Worker（按 drop-in 关闭 API 内置调度器）；安装时还会把仓库 `var`/`var/logs`/`var/backups`/`var/objects`/`var/work`/`var/cache`/`data` 收紧为运行用户 `700`，把 `.env`、`var/*.db*`、`var/*.key`、`var/logs/*.log` 收紧为 `600`，`var/backups` 递归去除组/其他权限；安装 nginx 配置前备份旧文件，`nginx -t` 失败时还原或删除新配置并以非 0 退出；会 `daemon-reload`、enable 服务与 timer 并默认启动/重启（`--no-start` 可跳过）。
- 目录调整：`docker/model-runner/` 已迁移到 `deploy/docker/model-runner/`，`scripts/build_model_image.sh` 与 Dependabot docker 配置引用新路径；`scripts/start.sh` 日志由覆盖改为追加以配合 logrotate；新增 `scripts/README.md`、`deploy/README.md`、`docs/deployment.md`、`docs/scaling.md`。详细操作步骤、TLS/防火墙/监控/升级/故障排查见 `docs/deployment.md`，备份恢复与密钥备份注意事项见 `docs/backup-restore.md`，多节点/Worker 扩展见 `docs/scaling.md`。

### 3.15 通知服务

- `services/notifications.py` 在 runner 将 run 置为终态 `completed`、`failed` 或 `cancelled` 后触发；每次发送在独立 daemon 线程中执行，查询 run 与 owner 的 `notify_webhook_url`、`notify_email`、`notify_on_success`、`notify_on_failure`，未配置任何通道或对应开关关闭时跳过。Webhook URL 通过 `validate_webhook_url()` 校验：仅 http/https、≤512 字符、无空白/控制字符/内嵌凭据，解析 DNS 后拒绝指向 loopback/private/link-local/reserved/multicast/unspecified/非 global 地址的主机；可通过 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR 逗号白名单）显式放行内部通知地址；发送时 `httpx.post(..., follow_redirects=False)` 禁用重定向。账号通知设置（`PUT /api/auth/notifications`）复用同一校验，非法 URL 返回 400。
- Webhook 以 JSON POST 发送 `event`（`run_completed`/`run_failed`/`run_cancelled`）、`run_id`、`run_name`、`status`、`model`、`dataset`、`metrics`（OA/AA/Kappa 摘要）、`error`、`created_at`；2xx 视为成功。SMTP 邮件仅在用户配置邮箱且平台设置 `HISPLATFORM_SMTP_HOST`、`HISPLATFORM_SMTP_FROM` 时发送；`HISPLATFORM_SMTP_PORT` 默认 587，`HISPLATFORM_SMTP_STARTTLS=true` 时启用 STARTTLS，`HISPLATFORM_SMTP_USERNAME` 非空时用 `HISPLATFORM_SMTP_PASSWORD` 登录；SMTP 密码等凭据不写入日志。`HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` 默认 8 秒。
- 通知失败只记录 warning（脱敏，不打印 webhook 查询串/SMTP 密码），不影响 runner 的 run 状态；无持久化重试队列。通知设置接口为 `GET/PUT /api/auth/notifications`。

### 3.16 基准矩阵、参数扫描与实验包

- **基准矩阵/排行榜**：`services/benchmarks.py` 从 `completed` 的训练 run 聚合单元，选取与 run 详情一致的 test（无 test 则 val）指标行（按 `best_epoch` 或最后一行），聚合键为 `(model, dataset, dataset_version, split_fingerprint, split_method, val_is_train)`，即按「模型 + 数据集版本 + split 指纹 + 协议」分组（`protocol = "{split_method}|val_is_train={0|1}"`）；排除带 `imported-bundle` 标签、runtime `source_bundle` 参数或 `metrics_source` 含 `imported` 的导入 run。每个 cell 暴露 `dataset_version_id`、`dataset_version`、`split_fingerprint`、`split_method`、`val_is_train`、`protocol` 及 `runs_count`、mean/std/min/max/best、best_run_id、mean_aa、mean_kappa、avg_duration_sec、last_run_at；rankings 按同一上下文（dataset/version/fingerprint/protocol）排名并给出 `protocols`/`mixed_protocols`，`datasets_count` 去重。支持 `model_family`、`source_type`、`dataset_slug`、`stage`、`since`、`until`、`min_runs`、`metric`（oa/aa/kappa）、`q` 以及 `dataset_version_id`、`split_fingerprint`、`split_method`、`protocol`、`val_is_train` 过滤；`GET /api/benchmarks`、`/api/benchmarks/leaderboard`、`/api/benchmarks/export`（csv/markdown/latex）。
- **参数扫描**：`POST /api/runs/sweep` 接收 `sweep` 参数到标量取值列表的映射，生成笛卡尔积组合（最多 200 组合 × seeds，总 run 不超过 400），可选 `split_id` 指定已有划分；未指定时自动创建默认 split（Botswana/KSC/PaviaU/WHU-Hi-LongKou 使用 reference，其他使用 ratio），创建 `RunGroup` 并批量入队所有 run；原生与外部模型参数均在服务端按 schema 校验。
- **实验包**：`services/repro.py` 导出 zip（`GET /api/runs/{id}/bundle`），包含 `manifest.json`、产物、checkpoint 与环境快照 `environment.json`（训练 run 在 `training/trainer.py` 中生成并作为 artifact 上传；导出时优先读取 artifact，缺失时回退工作目录或重新收集）；`POST /api/runs/import-bundle` 校验 zip 路径/大小/文件数/schema，创建已完成的导入 run（`imported-bundle` 标签，尽量按 slug/fingerprint 关联本地模型/数据集/划分并记录 warnings），把产物与 checkpoint 重新写入对象存储；核心逻辑位于 `write_run_bundle()` / `import_run_bundle()`。

### 3.17 可视化

- `services/visualization.py` + `api/visualization.py` 提供三类只读接口（需要登录）：`GET /api/runs/{run_id}/classification-map.tif` 从 `classification_labels.npy` 生成 GeoTIFF（按最大值选 uint8/uint16，TIFF description 写入 `class_names`/`class_values` JSON）；`GET /api/dataset-versions/{version_id}/pixel-spectrum?x=&y=` 读取 cube/GT 返回该像元各波段值、`class_id` 与是否截断（最多 2048 波段）；`GET /api/dataset-versions/{version_id}/split-map.png?split_id=` 从 split `.npz` 坐标生成 train/val/test 三色 PNG（unlabeled 灰、train 蓝、val 橙、test 绿，最长边超过 1200 时最近邻缩放）。
- 前端在实验详情提供分类图缩放/平移/叠加查看器与 GeoTIFF 导出，在数据集详情提供像元光谱曲线和 split 地图卡片；读取分类标签/数据集对象同样经过 `EncryptedObjectStore` 透明解密。

### 3.18 独立 Worker、API v1 与扩展部署

- **独立 Worker**：入口 `PYTHONPATH=backend python -m hsi_platform.worker`；启动时初始化 DB、配置日志、检查 `autopilot.enabled`，获取 `var/worker.lock`（`fcntl.flock` 非阻塞独占 + 写入 PID，权限 600）失败则以退出码 1 退出；成功后按需启动 `AgentTaskWorker`、`RunScheduler`、`RetentionWorker`、`AlertWorker`，收到 SIGTERM/SIGINT 停止并释放锁。它不启动 Orca Web 运行时，也不影响 API 的 HTTP 服务。
- **与 API 的互斥**：`HISPLATFORM_EMBEDDED_SCHEDULER=true`（默认）时 API 在 lifespan 中尝试获取同一把锁并运行上述后台组件；`false` 时 API 不启动它们。若 API 检测到锁被独立 Worker 持有，会记录 warning 并跳过内置调度器；反之 Worker 无法获取锁会直接退出。锁只对同一数据目录/同一主机上的进程有效，多主机部署必须由编排层保证只有一个 Worker（见 `docs/scaling.md`）。
- **systemd 集成**：`deploy/install-systemd.sh --with-worker` 安装 `hisplatform-worker.service` 与 `hisplatform.service.d/worker.conf` drop-in（`HISPLATFORM_EMBEDDED_SCHEDULER=false`、`UMask=0077`），Worker 日志追加到 `var/logs/worker.log`；单机默认仍使用 API 内置调度器；安装脚本收紧仓库运行时/密钥/日志/备份权限。
- **API v1 别名**：`main.py` 的 `ApiVersionAliasMiddleware` 将 HTTP 请求 `/api/v1` 或 `/api/v1/...` 透明重写到 `/api...`（同步改写 `raw_path`），并在响应缺少 `X-API-Version` 时补 `v1`；它是别名兼容层，不改变内部路由、审计/文档路径或认证规则；WebSocket 不经过该 HTTP 重写。
- **扩展模板**：`deploy/nginx/hisplatform-lb.conf.in` 提供多 API 节点 upstream 示例（`ip_hash` 以粘滞 Orca WebSocket），LB/编排器应使用 `/api/health/live`（或 `/livez`）与 `/api/health/ready`（或 `/readyz`，DB/对象存储异常返回 503）做存活/就绪检查；`docs/scaling.md` 说明 PostgreSQL 可选 extra（`pip install -e ".[postgres]"`，仪表盘活动日期查询已按 SQLite/PostgreSQL 方言适配，但仍需在 staging 验证迁移/事务）、共享对象存储、共享加密密钥、单 Worker、进程内限流/配额锁/预算预留与 Orca 粘滞边界。默认单机部署不启用这些扩展。

### 3.19 外部 Agent 接入（平台 MCP 与个人模型网关）

- **定位与边界**：用户在自己电脑或任意机器安装 Agent（Orca、Claude Code、Codex、OpenCode 等），通过 HTTPS 访问平台；服务器不为每个用户运行 Agent 运行时，也不绑定某个 Agent 产品。内嵌「Orca 智能体」页签仍是服务器上管理员维护的共享运行时（仅管理员可用；账号/模型/计费由 Orca 管理，不写入平台个人账本）；需要用户自带 Agent 与个人账本的场景使用「外部 Agent」。完整用户文档见 `docs/external-agent.md`。
- **Token scope 与权限**：`api_tokens.scopes` 仅允许 `read`/`write`/`agent`，创建时接受列表或逗号字符串并规范化持久化（默认 `read,write`，空/非法 400）；UI 提供「外部 Agent 接入」`read,write,agent` 与「只读查询」`read` 预设。`require_user` 对 GET/HEAD/OPTIONS 要求 `read`、其它方法要求 `write`（`/api/mcp` 单独处理）；`require_agent_scope` 要求真实账号 ID 与 `agent` scope；模型网关 `GET` 需要 `read` + `agent`、`POST` 需要 `write` + `agent`（Cookie 会话仅编辑者，`_external_agent_user` 拒绝 viewer）。旧 `read,write` Token 仍可访问普通 API/SDK，MCP 与网关需重新创建含 `agent` 的 Token。角色边界：admin 专属接口/工具（用户管理、设置、审计、全平台分账、模型包导入/doctor、全部 Orca 状态/配对/启停与代理工具）对非管理员返回 403；`retry_agent_task` 仅任务创建者或管理员；viewer 只能调用只读工具。
- **外部配置端点**：`GET /api/agent/external/config`（仅编辑者）返回 `configured`/`enabled`/`provider`/`provider_label`/`model`/`api_style`、`gateway.supported/reason/base_url_path/models_path/chat_completions_path`、`mcp.endpoint_path/transport/stdio_bridge`、`required_token_scopes`；不返回 API Key 或密文。前端 `ExternalAgentPanel` 据此展示 Token 要求、MCP HTTP/stdio 片段与网关环境变量，`frontend/lib/external-agent.ts` 提供纯函数生成配置与解析 scope。
- **MCP 服务端**：`POST /api/mcp`（`api/mcp.py`）为 Streamable HTTP JSON-RPC 2.0（不提供 GET SSE），支持协议 `2024-11-05`/`2025-03-26`/`2025-06-18`；方法包括 `initialize`、`notifications/*`（返回 202 空响应）、`ping`、`tools/list`、`tools/call` 与批量请求，未知工具/非法参数返回 JSON-RPC `-32602`。鉴权使用个人 API Token（需要 `agent` scope，且用户有真实账号 ID；浏览器 Cookie 会话也可访问，viewer 仅能调用只读工具）；写工具在转发后的 REST 接口按角色拒绝。当前提供 121 个语义化工具（输入 schema 由 OpenAPI 自动生成，覆盖平台/系统/设置/审计/用户、数据集/划分/可视化、模型/模型资产、实验/推理/实验包/分组/对比/基准、论文/知识/文件、个人 API/智能体/Orca 等全部业务域）以及 3 个通用工具：`list_platform_api_endpoints`（列出所有 `/api` 操作及对应工具/via/排除原因）、`describe_platform_api_operation`（解析参数与请求体 schema）、`platform_api_request`（以 Token 身份调用任意 `/api/**` REST，支持 query/JSON/form/multipart Base64 文件上传）。语义化工具与通用调用均通过 `httpx.ASGITransport` 在平台进程内向同一 FastAPI 应用转发到既有 REST 路径（携带原始 `Authorization`/`Cookie` 头），因此复用全部角色权限、存储/并发配额、通用限流与审计；不暴露数据库或服务器文件。成功结果返回 `content`（JSON 文本）与 `structuredContent`（对象或 `{"items":[...]}`）；目标接口 4xx/5xx 时返回 `isError: true` 及 HTTP 状态/去重后的错误详情。该端点不套用外层写权限中间件，由工具级路径自行校验；管理接口（用户管理/平台设置/审计/全平台分账）按用户角色鉴权。为保护内存与协议兼容，`/api/mcp`、SSE `/api/runs/{run_id}/events`、`/api/files/{file_id}` 与 `/download`、`/api/runs/{run_id}/bundle` 完整包、网关 `chat/completions`、OpenAPI 文档被列入传输排除（SDK/CLI/REST 仍可调用）；MCP 的 `download_run_bundle` 仅导出不含 checkpoint/artifacts 的轻量包、`download_file` 先校验元数据并限制单文件 ≤ 8 MB，二进制响应上限 8 MB，上传单文件 64 MB/单次 96 MB。
- **stdio 桥接**：`sdk/hsi_mcp.py` 仅使用 Python 标准库，按行读取 stdin 的 MCP JSON-RPC 并转发到 `POST {base}/api/mcp`（`Authorization: Bearer`），把响应写回 stdout；支持环境变量 `HISPLATFORM_BASE_URL`/`HSI_API_URL` 与 `HISPLATFORM_TOKEN`/`HSI_API_TOKEN`/`API_TOKEN`，以及 `--base-url`/`--token`/`--timeout` 参数；不打印 Token。HTTP 连接/鉴权错误转为 JSON-RPC error，通知类消息无响应时不输出。
- **个人模型网关**：`GET /api/agent/gateway/v1/models` 返回当前用户配置的模型列表（OpenAI `/v1/models` 兼容）；`POST /api/agent/gateway/v1/chat/completions` 接收 OpenAI Chat Completions 请求，使用该用户 `UserLLMConfig` 中保存并解密的上游 API Key 与 Base URL，`model` 强制替换为个人配置模型（保留 `requested_model` 到 meta），仅允许 `api_style=openai` 的服务商（deepseek/openai/qwen/moonshot/zhipu/custom），Anthropic/Google 返回 400 并提示改用直连账号+仅用 MCP；不提供 `/responses` 或 embeddings 端点。支持 `messages`、`tools`、`tool_choice`、`temperature`、`max_tokens`/`max_completion_tokens` 与 `stream=true`（SSE 原样透传 `data:` 事件）；预检/上游打开前错误返回 OpenAI 风格 `{"error":{"message","type","code"}}`（400 `invalid_request_error`、402 `insufficient_quota`、502 `upstream_error`），流式在开始传输前失败也返回 502。
- **网关账本、预算与流式清理**：调用前用与平台原生智能体相同的保守预估 + 并发预留检查月度预算（`reserve_gateway_budget` 与 `chat_completion` 共用 `_budget_lock` 内原子检查+预留，不足 402；所有成功/失败/异常路径在 `finally` 释放预留，即使账本写入失败也不泄漏）；非流式解析上游 `usage`，缺失按字符数估算并在 meta 标记 `usage_estimated`；流式由 `GatewayStream` 统计 SSE 内容/usage，并在结束、异常或客户端断流时通过 `BackgroundTasks`/`close()` 保证只记录一次账本并释放预算。每次成功/失败写入 `agent_usage_events`（`gateway.chat` 或 `gateway.chat.stream`，含 provider/model/tokens/费用/币种/价格快照/status/error/request_id/meta，其中 meta 记 `requested_model`/`usage_estimated`/`latency_ms`），错误文本与日志脱敏 API Key。若 Agent 直接使用自己的模型账号（不指向平台网关），费用发生在用户服务商侧，平台账本不记录该模型 token，只记录 MCP 工具调用与审计。
- **数据模型**：`api_tokens.scopes` 与 `agent_usage_events` 均为既有字段/表，外部 Agent 接入与平台完备性修复均未新增迁移或表（仍迁移 `0001`–`0005`、47 张 ORM 业务表，SQLite 含 `alembic_version` 共 48 张）。MCP 大文件/SSE 传输边界保持不变（`/api/files` 流、SSE events、完整大 bundle 仍走 SDK/CLI/REST）。

## 4. 数据流

### 4.1 数据集入库

入口：

- 页面“数据集 → 从源目录入库”调用 `POST /api/datasets/ingest`。
- 页面“上传数据集”调用 `POST /api/datasets/upload`，文件先落到 `data/tmp/upload_<uuid>/`，入库后删除临时目录。
- 批量脚本 `scripts/ingest_all_datasets.py` 调用 `ingest_all()` 或 `ingest_dataset_dir()`。

流程：

1. 递归收集支持的后缀：`.mat`、`.npy`、`.npz`、`.tif`、`.tiff`、`.hdr`、`.img`、`.txt`、`.csv`、`.json`；跳过隐藏路径。
2. 读取候选数组：`.mat` 优先 scipy，失败后按 HDF5（MATLAB v7.3）读取；`.npy/.npz` 用 NumPy；`.tif/.tiff` 用 tifffile。
3. 自动识别 cube：三维数组，且最短边 ≥2、最长边 ≥16；按数组大小和名称评分（含 `gt/label/truth/class` 的降权，含 `corrected/image/cube/data` 的加权）。识别 GT：二维、整数或整数型浮点、唯一值数量在 2..512、非负。
4. 统一 cube 布局为 `[H, W, B]`；GT 空间尺寸与 cube 不一致时在 `detect_cube_and_gt()`/`ingest_dataset_dir()` 直接抛错拒绝入库（`load_cube_gt` 读取时也再次校验），不再以 warning 继续标记 ready。
5. 类别统计保留原始非零 GT 类别 ID（`class_counts` 键）；内部连续标签按排序后的类别 ID 建立映射（`resolve_class_ids`/`map_original_to_internal`/`class_index_map`），`class_names` 按原始 ID 稀疏对齐（`align_class_names_to_ids`），支持 `{1,2,5}` 等非连续编号且无需数据库迁移。
6. 数据集 slug 优先使用内置目录 `backend/hsi_platform/catalog.py` 的规范名；未知数据集使用目录名 slugify。
7. 新版本号 = 当前最大版本 + 1；写入 `datasets`、`dataset_versions`、`dataset_classes`、`dataset_version_warnings`；类别名称按原始类别 ID 对齐后写入 `dataset_classes`（按内部连续索引排序）。
8. 原始文件上传到 `datasets/{slug}/v{n}/raw/{relative_path}`，并登记 `files` 与 `dataset_files`；角色包括 `cube`、`gt`、`cube_gt`、`split_mask`、`other`。
9. 生成 RGB 预览（按波段比例取三个波段并做 2%–98% 拉伸）和 GT 彩色预览，写入 `derived/`。
10. 物化缓存 `var/cache/datasets/v{version_id}` 使用 `.materialized.json`；命中前校验 version/dataset ID、文件清单/role/size/sha256 以及每个本地文件的实际大小/SHA-256，失效则清空目录重新下载并校验大小与 SHA-256。
11. `metadata`（shape、bands、dtype、min/max/mean、类别统计、标注像素数）由 `dataset_versions` 的列和关联表表达；cube/GT 的数组键保存在 `dataset_files.array_key`，预览通过 `dataset_files.role` 和 `file_id` 定位。

补充：`.hdr`、`.img`、`.txt`、`.csv`、`.json` 目前只作为原始文件收集和上传，不参与 cube/GT 自动识别；真正解析的后缀是 `.mat`、`.npy`、`.npz`、`.tif`、`.tiff`。

### 4.2 Split

入口：`POST /api/dataset-versions/{version_id}/splits`，或新建实验时不指定 `split_id` 自动创建。

方法：

| 方法 | 说明 |
| --- | --- |
| `stratified_fixed_count`（默认） | 每类随机取 `train_count_per_class` 个训练样本；从剩余池按 `val_ratio` 分层抽验证集；其余为测试集。没有验证集且 `use_train_as_val=true` 时，验证集复制训练集并标记。 |
| `stratified_ratio` | 每类按 `train_ratio`、`val_ratio` 分层抽取，其余为测试集。 |
| `reference` | 读取 `backend/hsi_platform/data/reference_protocols.json` 的逐类 train/val/test 数量；当前覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou。 |
| `predefined` | 从数据集中查找文件名包含 `train`/`test` 的 `.mat/.npy/.npz` 掩膜文件（优先匹配样本档位，如 `25`；找不到时回退到任意同名掩膜），读取为坐标和标签。`.txt/.csv` 目前不会作为预定义掩膜解析。 |

细节：

- 标签从 GT 原始非零类别 ID 按升序映射为连续 0-based 内部标签（`label_map`，不再假设 `class_id - 1`）；0 为背景，不参与 split；非连续编号（如 `{1,2,5}`）映射为 `0,1,2`，类别名/混淆矩阵/外部推理按同一顺序对齐。
- 相同 `dataset_version_id` + 相同数组内容生成相同 SHA-256 指纹；`create_split_record()` 命中已有指纹时直接复用，不重复写对象。
- split 保存为压缩 `.npz`（`train_coords/train_labels/val_coords/val_labels/test_coords/test_labels/metadata`），对象键 `splits/{split_id}/split.npz`。
- `splits` 保存计数和指纹；`split_params` 保存方法、seed、比例、样本数等开放参数（`value_text` + `value_type`）；`split_class_stats` 保存逐类计数。
- 新建 run 未显式给 `split_id` 时，`_default_split_config()` 对 Botswana、KSC、PaviaU、WHU-Hi-LongKou 使用 `reference`，其他数据集使用 `ratio`（`train_ratio=0.1`、`val_ratio=0.1`、`seed=42`）。

### 4.3 Run 创建与调度

`POST /api/runs`（`RunCreate`）：

1. 校验 `dataset_version_id`、`model_id`（软删除的数据集/模型返回 404）。
2. 外部模型校验 `supported_datasets` 与适配器参数；原生模型不限制数据集，但服务端按 `native_training_schema()` 校验训练参数类型/范围/choices/有限数值（非法返回 400）。
3. 若给 `split_id`，校验 split 属于该版本；否则按配置创建或复用 split。
4. 合并模型默认参数和请求参数；原生模型把参数拆成 `model` 段和 `training` 段（`run_params.section`）。
5. `seeds` 默认是 `[seed, seed+1, ..., seed+repeats-1]`；多于 1 个 seed 时创建 `run_groups`，所有 run 共享 group。
6. 每个 run 初始 `status=queued`，写 `runs`、`run_params`、`run_tags`；提交后唤醒调度器。调度器用条件 UPDATE 把 `queued -> starting` 并提交后才能 spawn；spawn 完成后条件更新为 `running`，不会覆盖快速结束的终态；取消 `queued` 与重试运行中 run 均有条件保护（见 3.5）。

批量参数扫描 `POST /api/runs/sweep` 复用上述流程：把 `sweep` 的笛卡尔积组合逐一套入参数，自动创建一个 `RunGroup`（即使 `seeds` 只有 1 个也按扫描组组织）并创建所有 seed×组合的 queued run；未指定 `split_id` 时使用默认 split 配置创建/复用 split（见 3.16）。

状态机：

```text
queued -> starting -> running -> completed
                         |-> failed
                         |-> cancelling -> cancelled
queued -> cancelled（尚未启动时条件更新直接取消，调度器不会 claim 已取消/正在取消的 run）
注：所有状态迁移均使用带当前状态条件的 UPDATE；worker 重启时对遗留 starting/running 做条件收敛；删除 run 仅允许终态并在删除前再次条件锁定。
```

### 4.4 原生训练数据流

```text
SQLite: run/split/model 元数据
   -> 对象存储下载数据集到 var/cache/datasets/v<id>/
   -> 读取 cube + GT
   -> 在 train split 标注像元上拟合 min-max + 可选 PCA（fit_preprocessing）
   -> 用变换处理整幅 cube（校验 bands_in/bands_out）-> patch/spectra 数据集 + DataLoader
   -> 训练循环：train/val 每 epoch 写 run_metrics（test 不逐 epoch 评估）
   -> 用 best 模型在 test split 评估一次，追加 history final_test 点与标准 test 指标
   -> best/last checkpoint（含 preprocessing/class_ids）、分类图、混淆矩阵、environment.json
   -> 上传对象存储 + 写 artifacts/checkpoints/run_summaries
   -> run.status=completed（触发终态通知）
```

每个 epoch 的指标提交一次，前端可以通过轮询或 SSE 看到进度；训练日志实时写入 `var/work/run_<id>/train.log` 并流式返回。

### 4.5 外部模型数据流

```text
SQLite + 对象存储
   -> materialize_external_root(): 校验缓存 manifest/size/sha256 后物化到 var/cache/hsi_data/<dataset_slug>/
   -> 读取 adapters/*.yml，校验数据集兼容性；请求参数经服务端 schema 校验
   -> 拼接命令（dataset/seed/device/output/run_id + 参数 CLI）
   -> 子进程运行外部仓库（独立 Python 环境；默认 Docker 最小权限沙箱）
   -> 解析日志 epoch 指标 -> run_metrics
   -> 解析 result JSON -> 最终指标（按数据集类别顺序对齐）
   -> 收集 artifacts/checkpoint -> files/artifacts/checkpoints
   -> run_summaries(metrics_source=external_adapter)
```

限制：外部模型的输出目录、日志格式、结果 JSON 路径都由适配器 YAML 约定；不同仓库差异较大，需要逐个适配和验证。当前 19 个外部适配器均已有 PaviaU 1 epoch smoke 记录（见 `docs/model-matrix.md`），但完整训练仍应逐模型/数据集验证；外部推理需要额外配置 `inference:` 并按 4.6 验证。

### 4.6 推理

原生模型（PyTorch 与 SVM）：

```text
已完成 run + checkpoint（POST /api/runs/{id}/inference，请求体可选 split_id）
   -> 下载 checkpoint
   -> PyTorch：weights_only=True 恢复模型结构、内嵌 preprocessing、patch size
      SVM：先校验来源可信（拒绝导入/不可信 run），再 joblib 加载字典或旧裸 SVC；
           有 preprocessing 用变换，无则旧行为全图重拟合并在 summary 标记 legacy_refit/legacy_warning
   -> apply_preprocessing 校验 bands_in/bands_out 与 PCA 维度；
      类别数、bands、SVM n_features_in_ 不一致则拒绝
   -> 对目标数据集版本预测（默认仅 GT>0 像素），按排序类别 ID 映射真值
   -> 指定 split_id：只在该 split 的 test 坐标计算标准指标，写 test 指标行 + summary_metrics.json，
      summary evaluation_scope=test_split、split_id、split_fingerprint、test_samples
      未指定 split_id：evaluation_scope=full_scene，仅 summary.full_scene_metrics 参考，
      不写标准 test 指标/metrics_json
   -> classification_labels.npy + classification_map.png
   -> 新 inference run（parent_run_id/checkpoint_id）
```

外部模型推理扩展点（当前 19 个适配器均未配置，尚不可用）：

```text
external training run + checkpoint
   -> 适配器 capabilities.inference=true（inference.entry 非空）才允许 POST /api/runs/{id}/inference
   -> run_external_inference: 下载 checkpoint、物化数据集、按 inference 配置拼命令
   -> 读取二维标签图（0=背景，1..C；或回退分类图）、校验 GT/空间范围
   -> runtime split_id（显式传入）时只在该 split test 像元计算指标并写标准 test 指标/metrics_json；
      未指定时仅 summary.full_scene_metrics 参考，不写标准指标
   -> 上传 classification_labels/classification_map/summary（有 split 时含 metrics_json）
   -> 新 inference run（metrics_source=external_inference）
```

外部仓库若需要推理，应在适配器中配置 `inference:` 入口并在真实模型上验证；未配置时 API 会拒绝创建推理 run。

### 4.7 对比与导出

`services/comparison.py`：

- 输入 run id 列表和/或 group id 列表（API 先校验存在性并去重，至少选择一个，避免重复关联触发唯一约束 500），展开为 run 集合。
- 汇总每个 run 的最终指标、训练曲线、逐类精度、混淆矩阵、分类图 URL、配置差异。
- 若所选 run 的 split 指纹不同，给出“指标不可直接横向比较”的警告；数据集不同也给警告。
- 可保存为 `comparisons` + `comparison_runs`/`comparison_groups` + `comparison_options`。
- 导出 JSON、CSV、Markdown；CSV/Markdown 使用 `summary_table`。
- 前端 Compare 支持 `runs`/`groups` URL 参数（实验组选择与预览）、已保存对比面板（列表/查看/删除/导出 JSON/CSV/Markdown、保存当前对比时填写名称与备注）、错误/加载态；`lib/compare.ts` 负责选择解析与校验。

### 4.8 前端更新

- 列表页使用 TanStack Query 缓存和失效；创建/删除后 invalidate 相关 query key。
- 运行中的 run：`EventSource` 订阅 `/api/runs/{id}/events`，接收 `status`、`log`、`done` 事件；同时每 4 秒轮询 run 详情作为兜底。
- 日志查看器从 SSE 增量追加，结束后调用 `/api/runs/{id}/logs` 拉取完整日志。
- 前端使用 `/api/...` 路径；外部 SDK/脚本可使用 `/api/v1/...` 别名，响应带 `X-API-Version: v1`；Benchmark/Agent 页面通过 lazy route 加载；Agent 支持 `?tab=agent|external|orca|api` 深链（Orca 分段仅管理员可见）；全站页面使用统一 `ErrorState` 与重试，写操作处理 busy/异常；DatasetDetail 支持版本切换、编辑数据集弹窗与 split 预设；ModelAssets 支持详情与备注编辑；Benchmark 使用 BoardUI DateRangePicker。

### 4.9 论文知识图谱与 Obsidian 导出

- `services/knowledge.py` 每次按论文、标签、作者、期刊、年份、分区和正文关键词构建图：
  - 作者从 `authors` 字段按逗号/分号/and 拆分；
  - 关键词从标题、摘要和正文前 1800 字符做 TF-IDF，过滤停用词和高频泛词，每篇取前 3 个；
  - 节点为 `paper/author/venue/tag/keyword/year/partition`，边为论文到实体的归属关系；
  - 后端只返回节点、边和统计；前端用 `d3-force` 在 Canvas 上做力导向布局，支持拖拽节点、关联跟随、平移/缩放和标签避让。
- 缓存键由数据库 URL、论文数量/最大 id/最大 `updated_at`、标签数量/最大 id 组成；论文增删改或标签变化后自动重建。
- 前端每 15 秒检查一次；知识图谱页支持类型筛选、缩放/拖拽、节点详情和实体索引。
- `GET /api/knowledge/obsidian` 把同一批实体关系导出为 Obsidian 兼容仓库：
  - `Papers/`、`Authors/`、`Venues/`、`Keywords/`、`Tags/`、`Years/`、`Partitions/`；
  - YAML frontmatter、`[[wikilink]]`、Obsidian 标签（`#论文库`、`#状态/...`、用户标签）；
  - `知识库.md` 和 `README.md` 提供入口和说明；不包含 PDF 附件。

### 4.10 个人 API 与 AI 流程工作流

```text
Agent 页「个人 API 与走账」
   -> PUT /api/agent/llm/config：校验 provider/Base URL/model/价格/预算
      -> Fernet 加密 API Key（HISPLATFORM_AGENT_SECRET_KEY 或 var/agent-llm.key）
      -> user_llm_configs（仅返回掩码 ****abcd）
   -> POST /api/agent/llm/config/test：用已保存配置发最小请求 -> agent_usage_events

详情页 AI 按钮（Paper/Dataset/Model/Run）
   -> POST /api/agent/workflows/{paper|dataset|model|run}/{id}
      -> 收集目标上下文（论文元数据+正文摘录 / 数据集最新版本+split / 模型+适配器分析+最近 run / run 指标+逐类+资源）
      -> 创建 AgentTask（kind=llm_*，status=running）
      -> chat_completion：检查配置/密钥/月度预算 -> 按 API 风格请求上游 -> 解析 token 与内容
         -> 写入 agent_usage_events（成功/failed 均独立 commit）
      -> 解析 JSON（失败保留摘要并标记 parse_error）
      -> 论文 apply=true 时只补空白字段与最多 5 个建议标签，不改已有字段/status/title/notes
      -> AgentTask.status=succeeded/failed，返回 result/applied/usage
   -> 前端结果弹窗展示摘要/建议/用量；论文写回后刷新详情；失败给出配置或预算引导
```

个人 API 与账本既是平台原生智能体（对话/后台任务）和流程智能体的后端；Orca 内嵌 Web 客户端仍是独立的完整会话界面，不读取个人 API 也不计入平台账本，两者不要混同。

### 4.11 平台原生智能体聊天与后台任务

```text
Agent 页「平台智能体」
   -> POST /api/agent/chat/sessions（创建会话，记录 provider/model）
   -> POST /api/agent/chat/sessions/{id}/messages
      -> 先保存用户消息（后续失败也不丢输入）
      -> personal_agent.run_tool_loop：
         system prompt + 最近历史 -> chat_completion（operation=chat，独立记账）
         -> 解析 JSON 动作：list_files/read_file（只读，var/ 仅允许 model_packages 与任务目录）/run_cli（只读 CLI 白名单、无 shell、120s）/finish
         -> 工具结果回填，最多 8 步；普通文本可直接作为回答
      -> 保存 assistant 消息（含 operations_json 与 usage_json）
   -> 历史通过 GET /api/agent/chat/sessions/{id}/messages 读取，按 user_id 隔离

后台 AgentTask：
   -> task_queue.AgentTaskWorker 认领 queued 任务
   -> _reconcile()：runs 且 attempts<2 重新排队；attempts>=2 标记 failed
   -> 条件 UPDATE queued -> running（attempts+1）；创建者启用 UserLLMConfig 时
      -> personal_agent.run_personal_task()：按 task_kind 仅允许对应受控写 CLI，
         写白名单目录与任务目录，finish -> result.json；每步 LLM 调用写账本
   -> 否则回退 zcode_runner.run_task()（ZCode/DeepSeek，净化环境变量）
   -> result_json/status/error 写回 AgentTask（重试接口仅创建者或管理员）
```

### 4.12 参数扫描、实验包与基准矩阵

```text
POST /api/runs/sweep
   -> 展开 sweep 笛卡尔积（参数组合 ≤200、总 run ≤400）
   -> 服务端校验原生/外部模型参数，校验/自动创建默认 split
   -> 创建 RunGroup -> 批量创建 queued run -> 唤醒调度器

GET /api/runs/{id}/bundle
   -> 汇总 run 元数据、最终指标、逐类/混淆矩阵、产物索引与 checkpoint
   -> 写入 environment.json（优先已有 artifact，回退 work 目录或重新采集）
   -> zip：manifest.json + 产物/checkpoint + environment.json

POST /api/runs/import-bundle
   -> 校验 zip 大小/数量/路径安全与 manifest schema
   -> 创建 completed 导入 run（带 imported-bundle 标签），按 slug/fingerprint 解析本地模型/数据集/split
   -> 把产物/checkpoint 写入对象存储与 files/artifacts/checkpoints，返回 imported/warnings

GET /api/benchmarks /leaderboard /export
   -> 查询 completed 训练 run（排除 imported-bundle/source_bundle/imported metrics）
      + 对应 test（回退 val）指标
   -> 按 (model, dataset, dataset_version, split_fingerprint, split_method, val_is_train)
      即 model + dataset version + split fingerprint + protocol 分组
   -> 单元含 dataset_version_id/dataset_version/split_fingerprint/split_method/val_is_train/protocol
      及 mean/std/min/max/best、best_run_id、mean_aa/kappa、耗时
   -> 按相同上下文排名并生成 leaderboard（标注 protocols/mixed_protocols）；
      支持版本/指纹/方法/协议/val_is_train 过滤；导出 csv/markdown/latex
```

### 4.13 可视化数据流

```text
run + classification_labels.npy artifact
   -> GET /api/runs/{id}/classification-map.tif
   -> 读取二维标签（允许 0 背景），按最大值编码 uint8/uint16 GeoTIFF，TIFF description 附类别名/值

dataset_version + cube/GT
   -> GET /api/dataset-versions/{id}/pixel-spectrum?x=&y=
   -> 校验坐标 -> 返回该像元各波段值（≤2048）、class_id、truncated

version 尺寸 + split_{id}/split.npz
   -> GET /api/dataset-versions/{id}/split-map.png?split_id=
   -> 绘制 train/val/test 像素颜色，必要时最近邻缩放（最长边 ≤1200）
```

### 4.14 运行通知数据流

```text
runner 将 run 置为 completed/failed/cancelled
   -> services/notifications.dispatch_run_notification_thread
      -> 加载 run 与 owner，检查 notify_on_success/notify_on_failure
      -> 若配置 notify_webhook_url：SSRF 校验（拒绝私网/回环/保留/凭据，按 HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS 白名单放行）-> POST JSON（follow_redirects=False，超时 HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS）
      -> 若配置 notify_email 且平台有 smtp_host/smtp_from：SMTP 发送邮件（可选 STARTTLS/login）
      -> 失败仅记录 warning，不重试，不改变 run 状态
```

### 4.15 外部 Agent 接入与模型网关数据流

```text
用户电脑（自装 Orca / Claude Code / Codex / OpenCode / ...）
   ├─ MCP：POST /api/mcp（Authorization: Bearer hsi_pat_...，scopes 含 read/write/agent）
   │   -> require_agent_scope（真实账号 + agent scope，viewer 可调只读工具）
   │   -> JSON-RPC 2.0：initialize / ping / tools/list / tools/call / notifications/* / batch
   │   -> 参数校验 + 映射到既有 REST 方法与路径
   │   -> httpx.ASGITransport 进程内调用同一 FastAPI app（透传 Authorization/Cookie）
   │   -> 目标接口执行角色校验/配额/限流/审计
   │   -> content JSON 文本 + structuredContent；HTTP 错误转 isError=true；未知工具 -32602
   │   （仅 stdio 客户端：python sdk/hsi_mcp.py 按行转发到同一 /api/mcp）
   │
   └─ 个人模型网关（OpenAI 兼容，可选）
       -> GET /api/agent/gateway/v1/models
       -> POST /api/agent/gateway/v1/chat/completions（stream 可 true）
          -> require_user（read/write）+ require_agent_scope（agent）+ 编辑者校验（拒绝 viewer）
          -> 读取 UserLLMConfig，解密个人 API Key；仅允许 api_style=openai
          -> 忽略请求模型，改用个人配置模型；保留 tools/tool_choice 等字段
          -> reserve_gateway_budget：与平台聊天共用 _budget_lock 原子检查+预留
             （保守 prompt + max_tokens 上限预估，UTC 月度预算；不足 402）
          -> 上游 /chat/completions（客户端创建/预检异常同样释放预留）
             非流式：解析 usage（缺失按字符估算）-> 写入 agent_usage_events(gateway.chat)
             流式：GatewayStream 透传 SSE，统计内容/usage，结束/异常/断流时
                   写入 agent_usage_events(gateway.chat.stream)
             所有路径 finally 释放预算（即使记账失败也不泄漏）
          -> 成功/失败均记账（价格快照/币种/request_id/meta: requested_model/usage_estimated/latency_ms）
          -> 错误统一 OpenAI 风格：400 invalid_request_error / 402 insufficient_quota / 502 upstream_error
          -> 上游 Key 与 Token 不出现在响应或日志；流式打开前失败返回 502
```

内嵌 Orca 页签仍是管理员维护的服务器共享运行时，不走上述个人 Token/MCP/网关账本；外部 Agent 直连自己的模型账号时，平台只记录 MCP 工具调用与审计，不记录模型 token。

## 5. 数据库 3NF 设计

### 5.1 设计原则

1. **一个实体一张表**：数据集、版本、类别、文件、split、模型、参数、run、指标、对比分别是独立实体，避免在单表里塞 JSON 数组或重复列。
2. **开放参数用类型化键值表**：split 参数、run 参数、模型默认值/能力/属性/选项使用 `key + value_text + value_type`，既保持 3NF（没有重复组），又能容纳不同模型的异构参数。
3. **关联表表达多对多**：`dataset_files`、`model_datasets`、`comparison_runs`、`comparison_groups` 都是关联实体，带唯一约束和位置列。
4. **外键 + 级联**：版本、split、run、artifact 等从属实体使用 `ON DELETE CASCADE`；可空的引用使用 `SET NULL`，保留历史 run 的可读性。
5. **唯一约束防重**：如 `(dataset_id, version)`、`(version_id, class_id)`、`(split_id, key)`、`(run_id, epoch, phase)`、`(comparison_id, run_id)`。
6. **数组不入库**：cube、GT、split 坐标、checkpoint、图片、日志都在对象存储；数据库只保存对象键、大小、SHA-256 和业务元数据。

边界说明：`splits.train_count/val_count/test_count`、`run_summaries`、`run_metrics` 中的汇总值属于为列表/曲线查询物化的摘要；其源数据分别是 split `.npz`、run 过程和指标行。它们不参与实体身份，重复计算可以从源数据重建。

### 5.2 表清单（47 张）

以下为 `backend/hsi_platform/models.py` 中 ORM 定义的 47 张业务表：Alembic 基线 `0001` 创建 42 张；`0002_agent_llm` 新增 `user_llm_configs`、`agent_usage_events` 2 张；`0003_personal_agent` 新增 `agent_chat_sessions`、`agent_chat_messages` 2 张；`0004_auth_mfa_oidc` 为 `users` 增加 MFA/OIDC 字段（无新表）；`0005_api_tokens_notifications` 新增 `api_tokens` 1 张并为 `users` 增加通知字段。当前本地库 `alembic_version=0005`，SQLite 连同 `alembic_version` 共 48 张表。外部 Agent 接入与平台完备性修复（评测语义、权限/安全、调度/前端）复用既有字段/表，未新增迁移或表（仍为 `0001`–`0005`、47 张 ORM 业务表；非连续 GT 类别映射通过 `class_counts` 键在应用层完成）。旧本地库可能包含不属于 ORM 的遗留表（例如 `agent_sessions`、`agent_messages` 空表）：`init_db()` 和 Alembic 不会自动删除这些表，`scripts/check_consistency.py` 会将其报告为 `unmanaged_tables`，需要人工确认后处理。旧库也可能残留未引用且对象缺失的 FileRecord 或孤儿对象，同样由巡检报告，`--fix` 只清理未引用且对象缺失的 FileRecord，遗留表和孤儿对象需人工确认后处理。

#### 文件与数据集

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `files` | 对象存储文件索引 | `id` PK；`sha256` 索引；`object_key` UNIQUE；`filename`、`content_type`、`size`、`created_at` |
| `datasets` | 数据集身份与展示信息 | `id` PK；`slug` UNIQUE；`name`、`description`、`source`、`builtin`、`default_patch_size`、`notes`、时间戳 |
| `dataset_versions` | 数据集版本及形状 | `id` PK；`dataset_id` FK；`version`；`height/width/bands`、`dtype`、`status`；UNIQUE(`dataset_id`,`version`) |
| `dataset_classes` | 版本内类别与像素数 | `id` PK；`version_id` FK；`class_id`、`name`、`pixel_count`；UNIQUE(`version_id`,`class_id`) |
| `dataset_version_warnings` | 入库警告（多值） | `id` PK；`version_id` FK；`message` |
| `dataset_files` | 版本与文件的关联及角色 | `id` PK；`version_id` FK；`file_id` FK；`role`、`relative_path`、`array_key`；UNIQUE(`version_id`,`relative_path`) |

#### Split

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `splits` | 一次划分 | `id` PK；`dataset_version_id` FK；`name`、`method`、`seed`、`train_count/val_count/test_count`、`fingerprint`、`file_id` FK、`created_at` |
| `split_params` | 划分参数（开放键值） | `id` PK；`split_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`split_id`,`key`) |
| `split_class_stats` | 逐类划分计数 | `id` PK；`split_id` FK；`class_id`、`total_count/train_count/val_count/test_count`；UNIQUE(`split_id`,`class_id`) |

#### 模型注册表

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `models` | 模型代码实现、来源和状态 | `id` PK；`slug` UNIQUE；`name`、`family`、`base_model`（同一论文/基模型分组）、`variant_label`（第几次复现/代码变体说明）、`description`、`source_type`、`code_availability`（`source`=论文/作者公开源码，`reproduction`=按论文复现）、`source_path`、`entry`、`python_path`、`adapter_file`、`status`、`status_detail`、时间戳 |
| `model_datasets` | 模型支持的数据集模式 | `id` PK；`model_id` FK；`dataset_pattern`；UNIQUE(`model_id`,`dataset_pattern`) |
| `model_params` | 模型参数 schema | `id` PK；`model_id` FK；`key`、`label`、`type`、`default_text/default_type/default_number`、`min_value/max_value/step_value`、`help_text`、`cli_flag`、`applies_to`、`sort_order`；UNIQUE(`model_id`,`key`) |
| `model_param_choices` | 参数的枚举值 | `id` PK；`param_id` FK；`value`；UNIQUE(`param_id`,`value`) |
| `model_defaults` | 不在参数 schema 中的默认值 | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |
| `model_capabilities` | 能力标记（是否支持指标/分类图/checkpoint/推理等） | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |
| `model_attributes` | 其他模型元数据 | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |

#### 实验与指标

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `run_groups` | 多 seed 实验组 | `id` PK；`name`、`dataset_version_id` FK、`model_id` FK、`stage`、`notes`、`created_at` |
| `runs` | 一次训练或推理 | `id` PK；`name`、`kind`、`group_id` FK、`parent_run_id` 自引用、`dataset_version_id` FK、`split_id` FK、`model_id` FK、`checkpoint_id`、`seed`、`device`、`status`、`stage`、`notes`、`error`、`pid`、`cancel_requested`、`duration_sec`、`best_epoch`、时间戳；索引(`status`,`created_at`)、(`dataset_version_id`,`model_id`) |
| `run_params` | run 的模型/训练参数 | `id` PK；`run_id` FK；`section`、`key`、`value_text`、`value_type`；UNIQUE(`run_id`,`section`,`key`) |
| `run_tags` | run 标签（多值） | `id` PK；`run_id` FK；`tag`；UNIQUE(`run_id`,`tag`) |
| `run_summaries` | run 结果摘要（1:1） | `run_id` PK/FK；`epochs_ran`、`selection_mode`、`val_is_train`、`model_kind`、`metrics_source`、`result_file` |
| `run_metrics` | 逐 epoch/阶段的总体指标 | `id` PK；`run_id` FK；`epoch`、`phase`、`loss`、`oa`、`aa`、`kappa`、`lr`、`created_at`；UNIQUE(`run_id`,`epoch`,`phase`) |
| `run_metric_classes` | 某条指标的逐类指标 | `id` PK；`metric_id` FK；`class_id`、`accuracy`、`f1`、`support`；UNIQUE(`metric_id`,`class_id`) |
| `run_confusion` | 混淆矩阵的非零元素 | `id` PK；`run_id` FK；`epoch`、`phase`、`true_class`、`pred_class`、`count`；UNIQUE(`run_id`,`epoch`,`phase`,`true_class`,`pred_class`) |
| `artifacts` | run 的普通产物 | `id` PK；`run_id` FK；`file_id` FK；`kind`、`name`、`created_at` |
| `checkpoints` | run 的模型权重 | `id` PK；`run_id` FK；`file_id` FK；`epoch`、`is_best`、`created_at` |
| `model_assets` | 每次训练产出的不可变模型资产 | `id` PK；`name`、`notes`；`run_id` FK UNIQUE（RESTRICT）；`checkpoint_id` FK（RESTRICT，可为空）；`model_id`/`dataset_version_id` FK；时间戳 |
| `run_resources` | 单次 run 的资源开销 | `run_id` PK/FK；`gpu_index`、`gpu_memory_peak_mb`、`gpu_memory_avg_mb`、`gpu_util_avg/max`、`cpu_peak_percent`、`ram_peak_mb`、`samples`、`scope`、`created_at` |

#### 划分预设

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `split_presets` | 可复用的划分配置 | `id` PK；`name` UNIQUE；`scope`、`method`、`dataset_slug`、`model_id`、`builtin`、`seed`、比例/每类数量、`created_by`、`created_at` |
| `split_preset_classes` | 手动每类预设的逐类计数 | `id` PK；`preset_id` FK；`class_id`、`split`、`count`；UNIQUE(`preset_id`,`class_id`,`split`) |

#### 论文库

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `papers` | 论文元数据与阅读状态 | `id` PK；`title`、`authors`、`venue`、`year`、`doi`、`url`、`abstract`、`notes`；`status`（`unread`/`reading`/`read`）、`favorite`、`partition`（中科院分区/会议/预印本）；`file_id` FK files、`owner_id` FK users（SET NULL）；时间戳 |
| `paper_tags` | 论文标签（多值） | `id` PK；`paper_id` FK CASCADE；`name`；UNIQUE(`paper_id`,`name`) |
| `paper_contents` | PDF 正文全文（1:1） | `paper_id` PK/FK CASCADE；`content`（最多 30 万字符）、`char_count`、`text_hash`（规范化正文 SHA-256，用于识别不同字节但正文相同的文件）、`extracted_at`；用于全文检索和去重，不进入列表查询 |

#### 用户与会话

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `users` | 平台账号、角色、密码哈希与扩展认证/通知设置 | `id` PK；`username` UNIQUE；`display_name`、`password_hash`、`role`、`is_active`；`email`（索引）、`oidc_subject`（索引）、`mfa_enabled`、`mfa_secret_encrypted`（Fernet 密文，与个人 API Key 同一密钥）、`mfa_recovery_codes`（哈希 JSON 列表）；`notify_webhook_url`、`notify_email`、`notify_on_success`、`notify_on_failure`；`created_at`、`last_login_at` |
| `user_sessions` | 登录会话 | `id` PK；`user_id` FK；`token_hash` UNIQUE；`created_at`、`expires_at`、`last_seen_at` |
| `api_tokens` | 个人 API Token（只保存摘要和前缀） | `id` PK；`user_id` FK users CASCADE；`name`、`token_prefix`（索引）、`token_hash` UNIQUE（SHA-256，索引）、`scopes`（默认 `read,write`；允许 `read`/`write`/`agent` 逗号分隔规范化值）、`expires_at`、`last_used_at`、`revoked_at`、`created_at`；索引 `(user_id, created_at)` |

#### 对比与审计

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `comparisons` | 一次保存的对比 | `id` PK；`name`、`notes`、`created_at` |
| `comparison_runs` | 对比与 run 的关联及顺序 | `id` PK；`comparison_id` FK；`run_id` FK；`position`；UNIQUE(`comparison_id`,`run_id`) |
| `comparison_groups` | 对比与实验组的关联及顺序 | `id` PK；`comparison_id` FK；`group_id` FK；`position`；UNIQUE(`comparison_id`,`group_id`) |
| `comparison_options` | 对比选项（开放键值） | `id` PK；`comparison_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`comparison_id`,`key`) |
| `audit_events` | 用户操作审计日志 | `id` PK；`kind`；`actor_id` FK users SET NULL、`actor_username`/`actor_role` 快照；`method`、`path`、`status_code`、`ip_address`、`user_agent`、`duration_ms`；`entity_type`、`entity_id`、`message`、`detail`、`created_at`；索引 created_at/actor/method。 |

#### Agent、个人 API、聊天与走账

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `app_settings` | 平台级自动任务/Orca 设置 | `id` PK；`key` UNIQUE；`value_text`、`value_type`、`updated_by` FK、`updated_at` |
| `agent_tasks` | 平台执行的文献/数据集/模型适配任务与 LLM 工作流任务 | `id` PK；`kind`（含 `llm_paper`/`llm_dataset`/`llm_model`/`llm_run`）、`target_type`、`target_id`、`title`、`status`、`input_json`、`plan_json`、`result_json`、`error`、`created_by` FK、时间戳 |
| `user_llm_configs` | 每用户个人模型 API 配置（1:1 用户） | `id` PK；`user_id` FK users CASCADE UNIQUE（索引 `ix_user_llm_configs_user_id`）；`provider`、`base_url`、`model`、`api_key_encrypted`（Fernet 密文）、`api_key_last4`、`api_key_set_at`、`input_price_per_million`/`output_price_per_million`、`currency`、`monthly_budget`、`enabled`、`created_at`/`updated_at` |
| `agent_usage_events` | 每次 LLM 调用的独立用量与费用账本 | `id` PK；`user_id` FK users SET NULL、`task_id` FK agent_tasks SET NULL；`provider`、`model`、`operation`、`prompt_tokens`/`completion_tokens`/`total_tokens`、`input_cost`/`output_cost`/`total_cost`、`currency`、`price_input_per_million`/`price_output_per_million`（价格快照）、`status`、`error`、`request_id`、`meta_json`、`created_at`；索引 `(user_id, created_at)` 及 user_id/task_id/created_at |
| `agent_chat_sessions` | 平台原生智能体的个人聊天会话（按用户隔离） | `id` PK；`user_id` FK users CASCADE；`title`（≤256）、`provider`、`model`、`created_at`、`updated_at`；索引 `user_id` 与 `(user_id, updated_at)` |
| `agent_chat_messages` | 个人聊天消息、工具操作摘要与用量快照 | `id` PK；`session_id` FK agent_chat_sessions CASCADE；`role`（user/assistant）、`content`、`operations_json`、`usage_json`、`created_at`；索引 `(session_id, id)` |

### 5.3 关系摘要

```text
datasets 1---N dataset_versions 1---N dataset_classes
                                 1---N dataset_version_warnings
                                 1---N dataset_files N---1 files
                                 1---N splits 1---N split_params
                                               1---N split_class_stats
split_presets 1---N split_preset_classes
               N---1 models / users（model_id、created_by，可空）
models 1---N model_datasets
       1---N model_params 1---N model_param_choices
       1---N model_defaults / model_capabilities / model_attributes
run_groups 1---N runs
runs 1---N run_params / run_tags / run_metrics / run_confusion / artifacts / checkpoints
runs 1---1 run_summaries
runs 1---1 run_resources
users 1---N user_sessions
users 1---N api_tokens（个人 API Token，删除用户级联删除）
users 1---N agent_chat_sessions 1---N agent_chat_messages（个人聊天，删除用户/会话级联删除）
users 1---1 user_llm_configs（个人 API 配置，删除用户级联删除）
users 1---N agent_usage_events（个人用量账本，删除用户 SET NULL）
agent_tasks 1---N agent_usage_events（任务与调用记录，删除任务 SET NULL）
users 1---N datasets / runs / papers（owner_id，可为空）
papers 1---N paper_tags
papers 1---1 paper_contents
runs 1---1 model_assets（训练 run 完成后自动生成；有资产的 run 不能直接删除）
run_metrics 1---N run_metric_classes
comparisons 1---N comparison_runs N---1 runs
            1---N comparison_groups N---1 run_groups
            1---N comparison_options
files 1---N dataset_files / splits / artifacts / checkpoints / papers
```

### 5.4 索引与完整性

- 外键全部由 SQLite `PRAGMA foreign_keys=ON` 强制。
- 常用查询列有索引：`runs.status`、`runs.created_at`、`runs.dataset_version_id`、`runs.model_id`、`splits.fingerprint`、`files.sha256`、`files.object_key`、`users.email`、`users.oidc_subject`、`api_tokens.token_prefix`、`api_tokens.token_hash` 等。
- 复合唯一约束防止重复登记和重复指标；`user_sessions.token_hash` 与 `api_tokens.token_hash` 均唯一（Token/会话只存摘要）；`api_tokens` 按 `(user_id, created_at)` 建索引，`agent_chat_sessions` 按 `(user_id, updated_at)`、`agent_chat_messages` 按 `(session_id, id)` 建索引。
- `runs.checkpoint_id` 是软引用（整数，没有数据库级 FK），推理接口在服务层校验 checkpoint 属于该 run；这样避免 `runs` 与 `checkpoints` 的循环外键。
- `model_assets.run_id` 是 UNIQUE + RESTRICT：一次训练最多一个模型资产，删除训练前必须先删除资产；资产只重命名，不覆盖旧 checkpoint。
- `user_llm_configs.user_id` 是 UNIQUE，保证每用户只有一份个人 API 配置；`agent_usage_events` 上的 `(user_id, created_at)` 复合索引支撑按用户按月汇总与分页明细。
- `users.mfa_secret_encrypted` 与个人 API Key 共用 `HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key` 加密；`mfa_recovery_codes` 只保存恢复码 SHA-256 哈希。

## 6. 对象存储布局

bucket 由 `HISPLATFORM_MINIO_BUCKET` 指定，默认 `hsi-platform`。key 使用正斜杠，不含前导 `/`。

```text
{ bucket }/
├── datasets/{dataset_slug}/v{version}/
│   ├── raw/{relative_path}                 # 原始 .mat/.npy/.npz/.tif/... 文件
│   └── derived/
│       ├── preview_rgb.png                 # RGB 预览
│       └── gt.png                          # GT 彩色预览（有 GT 时）
├── splits/{split_id}/split.npz             # train/val/test 坐标、标签、元数据
└── runs/{run_id}/
    ├── checkpoints/
    │   ├── best.pt                         # 原生 torch 最优权重
    │   ├── last.pt                         # 原生 torch 最后权重
    │   └── best.joblib                     # 原生 SVM 模型
    ├── history/history.jsonl               # 逐 epoch 训练历史
    ├── config/config.json                  # run 配置快照
    ├── summary/summary.json                # 结果摘要
    ├── environment/environment.json        # 环境快照（随实验包导出）
    ├── logs/train.log                      # 训练/推理日志
    ├── classification_map/classification_map.png
    ├── classification_labels/classification_labels.npy
    ├── confusion_matrix_image/confusion_matrix.png
    ├── confusion_matrix/confusion_matrix.json
    ├── result_json/{name}.json              # 外部适配器结果 JSON
    ├── metrics_json/summary_metrics.json    # 推理指标（可选）
    └── log/train.log                        # 外部适配器上传的日志（kind=log；原生另有 logs/train.log）
```

说明：

- 启用对象存储加密（默认）时，上述 key 在底层本地目录或 MinIO bucket 中实际保存的是 `HISENC1` 密文，key/目录结构不变；`files` 表记录的是明文逻辑大小与 SHA-256，读取/下载/备份通过 `EncryptedObjectStore` 自动解密；历史无 `HISENC1` 头的明文对象仍可读取。
- 原生训练上传的 artifact `kind` 与上表目录名一致；外部适配器的 `kind` 由适配器 YAML 的 `artifacts[].kind` 决定。
- 所有对象在 `files` 表中有记录（`object_key` 唯一），`dataset_files`、`artifacts`、`checkpoints`、`splits.file_id` 通过 `file_id` 引用。
- 使用本地对象存储时，根目录为 `var/objects/`，key 结构完全相同。
- 删除数据集/run 时，服务层先删除对象，再由数据库级联删除关联行，并在 flush 后调用 `cleanup_orphan_files` 清理不再被引用的 `files` 行；但历史遗留数据仍可能留下未引用 FileRecord 或孤儿对象，可用 `scripts/check_consistency.py` 巡检（见 3.13 和第 10 节），`--fix` 只删除未引用且对象缺失的 FileRecord。

### 6.1 本地缓存、工作目录与日志

| 路径 | 内容 | 是否可重建 |
| --- | --- | --- |
| `var/hsi.db` | SQLite 主库（含 WAL/SHM） | 否，需备份 |
| `var/cache/datasets/v{version_id}/` | 从对象存储物化的数据集文件，含 `.materialized.json` 校验标记；命中前校验版本/文件清单/角色/大小/SHA-256，失效则清空重下 | 是 |
| `var/cache/hsi_data/{dataset_slug}/` | 外部模型使用的 `HSI_DATA_ROOT/<slug>` 数据副本（同样按清单/大小/SHA-256 校验缓存） | 是 |
| `var/work/run_{run_id}/` | 训练工作目录：日志、checkpoint、图表、`command.json`、`outputs/` | 部分（产物已上传，但工作目录便于排查） |
| `var/logs/run_{run_id}.scheduler.log` | 调度器捕获的 runner 标准输出/错误 | 是 |
| `var/logs/api.log` | API 日志 | 是 |
| `var/logs/worker.log` | 独立 Worker（`python -m hsi_platform.worker`）日志 | 是 |
| `var/logs/minio.log` | MinIO 日志 | 是 |
| `var/worker.lock` | 调度器/Worker 文件锁（`fcntl.flock` + PID，权限 600），保证同一数据目录只有一个调度器拥有者 | 是（进程退出释放） |
| `var/backups/<UTC时间戳>/` | `scripts/backup.sh` 生成的数据库/对象备份与 manifest（基准目录可由 `HISPLATFORM_BACKUP_BASE` 覆盖，`--keep` 清理旧时间戳目录）；启用对象存储加密时对象归档为解密后的明文 | 否（备份不自动重建） |
| `var/backups/pre-restore-<UTC时间戳>/` | `scripts/restore.sh` 的恢复前快照 | 否 |
| `var/agent-llm.key` | 未设置 `HISPLATFORM_AGENT_SECRET_KEY` 时自动生成的 Fernet 加密密钥（权限 600，用于解密 `user_llm_configs` 中的 API Key 与 `users.mfa_secret_encrypted`） | 否（需单独备份；恢复数据库时保持一致） |
| `var/storage-encryption.key` | 未设置 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 时自动生成的对象存储加密主密钥（权限 600，用于 AES-256-GCM `HISENC1` 加解密） | 否（需单独备份；丢失后已有加密对象无法解密） |
| `var/model_packages/<slug>/` | 模型包导入解压目录（不登记 FileRecord，暂不计入个人存储配额统计） | 可从原模型包重新导入 |
| `var/ui-smoke/` | Playwright UI 冒烟截图与报告（CI 上传 artifact） | 是 |
| `var/bin/minio` | MinIO 二进制 | 是（可用 `scripts/setup_minio.sh` 重新下载） |
| `var/minio-data/` | MinIO 数据目录 | 项目内，已 gitignore；由 `HISPLATFORM_MINIO_DATA_DIR` 覆盖 |
| `var/api.pid`、`var/minio.pid` | 进程 pid 文件 | 是 |
| `data/tmp/` | 上传临时目录 | 是 |
| `data/cache/` | 预留数据缓存 | 是 |

## 7. API 概览

所有业务接口以 `/api` 为前缀；HTTP 层同时支持 `/api/v1/...` 透明别名（重写到 `/api/...` 并返回 `X-API-Version: v1`）。详细 schema 以 `/api/docs` 为准（OpenAPI 快照当前 118 paths，193295 bytes；`InferenceRequest.split_id` 与基准过滤参数已加入 schema，`/api/health/live|ready`、`/livez`、`/readyz` 为 `include_in_schema=False` 的运维探针）。

| 分组 | 端点 |
| --- | --- |
| 认证与用户 | `GET /api/auth/status`、`POST /api/auth/setup`、`POST /api/auth/login`、`POST /api/auth/logout`、`GET/PATCH /api/auth/me`、`GET /api/auth/quota`、`GET /api/auth/team`、`GET/POST /api/users`、`PATCH /api/users/{id}`、`POST /api/auth/mfa/setup`、`POST /api/auth/mfa/enable`、`POST /api/auth/mfa/disable`、`GET /api/auth/oidc/status`、`GET /api/auth/oidc/login`、`GET /api/auth/oidc/callback`、`GET/POST /api/auth/tokens`、`DELETE /api/auth/tokens/{id}`、`GET/PUT /api/auth/notifications` |
| 系统与可观测性 | `GET /api/health`、`GET /api/health/live`、`GET /api/health/ready`、`GET /livez`、`GET /readyz`、`GET /api/health/detailed`、`GET /metrics`（无 `/api` 前缀）、`POST /api/client-errors`、`GET /api/system`（含 `security` 段）、`GET /api/gpus`、`GET /api/storage`、`GET /api/meta/training-schema`、`GET /api/dashboard`（活动日期聚合按 SQLite/PostgreSQL 方言适配） |
| 智能体与走账 | `GET /api/agent/health`、`GET /api/agent/overview`、Orca 状态/接入/配对/启停 `/api/agent/orca/*`（仅管理员）、`GET/POST /api/agent/adapt/*`、`GET /api/agent/tasks`、`POST /api/agent/tasks/{id}/retry`（仅任务创建者或管理员）、`GET/PUT/DELETE /api/agent/llm/config`、`POST /api/agent/llm/config/test`、`GET /api/agent/llm/usage`、`GET /api/agent/llm/billing`（管理员）、`POST /api/agent/workflows/{paper,dataset,model,run}/{id}`、`GET/POST /api/agent/chat/sessions`、`DELETE /api/agent/chat/sessions/{id}`、`GET/POST /api/agent/chat/sessions/{id}/messages`、`GET /api/agent/external/config`（编辑者） |
| 外部 Agent / MCP | `POST /api/mcp`（Streamable HTTP JSON-RPC 2.0，需 `agent` scope，121 个语义化工具 + 3 个通用发现/调用工具覆盖全部 `/api` REST）、`GET /api/agent/gateway/v1/models`、`POST /api/agent/gateway/v1/chat/completions`（OpenAI 兼容网关，需 `agent` + read/write，编辑者） |
| 数据集 | `GET /api/datasets`、`POST /api/datasets/ingest`、`POST /api/datasets/upload`、`GET/PATCH /api/datasets/{id}`、`DELETE /api/datasets/{id}`（仅管理员）、`GET /api/datasets/{id}/versions`、`GET /api/dataset-versions/{id}`、`GET /api/dataset-versions/{id}/files`、`GET/POST /api/dataset-versions/{id}/splits`、`DELETE /api/splits/{id}`、`GET /api/dataset-versions/{id}/pixel-spectrum`、`GET /api/dataset-versions/{id}/split-map.png` |
| 模型 | `GET /api/models`、`POST /api/models/sync`、`GET /api/models/{id}`、`DELETE /api/models/{id}`（仅管理员，软删除后查询返回 404）、`POST /api/models/{id}/doctor`（仅管理员，隔离子进程）、`POST /api/models/import-package`（仅管理员，同 slug 409 不覆盖） |
| 模型资产 | `GET /api/model-assets`、`GET /api/model-assets/groups`、`PATCH /api/model-assets/{id}`、`DELETE /api/model-assets/{id}`（仅管理员） |
| 实验 | `GET/POST /api/runs`、`POST /api/runs/sweep`、`GET /api/runs/{id}`、`GET /api/runs/{id}/metrics`、`POST /api/runs/{id}/cancel`、`POST /api/runs/{id}/retry`（运行中/排队中 409）、`DELETE /api/runs/{id}`、`POST /api/runs/batch-delete`（删除接口仅管理员）、`GET /api/runs/{id}/logs`、`GET /api/runs/{id}/events`、`POST /api/runs/{id}/inference`（请求体可选 `split_id`；有则标准 test 指标，无则仅 `full_scene_metrics`）、`GET /api/runs/{id}/bundle`、`POST /api/runs/import-bundle`（计入 upload 限流桶）、`GET /api/runs/{id}/classification-map.tif` |
| 实验组 | `GET /api/groups`、`GET/DELETE /api/groups/{id}` |
| 对比 | `GET/POST /api/comparisons`、`POST /api/comparisons/preview`、`GET /api/comparisons/{id}`、`GET /api/comparisons/{id}/export`、`DELETE /api/comparisons/{id}` |
| 基准矩阵 | `GET /api/benchmarks`、`GET /api/benchmarks/leaderboard`、`GET /api/benchmarks/export`（csv/markdown/latex；支持 `dataset_version_id`、`split_fingerprint`、`split_method`、`protocol`、`val_is_train` 过滤） |
| 论文库 | `GET /api/papers`、`POST /api/papers/upload`、`POST /api/papers/inspect`、`POST /api/papers/upload-archive`、`POST /api/papers/import-local`、`GET /api/papers/duplicates`、`GET/PATCH/DELETE /api/papers/{id}` |
| 知识库 | `GET /api/knowledge/graph`、`GET /api/knowledge/obsidian` |
| 文件 | `GET /api/files/{id}`、`GET /api/files/{id}/download`、`GET /api/files/{id}/meta` |
| 审计 | `GET /api/audit-logs`（仅管理员，支持用户/方法/结果/日期/关键词筛选；总数用 SQL `count()`；detail 查询参数中 token/api_key/password 等敏感键脱敏为 `***`） |

## 8. 一致性与失败恢复

- **run 状态**：调度器以条件 UPDATE 完成 `queued -> starting`（spawn 前提交）、`starting/running -> running`、终态收敛；runner/取消/删除亦按状态条件更新，进程快速结束或并发取消不会把终态覆盖回运行态；启动时空闲检查 pid，进程消失超过约 4 秒标记 `failed`/`cancelled`。
- **取消与删除**：`cancel_requested` 是持久化标志；`queued` 直接条件置 `cancelled`，运行中先条件进入 `cancelling`，调度器对进程组发信号（8 秒后 SIGKILL）；删除仅允许终态并在删除前用条件 UPDATE 锁定行，避免与状态迁移竞争；重试拒绝活动 run（409）。
- **SQLite busy**：训练进程写指标时使用重试提交；busy timeout 30 秒；WAL 允许读写并发，但仍是单写者。
- **调度器互斥**：API 内置调度器与独立 Worker 共用 `var/worker.lock`（`fcntl.flock`），同一数据目录只允许一个调度器/后台任务/保留清理拥有者；API 启动时若锁被占则跳过内置调度器，Worker 启动时若锁被占则退出（退出码 1）。该锁只约束同机同数据目录，多主机需由编排层保证单 Worker。
- **对象与数据库一致性**：先写对象、再登记 `files`；训练失败时已上传的 artifact 可能保留，run 的 `error` 记录失败原因。没有跨存储事务；删除 run/dataset 时会清理关联的 FileRecord，历史遗留可由 `scripts/check_consistency.py` 巡检。`--fix` 只删除未引用且对象缺失的 FileRecord，不删除对象和遗留表。启用对象存储加密时，`files.sha256/size` 与对象操作接口都按明文语义工作；密钥不匹配/丢失时读取加密对象会抛 `StorageDecryptError`，不会静默返回错误数据。数据集缓存命中需通过 manifest/大小/SHA-256 校验，避免使用被篡改或损坏的本地缓存。
- **备份与恢复**：`scripts/backup.sh` 生成 `<HISPLATFORM_BACKUP_BASE 或 var/backups>/<UTC时间戳>/`（热备数据库 + 增量对象 + manifest，`--keep` 轮转）；写 manifest 前交叉校验数据库 `files.object_key` 与对象索引，缺失引用对象则失败且不生成 manifest；对象通过 `ObjectStore` 读取，启用加密时归档为解密后的明文（备份目标需自行做磁盘/卷加密）。`scripts/restore.sh` 拒绝在 API/Worker 进程、Worker 锁或 PID、`queued/starting/running/cancelling` run、tmux 会话存在时运行；校验 manifest/integrity/SHA-256 与对象数量/总字节，并在修改数据库前快照当前对象（快照失败中止不改库）；本地对象在暂存目录恢复并校验后原子切换（失败不修改现有对象），MinIO 失败时用快照尽力回滚对象并回滚数据库（可能残留新孤儿对象）；对象写入按当前存储配置重新加密。恢复后建议重启平台并运行一次一致性巡检；个人 API/MFA 加密密钥（`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key`）与对象存储加密密钥（`HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key`）不随备份恢复，需保持/单独备份，否则旧 API Key/MFA 密文或已有加密对象将无法解密。
- **保留策略**：`RetentionWorker` 在持有 `var/worker.lock` 的调度器进程（默认 API 内嵌，或独立 Worker）启动后立即清理一次，之后每 6 小时清理过期审计日志、`data/tmp`、旧日志和终态 run 的过期工作目录；`--dry-run`/`hsi-cli prune --dry-run` 可先预览。
- **通知失败隔离**：run 终态通知在独立 daemon 线程发送，Webhook/SMTP 异常只写 warning 日志，不重试也不影响 run 状态；未配置通道或开关关闭时直接跳过。
- **可观测性失败隔离**：请求 ID/访问日志/指标写入异常不会阻断业务请求；限流内部异常放行并记录日志；`/api/client-errors` 写入审计，`/metrics` 依赖采集失败时降级输出可用指标。
- **split 复用**：指纹由版本 id 和数组内容决定；相同指纹直接复用，避免重复 split 和重复对象。
- **checkpoint 选择**：存在独立验证集时按验证 OA 选 best；没有独立验证集时记录 `val_is_train`，不按测试集选择模型；测试集只在最终模型评估一次，预处理只在训练集拟合。
- **配额与预算并发**：存储配额与活动 run 并发检查在进程内共享互斥锁；LLM 预算检查+预留与网关共用同一内存锁，且所有路径在 `finally` 释放预留；这些锁不跨节点共享。
- **审计与查询**：审计总数使用 SQL `count()`，detail 查询参数敏感键脱敏；仪表盘活动日期聚合按当前数据库方言生成 SQL（SQLite `strftime` / PostgreSQL `to_char`）。

## 9. 部署与运行边界

- 默认部署仍是**单机单 API**：API 绑定 `127.0.0.1:8010`（代码、`scripts/start.sh` 与部署模板默认均为 8010，可由 `.env` 覆盖），默认内嵌调度器/后台任务，使用 SQLite + 本地/MinIO 对象存储。平台已内置本地多用户认证与角色权限（admin/researcher/viewer）、MFA、OIDC SSO（仅验证邮箱绑定）、个人 API Token、密码/MFA 变更会话撤销、登录失败限流、通用 API 限流、安全响应头、可信代理、配额、通知 Webhook SSRF 防护、文件响应安全策略和 HttpOnly 会话 Cookie；仍定位为实验室单机平台，不应直接暴露到公网，远程访问请通过同机 nginx + HTTPS 或 SSH 隧道，并开启 `HISPLATFORM_AUTH_COOKIE_SECURE=true`。OIDC 启用时回调地址需为 `https://<domain>/api/auth/oidc/callback` 并与提供方登记一致，反代后正确设置 `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1`。
- 外部 Agent 由用户在自己的电脑上运行，服务器无需安装或为每个用户启动 Agent 运行时；用户通过 HTTPS 访问 `POST /api/mcp` 与 `/api/agent/gateway/v1/*`，反向代理需保持 `proxy_buffering off` 与足够超时（模板已配置）以支持模型网关 SSE；共享 Orca 接口/代理/WebSocket 与 MCP Orca 工具仅管理员，模型包导入/doctor 仅管理员，`retry_agent_task` 仅任务创建者或管理员。内嵌 Orca 仍是服务器本机共享运行时，若只需要用户自装 Agent，可设置 `HISPLATFORM_AGENT_ORCA_MODE=off` 或关闭 Orca 自动启动（见 `docs/deployment.md`）。
- 推荐的生产部署使用 `deploy/install-systemd.sh` 安装 systemd 单元（`UMask=0077`）、备份 timer、logrotate 与可选 nginx 配置（80→443、TLS、SSE/WebSocket、大文件上传、`/metrics` 仅本机），以非 root 用户运行 uvicorn，App 只监听 `127.0.0.1`，安装脚本收紧 `.env`/状态目录/日志/备份/数据库/密钥权限；`HISPLATFORM_TRUSTED_PROXIES=127.0.0.1`、`HISPLATFORM_HSTS_ENABLED=true`、默认 `HISPLATFORM_MODEL_RUNTIME=docker`，并按需设置 `HISPLATFORM_AGENT_SECRET_KEY`（Settings/`.env` 或进程环境变量）、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或妥善备份自动生成的 `var/agent-llm.key` 与 `var/storage-encryption.key`）、`HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（仅内网 Webhook 需要）与备份基准/保留份数。需要将调度/后台任务从 API 拆出时使用 `--with-worker`（安装 `hisplatform-worker.service` 与 API drop-in）；多 API/LB 与 PostgreSQL 属于可选扩展，见 `docs/scaling.md`。完整步骤、TLS/防火墙/监控/升级/故障排查见 `docs/deployment.md`，备份恢复与密钥备份见 `docs/backup-restore.md`，模板说明见 `deploy/README.md`。
- `scripts/start.sh` 会启动 MinIO、按需构建前端、追加日志并启动 uvicorn、等待 `/api/health`；`scripts/stop.sh` 停止 API 和 MinIO；systemd 部署后不要同时运行脚本实例。独立 Worker 由 `python -m hsi_platform.worker` 或 `hisplatform-worker.service` 管理（默认不启动，API 内置调度器即可）。`restore.sh` 会检测 API/Worker 进程、Worker 锁/PID、`queued` 等活动 run 与 tmux 会话，停止不彻底会拒绝恢复。
- `scripts/dev.sh` 用于开发：启动 Vite 5174 和 uvicorn 8010；Vite 代理同样指向 8010。
- `scripts/setup_env.sh` 通过克隆本机已有的 `HIS_test` conda 环境创建 `hsi-platform`；没有该环境时需要手动创建并安装依赖。
- 外部模型使用各自的 Python 环境；平台只负责拼命令和收集结果，不把外部仓库依赖安装进 `hsi-platform`。
- 发布工程：`.github/workflows/ci.yml` 运行后端 pytest（覆盖率门槛 55%）、OpenAPI 契约检查、前端 lint/test/build 与 Playwright 冒烟 E2E；`.github/workflows/security.yml` 运行 CodeQL（python + javascript-typescript）与 PR Dependency Review；`.github/workflows/release.yml` 在 `v*` tag 先运行测试/安全检查 job（OpenAPI 快照检查 + pytest），通过后才构建 Python dist 与 `frontend-dist.tar.gz` 并创建/上传 GitHub Release；`.github/dependabot.yml` 每周检查 pip/npm/github-actions、每月检查 Docker。

## 10. 已知限制与后续演进

1. **外部适配器训练与推理**：`adapters/` 已有 19 个 YAML 适配器，均完成 PaviaU 1 epoch smoke，但各仓库数据布局、输出目录、日志和结果格式差异较大，仍需逐个模型/数据集验证完整训练，不能把 doctor 通过或单次 smoke 当作全场景可用。外部推理只有扩展点：当前 19 个适配器均未配置 `inference.entry`，`capabilities.inference` 为 false，需逐个配置并在真实模型上验证。
2. **自动化测试与 E2E**：后端 pytest 共 **262** 个用例（37 个测试文件；新增 `tests/test_security_ops_hardening.py` 16 项与 `tests/test_personal_agent.py` task-kind/重启重新排队测试，更新训练/数据集/基准/SVM/外部推理/备份/OIDC/审计测试；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断，不作为稳定通过依据）；前端 vitest 共 **15 个测试文件、172 个用例**（新增 `compare.test.ts`、`params.test.ts`；`npm run test:coverage` 语句/分支/函数/行 94.86/88.42/98.03/95.83，通过 85/75 门槛）；`npm run lint` 0 errors/0 warnings、`npm run build` 通过；OpenAPI 快照 118 paths（193295 bytes；新增 `InferenceRequest.split_id` 与基准过滤参数，健康探针不进入 schema）；UI 冒烟 22 个页面/场景通过。CI 覆盖后端 pytest（`--cov=hsi_platform --cov-fail-under=55`）、OpenAPI 契约、前端 lint/test/coverage/build 与 Playwright 页面冒烟 E2E，固定 Node 22.12.0 与 `.github/constraints.txt` 关键包版本。表单提交、拖拽上传等交互仍需要更完整的 E2E（现有 Playwright 主要为页面 smoke）。
3. **开发端口**：`scripts/dev.sh`、`frontend/vite.config.ts` 和 `.env` 均使用 8010；修改端口时需三处同步。
4. **前端构建**：`scripts/start.sh` 在 `frontend/dist/index.html` 不存在或前端源码更新时会构建；也可手动 `cd frontend && npm run build`（需要已安装依赖）。
5. **`files` 历史孤儿记录与孤儿对象**：删除 run/dataset 时会通过 `cleanup_orphan_files` 清理关联的 FileRecord，但历史数据仍可能保留未引用 FileRecord 或孤儿对象；`scripts/check_consistency.py` 可以报告它们，`--fix` 只删除未引用且对象缺失的 FileRecord，不删除对象文件和遗留表。
6. **审计日志范围**：记录登录/退出、页面数据读取（GET）和写操作（POST/PUT/PATCH/DELETE），登录失败/限流拦截也记录；同一用户对同一路径/查询的 GET 在 5 分钟内合并；审计 detail 中 token/api_key/password/secret 等查询参数脱敏为 `***`；总数使用 SQL `count()` 不再把全部 ID 载入内存。SSE 事件流和健康检查不记录；审计日志会按保留策略清理。
7. **`runs.checkpoint_id` 无 FK**：软引用由推理接口校验；如果未来需要数据库级完整性，可改为可延迟外键或独立关联表。
8. **推理范围**：原生 PyTorch 与 SVM 已支持 checkpoint 推理；新 checkpoint 内嵌 train split 拟合的预处理变换并校验波段/类别维度，旧 checkpoint 缺少变换时回退全图重新拟合并标记 `legacy_refit`/`legacy_warning`，指示结果不可与训练指标严格比较；旧裸 SVM 缺少 PCA 元数据时回溯训练配置，无法确定则拒绝；PyTorch 仅 `weights_only=True` 加载，SVM joblib 拒绝导入实验包/不可信来源。推理请求可选 `split_id`，显式提供时才产生可对比标准 test 指标，未提供仅保存 `full_scene_metrics` 参考。外部模型推理仍需适配器配置 `inference:`，现有 19 个适配器均未配置。
9. **Alembic 与遗留表**：已有迁移 `0001`–`0005`（42 + 2 + 2 + 1 = 47 张 ORM 业务表，SQLite 含 `alembic_version` 共 48 张）；后续 schema 变更应新增迁移修订。旧库补齐历史列与索引后 `stamp 0001` 并继续 `upgrade head`，但不会删除不属于 ORM 的遗留表（例如 `agent_sessions`、`agent_messages`），也不删除孤儿对象；需要人工确认或从备份恢复，`--fix` 不处理这些项。
10. **单机调度与 Worker 边界**：默认调度器/自动任务/保留清理/告警检查在 API 进程内；可用 `python -m hsi_platform.worker` 拆分到独立 Worker，并通过 `var/worker.lock` 互斥。调度器/后台任务使用条件 UPDATE 保证状态机（原子 claim、终态保护、重启 requeue attempts<2/超限 failed）；SQLite 仍为单写入者；`var/worker.lock` 只对同机同数据目录生效，多主机必须由编排层保证单 Worker，多节点/高并发需要 PostgreSQL、共享对象存储和外部任务队列（见 `docs/scaling.md`），当前没有内置远程 GPU Worker。
11. **环境元数据不一致**：当前 `hsi-platform` 环境同时存在 `numpy-1.26.4.dist-info` 和 `numpy-2.2.6.dist-info`，运行时 `import numpy` 为 2.2.6，但 `pip list/freeze` 报告 1.26.4；详见 `environment.txt` 的说明。
12. **`dataset_ingest.py` 类型注解**：`file_records: dict[Path, FileRecord]` 使用了未在该模块导入的 `FileRecord`；由于 `from __future__ import annotations`，运行时不受影响，但静态检查会报未定义名称。
13. **内存限流/配额/预算状态**：登录限流（`LoginRateLimiter`）、通用 API 限流（`SlidingWindowRateLimiter`）、配额检查互斥锁与 LLM 预算预留都在 API 进程内，重启清空且不跨多进程/多实例共享；面向单机部署足够，多实例需共享存储（如 Redis）或网关限流/共享预算状态。
14. **外部模型取消可能不彻底**：`runner_external.py` 用 `start_new_session=True` 启动外部进程，形成独立进程组；调度器按 runner 的进程组发 SIGTERM/SIGKILL 时不一定能覆盖外部子进程。接入外部模型后需要验证取消行为，必要时记录并管理外部进程组。
15. **备份/恢复需要停机与独立密钥备份**：`scripts/restore.sh` 要求 API 与 Worker 停止（检查进程、Worker 锁/PID、`queued/starting/running/cancelling` run 与 tmux 会话）；备份已交叉校验数据库引用对象，恢复前对象快照失败会中止，本地对象暂存校验后原子切换，MinIO 回滚为 best-effort（可能残留期间新写入的孤儿对象，但旧数据库一致性优先）；MinIO 后端、大数据量下的恢复耗时与空间占用仍需实际演练。备份不包含 `.env`、凭据、`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key` 或 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key`。启用对象存储加密时备份归档对象是解密后的明文（除非备份卷/磁盘加密），密钥需与备份分开保管；恢复后需确认配置、存储后端与两类密钥一致，否则旧 API Key/MFA 密文或已有加密对象无法解密（用户需重新保存 API Key，加密对象可能需原密钥）。
16. **个人 API、外部 Agent 与 Orca 的关系**：个人 API 与账本服务于平台原生智能体对话/后台任务（个人 API 路径）、平台流程智能体、`/api/agent/llm/*` 与外部 Agent 个人模型网关；Orca 内嵌页签仍是管理员在服务器上维护的共享运行时且仅管理员可用，使用自身模型配置，不读取个人 API，也不计入个人账本；后台任务无可用个人 LLM 配置时回退 ZCode。外部 Agent 是用户在自己机器上运行并通过 MCP/网关接入的客户端，不是服务器端共享运行时；其模型/工具使用的权限、配额与审计按 Token 所属用户执行。当前为共享实验室工作区模型：资源团队共享、文件下载需登录、破坏性操作按管理员/owner 规则执行。
17. **模型包配额与导入边界**：模型包导入与 doctor 仅管理员，已存在同 slug 包/导入适配器返回 409 不覆盖；导入入口会按上传/解压大小检查用户存储配额（超限 413），但解压到 `var/model_packages/` 的文件未登记 FileRecord，当前不计入 `GET /api/auth/quota` 的已用统计；历史无 owner 的共享数据集/论文也不归属个人配额。
18. **告警与客户端错误**：`AlertWorker` 依赖持有 `var/worker.lock` 的调度器进程存活（默认 API，或独立 Worker），该进程停止时不会发送磁盘/对象存储/数据库告警；客户端错误上报依赖浏览器能访问 `/api/client-errors`，前端按 10 秒签名去重、每页上限 20 条，可能丢弃高峰期重复错误；审计中客户端错误 detail 最长 4000 字符并会截断。
19. **密钥与依赖边界**：`cryptography` 为加密依赖；API Key、MFA TOTP 密钥只在服务端内存中解密、日志和错误文本会脱敏，但若主机/服务用户被攻破仍可能读取进程内存、`var/agent-llm.key` 或 `var/storage-encryption.key`，需用系统权限与磁盘加密保护；`HISPLATFORM_AGENT_SECRET_KEY` 现由 Settings 从进程环境/`EnvironmentFile`/`.env` 读取（环境变量优先），`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 建议通过环境变量/受限 EnvironmentFile 提供；`HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` 只应配置确实需要的内网通知主机/IP/CIDR。
20. **对象存储加密边界**：AES-256-GCM 分块加密（`HISENC1`）默认开启且对旧明文对象向后兼容，但密钥丢失/更换后已有加密对象不可解密（`StorageDecryptError`），当前没有自动密钥轮换/批量重加密工具；启用加密时 `presigned_url()` 返回 `None`，不能依赖 S3 预签名直链；备份脚本输出明文对象且数据库文件本身未做应用层加密，需依赖备份卷/数据库磁盘加密；多节点必须共享同一密钥。
21. **认证增强边界**：MFA OIDC 依赖服务器时钟、提供方可达性与严格的 redirect URI 配置，OIDC 发现文档/JWKS 缓存在进程内存；OIDC 仅按 `email_verified=true` 的邮箱绑定已有账号、不按用户名自动绑定，未验证邮箱不保存，但真实外部 IdP 流程仍需在目标环境验证；API Token 的 `scopes` 已限制为 `read`/`write`/`agent` 并校验规范化，按请求方法与 agent 端点执行（`/api/mcp` 工具级读写、网关/外部配置需 `agent` 且编辑者可用），但仍不是针对每个 REST 接口的细粒度 scope，权限主体仍按所属用户角色执行（viewer 只读）；密码/MFA 变更与管理员重置会撤销其他会话但不会撤销已签发 Token（Token 需单独撤销/过期）；SSO 自动创建用户的初始角色/管理员组映射由环境变量决定。通知为终态 best-effort 事件，无持久化重试队列/多 SMTP 配置，SMTP 为平台级全局设置；Webhook 默认阻断内网/回环目标（SSRF），内网接收端需显式白名单。
22. **外部 Agent 接入与后续路线边界**：个人模型网关只兼容 OpenAI Chat Completions 风格（`/models`、`/chat/completions`，不支持 Anthropic/Google 协议转换，也不提供 `/responses` 或 embeddings 端点）；Agent 直连自己的模型服务商账号时费用在服务商侧，平台不记录该模型 token，只记录 MCP 工具调用/审计；MCP 通过 121 个语义化工具 + 3 个通用发现/调用工具（OpenAPI 自动生成 schema）覆盖全部平台功能与 `/api` REST（含用户管理/平台设置等管理员接口，按用户角色鉴权；非管理员返回 403；模型包导入/doctor 与 Orca 工具仅管理员；`retry_agent_task` 仅创建者或管理员）；仅对 SSE 事件流、`/api/files` 任意大小文件流与含大体积文件的完整实验包保留传输边界（请用 SDK/CLI/REST）；stdio 桥接需要用户机器有 Python 与仓库脚本（或直接使用远程 HTTP MCP）；当前仅支持个人 API Token Bearer 认证，不支持 OAuth 动态客户端注册；内嵌 Orca 仅管理员可用且不纳入个人账本。本轮未实现主动学习、K-fold/分组/空间块交叉验证、不确定性/校准、SNV/SG/MSC/波段选择等预处理链、外部适配器统一 split 对齐与断点续训，属于后续功能路线图。
