# HISplatform · 高光谱图像分类实验平台

中文 | [English](README.md) | [架构设计](docs/architecture.md)

HISplatform 是一个本地优先的高光谱图像（HSI）分类实验平台。它把数据集入库、训练/验证/测试划分、模型训练、指标与产物记录、实验对比放在同一个工作区里，后端使用 FastAPI + SQLite + MinIO，前端使用 React 19 + Vite 8 + Tailwind CSS 4，界面组件来自 BoardUI 免费组件库（基于 React Aria Components）。

当前版本为 `0.1.0`（开发分支 `feat/server-production`），默认面向单机实验：API 默认只监听本机，训练任务由平台调度器在独立 tmux 会话中执行，断线或 API 重启不会中断训练。平台包含本机多用户账号、角色权限和用户管理，并提供评测正确性保障（训练集拟合预处理、测试集只在最终模型评估、AA 忽略零样本类别、非连续 GT 类别映射、基准按版本/split/协议分组、推理显式 `split_id` 评测范围与安全 checkpoint 加载）、安全响应头、请求 ID/结构化日志、Prometheus 指标与存活/就绪探针、告警 Webhook、通用 API 限流、用户存储与并发配额、个人 API 与独立走账、外部 Agent 接入（自装 Agent + 个人 API Token scope + 平台 MCP 工具 + 个人 OpenAI 兼容模型网关）、平台原生智能体对话（共享 Orca 仅管理员）、MFA 与 OIDC SSO、个人 API Token、AI 流程工作流、基准矩阵/参数扫描/实验包、可视化查看与导出、运行完成通知（SSRF 防护）、磁盘水位告警、对象存储静态加密、SQLite/对象存储备份恢复、一致性巡检、保留策略清理，以及 `deploy/` 下的 systemd/nginx/logrotate 服务器部署模板和可选的独立 Worker/负载均衡/PostgreSQL 扩展模板（默认仍为单机单 Worker，详见 [docs/scaling.md](docs/scaling.md)）。

## 目录

- [功能特性](#功能特性)
- [当前状态与边界](#当前状态与边界)
- [架构概览](#架构概览)
- [目录结构](#目录结构)
- [快速开始](#快速开始)
- [配置说明](#配置说明)
- [界面页面](#界面页面)
- [典型工作流](#典型工作流)
- [模型集成状态](#模型集成状态)
- [模型资产与容器运行](#模型资产与容器运行)
- [用户与权限](#用户与权限)
- [项目边界与只读原则](#项目边界与只读原则)
- [数据库与对象存储设计](#数据库与对象存储设计)
- [新增外部适配器](#新增外部适配器)
- [测试与验证](#测试与验证)
- [故障排查](#故障排查)
- [隐私、许可与数据合规](#隐私许可与数据合规)
- [相关文档](#相关文档)

## 功能特性

- **数据集入库**：扫描本地目录或通过页面上传 `.mat`、`.npy`、`.npz`、`.tif/.tiff`、官方 split 掩膜等文件，也支持直接上传 `.zip`、`.tar`、`.tar.gz` 等压缩包（单个最大 5 GB，自动解压并做路径安全校验）；自动识别三维 cube 和二维 GT，统计类别与标注像素数，生成 RGB/GT 预览图；GT 与 cube 空间尺寸不一致在入库/读取时直接拒绝（不再标记 ready）。
- **版本化数据集**：同一数据集可保留多个版本；每个版本有形状、波段数、数据类型、类别表、文件清单和警告信息；支持非连续/非 1 起 GT 类别编号，按排序后的原始类别 ID 映射到连续内部标签，类别名/混淆矩阵/推理保持一致且无需迁移；软删除数据集/版本查询返回 404。
- **多数据集实验**：先选模型，再多选该模型支持的数据集；同一套参数和划分方式会分别在每个数据集上创建实验。
- **数据划分**：支持自动默认、逐类比例、每类固定数量、手动填写每类 train/val/test，以及已有划分和数据集参考协议；split 标签按排序类别 ID 映射为连续内部标签；数据集详情支持版本切换、编辑类别名/默认 patch，以及划分预设选择/保存/删除与表单校验。
- **Split 指纹**：split 保存为 `.npz` 并计算内容指纹；相同版本和相同划分内容自动复用，保证实验可追溯。
- **原生模型训练**：SVM、MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；支持 PCA、patch、数据增强、AMP、cosine/step 调度、早停；min-max/PCA 仅在 train split 标注像元上拟合并持久化到 checkpoint/config/summary/environment，避免测试集泄漏；原生训练参数在服务端按 schema 校验。
- **逐 epoch 指标**：OA、AA（仅平均 support>0 类别）、Kappa、逐类 accuracy/F1/support、混淆矩阵；验证集逐 epoch 落库，测试集仅在最终模型评估一次（`history.jsonl` 追加 `final_test` 点）；前端可实时查看曲线和日志。
- **checkpoint 与分类图**：保存 best/last checkpoint（含拟合好的预处理变换与类别 ID）；训练后生成全场景分类图；原生 PyTorch 与 SVM（joblib）模型可从 checkpoint 发起推理 run（PyTorch 以 `weights_only=True` 加载；SVM 拒绝导入包/不可信来源，旧裸 SVC 仍兼容但无变换时标记 `legacy_refit`/`legacy_warning`）；推理请求可选 `split_id`，指定后仅在对应 test 像元计算标准指标，否则只保存 `full_scene_metrics` 参考。
- **实验管理**：单 run 或多 seed 实验组；stage、tags、notes；排队、GPU 选择、取消、重试、删除。
- **对比中心**：支持 `runs` 与 `groups` URL 参数、实验组选择/预览，按 run 或实验组比较最终指标、训练曲线、逐类精度、混淆矩阵、分类图和配置差异；提示 split/数据集不一致；提供已保存对比面板（列表/查看/删除/JSON/CSV/Markdown 导出、填写名称/备注保存当前对比）与加载/错误态；对比选择校验并去重 run/group ID。
- **BoardUI 界面系统**：使用 BoardUI 免费组件和设计 token（侧栏、统计卡、表格、表单、弹窗、Toast、图表、日期范围选择器、登录卡等），统一固定侧栏 + 居中内容区、清晰的主次层级、数字右对齐和语义色；支持明暗主题与移动端抽屉导航；全站统一 `ErrorState`、写操作 busy/错误处理和权限守卫，数字参数输入保留字符串草稿（`0.0005`/小数/清空/负数）并校验 min/max/step，设置页按后端 schema 动态渲染全部设置（含 `off`）。
- **侧栏全局搜索**：搜索实验（名称、模型、数据集、备注）、模型、数据集、模型资产和论文库，结果可直接跳转详情；支持 `Ctrl/⌘ + L` 聚焦。
- **多用户与权限**：管理员、研究员、只读三种角色；首次访问创建管理员；支持添加用户、调整角色、停用账号和重置密码；实验记录显示创建者，只读用户不能修改平台数据；共享 Orca 接口/代理/页签仅管理员，模型包导入/doctor 仅管理员，`retry_agent_task` 仅任务创建者或管理员。登录失败按 IP + 用户名滑动窗口限流（默认 15 分钟内 5 次失败锁定 15 分钟，触发返回 429 + `Retry-After`）；登录、账号和用户管理页面显示统一密码提示；修改密码、启用/停用 MFA、管理员重置密码会撤销该用户其他会话（保留当前会话）；会话 `last_seen_at` 写入按 300 秒节流。OIDC 仅当 `email_verified=true` 时按邮箱绑定/更新已有账号，不再按用户名自动绑定，未验证邮箱不保存；已绑定的 `sub` 始终复用。
- **安全响应头与可信代理**：默认开启 `X-Content-Type-Options`、`X-Frame-Options=SAMEORIGIN`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`、CSP（`/orca*` 路径自动跳过以兼容 Orca）与 HTTPS 下的 HSTS；`HISPLATFORM_TRUSTED_PROXIES`（逗号分隔 IP/CIDR）仅在直连来源命中时信任转发头，并按从右向左跳过可信代理、取第一个非可信地址（客户端伪造左侧 XFF 不生效）；同机 nginx 设为 `127.0.0.1`。CSP 会跳过 `/orca*` 和 `/api/docs`（Swagger UI 使用 CDN/内联脚本）。CORS 默认关闭（`HISPLATFORM_CORS_ORIGINS` 空数组），同源/开发代理无需跨域配置；`/api/system` 返回 `security` 段与配置风险 warnings。文件响应内联仅允许安全图片/PDF/纯文本，HTML/SVG/JS/未知类型强制附件 + `application/octet-stream` + `X-Content-Type-Options: nosniff`，文件名清洗防头注入；审计 detail 中 token/api_key/password 等查询参数脱敏。
- **可观测性与告警**：中间件生成/透传 `X-Request-ID` 并写入响应头，`/api/health`、`/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`、`/api/health/detailed`、`/api/client-errors` 返回 `request_id`（详细健康另带 `status: ok|degraded`）；就绪探针检查数据库查询与对象存储 `ready`，失败返回 503 且不泄露内部错误/密钥，不进入 OpenAPI schema、不消耗限流；`/api/health` 保持兼容。支持 `HISPLATFORM_LOG_JSON` 单行 JSON 日志与访问日志开关（不记录 query string）；Prometheus `/metrics` 暴露请求计数/耗时、uptime/内存、DB/队列/存储/磁盘/对象存储就绪等指标（默认仅本机回环，或配置 `HISPLATFORM_METRICS_TOKEN` 后使用 `Authorization: Bearer`）；`/api/health/detailed` 检查 DB/对象存储/调度器/磁盘；后台 `AlertWorker` 周期检查磁盘/对象存储/DB 并按 `HISPLATFORM_ALERT_WEBHOOK_URL` 发送 JSON 告警（按 `type:level` 节流）；前端 `ErrorBoundary` 与全局 `error`/`unhandledrejection` 上报到 `POST /api/client-errors`（10 秒去重、每页最多 20 条，写入 `kind=client_error` 审计）。
- **通用 API 限流与配额**：`RateLimitMiddleware` 按已验证的客户端 IP 作为身份（不信任请求自带的未校验 Cookie/Bearer，防止随机 token 绕过）对 `general`（默认 600/min）、写请求 `heavy`（默认 60/min）、上传/导入 `upload`（默认 30/min）三个桶限流，超限返回 429 + `Retry-After` + `X-RateLimit-*`；`/api/runs/import-bundle` 计入 upload 桶；健康/存活/就绪探针（`/api/health`、`/api/health/live|ready`、`/livez`、`/readyz`）与认证状态/登录等接口及非 `/api` 路径不消耗额度；`/api/health/detailed` 保留通用限流，SSE 算单请求。每用户存储配额 `HISPLATFORM_USER_STORAGE_QUOTA_GB`（按 owner 的数据集文件/split、run 产物/checkpoint、论文 PDF 去重统计，超限 413；模型包只在导入入口检查、暂不计入已用统计）与活动实验并发 `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`（统计 queued/starting/running/cancelling；创建批量/重试/推理前检查，超限 429）；配额检查在进程内共享互斥锁降低并发竞态；`GET /api/auth/quota` 返回个人用量与配额（管理员可查他人）。
- **个人 API 与独立走账**：每个用户在「智能体 → 个人 API 与走账」配置自己的模型服务商（deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom）、Base URL、模型与 API Key；API Key 用 Fernet 加密保存（密钥来自 `HISPLATFORM_AGENT_SECRET_KEY`——由 Settings 从进程环境/`.env` 读取，环境变量优先——或 `var/agent-llm.key`，接口只返回 `****abcd` 掩码，日志/错误文本脱敏）；切换服务商或 Base URL 时必须重新填写 API Key，避免把旧 Key 发给新地址；Base URL 默认拒绝本机/内网/链路本地/保留地址（防止 SSRF，确需本地模型网关可配置 `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS`）且不允许 query/fragment。支持输入/输出参考价（每百万 token）、币种与月度预算（超预算 402）；预算检查+预留在同一进程内锁中原子完成（平台聊天与模型网关共用），所有路径 `finally` 释放预留（即使账本写入失败）；每次调用无论成功失败都写入独立 `agent_usage_events` 账本，`GET /api/agent/llm/usage` 查看个人明细，管理员 `GET /api/agent/llm/billing` 查看全平台分账总览。平台原生智能体对话、后台自动任务（用户已配置个人 API 时）以及外部 Agent 个人模型网关也使用该配置并计入个人账本；外部 Agent 个人模型网关仅支持 OpenAI 兼容服务商（Anthropic/Google 等不转换），直连用户自己模型账号时费用发生在服务商侧，不写入平台账本。
- **AI 流程工作流**：论文详情「AI 校对/补全」、数据集详情「AI 诊断」、模型详情「AI 诊断」、实验详情「AI 分析」调用个人 API 执行，并创建对应 `AgentTask`（kind `llm_paper`/`llm_dataset`/`llm_model`/`llm_run`）；论文工作流只补空白 authors/venue/year/doi/abstract 和建议标签（最多 5 个），不覆盖已有字段，不修改 status/title/notes；`apply=false` 可只预览建议。结果以弹窗展示摘要、建议与 token/费用，错误 400/402/404/502 会提示去配置 API 或调整预算。**注意：Orca 内嵌页签是仅管理员可见/可用的服务器共享运行时，其内部账号、模型与计费独立于平台，不使用个人 API 也不计入个人走账；需要个人账本计费的智能体请使用「平台智能体」页签，或在自己机器上安装 Agent 并使用「外部 Agent」接入。**
- **平台原生智能体对话**：`/agent` 现为四个分段：「平台智能体」（默认）、「外部 Agent」、「Orca 智能体」与「个人 API 与走账」，支持 `?tab=` 深链；Orca 分段仅管理员可见/可用。「平台智能体」按用户保存聊天会话与消息到数据库；后端运行 JSON-Action 工具循环（列出/读取文件、白名单写入 `adapters/`、`vendor/models/`、`var/model_packages/`、任务目录，CLI 默认严格只读，`finish`），使用用户自己配置的模型 API 并计入个人走账；`var/` 仅允许 `var/model_packages` 与任务工作目录，拒绝 `.key/.pem/.p12/.pfx/.jks/.env/secret/credential/.ssh/.aws/.kube` 等敏感文件。后台自动任务在创建者配置了个人 API 时优先使用，否则回退 ZCode（子进程环境净化密钥）；后台任务按 `task_kind` 仅允许受控写入 CLI（literature: papers enrich/apply，model_import/dataset_script: models doctor，dataset_bridge: datasets bridge），任务队列原子抢占 queued->running，重启时 attempts<2 的 running 任务重新排队、达到上限标记 failed。
- **外部 Agent 接入（自装 Agent、MCP 与个人模型网关）**：用户可在自己电脑安装 Orca、Claude Code、Codex、OpenCode 等 Agent，通过个人 API Token（`read`/`write`/`agent` scope；默认 `read,write`，新建 Token 提供「外部 Agent 接入」预设）连接平台，服务器不再需要为每个用户启动 Agent 运行时。`POST /api/mcp` 提供 Streamable HTTP JSON-RPC 2.0 MCP 服务（协议 `2024-11-05`/`2025-03-26`/`2025-06-18`，121 个语义化工具，输入 schema 由 OpenAPI 自动生成，覆盖平台概览/系统/设置/用户审计、数据集/划分/可视化、模型/模型资产、实验/推理/实验包、基准/对比/分组、论文/知识/文件、个人 API/智能体/Orca 等全部业务域；另提供 `list_platform_api_endpoints`、`describe_platform_api_operation`、`platform_api_request` 3 个通用发现/调用工具，可发现并调用任意 `/api/**` REST 操作（查询/JSON/Base64 multipart 上传；SSE events、`/api/files` >8 MB 文件流与完整大 bundle 保留 SDK/CLI/REST 传输通道），在平台进程内通过 ASGI 转发到既有 REST API，复用用户角色、配额、限流与审计；`sdk/hsi_mcp.py` 提供零第三方依赖的 stdio 桥接。个人 OpenAI 兼容网关 `GET /api/agent/gateway/v1/models` 与 `POST /api/agent/gateway/v1/chat/completions` 使用用户保存的 `UserLLMConfig` 调用并计入个人账本、受月度预算约束（超预算 402），支持 `tools`/`tool_choice` 与 SSE 流式；只支持 OpenAI 兼容服务商，Anthropic/Google 不转换（可让 Agent 直连自己的账号，仅用 MCP）。`GET /api/agent/external/config`（仅编辑者）返回连接配置（不含密钥）。「Agent」页新增「外部 Agent」分段展示 Token、MCP HTTP/stdio、网关配置与边界，详见 [docs/external-agent.md](docs/external-agent.md)。共享 Orca 接口/代理/WebSocket 与 MCP Orca 工具仅管理员（researcher 403/WS 1008）；模型包导入/doctor 仅管理员；`retry_agent_task` 仅任务创建者或管理员；共享工作区中文件下载需登录。
- **认证增强（MFA、OIDC SSO、API Token）**：支持 TOTP MFA 与恢复码，登录时进行 MFA 挑战，账号设置中可启用/管理；支持 OIDC SSO（PKCE、JWT 校验、可选自动创建用户、管理员组映射；仅 `email_verified=true` 时按邮箱绑定已有账号、不再按用户名自动绑定本人账号、未验证邮箱不保存），登录页显示 SSO 按钮；密码修改、MFA 启用/停用、管理员重置密码会撤销该用户其他会话（保留当前会话）；账号设置可创建个人 API Token（`hsi_pat_...`，scope 仅允许 `read`/`write`/`agent` 并校验规范化，默认 `read,write`；新建 Token 提供「外部 Agent 接入（读写 + 模型网关）」`read,write,agent` 与「只读查询」`read` 预设；支持过期时间与撤销，使用 `Authorization: Bearer` 认证）。`require_user` 按请求方法要求 `read`（GET/HEAD/OPTIONS）或 `write`（其他方法，`/api/mcp` 例外，由工具级 scope 与角色处理）；`require_agent_scope` 要求真实用户账号与 `agent` scope，MCP 与模型网关需要含 `agent` 的 Token（旧的 `read,write` Token 仍可用于普通 API 与 SDK/CLI）。`sdk/` 提供配套 Python SDK、CLI 与 stdio MCP 桥接 `hsi_mcp.py`。
- **基准矩阵与排行榜**：新增 `/benchmark` 页面（日期筛选使用 BoardUI DateRangePicker），展示基准矩阵与排行榜；基准单元按「模型 + 数据集版本 + split 指纹 + 协议（`split_method|val_is_train`）」分组，单元/排行暴露 `dataset_version_id`、`dataset_version`、`split_fingerprint`、`split_method`、`val_is_train`、`protocol`、`protocols`/`mixed_protocols`，排除 `imported-bundle`/`source_bundle`/导入 metrics 的 run；接口 `/api/benchmarks`、`/api/benchmarks/export`、`/api/benchmarks/leaderboard` 支持 `dataset_version_id`、`split_fingerprint`、`split_method`、`protocol`、`val_is_train` 过滤与 CSV/Markdown/LaTeX 导出。
- **参数扫描与实验包**：`POST /api/runs/sweep` 支持参数笛卡尔积扫描（可选 `split_id`，未指定时使用自动默认 split，并创建一个 RunGroup）；支持实验包 zip 导出/导入（`GET /api/runs/{id}/bundle`、`POST /api/runs/import-bundle`），包含环境快照 `environment.json` 产物以保证可复现性。
- **可视化增强**：分类图支持缩放/平移/叠加查看器与 GeoTIFF 标签导出（`/api/runs/{id}/classification-map.tif`）；数据集详情支持像元光谱曲线（`/api/dataset-versions/{id}/pixel-spectrum`）与 split 地图 PNG（`/api/dataset-versions/{id}/split-map.png`）。
- **运行完成/失败通知**：按用户配置 Webhook 与 SMTP 邮件通知，在 run 完成或失败时发送；通知设置在账号设置的 `/api/auth/notifications` 配置。Webhook 校验/发送执行 SSRF 防护：拒绝内嵌凭据与解析到回环/私网/链路本地/保留/组播/未指定地址的目标，禁用重定向；内网接收端需显式配置 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR 逗号白名单），配置校验复用同一逻辑。
- **API v1 别名**：`/api/v1/...` 透明重写到 `/api/...`，并在响应头返回 `X-API-Version: v1`。
- **独立 Worker 与扩展部署**：`python -m hsi_platform.worker` 可独立运行调度器/自动任务/保留清理/告警；`var/worker.lock`（flock）防止重复调度器；`HISPLATFORM_EMBEDDED_SCHEDULER=true|false` 控制 API 是否内置调度器；`deploy/install-systemd.sh --with-worker` 安装 worker unit 与 API drop-in；提供 `deploy/systemd/hisplatform-worker.service.in`、`deploy/nginx/hisplatform-lb.conf.in` 与 [docs/scaling.md](docs/scaling.md)（多节点、负载均衡、可选 PostgreSQL extra `pip install -e ".[postgres]"`、staging 验证要求、SQLite 单写入者、无 RLS、单 Worker、Orca 需粘滞会话、进程内限流为单进程状态）。
- **对象存储静态加密**：对象存储写入使用 AES-256-GCM 分块流式格式 `HISENC1`，对对象存储透明；`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` 默认开启，密钥来自 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或自动生成的 `var/storage-encryption.key`（模式 600）；兼容读取旧明文对象；丢失密钥将无法恢复加密对象，需单独备份密钥；备份输出为解密后的明文，除非备份卷/磁盘本身启用加密（数据库文件静态加密仍由基础设施磁盘加密负责）。
- **SDK 与 CLI**：`sdk/` 提供 `HSIClient`/`HSIClientError`、CLI 命令（health、runs list/get/wait、datasets upload、benchmarks、bundle download/import）以及零第三方依赖的 MCP stdio 桥接 `sdk/hsi_mcp.py`，Token 可通过环境变量或参数提供，详见 [sdk/README.md](sdk/README.md)。
- **操作日志**：管理员可从团队菜单进入「操作日志」，查看登录、退出、页面数据读取（GET）和所有写操作（POST/PUT/PATCH/DELETE）的用户、角色、路径、结果、IP、耗时和时间；相同用户对同一路径/查询的 GET 在 5 分钟内合并，避免轮询刷屏；支持按用户、方法、结果和时间筛选；前端未捕获错误以 `kind=client_error` 记录。
- **资源开销记录**：训练期间每 3 秒采样 GPU 显存/利用率、CPU 和内存峰值；run 详情展示资源开销，调度器用同模型历史峰值避免在显存不足的 GPU 上启动新实验。
- **磁盘水位监控**：`/api/system`、`/api/dashboard`、`/api/storage` 返回磁盘使用率、`level`（`ok`/`warning`/`critical`）和阈值，`storage.warnings` 给出中文告警；仪表盘和系统设置显示磁盘状态与告警条（默认 85% 警告、95% 严重）。
- **备份与恢复**：`scripts/backup.sh` 热备 SQLite（`.backup`，回退 Python backup API，并执行 `PRAGMA integrity_check`）并增量备份本地/MinIO 对象，写 manifest 前交叉校验数据库 `files.object_key` 与对象索引（缺失引用对象则失败且不生成 manifest）；支持 `HISPLATFORM_BACKUP_BASE` 与 `HISPLATFORM_BACKUP_KEEP`/`--keep N` 仅清理严格时间戳目录（跳过 `pre-restore-*` 等）；`scripts/restore.sh` 拒绝在 API 进程、Worker 进程/文件锁/PID、`queued/starting/running/cancelling` run 或 tmux 会话存在时恢复，校验 manifest/完整性/SHA-256 与对象数量，先在修改数据库前快照当前对象（快照失败中止不改库），数据库临时文件校验后原子替换；本地对象先在同级暂存目录恢复并校验后原子切换（失败不修改现有对象），MinIO 恢复失败用快照尽力回滚对象并回滚数据库（可能残留新写入的孤儿对象）。个人 API 加密密钥（`HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`）与对象存储加密密钥（`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key`）不在备份内，需单独备份；启用对象存储加密时，备份输出为解密后的明文，除非备份卷/磁盘启用加密。详见 [docs/backup-restore.md](docs/backup-restore.md)。
- **服务器部署**：`deploy/` 提供 systemd 服务（非 root、自动重启、日志追加、基础加固、`UMask=0077`）、每日备份 service/timer（03:30、`UMask=0077`）、nginx TLS 反向代理模板（80→443、大文件上传、SSE/WebSocket、`/metrics` 仅本机）、logrotate 模板与 `install-systemd.sh`（支持 `--dry-run`、`--with-nginx`、`--with-worker`、`--server-name`、`--ssl-cert/--ssl-key`、`--python`、`--backup-base/--backup-keep`、`--user/--group`、`--no-start`、`--root`，`nginx -t` 失败自动还原备份；安装时收紧 `.env`/`var` 状态目录/日志/备份/DB/密钥权限）。`--with-worker` 会安装独立 worker unit 与 API drop-in（将 API 的 `HISPLATFORM_EMBEDDED_SCHEDULER` 设为 `false`）；另提供 Worker unit 模板与负载均衡 nginx 模板，多节点/扩展说明见 [docs/scaling.md](docs/scaling.md)。完整服务器部署手册见 [docs/deployment.md](docs/deployment.md)。
- **一致性巡检**：`scripts/check_consistency.py` 检测缺失对象、孤儿对象、未引用 FileRecord 和 SQLite 多余表，支持 `--json` 与 `--fix`；`--fix` 只删除“未被引用且对象缺失”的 FileRecord，绝不删除对象或多余表。
- **保留策略**：后台 worker 在启动后立即运行一次并每 6 小时清理过期审计日志（默认 90 天）、`data/tmp` 旧文件（24 小时）、`var/logs` 旧日志（14 天，跳过 `api.log`/`minio.log`）和终态 run 的过期 `var/work/run_*` 目录；也可用 `python -m hsi_platform.cli prune --dry-run` 预览。
- **对象存储分层**：SQLite 保存元数据、索引和指标；MinIO/本地对象存储保存数据集、split、checkpoint、分类图、日志等大文件。
- **模型注册表**：原生模型和外部模型统一登记；外部模型通过 YAML 适配器描述入口、参数、日志和结果格式；每个模型详情附对应论文的标题、作者、期刊、DOI 和可用时的本地 PDF；模型列表/详情提供 doctor 诊断结果弹窗（仅管理员可执行 doctor）；模型包导入仅管理员，已存在同 slug 包/导入适配器返回 409 不覆盖；软删除模型查询返回 404。
- **外部模型推理扩展点**：适配器 YAML 支持可选顶层 `inference:` 配置（入口、checkpoint 参数、可覆盖的命令行 flag、标签图/分类图 glob 等）；仅当配置 `inference.entry` 时模型的 `capabilities.inference` 才为 true，才能创建推理 run。现有 19 个外部适配器均未配置 `inference:`，因此目前外部推理只是扩展点，仍需逐模型配置并在真实模型上验证。
- **论文库**：侧栏「论文库」集中管理阅读文献；上传单个 PDF 或包含多篇 PDF 的 ZIP/TAR 压缩包（单个文件/压缩包最大 5 GB，单包最多 10000 篇），上传时自动从 PDF、文件名和 Crossref/arXiv 补全标题、作者、期刊/会议、年份、DOI、摘要和中科院分区（只填空白字段）；平台按 PDF 文件 SHA-256、正文指纹、DOI、规范化标题和近似标题核对，文件相同或正文相同都不会重复入库，并提供「检查重复」报告；可按期刊、年份、分区、标签、阅读状态和收藏筛选；关键词从标题、摘要和正文自动提取，卡片和详情页展示，点击卡片关键词会填入搜索框；搜索覆盖标题、作者、期刊、关键词、摘要、笔记和 PDF 正文，并支持标题/作者/期刊的模糊匹配；详情页直接阅读 PDF。
- **论文知识图谱与知识库**：侧栏「知识库」从论文、作者、期刊/会议、标签、关键词、年份和分区实时生成关系图谱；Obsidian 风格力导向布局，节点可拖拽，拖拽时关联节点实时跟随；画布支持平移、滚轮缩放、自动避让标签和适应视图；支持节点类型筛选、点击节点查看关联论文；「实体索引」支持搜索和分页；每 15 秒自动检查论文变化；可导出 Obsidian 兼容的 Markdown 仓库（YAML frontmatter、`[[wikilink]]`、Obsidian 标签），在 Obsidian 中打开即可看到同源图谱。
- **AI 智能体（平台智能体、外部 Agent 与 Orca）**：侧栏「智能体」含四个分段：「平台智能体」（默认，按用户保存会话/消息，使用个人 API 计费并可调用受控工具）、「外部 Agent」（自装 Agent 接入、Token scope、MCP HTTP/stdio 桥接与个人 OpenAI 兼容模型网关，详见 [docs/external-agent.md](docs/external-agent.md)）、「Orca 智能体」与「个人 API 与走账」。「Orca 智能体」直接嵌入 Orca 自带的完整 Web 客户端（需要本机安装并运行 [Orca](https://orca.dev/download)）：平台只做运行时检测、仓库注册、配对链接和 iframe 承载，并把 Orca 的 HTTP/WebSocket 同源代理到 `/orca/` 下，因此浏览器只需要访问平台端口；会话、模型/CLI 路由、工具调用、终端、工作区、权限、插件与自动化全部由 Orca 提供。可用 agent 以 `orca agent installed` 为准（本机为 Claude、Codex、OpenCode 等）。平台另外提供受控的适配 API（文献补全、数据集桥接、模型诊断）、「个人 API 与走账」分段（配置个人模型 API、测试连接、月度费用/预算/明细、管理员全用户分账表）和详情页 AI 工作流；**平台智能体、平台工作流与外部 Agent 模型网关使用个人 API 并计入个人走账；内嵌 Orca 页签是仅管理员可见/可用的服务器共享运行时，其自身对话/账号/计费独立于平台，不计入个人账本**。四条自动流程（文献上传补全、模型包适配、数据集桥接、不支持数据集改脚本）默认交给 **ZCode + DeepSeek** 后台任务执行；设置页可逐项切换为旧后端实现或关闭。Orca 随平台启动/关闭（已运行的实例只会被复用，不会被平台停止）。ZCode 只用于后台自动任务；当前安装的 ZCode 交互式 TUI 有 `.ts` 加载问题，Orca 手动 agent 请使用 Claude/Codex/OpenCode。
- **模型资产**：每次训练完成自动生成一个不可变模型资产（绑定 run 与 best checkpoint），可重命名、下载、回到实验；页面按基模型分组，展开后先看到来自模型文件夹的代码变体，再看到按数据集/种子/参数区分的实验记录，新训练不会覆盖旧记录。
- **数据库迁移**：使用 Alembic（`alembic.ini` + `migrations/`，迁移 `0001`–`0005`：`0001` 基线 42 张 ORM 业务表，`0002` 新增 `user_llm_configs`、`agent_usage_events` 2 张，`0003` 新增个人智能体会话/消息 2 张，`0004` 增加 MFA/OIDC 字段，`0005` 新增 `api_tokens` 与通知设置字段，共 47 张 ORM 业务表；SQLite 含 `alembic_version` 共 48 张表）；空库自动 `upgrade head`，旧库补齐历史列与缺失索引后 `stamp 0001` 并继续 `upgrade head`，已有版本的库自动升级到 head。
- **容器化运行**：外部模型默认使用 Docker 运行时（`HISPLATFORM_MODEL_RUNTIME=docker` 沙箱，主机运行时仍可作为受信任回退），把依赖环境打包进镜像，避免各仓库 Python/CUDA 依赖冲突；容器仅挂载模型源码只读、数据只读、sandbox 链接只读与 run 工作目录读写，启用 `--network=none`、`--ipc=private`、`--cap-drop=ALL`、`--security-opt=no-new-privileges`、`--read-only`、tmpfs `/tmp`、pids 限制，并过滤 `docker_extra_args` 中的危险覆盖参数。
- **拖拽导入**：数据集支持整页拖拽自动入库；模型包支持拖拽 `.zip`（含 `adapter.yaml`，最大 5 GB）导入（仅管理员执行，同 slug 409 不覆盖，doctor 隔离子进程校验），后续可接 agent 自动生成适配清单。

## 当前状态与边界

已实现并验证：

- 数据集入库、版本管理、类别统计、预览；GT/cube 空间尺寸不一致直接拒绝；非连续 GT 类别编号映射到连续内部标签（`class_counts` 保留原始 ID，类别名/混淆矩阵/推理对齐）。
- 多种 split 方式（比例、每类固定、手动每类、参考协议、预定义掩膜）、split 指纹、split `.npz` 持久化；split 内部标签按排序类别 ID 映射。
- 六种原生模型的训练；SVM 走 scikit-learn，其余走 PyTorch；min-max/PCA 仅在 train split 标注像元拟合，变换写入 checkpoint/config/summary/environment；测试集只在最终模型评估一次，验证集逐 epoch 评估；AA 仅平均 support>0 类别；原生参数服务端校验。
- 指标、逐类指标、混淆矩阵、checkpoint、分类图；PyTorch checkpoint 以 `weights_only=True` 加载，SVM joblib 拒绝导入包/不可信来源；推理可选 `split_id`（有则标准 test 指标，无则仅 `full_scene_metrics` 参考），旧 checkpoint 无变换时标记 `legacy_refit`/`legacy_warning`。
- 原生 PyTorch 模型与 SVM（scikit-learn/joblib）checkpoint 推理；所有原生模型的 `capabilities.inference` 均为 true。
- 本地多用户认证与角色权限（admin/researcher/viewer）、登录失败限流、密码提示和 `last_seen_at` 节流；TOTP MFA 与恢复码、OIDC SSO（PKCE/JWT 校验/仅验证邮箱绑定/不按用户名自动绑定/可选自动建用户/管理员组映射）、个人 API Token（`hsi_pat_...`，`read`/`write`/`agent` scope 校验与规范化，默认 `read,write`，过期/撤销/Bearer；MCP 与模型网关要求 `agent`）；密码修改/MFA 启用停用/管理员重置撤销其他会话（保留当前）。
- 安全响应头/CSP/HSTS、可信代理、通用 API 限流（`import-bundle` 计入 upload 桶、探针豁免）、存储/并发配额（进程内锁）与 `GET /api/auth/quota`；文件响应安全类型/附件/`nosniff` 与文件名清洗；请求 ID、结构化 JSON 日志、`/metrics`、`/api/health/live|ready`、`/livez`/`/readyz`（DB/对象存储异常 503、不泄露密钥）、`/api/health/detailed`（含 `status`）、告警 Webhook、客户端错误上报；API v1 别名（`/api/v1/...` 重写与 `X-API-Version: v1`）。
- 个人 API 配置与独立走账（Fernet 加密、掩码返回、多服务商、参考价、币种、月度预算、原子预算预留/失败释放、用量账本、管理员分账；`HISPLATFORM_AGENT_SECRET_KEY` 经 Settings 读取，环境变量优先）；论文/数据集/模型/实验 AI 工作流；平台原生智能体对话与受控工具循环（`var/` 仅放行 `var/model_packages` 与任务目录，敏感后缀/片段拒绝，CLI 默认只读、后台任务按 task_kind 受控写入，ZCode/Orca 子进程环境净化）；后台任务队列原子抢占 queued->running，重启时 attempts<2 重新排队、达到上限标 failed，`retry_agent_task` 仅创建者或管理员；外部 Agent 接入：`POST /api/mcp`（Streamable HTTP JSON-RPC 2.0，121 个 OpenAPI schema 语义化工具 + 3 个通用发现/调用工具覆盖全部 /api REST，进程内 ASGI 转发复用角色/配额/限流/审计；Orca 工具仅管理员）、`sdk/hsi_mcp.py` stdio 桥接、个人 OpenAI 兼容模型网关（`/api/agent/gateway/v1/models`、`/chat/completions`，流式/工具透传/预算与账本）、`GET /api/agent/external/config` 与前端「外部 Agent」分段；共享 Orca 接口/代理/WebSocket/页签仅管理员。
- 磁盘水位监控/告警、SQLite/对象存储备份与恢复（`HISPLATFORM_BACKUP_BASE`/`--keep`；备份交叉校验 DB 引用对象；恢复拒绝 API/Worker 进程、Worker 锁/PID、`queued/starting/running/cancelling` run 与 tmux，本地对象暂存校验后原子切换，快照失败不改库，MinIO 回滚 best-effort）、一致性巡检、保留策略清理；对象存储 AES-256-GCM 静态加密（HISENC1、默认开启、兼容旧明文读取）；按用户运行完成/失败 Webhook（SSRF 防护/禁用重定向/可选 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` 白名单）与 SMTP 通知。
- Alembic 迁移（`0001`–`0005`，共 47 张 ORM 业务表）及旧库兼容路径；基准矩阵/排行榜按模型+数据集版本+split 指纹+协议分组、排除导入实验、支持版本/指纹/方法/协议/`val_is_train` 过滤与 CSV/Markdown/LaTeX 导出；参数扫描（原生/外部参数服务端校验）、实验包 zip 导出/导入（含 `environment.json` 环境快照）；分类图缩放/平移/叠加、GeoTIFF 导出、像元光谱曲线与 split 地图 PNG。
- 单 run/多 seed 实验组、调度（条件 UPDATE 原子 claim、终态保护、取消/重试/删除条件更新、runs 列表 selectinload）、取消、重试、日志 SSE；可选独立 Worker（`python -m hsi_platform.worker`，`var/worker.lock` 互斥）与 LB/PostgreSQL 扩展模板；仪表盘活动日期查询兼容 SQLite/PostgreSQL。
- 前端 vitest 单测与覆盖率门槛（15 个测试文件 172 个用例；语句/分支/函数/行 94.86/88.42/98.03/95.83）、OpenAPI 契约快照（118 paths / 193295 bytes）、部署模板（`deploy/`，systemd `UMask=0077` 与安装权限收紧、发布工作流测试门禁）与 `sdk/` SDK/CLI/MCP stdio 桥接。
- 对比中心支持 `runs`/`groups`、实验组选择/预览、保存对比面板（查看/删除/JSON/CSV/Markdown 导出/名称备注保存）；全站统一 `ErrorState`、写操作 busy/错误与权限守卫；`ParamField` 数字草稿与 min/max/step 校验；Settings 动态渲染全部 schema 设置（含 `off`）；DatasetDetail 版本切换/编辑弹窗/split 预设；Models/ModelDetail doctor 弹窗；ModelAssets 详情与备注编辑；Agent `?tab=` 深链与管理员 Orca 门控；Benchmark DateRangePicker；论文库：PDF 上传与本地导入、元数据/标签、阅读状态、收藏、阅读笔记、搜索筛选和删除。
- 当前本地库 `alembic_version=0005`、48 张 SQLite 表（47 ORM 业务表 + `alembic_version`）；`/api/health`、`/api/health/live`、`/api/health/ready`、`/api/health/detailed`、`/metrics` 已启动验证通过（磁盘处于 warning 水位时只会报告状态，不影响接口可用性）。
- 当前验证链路：synthetic 数据集 → split → 原生 MLP 训练 → metrics/checkpoints/classification map → inference；API 端点可响应；后端 262 个 pytest 用例（37 个测试文件；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断）、前端 15 个测试文件 / 172 个用例通过；前端 TypeScript 构建、lint（0/0）、单测、覆盖率门槛通过；UI 冒烟 22 个页面/场景通过。验证使用隔离的测试数据库/对象目录；本次文档整理未运行训练，也未修改数据。

仍在进行中/已知边界：

- **外部模型适配器**：`adapters/` 已登记 19 个外部模型（CSPT/CSPT2、WD-SSMamba、NoCode 六个、DGFNet、SSEFN、HGTFN、SCMT、CSCANet、DBMGNet、SpectralFormer、SS-Mamba、Mamba-in-Mamba、IEEE TGRS GCN）。25 个模型 doctor 均为 ready；其中 GCN 使用 `$HOME/lab/.venvs/compare_tf` 的 TensorFlow 1.x 兼容环境。19 个外部模型全部完成真实 1 epoch smoke（PaviaU），包括 CSPT、CSPT2、WD-SSMamba、NoCode 六个、DGFNet、SSEFN、HGTFN、SCMT、CSCANet、DBMGNet、SpectralFormer、SS-Mamba、Mamba-in-Mamba 和 GCN（CPU）；原生 MLP/1D-CNN 也已完成真实训练。外部推理目前仅提供扩展点：现有 19 个适配器均未配置 `inference.entry`（`capabilities.inference` 仍为 false），需要逐个配置并在真实模型上验证；外部适配器尚未统一消费平台 split（统一 split 对齐/推理入口配置属后续路线图）。
- **外部模型能力差异**：CSPT2/SCMT/SpectralFormer/SS-Mamba 无 checkpoint；CSPT/CSPT2/NoCode 无分类图；DBMGNet 仅日志解析；平台在模型库中按能力标记，不伪造产物。
- **自动化测试**：后端 pytest 共 **262** 个用例（37 个测试文件；新增 `tests/test_security_ops_hardening.py` 16 项与 `tests/test_personal_agent.py` task-kind/重启重新排队测试，更新训练/数据集/基准/SVM/外部推理/备份/OIDC/审计测试；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断）；前端 vitest **15 个测试文件、172 个用例**（新增 `lib/compare.test.ts`、`lib/params.test.ts`），`npm run test:coverage` 通过（语句/分支/函数/行 94.86/88.42/98.03/95.83）；OpenAPI 快照 118 paths / 193295 bytes；UI 冒烟 22 个页面/场景通过。测试覆盖统一 5 GB 上传上限、论文压缩包数量上限、入库（含 ZIP/TAR 数据集压缩包上传与多级目录解压、GT 尺寸拒绝、非连续类别映射、缓存清单/sha256 校验）、split 指纹、原生训练（preprocessing 仅 train、test 只评一次、AA、权重安全加载）、API、外部适配器、Docker 沙箱构造与参数过滤、模型包导入/doctor 权限隔离、论文库（压缩包、去重、分区/关键词筛选、内容/模糊搜索）、知识图谱/Obsidian 导出、认证安全（MFA/OIDC 邮箱验证与不自动按用户名绑定/Token scope/会话撤销/Webhook SSRF/文件响应安全）、巡检、迁移（0001–0005）、保留策略、SVM/外部推理（split_id 范围、legacy 标记、joblib 来源校验）、OpenAPI 契约、个人 API 加密/走账/预算原子预留/工作流、平台原生智能体（敏感路径/CLI/环境净化/任务队列重启恢复）、外部 Agent 配置/模型网关/MCP 全量工具与通用 REST 调用/stdio 桥接、基准矩阵按版本/split/协议分组、参数扫描、实验包、可视化接口、存储加密、Worker/锁、通知、SDK/CLI、安全头/可信代理/请求 ID/日志/metrics/告警/客户端错误、通用限流与存储/并发配额、备份交叉校验与恢复保护、systemd 权限与发布门禁。CI 运行后端 pytest（覆盖率门槛 55%）+ OpenAPI 契约检查、前端 lint/test/coverage/build，并有 Playwright UI smoke E2E job（22 个页面/场景，含 `/benchmark` 与 `/agent`；临时隔离 root + `auth_disabled` + local 存储，上传 `var/ui-smoke`）。测试通过 `HISPLATFORM_ROOT_DIR` 隔离到临时目录，不写真实 `data/tmp`。
- **数据库迁移与旧库遗留**：已接入 Alembic（`alembic.ini` + `migrations/`，迁移 `0001`–`0005`，共 47 张 ORM 业务表；当前本地库 `alembic_version=0005`，含 `alembic_version` 共 48 张 SQLite 表）。`db.py init_db` 对空库执行 `upgrade head`；对没有 `alembic_version` 的旧库先 `create_all` + 补齐历史列/索引再 `stamp 0001` 并继续 `upgrade head`；已有版本的库执行 `upgrade head`。旧本地库可能仍有不属于 ORM 的遗留空表（如历史版本的 `agent_sessions`、`agent_messages`）或未引用/缺失的 FileRecord 与孤儿对象：首次升级不会自动删除这些表和对象，巡检会如实报告；`--fix` 只清理未引用且对象缺失的 FileRecord，遗留表和孤儿对象需人工确认后处理。
- **Orca 与个人 API/平台原生智能体/外部 Agent 的边界**：Orca 内嵌页签仍是管理员在服务器上维护的共享桌面运行时（仅管理员可见/可用，接口/代理/WebSocket 非管理员 403/1008），其运行时账号与计费与平台独立；平台原生智能体、AI 工作流与外部 Agent 个人模型网关使用用户个人 API 并计入个人走账，后台自动任务在创建者配置了个人 API 时使用之，否则回退 ZCode。用户在自己机器上安装的 Agent（Orca/Claude Code/Codex/OpenCode 等）通过个人 API Token 调用平台 MCP 与可选网关，不属于服务器端共享 Orca 运行时；MCP 的 Orca 工具、模型包导入/doctor 仅管理员，`retry_agent_task` 仅创建者或管理员。
- **智能体工具与后台任务边界**：平台原生智能体工具循环仅允许白名单写入（`adapters/`、`vendor/models/`、`var/model_packages/`、任务目录）与受限白名单 CLI；`var/` 除 `var/model_packages` 与任务工作目录外整体禁止，敏感后缀/文件名与符号链接逃逸被拒绝；不会越过平台权限/配额控制。后台自动任务仍可能使用 ZCode 运行时（环境变量已净化）。
- **外部 Agent 接入边界**：模型网关只兼容 OpenAI Chat Completions 风格（`/models`、`/chat/completions`，不转换 Anthropic/Google 协议，不提供 `/responses` 或 embeddings 端点）；Agent 直连自己的模型服务商账号时费用发生在供应商侧，平台账本只记录 MCP 工具调用/审计，不记录该模型 token；MCP 通过 121 个语义化工具 + 通用 REST 发现/调用覆盖平台全部功能，用户管理/平台设置/审计/全平台分账/Orca 工具/模型包导入与 doctor 等管理员接口按用户角色鉴权（非管理员返回 403）；仅对 SSE 事件流、`/api/files` 任意大小文件流与含大体积文件的完整实验包保留传输边界（请用 SDK/CLI/REST）；stdio 桥接需用户机器有 Python 与仓库脚本，或直接使用远程 HTTP MCP；当前使用个人 API Token Bearer 头，不支持 OAuth 动态客户端注册；内嵌 Orca 仍是共享运行时。详见 [docs/external-agent.md](docs/external-agent.md)。
- **共享工作区与文件边界**：平台定位共享实验室工作区，资源按团队共享、角色权限控制读写；文件下载需登录并经过安全响应策略；破坏性操作（删除数据集/模型/资产/实验等）按已实现的管理员/owner 规则执行。当前仍无数据库级多租户 RLS。
- **个人 API 与对象存储加密密钥**：API Key 依赖 `HISPLATFORM_AGENT_SECRET_KEY`（Settings 从进程环境/`.env` 读取，环境变量优先）或自动生成的 `var/agent-llm.key`（权限 600）解密；对象存储静态加密依赖 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或自动生成的 `var/storage-encryption.key`（权限 600）；数据库备份不包含这些密钥，需单独备份并保持一致；丢失对象存储加密密钥意味着无法解密已加密对象；备份输出为解密后的明文，除非备份卷/磁盘本身启用加密；数据库文件静态加密仍依赖操作系统/基础设施磁盘加密。
- **配额统计边界**：模型包导入入口（仅管理员）会按大小检查存储配额（超限 413），但解压到 `var/model_packages/` 的文件未登记 FileRecord，当前不计入已用统计；无 owner 的历史共享数据集/论文不计入个人配额。
- **单机默认与扩展边界**：默认部署仍是单机 Linux（一个 uvicorn 进程 + 进程内调度/保留/告警线程 + SQLite + 本地/MinIO 对象存储）；可选独立 Worker、nginx 负载均衡（`/api/health/live`/`ready` 探针）与 PostgreSQL extra 仅提供模板与文档（[docs/scaling.md](docs/scaling.md)），多节点/PostgreSQL 需先在 staging 验证。当前仍为单 Worker 调度（`var/worker.lock` 防同机重复）、SQLite 单写入者、无数据库级多租户 RLS、无云自动伸缩；Orca 多节点需要粘滞会话；限流/配额锁/预算预留为单进程状态。
- **尚未实现的功能路线图**：主动学习闭环、K-fold/分组/空间块交叉验证、不确定性/概率校准、SNV/SG/MSC/波段选择等预处理链、外部适配器统一 split 对齐、断点续训/完整实验包数据与代码快照、更完整指标与显著性检验等未在本次范围内实现。
- **未在真实验证环境执行的部分**：真实 systemd/nginx 安装、外部 OIDC 提供方与真实 SMTP 邮件发送流程未在本环境执行（仅有 mock/单元测试）；生产启用前需按文档在目标环境实测。

## 架构概览

```text
浏览器
  │  React SPA（frontend，React 19/Vite 8/Tailwind 4/BoardUI）
  ▼
FastAPI（backend/hsi_platform）
  ├─ 中间件链：API v1 别名（X-API-Version: v1）→ 可观测性/安全头/可信代理 → CORS → 通用 API 限流 → 审计
  ├─ SQLite（var/hsi.db）：元数据、参数、指标、索引（Alembic 管理迁移 0001–0005）
  ├─ MinIO（bucket: hsi-platform）/ 本地对象存储：数据集、split、checkpoint、分类图、日志；AES-256-GCM 分块流式加密（HISENC1，默认开启）
  ├─ 可选独立 Worker（python -m hsi_platform.worker，var/worker.lock 互斥）：调度/自动任务/保留/告警
  │    └─ 默认内嵌于 API 进程（HISPLATFORM_EMBEDDED_SCHEDULER=true）：
  │         ├─ RunScheduler：排队、并发限制、GPU 选择、取消、参数扫描
  │         ├─ RetentionWorker：启动后执行并每 6 小时清理过期数据
  │         └─ AlertWorker：周期检查磁盘/对象存储/DB 并发送告警 Webhook
  ├─ 认证与账号：会话 Cookie、MFA（TOTP/恢复码）、OIDC SSO（PKCE/JWT）、API Token（hsi_pat_...，read/write/agent scope）
  ├─ 个人 API/LLM 客户端（services/agent/llm_*）：加密配置、用量账本、预算控制
  ├─ 外部 Agent 接入：POST /api/mcp（Streamable HTTP / 121 语义化工具 + 3 通用发现/调用工具覆盖全部 /api REST，进程内 ASGI 转发）与 /api/agent/gateway/v1/*（OpenAI 兼容网关/个人账本；services/agent/llm_gateway.py、api/mcp.py）
  ├─ 平台原生智能体（services/agent/personal_agent.py）：会话/消息入库、JSON-Action 工具循环、个人 API 计费
  ├─ 流程智能体（services/agent/workflows.py）：论文/数据集/模型/实验 AI 操作
  ├─ 基准/实验包/可视化/通知/加密（services/benchmarks.py、repro.py、visualization.py、notifications.py、storage_crypto.py）
  └─ runner 子进程（python -m hsi_platform.runner）
       ├─ 原生训练/推理（training/，PyTorch 与 SVM joblib）
       └─ 外部模型子进程（services/runner_external.py + adapters/*.yml，含可选推理入口；默认 Docker 沙箱）
```

更完整的组件、数据流、47 张表说明和部署边界见 [docs/architecture.md](docs/architecture.md)；外部 Agent 接入、MCP 工具与个人模型网关见 [docs/external-agent.md](docs/external-agent.md)；服务器部署步骤见 [docs/deployment.md](docs/deployment.md)；多节点/独立 Worker/负载均衡与扩展边界见 [docs/scaling.md](docs/scaling.md)。

## 目录结构

```text
HISplatform/
├── backend/hsi_platform/
│   ├── main.py                 # FastAPI 应用、静态页面、SPA 回退、后台线程启动
│   ├── config.py               # pydantic-settings 配置（HISPLATFORM_*，含安全/可观测性/限流/配额/备份/加密/OIDC/通知/Worker）
│   ├── db.py                   # SQLite 引擎、会话、PRAGMA、Alembic 初始化/旧库兼容
│   ├── models.py               # SQLAlchemy 3NF 模型（47 张表）
│   ├── schemas.py              # 请求/响应 Pydantic 模型
│   ├── runner.py               # 单个 run 的子进程入口（训练/推理分派）
│   ├── worker.py               # 独立 Worker 入口（python -m hsi_platform.worker）
│   ├── catalog.py              # 已知数据集目录与类别名
│   ├── data/
│   │   └── reference_protocols.json
│   ├── api/                    # system/datasets/models/runs/groups/comparisons/papers/knowledge/auth/users/agent/mcp（api/mcp.py）/observability/benchmarks/visualization 等路由
│   ├── services/               # 对象存储、入库、split、调度、适配器、论文库、知识图谱、agent（含 services/agent/llm_gateway.py、llm_*/workflows/personal_agent）、mfa、oidc、notifications、visualization、benchmarks、repro、storage_crypto、worker_lock、observability、rate_limit、quotas、maintenance、retention
│   └── training/               # 原生模型、pipeline、trainer、inference、metrics
├── frontend/
│   ├── components/             # BoardUI 免费组件（源码自有，@/ 别名引用），含 agent 页面组件（ExternalAgentPanel 等）
│   ├── pages/                  # Dashboard/Datasets/Models/Papers/Knowledge/Agent/Benchmark/Runs/NewRun/Compare/...
│   ├── lib/                    # REST + SSE 客户端、agent-chat、external-agent、benchmark、compare、params、visualization、error-reporting、llm 格式化、storage 与格式化工具
│   ├── src/
│   │   ├── layout/AppFrame.tsx # 侧栏 + 面包屑 + 页面头部 + 内容居中
│   │   ├── auth/               # 登录（MFA/OIDC）、AuthContext、mfa-policy 与测试
│   │   └── components/         # 图表、运行表格、ErrorState、DiskWarning、ErrorBoundary、ExternalAgentPanel、compare/datasets/models 弹窗与面板、MFA/API Token/通知/分类图/光谱曲线/split 地图组件等
│   ├── scripts/ui-smoke.mjs    # Playwright 页面验收（22 个页面/场景，含 /benchmark 与 /agent）
│   ├── styles/globals.css      # BoardUI 设计 token
│   ├── vitest.config.ts        # vitest 配置（npm test；npm run test:coverage 含覆盖率门槛）
│   └── vite.config.ts          # 开发端口 5174，代理 /api -> 127.0.0.1:8010；构建拆包配置
├── sdk/                        # Python SDK（HSIClient/HSIClientError）、CLI（hsi_client.py）与 MCP stdio 桥接（hsi_mcp.py、README.md）
├── adapters/                   # 外部模型 YAML 适配器（指向 vendor 源码副本）
├── vendor/models/              # 19 个外部模型的源码副本（不含数据/权重/输出）
├── deploy/
│   ├── install-systemd.sh      # systemd/logrotate/可选 nginx/--with-worker 安装脚本（--dry-run 等）
│   ├── systemd/                # hisplatform.service / backup service / timer / worker unit / API worker drop-in 模板
│   ├── nginx/                  # hisplatform.conf.in（TLS 反代）与 hisplatform-lb.conf.in（负载均衡）
│   ├── logrotate/              # hisplatform.in（var/logs/*.log 轮转）
│   ├── docker/model-runner/    # 外部模型运行时 Dockerfile（默认 Docker 沙箱）
│   └── README.md               # 部署模板说明
├── alembic.ini                 # Alembic 配置（数据库 URL 由 config.py 解析）
├── migrations/                 # Alembic 迁移脚本（0001–0005，最终 47 张 ORM 业务表）
├── scripts/                    # 环境、MinIO、启动/停止、数据入库、backup/restore、check_consistency、export_openapi
├── scripts/README.md           # 脚本索引与说明
├── tests/                      # pytest 自动化测试（37 个测试文件、262 个用例）
├── .github/
│   ├── workflows/ci.yml        # CI：后端 pytest+覆盖率 + OpenAPI 检查；前端 lint/test/build；Playwright E2E
│   ├── workflows/security.yml  # CodeQL（python/js-ts）+ PR Dependency Review
│   ├── workflows/release.yml   # v* tag 构建 Python dist + frontend-dist.tar.gz 并发布 Release
│   ├── dependabot.yml          # pip/npm/github-actions/docker 依赖更新
│   └── constraints.txt         # CI 关键包固定版本
├── docs/
│   ├── architecture.md         # 架构、数据流、3NF 表、可观测性/安全/个人 API、部署
│   ├── deployment.md           # 服务器部署手册（systemd/nginx/TLS/备份/监控/排障）
│   ├── scaling.md              # 多节点、独立 Worker、负载均衡、PostgreSQL 与扩展边界
│   ├── external-agent.md       # 外部 Agent 接入、Token scope、MCP 工具、个人模型网关与排障
│   ├── backup-restore.md       # 备份、恢复、一致性巡检与密钥备份
│   ├── model-matrix.md         # 模型就绪与能力矩阵
│   ├── openapi.json            # OpenAPI 契约快照（118 paths / 193295 bytes）
│   └── report/                 # 组会汇报材料：讲稿、截图、五张图（drawio / png / svg）
├── 日志/                       # 编号工作日志
├── var/                        # 本地运行时目录（gitignore，含 backups/、objects/、agent-llm.key、storage-encryption.key、worker.lock 等）
├── data/
│   ├── dataset/                # 项目内数据集副本（gitignore）
│   ├── literature/             # 模型论文 PDF 本地副本（gitignore；论文库可一键导入）
│   └── tmp/、cache/            # 上传临时目录/缓存
├── CHANGELOG.md                # 更新日志（Keep a Changelog）
├── pyproject.toml
├── environment.txt
└── README.md / README.zh-CN.md
```

`var/`、`data/tmp/`、`.env`、`*.db`、`frontend/dist/`、`node_modules/` 等已在 `.gitignore` 中排除，不应提交；`var/agent-llm.key` 与 `var/storage-encryption.key` 需单独备份且绝不入库。

## 快速开始

### 前置条件

- Linux x86_64。
- Conda（脚本默认使用 `~/miniconda3`）。
- Node.js 22+ 与 npm（当前环境为 Node 22.20.0、npm 10.9.3）。
- 可选 NVIDIA GPU；没有 GPU 时平台会使用 CPU。
- `tmux`（默认运行器模式；没有 tmux 时会回退到普通子进程）。
- 可访问 MinIO 下载地址，或准备本地 `var/bin/minio`；也可以使用本地对象存储回退。

### 1. 获取代码并准备配置

```bash
git clone https://github.com/STEYZJ/HISplatform.git
cd HISplatform
cp .env.example .env
```

编辑 `.env`，至少确认：

- `HISPLATFORM_MINIO_*`：MinIO 地址、bucket、访问凭据；不要沿用示例凭据做非本地部署。
- `HISPLATFORM_DATASET_SOURCE_ROOT`：项目内数据集根目录，默认 `data/dataset`。
- `HISPLATFORM_EXTERNAL_REPOS_ROOT`：项目内对比模型源码目录，默认 `vendor/models/compare`。
- `HISPLATFORM_API_PORT`：默认 8010。
- `HISPLATFORM_DATABASE_URL`：默认 `sqlite:///var/hsi.db`。

本地 `.env` 包含环境相关的外部数据路径，已被 `.gitignore` 排除，不要提交。

### 2. 创建 Python 环境

```bash
bash scripts/setup_env.sh
```

该脚本会：

- 如果 `hsi-platform` conda 环境不存在，则从本机已有的 `HIS_test` 克隆。
- `pip install -e ".[dev]"` 安装平台和开发依赖。
- 检查 PyTorch 与 CUDA。
- 如果 `frontend/node_modules` 不存在，执行 `npm install`。

如果你的机器没有 `HIS_test` 环境，请手动创建：

```bash
conda create -n hsi-platform python=3.10 -y
conda activate hsi-platform
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

精确版本参考 [environment.txt](environment.txt)。

### 3. 安装并启动 MinIO

```bash
bash scripts/setup_minio.sh
```

脚本会把 MinIO 二进制下载到 `var/bin/minio`。`scripts/start.sh` 会自动调用 `scripts/start_minio.sh` 启动 MinIO：

- S3 地址：`127.0.0.1:9000`
- 控制台：`127.0.0.1:9001`
- 数据目录：`HISPLATFORM_MINIO_DATA_DIR`，默认 `var/minio-data`（项目内，已 gitignore）

如果不需要 MinIO，可在 `.env` 中设置：

```bash
HISPLATFORM_STORAGE_BACKEND=local
```

对象会写入 `var/objects/`。

### 4. 导入数据集

数据集默认从项目内 `data/dataset/` 读取（已 gitignore，不随仓库分发）。首次部署时把原始数据集复制进来，例如：

```bash
mkdir -p data
rsync -a --exclude='.git' ../lab/Mamba_test/dataset/ data/dataset/
```

也可以把 `HISPLATFORM_DATASET_SOURCE_ROOT` 指向别的目录，但平台不会写回该目录。

推荐先激活环境，再从项目根目录执行：

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
python scripts/ingest_all_datasets.py
```

常用参数：

```bash
# 指定源目录
python scripts/ingest_all_datasets.py --source ../path/to/datasets

# 只导入指定目录名
python scripts/ingest_all_datasets.py --only Indian_pines PaviaU

# 已有数据集也创建新版本
python scripts/ingest_all_datasets.py --force
```

也可以直接使用页面“数据集 → 从源目录入库”，或上传文件 / 压缩包。

### 5. 启动平台

```bash
bash scripts/start.sh
```

脚本会：

1. 激活 `hsi-platform` 环境并加载 `.env`。
2. 启动 MinIO（`HISPLATFORM_STORAGE_BACKEND=minio` 时）。
3. 如果 `frontend/dist/index.html` 不存在，执行 `npm install && npm run build`。
4. 启动 uvicorn 并等待 `/api/health` 通过。

访问：

- 平台页面：<http://127.0.0.1:8010>
- API 文档：<http://127.0.0.1:8010/api/docs>
- 健康检查：<http://127.0.0.1:8010/api/health>

停止：

```bash
bash scripts/stop.sh
```

### 开发模式

```bash
bash scripts/dev.sh
```

开发模式启动 MinIO、Vite（5174）和带 `--reload` 的 API。开发模式 API 与 Vite 代理均使用 8010；如果修改 `.env` 端口，请同步修改 `frontend/vite.config.ts`。

### 手动启动后端

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

如果包没有以 editable 模式安装，可在项目根目录使用：

```bash
PYTHONPATH=backend uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

### 服务器部署

生产/实验室服务器建议使用 `deploy/` 下的 systemd + nginx 模板和安装脚本，而不是长期依赖 `scripts/start.sh`：

```bash
# 预览渲染结果（不写 /etc，不需要 root）
bash deploy/install-systemd.sh --dry-run

# 正式安装（需 root；按需加 --with-nginx、--with-worker、--server-name、--ssl-cert/--ssl-key 等）
sudo bash deploy/install-systemd.sh --with-nginx --with-worker --server-name <域名或IP> \
  --ssl-cert <证书路径> --ssl-key <私钥路径>
```

完整前置条件、TLS 证书、防火墙、升级回滚和排障步骤见 [docs/deployment.md](docs/deployment.md)，多节点/独立 Worker/负载均衡/PostgreSQL 扩展说明见 [docs/scaling.md](docs/scaling.md)，模板占位符说明见 [deploy/README.md](deploy/README.md)。`--with-worker` 会额外安装独立 Worker unit 并把 API 的 `HISPLATFORM_EMBEDDED_SCHEDULER` 置为 `false`。

### 备份、恢复与一致性巡检

```bash
# 备份 SQLite 与对象存储到 var/backups/<UTC时间戳>/（也可设置 HISPLATFORM_BACKUP_BASE）
bash scripts/backup.sh
# 备份成功后仅保留最近 7 份时间戳备份（仅清理 YYYYMMDDTHHMMSSZ 目录，跳过 pre-restore-*）
bash scripts/backup.sh --keep 7

# 停止平台后恢复（恢复脚本拒绝 API/Worker 进程、Worker 锁/PID、queued 等活动 run 或 tmux 会话）
bash scripts/stop.sh
bash scripts/restore.sh var/backups/<UTC时间戳>

# 只读巡检（--json 输出机器可读结果；--fix 只清理未引用且对象缺失的 FileRecord）
python scripts/check_consistency.py
python scripts/check_consistency.py --json

# 预览保留策略清理（过期审计日志、data/tmp、旧日志、终态 run 的 var/work 目录）
python -m hsi_platform.cli prune --dry-run
```

详细步骤、`manifest.json` 校验、预恢复快照、本地/MinIO 对象存储差异和 `--fix` 风险见 [docs/backup-restore.md](docs/backup-restore.md)。保留策略由后台 worker 在 API 启动时运行一次、之后每 6 小时运行一次，默认阈值见“配置说明”。备份不包含 `.env`、凭据、个人 API 加密密钥（`HISPLATFORM_AGENT_SECRET_KEY` / `var/agent-llm.key`）或对象存储加密密钥（`HISPLATFORM_STORAGE_ENCRYPTION_KEY` / `var/storage-encryption.key`），这些密钥需单独备份；启用对象存储静态加密时，备份输出为解密后的明文，除非备份卷/磁盘本身启用加密。

## 配置说明

配置来自 `.env` 和 `HISPLATFORM_*` 环境变量，优先级高于 `config.py` 默认值。

| 变量 | 默认/示例 | 说明 |
| --- | --- | --- |
| `HISPLATFORM_DATABASE_URL` | `sqlite:///var/hsi.db` | SQLite 数据库地址 |
| `HISPLATFORM_STORAGE_BACKEND` | `minio` | `minio` 或 `local` |
| `HISPLATFORM_MINIO_ENDPOINT` | `127.0.0.1:9000` | MinIO S3 地址 |
| `HISPLATFORM_MINIO_ACCESS_KEY` | 本地示例值 | MinIO 访问键；不要提交真实凭据 |
| `HISPLATFORM_MINIO_SECRET_KEY` | 本地示例值 | MinIO 密钥；不要提交真实凭据 |
| `HISPLATFORM_MINIO_BUCKET` | `hsi-platform` | 对象存储 bucket |
| `HISPLATFORM_MINIO_SECURE` | `false` | 是否使用 HTTPS |
| `HISPLATFORM_MINIO_DATA_DIR` | `var/minio-data` | MinIO 数据目录（项目内，gitignore） |
| `HISPLATFORM_DATASET_SOURCE_ROOT` | `data/dataset` | 项目内数据集根目录（gitignore） |
| `HISPLATFORM_EXTERNAL_REPOS_ROOT` | `vendor/models/compare` | 项目内对比模型源码目录 |
| `HISPLATFORM_MAX_CONCURRENT_RUNS` | `1` | 同时运行的 run 数；SQLite 单机建议 1 |
| `HISPLATFORM_DEFAULT_DEVICE` | `auto` | 默认设备 |
| `HISPLATFORM_RUNNER_MODE` | `tmux` | `tmux` 或 `process`；tmux 断线不中断 |
| `HISPLATFORM_TMUX_SESSION_PREFIX` | `hsi-run` | tmux 会话名前缀 |
| `HISPLATFORM_AUTH_SESSION_DAYS` | `7` | 登录会话有效天数 |
| `HISPLATFORM_AUTH_COOKIE_SECURE` | `false` | HTTPS 部署时设为 `true` |
| `HISPLATFORM_SECURITY_HEADERS_ENABLED` | `true` | 开启安全响应头（X-Content-Type-Options/X-Frame-Options/Referrer-Policy/Permissions-Policy/COOP/CSP/HSTS） |
| `HISPLATFORM_CONTENT_SECURITY_POLICY` | 内置默认策略 | 覆盖默认 CSP；`/orca*` 路径自动跳过 CSP |
| `HISPLATFORM_HSTS_ENABLED` | `true` | HTTPS 或 `X-Forwarded-Proto: https` 时下发 HSTS |
| `HISPLATFORM_CORS_ORIGINS` | `[]` | 允许跨域的 origin JSON 数组；同源/开发代理保持空即可 |
| `HISPLATFORM_TRUSTED_PROXIES` | `""` | 逗号分隔可信代理 IP/CIDR；命中时才信任 `X-Forwarded-For`/`X-Real-IP`，同机 nginx 设 `127.0.0.1` |
| `HISPLATFORM_ACCESS_LOG_ENABLED` | `true` | 输出访问日志（不记录 query string） |
| `HISPLATFORM_LOG_JSON` | `false` | 输出单行 JSON 结构日志（含 request_id） |
| `HISPLATFORM_METRICS_ENABLED` | `true` | 开启 Prometheus `/metrics`（关闭返回 404） |
| `HISPLATFORM_METRICS_TOKEN` | `""` | `/metrics` 令牌；空时仅允许回环访问，非空时需 `Authorization: Bearer`（不接受 `?token=`） |
| `HISPLATFORM_ALERT_WEBHOOK_URL` | `""` | 告警 Webhook；空时仅写日志不发送外部请求 |
| `HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS` | `60` | 后台告警检查周期（秒） |
| `HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS` | `300` | 同类型/级别告警的最小发送间隔（秒） |
| `HISPLATFORM_RATE_LIMIT_ENABLED` | `true` | 通用 API 限流总开关 |
| `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE` | `600` | general 桶每分钟上限；0 关闭该桶 |
| `HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE` | `60` | heavy（非 GET 写请求）桶每分钟上限；0 关闭该桶 |
| `HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE` | `30` | upload（上传/导入，含 `/api/runs/import-bundle`）桶每分钟上限；0 关闭该桶 |
| `HISPLATFORM_USER_STORAGE_QUOTA_GB` | `0` | 每用户存储配额（GB，0 不限）；超限 413；模型包暂不计入已用统计 |
| `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER` | `0` | 每用户最大活跃 run 数（queued/starting/running/cancelling，0 不限）；超限 429 |
| `HISPLATFORM_AGENT_SECRET_KEY` | `""` | 个人 API Key/MFA 的 Fernet 加密密钥来源；由 Settings 从进程环境/`.env` 读取（环境变量优先），空时使用/生成 `var/agent-llm.key`（600），需单独备份 |
| `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` | `""` | 允许个人 API Base URL 指向本机/内网/保留地址的主机/IP/CIDR 白名单（逗号分隔）；默认拒绝 SSRF 目标，仅本地模型网关才需显式配置 |
| `HISPLATFORM_MODEL_RUNTIME` | `docker` | 外部模型运行时；默认 `docker` 沙箱，`host` 为受信任主机回退 |
| `HISPLATFORM_EMBEDDED_SCHEDULER` | `true` | API 进程是否内嵌调度器/自动任务/保留/告警；`false` 时由独立 `python -m hsi_platform.worker` 承担 |
| `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED` | `true` | 对象存储写入启用 AES-256-GCM 分块流式加密（HISENC1）；仍可读取旧明文对象 |
| `HISPLATFORM_STORAGE_ENCRYPTION_KEY` | `""` | 对象存储加密密钥来源；空时使用/生成 `var/storage-encryption.key`（600），丢失将无法解密对象，需单独备份 |
| `HISPLATFORM_MFA_ISSUER` | `HISplatform` | TOTP MFA 在认证器 App 中显示的签发方名称 |
| `HISPLATFORM_OIDC_ENABLED` | `false` | 启用 OIDC SSO |
| `HISPLATFORM_OIDC_PROVIDER_NAME` | `SSO` | 登录页 SSO 按钮/提供方显示名称 |
| `HISPLATFORM_OIDC_ISSUER` | `""` | OIDC Issuer URL |
| `HISPLATFORM_OIDC_CLIENT_ID` | `""` | OIDC Client ID |
| `HISPLATFORM_OIDC_CLIENT_SECRET` | `""` | OIDC Client Secret；仅放在本地环境/受限凭据文件，不提交仓库 |
| `HISPLATFORM_OIDC_REDIRECT_URI` | `""` | OIDC 回调地址（需在提供方注册一致） |
| `HISPLATFORM_OIDC_SCOPES` | `openid profile email` | OIDC 请求 scope（空格分隔） |
| `HISPLATFORM_OIDC_AUTO_CREATE_USERS` | `true` | OIDC 首次登录是否自动创建平台用户 |
| `HISPLATFORM_OIDC_DEFAULT_ROLE` | `researcher` | OIDC 自动创建用户的默认角色（researcher/viewer/admin） |
| `HISPLATFORM_OIDC_ADMIN_GROUP` | `""` | 可选：groups claim 命中该组时映射为 admin（多个用逗号分隔） |
| `HISPLATFORM_SMTP_HOST` | `""` | SMTP 主机（用于运行完成/失败邮件通知）；空则不发送邮件 |
| `HISPLATFORM_SMTP_PORT` | `587` | SMTP 端口 |
| `HISPLATFORM_SMTP_USERNAME` | `""` | SMTP 用户名 |
| `HISPLATFORM_SMTP_PASSWORD` | `""` | SMTP 密码；仅放在本地环境/受限凭据文件，不提交仓库 |
| `HISPLATFORM_SMTP_FROM` | `""` | 通知邮件发件地址 |
| `HISPLATFORM_SMTP_STARTTLS` | `true` | SMTP 是否使用 STARTTLS |
| `HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` | `8` | 通知 Webhook/SMTP 请求超时（秒） |
| `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` | `""` | 通知 Webhook 允许指向回环/私网/链路本地/保留地址的主机/IP/CIDR 白名单（逗号分隔）；默认拒绝（SSRF 防护，发送禁用重定向） |
| `HISPLATFORM_BACKUP_BASE` | `var/backups` | 备份基准目录（脚本/systemd 备份 unit 使用） |
| `HISPLATFORM_BACKUP_KEEP` | `0` | 备份默认保留份数；`--keep` 优先，`0` 不清理（systemd 安装默认 7） |
| `HISPLATFORM_LOGIN_MAX_FAILURES` | `5` | 登录限流窗口内最大失败次数；设为 0 可关闭限流 |
| `HISPLATFORM_LOGIN_FAILURE_WINDOW_MINUTES` | `15` | 登录失败滑动窗口长度（分钟） |
| `HISPLATFORM_LOGIN_LOCKOUT_MINUTES` | `15` | 触发限流后的锁定时长（分钟） |
| `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` | `5` | 同一用户名跨 IP 的失败阈值；<=0 禁用 |
| `HISPLATFORM_LOGIN_IP_MAX_FAILURES` | `20` | 同一 IP 跨用户名的失败阈值（防密码喷洒）；<=0 禁用 |
| `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS` | `300` | 会话 `last_seen_at` 写入节流间隔（秒） |
| `HISPLATFORM_DISK_WARN_PERCENT` | `85` | 磁盘使用率警告阈值（百分比） |
| `HISPLATFORM_DISK_CRITICAL_PERCENT` | `95` | 磁盘使用率严重告警阈值（百分比） |
| `HISPLATFORM_AUDIT_RETENTION_DAYS` | `90` | 审计日志保留天数 |
| `HISPLATFORM_LOG_RETENTION_DAYS` | `14` | `var/logs` 旧日志与终态 run 工作目录保留天数 |
| `HISPLATFORM_TEMP_RETENTION_HOURS` | `24` | `data/tmp` 临时文件保留小时数 |
| `HISPLATFORM_API_HOST` | `127.0.0.1` | API 监听地址 |
| `HISPLATFORM_API_PORT` | `8010` | API 端口（`.env` 示例） |

`config.py`、`scripts/start.sh` 与部署脚本默认端口均为 8010；`scripts/start.sh` 和 `scripts/dev.sh` 加载 `.env` 后使用 8010。磁盘水位、登录限流、保留阈值、安全响应头、可信代理、可观测性、API 限流、配额、通知白名单、备份基准/保留份数等都可以在 `.env` 覆盖，修改后重启 API（systemd 用 `systemctl restart hisplatform.service`）。登录/API 限流、告警节流、配额检查锁与 LLM 预算预留状态保存在 API 进程内存中，重启会清空。`HISPLATFORM_AGENT_SECRET_KEY` 请使用随机长字符串并通过环境变量/受限 EnvironmentFile/`.env` 提供（Settings 读取，进程环境变量优先），不要提交到 Git；未设置时自动生成 `var/agent-llm.key`（权限 600），两者都需与数据库备份分开保存。OIDC 账号仅在 ID Token `email_verified=true` 时按邮箱绑定已有账号，不再按用户名自动绑定；未验证邮箱不保存。对象存储加密密钥同理：`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或自动生成的 `var/storage-encryption.key`（权限 600）需单独备份，丢失后加密对象无法恢复；备份输出为解密后的明文，除非备份卷/磁盘本身加密。`HISPLATFORM_OIDC_CLIENT_SECRET` 与 `HISPLATFORM_SMTP_PASSWORD` 同样只通过本地环境/受限文件提供。`HISPLATFORM_EMBEDDED_SCHEDULER=false` 时 API 不再启动内置调度/自动任务/保留/告警，由独立 Worker 进程执行（`var/worker.lock` 保证同机单实例）。多节点、PostgreSQL 与负载均衡部署需先在 staging 验证，见 [docs/scaling.md](docs/scaling.md)。

## 界面页面

| 页面 | 路径 | 主要功能 |
| --- | --- | --- |
| 登录 | `/login` | 密码登录（含 MFA 挑战）；配置 OIDC 后显示 SSO 登录按钮 |
| 仪表盘 | `/` | 数据集/模型/实验计数，对象存储与 GPU 状态、磁盘使用率状态与告警条，最近/运行中/OA 最高的实验，按用户切换的贡献热力图，当前队列（可点击切换调度队列 / tmux 会话，含所属用户） |
| 数据集 | `/datasets` | 搜索、从源目录入库、上传文件或 ZIP/TAR 压缩包（自动解压）、预览缩略图；卡片显示数据集发布时间；管理员可在详情页删除数据集 |
| 数据集详情 | `/datasets/:id` | 多版本切换、形状/波段/类别/标注像素/发布时间、RGB/GT 预览、来源论文、文件列表、split 创建/删除（含比例/固定数量校验）、split 地图 PNG、像元光谱曲线（点击像元查看光谱）、类别名展示与编辑弹窗（名称/描述/备注/默认 patch/类别名）、划分预设选择/保存/删除、「用该版本训练」；可编辑用户可使用「AI 诊断」（个人 API）查看质量问题、风险与建议步骤 |
| 模型库 | `/models` | 按 family 分组；同一基模型下展示不同代码变体（来自模型文件夹）；卡片显示期刊与发表年份；支持关键词、期刊来源、发表年份筛选；同步注册表、模型包导入（仅管理员，同 slug 409 不覆盖）、环境自检 doctor（仅管理员）及结果弹窗；管理员可删除模型（从库移除，历史保留） |
| 模型详情 | `/models/:id` | 来源、入口、Python、适配器、能力、该模型的历史 run、对应文献（标题/作者/期刊/DOI，可打开本地 PDF）、doctor 诊断结果弹窗；可编辑用户可使用「AI 诊断」获取就绪度评估、问题与测试计划 |
| 模型资产 | `/model-assets` | 按基模型分组；支持按基模型、数据集、日期和关键词筛选；展开查看代码变体和模型资产（数据集/种子/参数），查看详情、编辑名称/备注、下载 checkpoint、回到实验；管理员可删除模型资产 |
| 论文库 | `/papers` | 上传单个 PDF 或 ZIP/TAR 压缩包并自动识别元数据与中科院分区；平台按文件 SHA-256、正文指纹、DOI 和标题去重，并提供「检查重复」报告；一键导入 `data/literature/` 已有文献；按期刊、年份、分区、标签、阅读状态和收藏筛选；关键词自动提取，卡片/详情可见，点击卡片关键词填入搜索框；搜索标题、作者、期刊、关键词、摘要、笔记和 PDF 正文，支持模糊匹配；列表每页 18 篇分页；卡片可收藏、编辑和删除 |
| 知识库 | `/knowledge` | 论文—作者—期刊/会议—标签—关键词—年份—分区知识图谱；Obsidian 风格力导向画布，节点可拖拽、关联跟随、平移缩放、标签避让；类型筛选、节点详情、实体索引搜索/分页；每 15 秒自动检查更新；导出 Obsidian 兼容 Markdown 仓库 |
| 智能体 | `/agent` | 支持 `?tab=` 深链；分段：「平台智能体」（默认）按用户保存会话/消息，敏感路径拒绝、CLI 默认只读/按任务受控写，使用个人 API 并计入个人走账；「外部 Agent」展示个人 Token、MCP HTTP/stdio 配置、个人 OpenAI 兼容网关状态/环境变量与边界说明；「Orca 智能体」仅管理员可见/可用，嵌入 Orca 自带完整 Web 客户端（Claude/Codex/OpenCode、终端、worktree、插件等；平台负责运行时检测、仓库注册和配对链接；管理员维护的共享运行时，账号与平台计费独立）；「个人 API 与走账」配置服务商/Base URL/模型/API Key/参考价/币种/月度预算、测试连接、查看个人月度费用与调用明细，管理员可查看全用户分账表；另提供受控的文献补全、数据集桥接和模型诊断 API |
| 论文详情 | `/papers/:id` | 内嵌 PDF 阅读；切换阅读状态、收藏、编辑元数据、编辑并保存阅读笔记；可编辑用户可使用「AI 校对/补全」只补空白字段与建议标签（不覆盖已有字段/status/title/notes）；打开原文/下载 PDF/删除 |
| 实验列表 | `/runs` | 先选模型，再按数据集、日期、状态筛选；搜索覆盖名称、模型、数据集和备注；参数使用可折叠表单，可添加多个参数条件（同时满足）；表头可点击按正序/逆序排序，创建时间显示完整年月日时分秒；模型/数据集、备注分列显示，并支持多选显示列（本地记忆）；管理员可多选批量删除，确认弹窗 5 秒倒计时后按钮才可用；支持实验包 zip 导入 |
| 新建实验 | `/runs/new` | 先按类型筛选并选择模型，再多选该模型支持的数据集（每个数据集分别创建实验），然后选择已有或新建 split（比例/固定数量校验）、动态参数（数字草稿保持 `0.0005`/小数/清空/负数并校验 min/max/step）、seed/重复次数校验、设备、stage/tags/notes；支持参数扫描（sweep，参数笛卡尔积） |
| 实验详情 | `/runs/:id` | OA/AA/Kappa/Best epoch/耗时、资源开销（GPU 显存/利用率、CPU/内存峰值）、训练曲线、逐类精度、混淆矩阵、分类图查看器（缩放/平移/叠加）与 GeoTIFF 标签导出、产物、日志、取消/重试/删除、实验包 zip 导出、按模型能力显示推理按钮（原生 PyTorch/SVM，或已配置 `inference.entry` 的外部模型）；可编辑用户可使用「AI 分析」获取亮点、关注点、后续实验与参数建议 |
| 基准矩阵 | `/benchmark` | 基准矩阵与排行榜（按模型+数据集版本+split 指纹+协议分组）；按指标/数据集/模型家族/日期范围（BoardUI DateRangePicker）等筛选；支持 CSV/Markdown/LaTeX 导出 |
| 实验组 | `/groups/:id` | 多 seed 聚合（mean/std/min/max）与各 run |
| 对比中心 | `/compare`、`/compare/:id` | 支持 `runs`/`groups` 参数、实验组选择/预览；模型 → 实验记录 → 数据集/日期/参数筛选，选 2–8 个 run 或实验组对比指标、曲线、逐类精度、混淆矩阵、分类图和配置差异；已保存对比面板支持查看/删除/导出 JSON/CSV/Markdown，并可填写名称/备注保存当前对比；有加载/错误态与重试 |
| 我的账号 | `/account` | 当前用户资料：显示名称、修改密码（显示统一密码提示）；MFA（启用/恢复码）、个人 API Token（新建/撤销/过期/scope，提供「SDK/CLI（读写）」「外部 Agent 接入（读写+模型网关）」「只读查询」预设）、运行完成/失败通知设置（Webhook 与邮件） |
| 用户与权限 | `/users` | 仅管理员：账号列表、添加用户、角色/状态、重置密码（显示统一密码提示） |
| 操作日志 | `/audit-logs` | 仅管理员：登录/退出、页面读取与写操作日志，按用户、方法、结果、时间筛选 |
| 系统设置 | `/settings` | 平台信息、API/路径、存储用量、磁盘水位状态与告警条、自动任务状态/重试；按后端 schema 动态渲染全部平台设置（含 `off` 等选项），数字设置保留字符串草稿并校验，保存/重试有 busy/错误提示 |

## 典型工作流

### 1. 数据集

- 小数据量或零散文件：页面“数据集 → 上传数据集”，选择 `name`、可选 `slug` 和文件；也可以直接选择 `.zip` / `.tar.gz` 等压缩包，平台会先解压、去掉压缩包顶层的单一目录，再识别其中的 cube/GT。
- 批量本地数据：把数据集目录放在 `HISPLATFORM_DATASET_SOURCE_ROOT` 下，执行 `python scripts/ingest_all_datasets.py`，或页面“从源目录入库”。
- 每个目录会成为一个数据集；目录内自动识别 cube/GT；支持的文件后缀见架构文档。
- 原始数据已复制到项目内 `data/dataset/`（由 `HISPLATFORM_DATASET_SOURCE_ROOT` 指定，已 gitignore）；入库时文件被上传到对象存储，训练缓存放在 `var/cache`。外部原始数据集不会再被写入。
- 入库后检查数据集详情中的形状、类别数、标注像素、预览和 warning。GT 与 cube 空间尺寸不一致会在入库/读取时直接拒绝；非连续 GT 类别编号会自动映射到连续内部标签（类别名/混淆矩阵/推理一致）。

### 2. Split

在数据集详情页创建 split，或在新建实验页直接新建：

- **逐类固定数量**：适合 few-shot/每类 N 样本协议，例如每类 20 个训练样本；可指定每类验证/测试数量，测试留空表示剩余样本。
- **逐类比例**：适合按比例划分，例如 10% 训练、10% 验证、80% 测试。
- **手动每类**：逐类填写训练、验证、测试样本数；测试留空表示该类剩余样本；三类合计不能超过该类像素总数。
- **Reference Protocol**：当前覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou；其他数据集没有内置协议。
- **预定义掩膜**：需要数据集中有 `Train{ N }`/`Test{ N }` 形式的掩膜文件。
- 数据集详情可将当前划分参数保存为预设、选择预设自动填充或删除自定义预设；比例与固定数量输入会校验总和/范围。

没有独立验证集时，平台可以选择“用训练集作为验证集”，但会记录 `val_is_train=True`；训练选择模式会变为 `final`，不会拿测试集挑 epoch。

### 3. Run

新建实验：

1. 先选择模型，可按类型筛选（Transformer、Mamba、CNN、GCN、经典机器学习）；外部模型的可用数据集按 `supported_datasets` 过滤。
2. 勾选一个或多个该模型支持的数据集；每个数据集使用各自最新版本，提交时分别创建实验。
3. 选择已有 split，或新建 split（不选时后端按默认协议自动创建/复用：Botswana、KSC、PaviaU、WHU-Hi-LongKou 用 reference protocol，其余数据集用 10% 训练 / 10% 验证的逐类比例划分）。多数据集时支持自动、百分比和每类固定数量，已有划分/手动每类仅支持单数据集。
4. 调整模型结构参数；训练参数（epochs、batch size、lr、weight decay、scheduler、patience、label smoothing、patch size、PCA、AMP、map_after_train、deterministic 等）统一放在“4 · 实验设置”区，与 seed、设备、备注一起配置；数字参数保留字符串草稿并校验 min/max/step，seed/重复次数有输入校验；训练参数还会在服务端校验。`test_every` 旧字段保留兼容但测试集只在最终模型评估一次。
5. 设置基础 seed、重复次数、设备、stage、tags、notes；如需扫描多组超参数，可启用 sweep（参数笛卡尔积，可指定 `split_id`，未指定时后端自动使用默认 split 并创建一个 RunGroup；对应 `POST /api/runs/sweep`）。
6. 提交后 run 进入 `queued`，调度器按顺序执行，并在独立 tmux 会话中启动 runner；多 seed 自动创建实验组，多数据集会按数据集分别创建实验组。
7. 训练期间可以关闭浏览器或断开 SSH；tmux 会话继续运行。仪表盘“当前队列”可点击切换“调度队列”和“tmux 会话”，并显示对应用户。
8. 完成/失败通知可按用户在账号设置配置 Webhook 与邮件；实验详情可导出实验包 zip（含 `environment.json` 环境快照），在实验列表导入实验包；对应 `GET /api/runs/{id}/bundle` 与 `POST /api/runs/import-bundle`。

运行中可查看实时日志和指标；可取消（先 SIGTERM，后 SIGKILL）；失败后可重试（创建新 run，保留 `parent_run_id`）；完成后可删除（删除对象和数据库记录）。

对已完成训练且声明推理能力的模型可发起推理 run：原生 PyTorch/SVM 可直接从 checkpoint 推理（预处理从 checkpoint 加载并校验波段数；旧 checkpoint 无变换时标记 `legacy_refit`/`legacy_warning`）；请求可选 `split_id`——指定时只在该 split 的 test 像元计算并保存标准 test 指标（`evaluation_scope=test_split`、`split_fingerprint`、`test_samples`），未指定时 `evaluation_scope=full_scene`，全图指标仅存 summary `full_scene_metrics`，不进入测试指标/对比/排行榜；外部模型需要在适配器配置 `inference.entry`（现有 19 个适配器均未配置）。

### 4. 对比

- 在“对比中心”选择最多 8 个已完成 run，或至少 1 个实验组（支持 `/compare?runs=...&groups=...`，实验组可预览）。
- 查看 summary table、训练曲线、逐类精度热图、混淆矩阵、分类图和配置差异。
- 如果所选 run 的 split 指纹不同，会提示“指标不可直接横向比较”；数据集不同也会提示；对比请求会校验并去重 run/group ID。
- 填写名称/备注可保存当前对比；“已保存的对比”面板支持列表/查看/删除及 JSON、CSV、Markdown 导出，之后也可在 `/compare/:id` 打开。
- 在「基准矩阵」`/benchmark` 查看基准矩阵与排行榜，支持 CSV/Markdown/LaTeX 导出（`/api/benchmarks`、`/api/benchmarks/export`、`/api/benchmarks/leaderboard`）。

### 5. 个人 API 与 AI 流程工作流

1. 进入侧栏「智能体 → 个人 API 与走账」，选择服务商（deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom），填写 Base URL、模型、API Key、币种、输入/输出参考价（每百万 token）与月度预算（0 不限），保存配置；API Key 加密保存，界面只显示 `****abcd` 掩码，留空保存会保留旧 Key。
2. 点击「测试连接」会用已保存配置发送一次最小请求（operation=`config:test`），结果展示回复、延迟、token 与估算费用，并计入个人走账。测试连接要求先保存配置。
3. 在论文详情点「AI 校对/补全」、数据集/模型详情点「AI 诊断」、实验详情点「AI 分析」。平台会先创建 `AgentTask`（kind `llm_paper`/`llm_dataset`/`llm_model`/`llm_run`），再用当前用户的个人 API 调用上游模型，并把本次用量与费用独立写入 `agent_usage_events`。论文工作流只填空白的 authors/venue/year/doi/abstract，并最多添加 5 个不重复建议标签，**不覆盖已有字段，不修改 status/title/notes/url**；API 调用 `POST /api/agent/workflows/paper/{id}?apply=false` 可只预览建议。
4. 结果弹窗展示摘要、诊断/分析条目、建议标签/笔记、已写回字段与本次 token/费用；失败提示会把 400（未配置/停用/Key 解密失败）/402（月度预算用尽）/404（目标不存在）/502（上游服务异常）转成中文引导。
5. 「我的走账」按月展示请求数、token、估算费用、预算进度与调用明细；管理员额外看到「管理员走账总览」，按用户汇总配置、本月费用/预算使用、累计费用与最近使用时间。费用是按配置参考价估算，实际扣费以服务商账单为准。
6. 个人 API 用于平台流程智能体、`/api/agent/llm/*`、平台原生智能体对话、已配置个人 API 的后台自动任务以及外部 Agent 个人模型网关（仅 OpenAI 兼容服务商）；Orca 页签的内嵌客户端仍使用服务器上的共享 Orca 运行时进行对话/终端操作，其运行时账号与计费与平台相互独立。

### 6. 平台原生智能体、账号安全与 SDK

1. 进入侧栏「智能体 → 平台智能体」创建聊天会话；会话与消息按用户保存到数据库，模型调用使用当前用户个人 API 并写入个人走账。后端 JSON-Action 工具循环可列出/读取文件（`var/` 仅放行 `var/model_packages` 与任务工作目录，拒绝密钥/凭据文件）、白名单写入 `adapters/`、`vendor/models/`、`var/model_packages/` 与任务目录、执行只读 CLI（overview/health；models list|analyze；datasets list|compatibility；papers missing|context），并以 `finish` 结束。
2. 后台自动任务（文献补全、模型包适配、数据集桥接、数据集脚本）在创建者配置了个人 API 时使用创建者个人 API，否则回退 ZCode；任务队列原子抢占 queued->running，重启时 attempts<2 的 running 任务重新排队、达到上限标 failed；各任务类型只允许对应受控写 CLI（literature: papers enrich/apply；model_import/dataset_script: models doctor；dataset_bridge: datasets bridge）；重试任务仅创建者或管理员可调用。
3. 在「我的账号」启用 MFA（TOTP，保存恢复码）、管理 API Token（`hsi_pat_...`，scope 为 `read`/`write`/`agent`，新建时可选「外部 Agent 接入」「只读查询」等预设，支持过期/撤销）、配置通知（Webhook 和/或 SMTP 邮件，分别开关成功/失败通知，接口 `/api/auth/notifications`）。
4. 如需 OIDC 单点登录，由管理员配置 OIDC 环境变量后在登录页使用 SSO 按钮（PKCE、JWT 校验、可选自动创建用户、管理员组映射）。真实外部 OIDC/SMTP 流程需在目标环境实测。
5. 脚本集成可在「我的账号」创建 API Token，并使用 `sdk/` 中的 `HSIClient` 或 `sdk/hsi_client.py` CLI（health、runs、datasets upload、benchmarks、bundle 等）；`/api/v1/...` 可作为 `/api/...` 的版本化别名，响应头返回 `X-API-Version: v1`。Token 只在创建时显示一次明文，请勿提交到仓库。

### 7. 外部 Agent 接入

面向用户在自己电脑上安装的 Agent（Orca、Claude Code、Codex、OpenCode 等），服务器不需要运行每用户 Agent 运行时；完整说明、配置示例与排障见 [docs/external-agent.md](docs/external-agent.md)。

1. 先登录独立多用户账号，并在「智能体 → 个人 API 与走账」配置个人模型 API（走平台网关时需 OpenAI 兼容服务商；Anthropic/Google 等可让 Agent 直连自己的账号）。
2. 在「我的账号 → API Token」新建 Token 并选择「外部 Agent 接入（读写 + 模型网关）」预设（`read,write,agent` scope）；Token 明文只显示一次。旧的 `read,write` Token 仍可用于普通 API/SDK，但不能调用 MCP 或模型网关。
3. 连接平台工具：支持 Streamable HTTP 的 Agent 配置 `POST https://<平台域名>/api/mcp`，请求头 `Authorization: Bearer hsi_pat_...`（协议 2024-11-05/2025-03-26/2025-06-18）；只支持 stdio 的客户端使用仓库自带零第三方依赖桥接 `python sdk/hsi_mcp.py`（环境变量 `HISPLATFORM_BASE_URL`/`HISPLATFORM_TOKEN`，或 `--base-url`/`--token`/`--timeout`）。MCP 提供 121 个语义化工具（OpenAPI 自动生成 schema，覆盖数据集/模型/实验/基准/论文/系统/用户/个人 API/智能体/Orca 等全部领域）与 `list_platform_api_endpoints` / `describe_platform_api_operation` / `platform_api_request` 通用工具（可发现并调用任意 `/api/**` REST，支持 JSON/query/Base64 multipart 文件上传）；调用以 Token 所属用户身份执行，viewer 只能使用读工具，管理员接口按角色鉴权，写操作还受配额、限流与审计约束。
4. 可选模型网关：把 OpenAI 兼容 Agent 的 Base URL 指向 `https://<平台域名>/api/agent/gateway/v1`，API Key 填个人 Token（`hsi_pat_...`，不是上游 Key），模型名填个人配置中的模型；`GET /models` 与 `POST /chat/completions` 代理到用户保存的个人模型 API，支持 `tools`/`tool_choice` 与 SSE 流式，成功/失败调用写入 `agent_usage_events` 并受月度预算约束（超预算 402）。
5. 「智能体 → 外部 Agent」分段会展示 Token 要求、MCP HTTP/stdio 片段、网关状态与环境变量，并可跳转账户设置或管理个人 API；`GET /api/agent/external/config`（仅编辑者）返回不含密钥的连接配置。内嵌「Orca 智能体」页签仍是管理员维护的共享运行时（仅管理员可见/可用，接口/代理/WS 非管理员 403/1008），与个人账本独立；MCP 的 Orca 工具、模型包导入/doctor 仅管理员，`retry_agent_task` 仅创建者或管理员。

## 模型集成状态

### 原生模型（已实现）

| slug | 名称 | family | 输入 | 后端 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `svm` | SVM (RBF) | Classical | 像素光谱 | scikit-learn | 可用（训练与 joblib 推理） |
| `mlp` | MLP | Classical | 像素光谱 | PyTorch | 可用 |
| `cnn1d` | 1D-CNN | CNN | 像素光谱 | PyTorch | 可用 |
| `cnn2d` | 2D-CNN | CNN | patch（默认 PCA 30） | PyTorch | 可用 |
| `cnn3d` | 3D-CNN | CNN | patch3d（默认 PCA 30） | PyTorch | 可用 |
| `hybridsn` | HybridSN | CNN | patch3d（默认 PCA 30） | PyTorch | 可用 |

原生模型在应用启动时由 `sync_native_models()` 写入/更新 `models` 表；默认参数和参数 schema 来自 `training/native_models.py`，通用训练参数来自 `services/model_registry.py`。所有原生模型的 `capabilities.inference` 均为 true；SVM 使用 joblib，新 checkpoint 为带预处理元数据的字典并兼容旧裸 SVC。

### 外部模型（19 个适配器）

> 逐模型状态与能力矩阵见 [docs/model-matrix.md](docs/model-matrix.md)。

| slug | 模型 | 支持数据集 | 结果来源 | checkpoint | 分类图 |
| --- | --- | --- | --- | --- | --- |
| `cspt` | CSPT | 4 个统一数据集 | summary.json | 有 | 无 |
| `cspt2` | CSPT2 | 4 个统一数据集 | summary.json + npz | 无 | 无 |
| `wd_ssmamba` | WD-SSMamba | 6 个 | summary.json | 有 | 有 |
| `no_code_mscdm` / `bissformer` / `s2dbft` / `miefsl` / `plgcn` / `dbhgcn` | NoCode 复现 | 4 个统一数据集 | metrics.json | 有 | 无 |
| `dgfnet` | DGFNet | 4 个统一数据集 | summary.json | 有 | 有 |
| `ssefn` | SSEFN | 4 个统一数据集 | result.txt | 有 | 有 |
| `hgtfn` | HGTFN | 4 个统一数据集 | summary.json | 有 | 有 |
| `scmt` | SCMT | 4 个统一数据集 | recorder JSON | 无 | 有 |
| `cscanet` | CSCANet | 7 个 | report txt | 有 | 有 |
| `dbmgnet` | DBMGNet | 4 个统一数据集 | stdout/log | 有 | 无（训练模式） |
| `spectralformer` | SpectralFormer | 4 个统一数据集 | summary.txt | 无 | 有 |
| `ss_mamba` | SS-Mamba | 8 个 | `_end.txt` | 无 | 有 |
| `mamba_in_mamba` | Mamba-in-Mamba | 6 个 | stdout | 有 | 有 |
| `ieee_tgrs_gcn` | miniGCN | 4 个统一数据集 | metrics.json | TF ckpt | 有 |

- 模型库中的“源码 / 复现”标签由 `code_availability` 决定：`source` 表示论文或作者已公开官方源码，`reproduction` 表示没有公开源码、按论文复现。原生模型在 `training/native_models.py` 中声明，外部模型在适配器 YAML 中声明。
- 外部模型训练依赖各自仓库的 Python 环境（默认 `Mamba_test`）和入口；平台不修改外部源码，不把外部依赖安装进 `hsi-platform`。
- GCN 需要 TensorFlow 1.x 兼容环境（`$HOME/lab/.venvs/compare_tf`），当前 `doctor` 已通过并完成 CPU 1 epoch smoke；GPU 受 TF/CUDA 兼容性限制，默认 CPU。
- 外部模型的 checkpoint 推理目前不统一；平台对原生 PyTorch/SVM 提供 checkpoint 推理，并为外部模型提供可选 `inference:` 扩展点（入口、checkpoint 参数、命令行 flag 覆盖、标签图/分类图 glob）。目前 19 个适配器都没有配置 `inference:` 且 `capabilities.inference: false`，因此尚不支持外部模型推理；需逐个配置 `inference.entry` 并在真实模型上验证。
- 具体接入步骤见下一节。

## 模型资产与容器运行

### 模型资产

- 每个 `completed` 的训练 run 自动生成一个 `model_assets` 记录，绑定 best checkpoint（无 checkpoint 的模型允许为空）。
- 资产名称可编辑，run、checkpoint、指标和 split 指纹保持不变；同一 run 只允许一个资产。
- 有资产关联的 run 不能直接删除，需先删除资产；资产删除不会删除训练记录或权重文件。
- 页面：`/model-assets`，默认按基模型分组；展开后先列出代码变体，再列出实验记录（数据集/种子/参数）。页面支持按基模型、数据集、日期和关键词筛选。接口：`GET /api/model-assets/groups`、`GET/PATCH/DELETE /api/model-assets`，列表支持 `model_id`、`base_model`、`dataset_id`、`date_from`、`date_to`、`q` 过滤；历史数据仍保留 `stage` 字段供 API 查询。

### 容器化外部模型

外部模型的兼容性问题可通过 Docker 运行时隔离：

```bash
# 1) 构建镜像（会把本机 Mamba_test 环境 conda-pack 后放进镜像）
./scripts/build_model_image.sh

# 2) 在本地 .env 中配置运行时（docker 已是默认）
HISPLATFORM_MODEL_RUNTIME=docker
HISPLATFORM_DOCKER_IMAGE=hsi-model-runner:cu118
HISPLATFORM_DOCKER_PYTHON=/opt/env/bin/python

# 3) 重启平台（脚本会自动用 sg docker 处理旧 shell 组）
./scripts/start.sh
```

平台默认使用 `HISPLATFORM_MODEL_RUNTIME=docker` 沙箱（主机运行时仍可作为受信任回退）。本机已实际构建 `hsi-model-runner:cu118`（15.9GB），并在容器内验证 `torch 2.3.1+cu118 / CUDA True / 2 GPUs`；CSPT2 已通过 Docker 运行时完成 1 epoch 训练、结果解析和产物上传；GCN 适配器显式 `runtime: host` 使用 TF venv。

- 运行时使用 `docker run --rm --network=none --ipc=private --cap-drop=ALL --security-opt=no-new-privileges --read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g --pids-limit 512`（CUDA 时加 `--gpus all`，非 root 用户），仅挂载模型源码只读、数据只读、适配器 `sandbox_links` 只读与 run 工作目录读写；不再挂载整个仓库或使用 `--ipc=host`，并过滤 `docker_extra_args` 中的危险覆盖参数；容器镜像只提供环境，模型代码来自平台副本。
- 镜像基于本地 `ubuntu:24.04` + conda-pack 的 `Mamba_test` 环境（避免构建时访问镜像仓库），CUDA 用户态库来自 conda 环境，NVIDIA runtime 注入驱动；GCN 的 TensorFlow 环境不在该镜像中，继续用 host。
- 本机用户已加入 `docker` 组；旧 shell 可通过脚本自动 `sg docker` 或重新登录。Docker 根目录剩余空间较紧（约 12GB），如后续构建更多镜像，建议把 Docker data-root 迁到空闲空间更大的分区或清理未使用镜像。
- 未启用 Docker 时显式设置 `HISPLATFORM_MODEL_RUNTIME=host`，沿用 `Mamba_test` 环境（仅作为受信任环境回退）。

### 拖拽导入

- 数据集：在「数据集」页把文件拖到页面任意位置，松开后自动打开上传并入库。
- 模型包：在「模型库」→「导入模型包」中拖入 `.zip`（仅管理员），压缩包需含 `adapter.yaml`（或 `model.yaml`）和入口代码；平台会安全解压到 `var/model_packages/<slug>` 并登记适配器，同 slug 已存在时返回 409 不覆盖；doctor 仅管理员且隔离子进程执行。自动生成清单的智能适配预留为 agent 扩展点。

### 历史实验结果导入

原研究目录中的实验结果可以批量导入平台，源目录只读：

```bash
# 先扫描，不写入；输出按模型/数据集统计和预计产物大小
python scripts/import_history.py --dry-run

# 写入数据库并把结果文件复制到 MinIO；可先小批量验证
python scripts/import_history.py --apply --limit 20
python scripts/import_history.py --apply
```

- 默认扫描 `../lab/Mamba_test`、`../lab/对比模型`、`../lab/对比结果`。
- 支持 `summary.json` 和 `metrics.json` 两种结果格式；自动识别模型、数据集、seed、OA/AA/Kappa、逐类指标和混淆矩阵。
- 默认排除 backup、legacy、smoke、probe、debug、worktree、scratch、demo 等目录。
- 结果文件、日志、分类图、混淆矩阵和 checkpoint 复制到 `runs/<id>/...`；有 checkpoint 的训练会生成模型资产。
- 每次导入用结果文件内容和路径生成 `[history:<key>]` 去重键，重复执行不会重复导入。
- 导入的 run 使用 `imported` 标签，可按模型/数据集/seed 参与对比。

## 用户与权限

- **首次访问**：如果 `users` 表为空，页面显示「创建管理员」；创建后自动登录。
- **角色**：
  - `admin`：用户管理、模型同步、模型包导入/doctor、共享 Orca、所有创建/修改/删除操作；
  - `researcher`：创建数据集、实验和对比等，不能管理用户或导入模型包/执行 doctor，不能使用共享 Orca；
  - `viewer`：只读；可以查看数据、实验、对比、模型和文献，不能提交写操作。
- **登录与 MFA/OIDC**：`POST /api/auth/login` 设置 HttpOnly Cookie；默认 7 天有效；启用 MFA 的账号登录时进入 TOTP/恢复码挑战。登录失败按「客户端 IP + 用户名」「全局用户名」「全局 IP」三个内存滑动窗口桶计数：默认 15 分钟内同一 (IP, 用户名) 失败 5 次、全局用户名失败 5 次、全局 IP 失败 20 次（`HISPLATFORM_LOGIN_MAX_FAILURES` / `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` / `HISPLATFORM_LOGIN_IP_MAX_FAILURES`）即锁定 15 分钟；触发时返回 429 + `Retry-After`，成功登录会清除该 (IP, 用户名) 与用户名的失败计数（保留 IP 桶防止喷洒计数被自有账号重置）。配置 OIDC 后登录页显示 SSO 按钮，走 PKCE 授权码流程并校验 JWT，可选自动创建用户（`HISPLATFORM_OIDC_AUTO_CREATE_USERS`、`HISPLATFORM_OIDC_DEFAULT_ROLE`）与管理员组映射（`HISPLATFORM_OIDC_ADMIN_GROUP`）；仅 `email_verified=true` 时按邮箱绑定/更新已有账号，不再按用户名自动绑定，未验证邮箱不保存，已绑定 `sub` 始终复用。修改密码、启用/停用 MFA、管理员重置密码会撤销该用户其他会话（保留当前会话）。
- **账号安全与 API Token**：账号设置可启用/停用 TOTP MFA 并查看恢复码、创建/撤销个人 API Token（`hsi_pat_...`，scope 仅允许 `read`/`write`/`agent` 并校验规范化，默认 `read,write`，新建提供「外部 Agent 接入」`read,write,agent` 与「只读查询」`read` 预设；支持过期时间，明文只在创建时返回一次，平台保存摘要与前缀；`Authorization: Bearer` 可访问受保护 API，`require_user` 对 GET/HEAD/OPTIONS 要求 `read`、其他方法要求 `write`（`/api/mcp` 由工具级 scope 处理），viewer 的 Token 仍只读；MCP 与模型网关还需 `agent` scope 及真实账号 ID），配置运行完成/失败通知（Webhook 与 SMTP 邮件，`/api/auth/notifications`）。
- **密码提示**：`/api/auth/status` 返回 `password_hint`（“密码至少 8 位，建议 12 位以上并混合大小写字母、数字和符号”），登录、创建管理员、我的账号和用户管理页面显示该提示。
- **活跃时间**：每次请求更新 `user_sessions.last_seen_at`，写入按 `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS`（默认 300 秒）节流，避免高频轮询写 SQLite。
- **用户管理**：管理员从左下角团队菜单进入「用户与权限」独立页面，添加用户、调整角色、停用账号和重置密码；侧栏导航不单列入口。点击左下角头像直接进入「我的账号」。
- **实验室共享**：数据集和模型库对登录用户共享；实验记录显示创建者；所有写操作经过后端角色校验，不能仅靠隐藏按钮。
- **接口**：`/api/auth/*`、`/api/users` 为认证/用户接口；其余 `/api/*` 需要登录或 Bearer Token（`POST /api/mcp`、`/api/agent/gateway/v1/*` 还需要 `agent` scope，网关/外部配置仅编辑者可用；模型包导入/doctor 与共享 Orca 接口/代理仅管理员；`retry_agent_task` 仅任务创建者或管理员），`/api/v1/...` 为 `/api/...` 的透明别名并返回 `X-API-Version: v1`；`/api/health`、`/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`、`/api/health/detailed`、`/metrics`（按规则）与 `POST /api/client-errors` 保持公开。`/api/system` 的 `security` 段与 `warnings` 汇总当前安全配置风险。
- **配额**：`GET /api/auth/quota` 返回当前用户存储已用/配额/剩余与数据集/run/论文分类明细，管理员可传 `user_id` 查询他人；超存储配额返回 413，超每用户活跃 run 并发返回 429。
- **个人 API 与走账**：每个编辑者（admin/researcher）可在「智能体 → 个人 API 与走账」配置个人模型 API；只读用户不能配置或调用，管理员可查看全用户走账总览。API Key 用 Fernet 加密存于 `user_llm_configs`，密钥来自 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`（权限 600），接口只返回 `****abcd` 掩码；每次调用（成功或失败）写入 `agent_usage_events`，按 UTC 自然月统计预算，超预算返回 402。个人 API 用于平台工作流、`/api/agent/llm/*`、平台原生智能体对话、已配置个人 API 的后台自动任务及外部 Agent 个人模型网关（仅 OpenAI 兼容服务商）；内嵌 Orca 自身对话使用其独立运行时账号与计费。
- **平台原生智能体**：`/agent` 默认分段，按用户保存会话/消息；工具循环仅允许列出/读取文件（`var/` 仅 `var/model_packages` 与任务目录）、白名单目录写入与受限白名单 CLI（默认严格只读，后台任务按 `task_kind` 受控写）；不受信任的模型输出仍受后端白名单限制。后台自动任务优先使用创建者个人 API，未配置时回退 ZCode（环境净化）；任务队列原子抢占、重启时 attempts<2 重新排队/达到上限失败。`retry_agent_task` 仅任务创建者或管理员。
- **外部 Agent**：用户自装 Agent 通过个人 API Token（需 `agent` scope；调用 MCP 时 viewer 可用读工具，写工具受角色限制；模型网关与外部配置仅编辑者可用）操作平台；`POST /api/mcp` 不套用外层编辑写中间件，而是在工具转发到既有 REST API 时复用角色/配额/限流/审计；模型包导入/doctor 与 Orca 工具仅管理员，共享 Orca 接口/代理/页签仅管理员；`GET /api/agent/external/config` 仅供编辑者读取不含密钥的连接配置。
- 密码使用 PBKDF2-SHA256 加盐哈希，用户和会话分别存于 `users` / `user_sessions` 表；不在配置文件里保存明文密码。

## 项目边界与只读原则

- **原始数据只读**：外部数据集、模型仓库和历史结果目录只在复制/导入时读取；平台运行默认使用 `data/dataset` 和 `vendor/models/compare`，不写回、不修改原文件。
- **模型代码副本**：19 个外部模型源码复制到 `vendor/models/compare/`，适配器和容器只使用副本；后续适配修改只改副本。
- **结果落在项目内**：SQLite 在 `var/hsi.db`，MinIO 对象在 `var/minio-data/`，本地对象存储在 `var/objects/`，运行工作目录在 `var/work/`，缓存和日志在 `var/cache/`、`var/logs/`，模型包解压在 `var/model_packages/`，个人 API 加密密钥文件在 `var/agent-llm.key`、对象存储加密密钥文件在 `var/storage-encryption.key`（均权限 600），独立 Worker 互斥锁在 `var/worker.lock`；这些目录都在项目内且已 gitignore，密钥文件需单独妥善备份。
- **历史结果复制而非引用**：历史实验的指标写入本项目数据库，结果文件、日志、分类图和 checkpoint 复制进本项目 MinIO；原结果目录保持不变。
- **容器只负责环境**：`hsi-model-runner:cu118` 镜像只提供 Python/CUDA 依赖，不包含也不修改原始模型仓库。

## 数据库与对象存储设计

### 数据库

- SQLite 文件：`var/hsi.db`；WAL 模式，外键开启。
- 47 张 ORM 业务表，按 3NF 拆分：文件、数据集/版本/类别/文件关联、split/参数/逐类统计/划分预设、模型/参数/默认值/能力/属性、run/组/参数/标签/摘要/指标/逐类指标/混淆矩阵/产物/checkpoint/资源开销、论文库/标签/正文、用户/会话、对比/关联/选项、审计日志、agent 适配任务、平台设置、个人 LLM 配置（`user_llm_configs`）、LLM 用量账本（`agent_usage_events`）、个人智能体会话/消息（`agent_chat_sessions`、`agent_chat_messages`）、个人 API Token（`api_tokens`）；MFA/OIDC 字段与通知设置保存在 `users` 表（如 `oidc_subject`、`mfa_enabled`、`mfa_secret_encrypted`、`mfa_recovery_codes`、`notify_webhook_url`、`notify_email`、`notify_on_success`、`notify_on_failure`）。
- 数组和二进制不入库：数据库只保存对象键、SHA-256、大小、业务参数和指标。
- 迁移：`alembic.ini` + `migrations/`（`0001`–`0005`：`0001` 基线创建 42 张 ORM 业务表，`0002_agent_llm` 新增 `user_llm_configs`、`agent_usage_events` 2 张，`0003_personal_agent` 新增个人智能体会话/消息 2 张，`0004_auth_mfa_oidc` 增加 MFA/OIDC 列，`0005_api_tokens_notifications` 新增 `api_tokens` 与通知字段，共 47 张 ORM 业务表；当前本地库 `alembic_version=0005`，连同 `alembic_version` 共 48 张 SQLite 表）。`init_db()` 对空库执行 `upgrade head`，对没有 `alembic_version` 的旧库先补齐历史列/索引再 `stamp 0001` 并继续 `upgrade head`，已有版本则 `upgrade head`。旧库中不属于 ORM 的遗留表（如历史版本的 `agent_sessions`、`agent_messages`）或未引用/缺失的 FileRecord 与孤儿对象不会被自动清理，`scripts/check_consistency.py` 会报告它们；`--fix` 只删除未引用且对象缺失的 FileRecord，遗留表和孤儿对象需人工确认后处理。
- `user_llm_configs` 每用户 1 行（user_id UNIQUE），保存 provider/base_url/model/api_key_encrypted/api_key_last4/价格/币种/月度预算/enabled；`agent_usage_events` 记录每次调用的 provider/model/operation/tokens/费用/币种/价格快照/status/error/request_id/meta/created_at，按 `(user_id, created_at)` 索引（外部 Agent 网关写入 `gateway.chat`/`gateway.chat.stream`）；`agent_chat_sessions`/`agent_chat_messages` 按用户保存平台原生智能体会话与消息；`api_tokens` 保存 Token 名称、摘要、前缀、scope（`read`/`write`/`agent`）、过期时间与撤销/最近使用信息（`scopes` 字段已存在，外部 Agent 接入未新增迁移或表）。
- 完整表清单、字段和关系见 [docs/architecture.md](docs/architecture.md#5-数据库-3nf-设计)。

### 对象存储

默认 bucket：`hsi-platform`。主要 key：

```text
datasets/{dataset_slug}/v{version}/raw/{relative_path}
datasets/{dataset_slug}/v{version}/derived/preview_rgb.png
datasets/{dataset_slug}/v{version}/derived/gt.png
splits/{split_id}/split.npz
runs/{run_id}/checkpoints/{best.pt|last.pt|best.joblib}
runs/{run_id}/logs/train.log
runs/{run_id}/classification_map/classification_map.png
runs/{run_id}/classification_labels/classification_labels.npy
runs/{run_id}/confusion_matrix/confusion_matrix.json
runs/{run_id}/confusion_matrix_image/confusion_matrix.png
runs/{run_id}/history/history.jsonl
runs/{run_id}/config/config.json
runs/{run_id}/summary/summary.json
papers/{uuid}.pdf
```

本地回退时根目录为 `var/objects/`，key 结构相同。对象存储接口提供 `list_keys()` 和 `object_size()`，供备份脚本与一致性巡检枚举对象；备份/恢复与巡检命令见 [docs/backup-restore.md](docs/backup-restore.md)。缓存/工作目录/日志的完整说明见 [docs/architecture.md](docs/architecture.md#6-对象存储布局)。

### 对象存储静态加密

默认对对象存储写入启用 AES-256-GCM 分块流式加密格式 `HISENC1`，对上层对象存储透明：元数据与对象键不变，读取时自动解密，同时兼容读取升级前的明文对象。开关为 `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`（默认），密钥来自 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`，未设置时自动生成 `var/storage-encryption.key`（权限 600）。**丢失密钥意味着已加密对象无法恢复**，请将密钥与数据库/对象备份分开妥善保存；备份输出是解密后的明文，除非备份卷/磁盘自身启用加密；数据库文件的静态加密仍由操作系统/基础设施磁盘加密负责。

## 新增外部适配器

外部适配器是 `adapters/` 下的 YAML 文件（`*.yml` 或 `*.yaml`），平台启动或调用 `POST /api/models/sync` 时加载。最小示例（占位值，按实际仓库修改）：

```yaml
slug: example-net
name: ExampleNet
family: External
description: 外部 HSI 分类模型示例适配器
code_availability: reproduction         # source=论文/作者公开源码；reproduction=按论文复现
source_path: vendor/models/compare/ExampleNet   # 平台内源码副本；用 scripts/vendor_model_code.py 复制
entry: train.py
python_env: your-external-env           # 解析为 ~/miniconda3/envs/<env>/bin/python；也可改用 python: /path/to/python
supported_datasets: ["*"]               # 或 ["PaviaU", "KSC"]
dataset_flag: --dataset
data_root_flag: --data-root             # 外部仓库需要显式数据根时使用
seed_flag: --seed
split_seed_flag: --split-seed           # 可选：单独控制 split seed
split_seed_value: 42
device_flag: --device
device_mode: cuda_index                 # 或 name
output_flag: --output-dir
output_subdir: outputs
cwd_mode: sandbox                       # sandbox 或 repo
fixed_args: []
param_schema:
  - key: epochs
    label: Epochs
    type: int
    default: 100
    min: 1
    cli: --epochs
  - key: lr
    label: Learning rate
    type: float
    default: 0.001
    cli: --lr
result:
  glob: "**/result.json"
  scale: 100
  metrics:
    oa: ["oa", "OA"]
    aa: ["aa", "AA"]
    kappa: ["kappa", "Kappa"]
    per_class: ["per_class_accuracy"]
    support: ["support"]
    confusion: ["confusion_matrix"]
  best_epoch: ["best_epoch"]
artifacts:
  - glob: "**/*.pth"
    kind: checkpoint
  - glob: "**/classification_map.png"
    kind: classification_map
doctor:
  imports: ["torch", "numpy"]
# 可选：外部推理入口；配置 entry 后 capabilities.inference 才为 true
# 现有 19 个适配器均未配置此段
# inference:
#   entry: infer.py
#   checkpoint_flag: --checkpoint         # 默认 --checkpoint
#   labels_glob: "**/classification_labels.npy"
#   map_glob: "**/classification_map.png"
```

接入步骤：

1. 在 `adapters/` 新建 YAML，填写 `slug`、`name`、`source_path`、`entry`；用 `python_env` 指定外部 conda 环境，或用 `python` 指定解释器。
2. 用 `param_schema` 声明参数；需要转成 CLI 的参数加 `cli`。`type` 支持 `int`、`float`、`bool`、`str`、`select`。
3. 用 `dataset_flag`、`data_root_flag`、`seed_flag`、`split_seed_flag`、`extra_seed_args`、`device_flag`、`output_flag`、`run_id_flag` 描述命令行约定；`device_mode=cuda_index` 时平台传入 GPU 索引，`name` 时传入 `cuda`/`cpu`；`split_seed_value` 控制 split seed。
4. 用 `result.glob` 和 `result.metrics` 描述结果 JSON 的路径和字段映射；`scale=100` 表示结果已是百分数，`scale=1` 表示 0–1。
5. 用 `artifacts[].glob` 收集图片、日志、checkpoint 等；`kind=checkpoint` 的产物会写入 `checkpoints` 表。
6. 在模型库页面点“同步模型库”，再由管理员对模型点“环境自检”（doctor，结果弹窗展示检查项）。检查 `models.status` 和 `status_detail`；doctor 仅接受点分模块导入名并在隔离子进程执行。
7. 新建实验时选择该模型；确认 `supported_datasets` 与目标数据集兼容。
8. 先跑一个小数据集/少 epoch 验证命令、日志解析、结果 JSON 和产物上传，再扩大实验。
9. 如需支持外部推理，在 YAML 增加顶层 `inference:` 并至少设置 `entry`（相对 `source_path`）；可按需覆盖 `checkpoint_flag`（默认 `--checkpoint`）、`dataset_flag`、`data_root_flag`、`seed_flag`、`device_flag`、`device_mode`、`output_flag`、`run_id_flag`、`output_subdir`、`fixed_args`、`labels_glob`（默认 `**/classification_labels.npy`）和 `map_glob`。推理入口应写出二维整型标签图（0 表示背景，1..C 表示类别）或分类图 PNG；平台校验形状、按排序类别 ID 映射 GT 计算指标并上传产物；推理请求可选 `split_id`，省略时仅 summary `full_scene_metrics` 参考。配置后需同步模型库并在真实模型上验证。

注意事项：

- 外部仓库可能写死自己的输出目录；`runner_external.py` 会先搜索 `output_dir`，找不到再搜索仓库目录，但这只是兜底，适配器应尽量明确 `output_flag`。
- 外部模型的日志必须包含可解析的 epoch 行（如 `epoch 1 loss=... OA=...`）才能逐 epoch 入库；否则只能拿到最终结果。
- 外部模型的 Python 解释器路径属于环境相关配置；不要把带绝对路径的本地 YAML 提交到公开仓库，必要时使用仓库内相对路径或在本地维护不入库的适配器。
- 外部推理目前只是扩展点：现有 19 个适配器均未配置 `inference:`，`capabilities.inference` 为 false，创建外部推理 run 会被拒绝；不要假设所有外部模型都可推理。
- 19 个适配器均有 PaviaU 1 epoch smoke 记录，但各仓库数据集/输出/日志差异较大，不能只凭 `doctor` 通过、模型显示 `ready` 或单次 smoke 就认为指定场景可用；应先用小数据/少 epoch 跑通完整训练，并在需要推理时逐个配置和验证 `inference:`。

## 测试与验证

后端 pytest 共 **262** 个用例（37 个测试文件；新增 `tests/test_security_ops_hardening.py` 16 项：模型导入/doctor 管理员与隔离、Docker 沙箱与参数过滤、个人智能体敏感路径/CLI、ZCode/Orca 环境净化、Orca 管理员、任务重试权限、Webhook SSRF、文件响应安全、LLM 预算原子预留/释放、Agent 密钥 Settings、密码/MFA 会话撤销、健康探针、import-bundle 限流桶、systemd 权限/发布门禁；`tests/test_personal_agent.py` 新增 task-kind 受控 CLI 与重启重新排队/尝试上限测试；更新训练/数据集/基准/SVM/外部推理/备份/OIDC/审计测试；逐文件运行全部通过，单进程汇总曾因外部 SIGKILL 中断，不作为稳定通过依据）。覆盖统一 5 GB 上传上限、论文压缩包数量上限、入库（含 ZIP/TAR 数据集压缩包上传与多级目录解压、GT 空间尺寸拒绝、非连续类别映射、缓存 manifest/size/sha256 校验）、split 指纹、原生训练（preprocessing 仅 train、test 只评一次、AA、权重安全加载）、API、外部适配器、Docker 沙箱构造与参数过滤、模型包导入/doctor 权限隔离、论文库（压缩包、去重、分区/关键词筛选、内容/模糊搜索）、知识图谱/Obsidian 导出，以及认证安全（含 TOTP MFA、OIDC 邮箱验证/不按用户名自动绑定、API Token 与 scope、会话撤销、Webhook SSRF、文件响应安全）、巡检、迁移（0001–0005）、保留策略、SVM/外部推理（split_id 范围、legacy 标记、joblib 来源校验）、OpenAPI 契约、个人 API 加密/配置/走账/预算原子预留/工作流、平台原生智能体与工具白名单/环境净化/任务队列重启恢复、外部 Agent 配置/模型网关/MCP 全量工具与通用 REST 调用/stdio 桥接、基准矩阵按版本/split/协议分组、参数扫描、实验包、可视化接口、通知、对象存储加密、Worker 锁/独立 Worker、SDK/CLI、安全响应头/可信代理/请求 ID/JSON 日志/metrics/告警 Webhook/客户端错误上报、通用限流与存储/并发配额、备份交叉校验与恢复保护、systemd 权限与发布门禁。前端 vitest 共 **15 个测试文件、172 个用例**（新增 `frontend/lib/compare.test.ts`、`frontend/lib/params.test.ts` 等），`npm run lint` 为 0 errors、0 warnings，`npm run build` 通过；`npm run test:coverage` 通过 v8 覆盖率门槛（语句/分支/函数/行 94.86/88.42/98.03/95.83）。**说明**：真实 systemd/nginx 安装、外部 OIDC/SMTP 实时流程与真实用户自装 Agent 端到端流程未在本环境执行，仅使用 mock/单元测试覆盖。

GitHub Actions CI（`.github/workflows/ci.yml`）在 push/PR 时运行：
- `backend`：Python 3.10 + CPU torch，`pytest --cov=hsi_platform --cov-report=term-missing --cov-fail-under=55`，并执行 OpenAPI 快照检查；
- `frontend`：Node 22.12.0 + `npm ci` + lint + test + coverage + build（vitest 覆盖率门槛）；
- `e2e`：构建前端、用临时隔离 `HISPLATFORM_ROOT_DIR` + `HISPLATFORM_AUTH_DISABLED=1` + local 存储启动 8031 端口后端，运行 Playwright `ui-smoke`（22 个页面/场景，含 `/benchmark` 与 `/agent`）并上传 `var/ui-smoke` artifact。
- `.github/workflows/security.yml`：CodeQL（python + javascript-typescript）与 PR Dependency Review（high 级别失败）；`.github/workflows/release.yml`：`v*` tag 先运行测试/安全检查 job（OpenAPI 快照检查 + pytest），通过后才构建 Python dist 与 `frontend-dist.tar.gz` 并 `gh release create/upload`；`.github/dependabot.yml`：pip/npm/github-actions 每周、docker 每月检查；`.github/constraints.txt` 固定 FastAPI/Pydantic/SQLAlchemy/Alembic/cryptography 等关键包版本。

已有验证包括：

- synthetic 数据集 → split → 原生 MLP 训练 → metrics/checkpoints/classification map → inference 全流程。
- SVM joblib checkpoint 推理端到端（`tests/test_svm_inference.py`）。
- API 端点响应（`/api/health`、`/api/health/live`、`/api/health/ready`、`/api/health/detailed`、`/metrics`、数据集/模型/实验/对比/智能体接口）。
- 前端构建：`cd frontend && npm run build`（`tsc -b` + Vite）。
- 前端单测、覆盖率与静态检查：`cd frontend && npm test`（15 文件 172 用例）、`npm run test:coverage`（v8 覆盖率门槛通过，语句/分支/函数/行 94.86/88.42/98.03/95.83）、`npm run lint`（0/0）。
- OpenAPI 契约快照：`docs/openapi.json`（**118 paths**，**193295 bytes**；`InferenceRequest.split_id` 与基准过滤参数已加入，健康就绪探针 `include_in_schema=False`），`python scripts/export_openapi.py --check` 校验与当前 FastAPI schema 一致。
- Playwright UI 验收：`cd frontend && npm run ui-smoke`，检查 22 个页面/场景（含 `/benchmark` 与 `/agent`）全部通过，覆盖模型/数据集详情、对比结果、导入弹窗、移动端导航和横向溢出，截图与报告输出到 `var/ui-smoke/`；CI E2E job 已自动运行该冒烟。
- 数据库与 ORM 元数据一致性检查：`models.py` 的 `Base.metadata` 定义 47 张 ORM 业务表；Alembic 迁移 `0001`–`0005` 与之一致，`tests/test_migrations.py` 覆盖升级/降级/旧库 stamp。
- 部署与可观测性实测：当前本地库 `alembic_version=0005`、同步 48 张 SQLite 表（47 ORM 业务表 + `alembic_version`）；`/api/health`、`/api/health/live`、`/api/health/ready`、`/livez`、`/readyz`、`/api/health/detailed`、`/metrics` 已启动验证通过（就绪探针在 DB/对象存储异常时返回 503 且不泄露内部错误；磁盘 warning 时 detailed 仍正常返回并带 `status`）。
- 一致性巡检：`python scripts/check_consistency.py` 检查缺失对象、孤儿对象、未引用 FileRecord 和遗留表；本地旧库可能报告历史遗留空表（如 `agent_sessions`/`agent_messages`）、未引用且对象缺失的 FileRecord 与孤儿对象，`--fix` 只删除未引用且对象缺失的 FileRecord，遗留表和孤儿对象需人工确认后处理。
- 外部 Agent 接入：`tests/test_external_agent.py` 覆盖 Token scope 校验与执行、外部配置权限、OpenAI 兼容网关（非流式/流式、工具透传、预算预留/402、账本记录、非 OpenAI 服务商拒绝）和 MCP 协议（initialize/ping/tools/list/tools/call/notifications/batch、工具分发、viewer 只读限制、错误映射）以及 stdio 桥接；前端 `external-agent.test.ts` 覆盖配置片段生成与 scope 解析。
- 安全与正确性专项：`tests/test_security_ops_hardening.py` 与更新后的训练/数据集/基准/备份/OIDC/审计/个人智能体测试覆盖非连续类别映射、预处理仅 train、test 只评一次、AA、推理 split_id、权重安全加载、基准协议分组、调度原子 claim、缓存校验、软删除 404、比较去重、审计脱敏、OIDC 邮箱验证、会话撤销、Webhook SSRF、文件响应安全、Docker 沙箱、doctor 隔离、个人智能体敏感路径/CLI、任务队列重启恢复、备份交叉校验与恢复保护、健康探针、systemd 权限与发布门禁。
- 测试隔离：`tests/conftest.py` 使用 `HISPLATFORM_ROOT_DIR`（兼容旧 `HISPLATFORM_ROOT`）把测试数据库、对象、缓存、日志和临时目录隔离到临时目录，不写真实 `data/tmp`。

常用检查命令：

```bash
# 后端语法/导入检查
python -m compileall -q backend/hsi_platform

# 后端测试（覆盖率门槛与 CI 一致）与 OpenAPI 契约检查
python -m pytest -q --cov=hsi_platform --cov-report=term-missing --cov-fail-under=55
python scripts/export_openapi.py --check

# 一致性巡检与保留策略预览
python scripts/check_consistency.py
python -m hsi_platform.cli prune --dry-run

# 前端 lint、单测、覆盖率、构建与 UI 验收
cd frontend
npm run lint
npm test
npm run test:coverage
npm run build
npm run ui-smoke   # 需要 API 已在 8010/对应 HISPLATFORM_URL 运行

# API 健康、详细健康、安全姿态与指标（服务启动后）
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://127.0.0.1:8010/api/health/live
curl -fsS http://127.0.0.1:8010/api/health/ready
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
curl -fsS http://127.0.0.1:8010/metrics | head
```

后续建议补充：

- 外部模型推理适配器逐个配置 `inference:`（19 个适配器目前均未配置）并在真实模型/数据集上验证；统一外部适配器 split 对齐与结果解析。
- 真实 GPU 环境下的 SVM/2D-CNN/3D-CNN/HybridSN 训练与推理 smoke，以及演示 exe 在真实 Windows 机器上的双击验证。
- 表单提交、拖拽上传、个人 API/工作流等交互的完整 E2E（现有 Playwright 主要为页面 smoke）。
- 备份/恢复脚本在 MinIO 后端、大数据量以及个人 API 密钥轮换场景下的恢复演练，以及保留策略在长期运行库上的观察；确认 MinIO 回滚残留孤儿对象的清理流程。
- 多节点/PostgreSQL/负载均衡与集中式日志/Prometheus/Grafana 接入：已有可选独立 Worker/LB/PostgreSQL 模板与 [docs/scaling.md](docs/scaling.md)，需在 staging 验证；数据库级多租户 RLS 与云自动伸缩尚未提供（当前单 Worker、SQLite 单写入者、进程内限流/配额锁/预算预留）。
- 真实 systemd/nginx 安装、外部 OIDC 提供方与 SMTP 实发邮件的端到端演练；对象存储加密密钥轮换与恢复演练。
- 后续方法学路线图：主动学习、K-fold/分组/空间块交叉验证、不确定性/校准、SNV/SG/MSC/波段选择预处理链、断点续训/完整实验包数据与代码快照、更完整指标与显著性检验（本次未实现，见 [docs/architecture.md](docs/architecture.md) 第 10 节）。

## 故障排查

| 现象 | 排查方向 |
| --- | --- |
| 页面打不开 / 404 | 确认 `scripts/start.sh` 已启动，访问 8010；检查 `var/logs/api.log`；前端未构建时执行 `cd frontend && npm run build` |
| `/api` 请求失败 | 检查 API 是否监听 8010；确认 `.env` 与 `frontend/vite.config.ts` 端口一致 |
| MinIO 启动失败 | 查看 `var/logs/minio.log`；确认 9000/9001 未被占用；重新执行 `bash scripts/setup_minio.sh`；或设置 `HISPLATFORM_STORAGE_BACKEND=local` |
| 对象存储显示 `local-fallback` | MinIO 不可达，平台已回退到 `var/objects/`；修复 MinIO 后重启 API；此前写入本地对象的记录不会自动迁移 |
| 磁盘告警 / 磁盘已满 | 查看 `/api/storage` 的 `storage.disk`（`percent_used`/`level`）和 `storage.warnings`；清理旧备份、`data/tmp`、`var/work`、`var/cache` 或迁移数据；可用 `python -m hsi_platform.cli prune --dry-run` 预览保留策略；仍不足时调整 `HISPLATFORM_DISK_WARN_PERCENT`/`HISPLATFORM_DISK_CRITICAL_PERCENT` 或扩容 |
| 登录返回 429 | 触发登录失败限流（默认 15 分钟内 5 次失败锁定 15 分钟）；按响应 `Retry-After` 等待，或由管理员确认账号状态；限流状态在 API 进程内存中，重启 API 会清空；检查 `HISPLATFORM_LOGIN_*` 配置 |
| 普通接口返回 429 | 触发通用 API 限流（general 600/min、heavy 写 60/min、upload 30/min）；查看 `Retry-After`/`X-RateLimit-*`，等待窗口恢复或调整 `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE`/`HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE`/`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`（0 关闭对应桶，`HISPLATFORM_RATE_LIMIT_ENABLED=false` 全关）；若所有客户端共享同一 IP，确认 `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 且 nginx 转发 `X-Forwarded-For`/`X-Real-IP` |
| 接口返回 413 / 配额不足 | 用户存储配额 `HISPLATFORM_USER_STORAGE_QUOTA_GB` 超限（错误详情含已用/配额/本次需要）；查看 `GET /api/auth/quota` 分类明细，清理或由管理员调整配额；模型包只在导入入口检查、暂不计入已用统计；无 owner 的历史共享数据不计入个人配额 |
| 个人 API / AI 工作流调用失败 | `400`：未配置/已停用/API Key 解密失败或参数校验失败，到「智能体 → 个人 API 与走账」重新保存并测试连接；`402`：本月预算用尽（按 UTC 自然月与配置币种统计）；`404`：目标论文/数据集/模型/实验不存在；`502`：上游 LLM HTTP/网络/响应异常，检查 Base URL、模型名、服务商额度与网络（错误文本已脱敏 Key）。测试连接使用已保存配置并计入走账；外部 Agent 模型网关使用相同错误风格 |
| `/metrics` 返回 403/401/404 | `HISPLATFORM_METRICS_ENABLED=false` 时为 404；`HISPLATFORM_METRICS_TOKEN` 为空时仅本机回环可访问，非回环 403；设置了 token 时缺少/错误 Authorization Bearer 返回 401（不接受 `?token=`，避免令牌进入日志）；nginx 模板对 `/metrics` 仅允许 127.0.0.1/::1（其它来源 403）。同机 Prometheus 直接抓 `127.0.0.1:8010` 并配置 `authorization` |
| CSP / 安全响应头 / Orca 异常 | 安全响应头默认开启，`/orca*` 路径自动跳过 CSP；查看浏览器控制台 CSP 报错，必要时调整 `HISPLATFORM_CONTENT_SECURITY_POLICY`（保留 `frame-src 'self'`、`connect-src 'self' ws: wss:` 等）或临时 `HISPLATFORM_SECURITY_HEADERS_ENABLED=false` 排查；HSTS 只在 HTTPS 或 `X-Forwarded-Proto: https` 时下发；`/api/system` 的 `security.warnings` 会提示 `auth_disabled`、`cookie_secure`、监听 `0.0.0.0`、metrics token、trusted proxies、rate_limit、host runtime 等风险 |
| 恢复数据库后个人 API 报 Key 解密失败 | 数据库中的 `user_llm_configs.api_key_encrypted` 依赖 `HISPLATFORM_AGENT_SECRET_KEY`（Settings/`.env`/环境变量）或 `var/agent-llm.key` 解密；确认恢复后与备份前一致（权限 600、属主正确），否则让用户重新保存 API Key；备份时把密钥与数据库备份分开妥善保存 |
| 备份/恢复被拒绝或失败 | 备份提示数据库引用对象未出现在对象备份中时会失败且不写 manifest，先修复对象存储/巡检；恢复要求停止 API 与 Worker（检查进程、`var/worker.lock`、`var/worker.pid`、tmux 与 `queued` 等活动 run）；对象快照失败会在改库前中止；本地对象失败不改现有对象，MinIO 回滚可能残留新孤儿对象，需按巡检确认；详见 [docs/backup-restore.md](docs/backup-restore.md) |
| 对象存储对象无法读取/解密失败 | 检查 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key`（权限 600）是否与写入时一致；丢失密钥无法恢复已加密对象，只能从含明文对象的备份恢复后重新加密写入；备份输出本身是明文，需备份卷/磁盘加密保护；数据库文件静态加密依赖 OS/基础设施磁盘加密 |
| MFA 无法登录 | 使用恢复码登录并在账号设置重新绑定 MFA；管理员确认账号状态与服务器时间（TOTP 依赖时钟同步）；恢复码与 `mfa_secret_encrypted` 依赖个人 API 加密密钥解密，恢复数据库后需保证密钥一致 |
| OIDC SSO 登录失败 | 检查 `HISPLATFORM_OIDC_ENABLED`、Issuer、Client ID/Secret、Redirect URI 与提供方配置；`HISPLATFORM_OIDC_SCOPES` 需包含 `openid`；管理员组映射检查 groups claim 与 `HISPLATFORM_OIDC_ADMIN_GROUP`；只有 `email_verified=true` 的邮箱才会绑定已有账号，未验证邮箱不会写入/匹配，用户名不会自动绑定本地账号（用户名冲突会创建后缀新账号）；本环境仅覆盖 mock 测试，真实提供方需按日志排查 |
| 邮件/Webhook 通知未发送 | 在账号设置检查通知开关与 Webhook URL/邮箱，确认 `HISPLATFORM_SMTP_*` 配置、STARTTLS 与网络可达；若 Webhook 指向内网/回环地址会被 SSRF 防护拒绝（保存 400/发送失败），确需内部地址配置 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR 逗号分隔），重定向不会跟随；查看 `HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` 与 API 日志；通知失败不影响 run 状态 |
| API Token 无法访问或权限不足 | Token 形如 `hsi_pat_...` 且明文只在创建时返回一次；确认未过期/未撤销、scope 满足接口要求、`Authorization: Bearer` 格式正确。`read` 用于 GET/HEAD/OPTIONS，`write` 用于其他方法，`agent` 用于 `/api/mcp` 与 `/api/agent/gateway/v1/*`；旧 `read,write` Token 不能调用 MCP/网关，需新建「外部 Agent 接入」Token。viewer 角色 Token 仍只读（写请求 403）；`/api/v1/...` 是 `/api/...` 的别名并返回 `X-API-Version: v1` |
| 外部 Agent 接入失败 | 先确认 Token 含 `agent` scope、用户为编辑者且非本地免登录模式；`MCP 403 缺少 agent 权限` 请重建 Token；写工具被拒检查角色/viewer；网关 400 多为非 OpenAI 兼容服务商或未配置个人 API，402 为月度预算不足，502 为上游异常；stdio 桥接检查 `HISPLATFORM_BASE_URL` 可达、Token 有效与 Python 版本；详见 [docs/external-agent.md](docs/external-agent.md) |
| Worker 重复调度/调度未运行 | 检查 `HISPLATFORM_EMBEDDED_SCHEDULER`（`false` 时需独立运行 `python -m hsi_platform.worker`）；同机通过 `var/worker.lock`（flock）互斥，多机需在编排层保证只有一个 Worker；查看 `var/logs/worker.log`；停止 Worker 时 API 不会自动接管，需重启 API 或手动启动 Worker |
| systemd/nginx 部署问题 | 服务失败看 `journalctl -u hisplatform.service -n 100 --no-pager` 与 `var/logs/api.log`；核对 `--python`/用户权限/端口占用；502 检查 `systemctl status hisplatform.service` 与 `curl http://127.0.0.1:8010/api/health`；修改 nginx 后 `sudo nginx -t && sudo systemctl reload nginx`，或重新运行 `deploy/install-systemd.sh --with-nginx`（会备份旧配置并在 `nginx -t` 失败时还原）；独立 Worker 用 `--with-worker` 或 `systemctl status hisplatform-worker.service`；多节点/LB 见 [docs/scaling.md](docs/scaling.md)，详见 [docs/deployment.md](docs/deployment.md) |
| `/api/health/ready`/`/readyz` 返回 503 | 查看 `checks.database.ok` 与 `checks.object_store.ok`（响应不含内部错误/密钥）：检查数据库文件/权限/磁盘/迁移或 MinIO 服务、凭据、bucket、`var/objects` 权限；`/api/health/live` 仍 200 说明 API 进程存活 |
| Orca/模型包/任务重试返回 403、409 或 WS 1008 | 共享 Orca 接口/代理/WebSocket、MCP Orca 工具、模型包导入/doctor 仅管理员；`retry_agent_task` 仅任务创建者或管理员；同 slug 模型包/导入适配器已存在返回 409（不覆盖，删除旧包或换 slug）；普通研究员使用平台智能体或外部 Agent |
| 数据集入库失败 | 确认文件后缀受支持、目录非空、存在三维 cube；GT 与 cube 空间尺寸不一致会被直接拒绝，需先修正数据；非连续 GT 类别编号已支持自动映射（类别统计保留原始 ID）；缓存异常可删除 `var/cache/datasets/v<id>` 让其重新物化 |
| 找不到 reference protocol | 当前只覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou；其他数据集用固定数量/比例/预定义掩膜 |
| 训练启动后立即失败 | 查看 run 详情日志和 `var/logs/run_<id>.scheduler.log`；确认 split 非空、GT 存在、模型/数据集匹配 |
| SVM 推理失败 | 确认模型为原生 SVM 且 checkpoint 为 best.joblib，且不是来自导入实验包/不可信 run（joblib 反序列化前会拒绝）；新 checkpoint 带 train split 拟合的预处理变换、波段与类别元数据；旧 checkpoint 无变换时按旧行为整图重拟合并标记 `legacy_refit`/`legacy_warning`，旧裸 SVC 会回溯训练配置读取 PCA 参数（`pca_components_source`），无法确定则拒绝；同时校验 checkpoint 类别数、`bands_in`/`bands` 与 `n_features_in_`；若波段不一致，检查训练与推理数据集/PCA 维数 |
| CUDA OOM | 降低 `batch_size`、`patch_size`、PCA 维数；确认 `HISPLATFORM_MAX_CONCURRENT_RUNS=1`；在新建实验中选择空闲 GPU |
| SQLite `database is locked` | 避免多个 API/训练进程同时写；保持 WAL 和 busy timeout；必要时停止后重启 API；不要手改数据库 |
| 数据库迁移/启动失败 | 先执行 `bash scripts/backup.sh` 备份；检查 `alembic_version`（当前 head 为 `0005`）、`migrations/` 和启动日志；空库会执行 `upgrade head`，无 `alembic_version` 的旧库会补历史列/索引并 `stamp 0001`；可用 `python -m pytest tests/test_migrations.py -q` 验证迁移链路；不要手工删除 `alembic_version` 或遗留表 |
| 一致性巡检报缺失对象/孤儿对象/未引用记录 | 先备份，再运行 `python scripts/check_consistency.py --json` 查看明细；`--fix` 只删除未引用且对象缺失的 FileRecord，不删除对象文件和遗留表；被引用但对象缺失的记录需从备份恢复对象；孤儿对象和遗留表（如 `agent_sessions`/`agent_messages`）需人工确认后处理 |
| 外部模型推理失败 | 先确认适配器 YAML 是否配置顶层 `inference:` 和 `entry`，且 `capabilities.inference` 为 true；现有 19 个适配器均未配置，不能直接创建外部推理 run；配置后检查 `command.json`、checkpoint 路径、`labels_glob`/`map_glob` 输出、标签图形状与 `split_id`（未指定时仅 `full_scene_metrics` 参考，不写标准 test 指标）；必须在真实模型上验证 |
| 取消后状态不变 | tmux 模式下调度器 kill 会话，process 模式先 SIGTERM 后 SIGKILL；等待一个轮询周期；检查 `tmux ls` 是否还有会话 |
| 外部模型无法运行 | 检查 `adapters/` 下是否存在对应 YAML；确认 `source_path`/`entry`/`python_env`（或 `python`）正确；先运行模型详情页的 doctor；查看 run 的 `command.json` 和日志；当前主库已有完成和失败的外部 run，说明适配仍在逐个调试 |
| 前端修改后页面没变 | `start.sh` 会在源码比 dist 新时自动构建；也可手动 `cd frontend && npm run build` 后刷新 |
| `pip freeze` 出现 git 警告 | 仓库尚无初始 commit 时，editable 安装的 VCS 定位会告警；不影响运行。提交初始 commit 后可消除 |
| numpy 版本显示不一致 | 当前环境同时存在 `numpy-1.26.4.dist-info` 和 `numpy-2.2.6.dist-info`，运行时为 2.2.6，`pip list/freeze` 可能显示 1.26.4；见 `environment.txt` |

## 隐私、许可与数据合规

- **不要提交**：`.env`、真实 MinIO/数据库凭据、访问令牌（含 `hsi_pat_...` 个人 API Token 以及包含 Token 的 MCP/Agent/网关配置片段）、SSH 私钥、sudo 密码、`HISPLATFORM_AGENT_SECRET_KEY`、`var/agent-llm.key`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`、`var/storage-encryption.key`、`HISPLATFORM_OIDC_CLIENT_SECRET`、`HISPLATFORM_SMTP_PASSWORD`、用户个人模型 API Key、数据集原文件、checkpoint、SQLite 数据库、MinIO 数据目录、`var/` 和 `data/tmp/`。这些路径已在 `.gitignore` 中排除。
- **本地凭据与个人 API Key**：`.env.example` 中的 MinIO 访问键/密钥只是本地示例，非本地或共享环境必须替换；凭据只放在本地 `.env` 或环境变量中。用户个人 API Key 以 Fernet 密文保存在数据库，密钥来自 `HISPLATFORM_AGENT_SECRET_KEY` 或自动生成的 `var/agent-llm.key`（权限 600）；请把环境变量/key 文件与数据库备份分开妥善保管，接口只显示 `****abcd` 掩码，日志和错误文本会脱敏原始 Key。对象存储加密密钥（`HISPLATFORM_STORAGE_ENCRYPTION_KEY` / `var/storage-encryption.key`，权限 600）同理需单独备份；API Token 仅保存摘要与前缀，明文只在创建时返回一次；用户电脑上的外部 Agent MCP/网关配置应从本地环境变量读取 Token，不要提交到仓库或共享目录；平台原生智能体聊天会话与消息会按用户保存在数据库中。
- **通知与 SSO 数据**：通知配置包含用户 Webhook URL 与邮箱；OIDC 登录会保存 `oidc_subject`、已验证邮箱（仅 `email_verified=true`）与用户资料；SMTP/OIDC 凭据只放在受限环境配置中，不写入仓库或日志；内网 Webhook 白名单 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` 只配置真正需要的主机/IP/CIDR；审计 detail 中 token/api_key/password 等敏感查询参数会脱敏，但分享日志/审计前仍应检查。
- **客户端错误数据**：`POST /api/client-errors` 会把前端错误的 message/stack/component_stack/url 写入审计日志（kind `client_error`，按 4000 字符上限截断）；不采集 cookie/token/密码或认证头，但分享审计日志前仍应检查是否包含敏感路径/信息。
- **数据许可**：Indian Pines、PaviaU、KSC、Botswana、WHU-Hi、Houston 等数据集有各自的引用和许可要求；使用、再分发或发表前请遵守原始数据提供方条款。平台不附带数据集。
- **代码许可**：仓库当前没有声明开源许可证。对外发布前应补充 `LICENSE` 并确认所有依赖/外部仓库的许可兼容性。
- **第三方组件**：MinIO 二进制为 AGPLv3（见其上游许可）；PyTorch、scikit-learn、FastAPI、React、Vite 等遵循各自上游许可。不要把 MinIO 二进制或大数据文件提交到 Git。
- **外部仓库**：19 个对比模型的源码快照保存在 `vendor/models/compare/`，不包含数据集、权重和训练输出；适配器和容器运行时使用这些副本，原仓库保持只读且不被修改。源码和许可仍由各自上游项目负责，更新快照用 `python scripts/vendor_model_code.py --clean`。
- **论文 PDF**：模型文献的引用元数据在 `backend/hsi_platform/data/model_literature.json`；PDF 只复制到本地 `data/literature/`（已 gitignore），不随仓库分发，使用时请遵守论文版权。
- **隐私与访问控制**：平台默认只监听 `127.0.0.1`，并已内置本地多用户认证（管理员/研究员/只读）、MFA、OIDC SSO、个人 API Token、HttpOnly Cookie 会话、登录失败限流、通用 API 限流、安全响应头与可信代理；仍不建议直接暴露到公网，如需远程访问请使用 `deploy/` 提供的同机 nginx + HTTPS 部署（启用 `HISPLATFORM_AUTH_COOKIE_SECURE=true`、`HISPLATFORM_HSTS_ENABLED=true`）或 SSH 隧道。备份不复制 `.env`、凭据、个人 API 加密密钥或对象存储加密密钥；实验日志可能包含本地路径，分享日志前先检查。

## 相关文档

- [架构设计（中文）](docs/architecture.md)：组件、数据流、3NF 表、对象存储布局、评测语义与安全正确性、安全/可观测性/限流配额、个人 API 与工作流、外部 Agent 接入（MCP/网关）、认证与运维、部署、已知限制与后续路线图。
- [服务器部署手册](docs/deployment.md)：systemd/nginx/TLS/防火墙/日志轮转/定时备份/监控告警/限流配额调优/升级回滚/排障。
- [扩展与多节点部署](docs/scaling.md)：独立 Worker、多 API 节点/负载均衡、PostgreSQL extra、单 Worker/SQLite 单写入者/无 RLS/粘滞会话等边界。
- [外部 Agent 接入](docs/external-agent.md)：自装 Agent、个人 API Token scope、MCP Streamable HTTP/stdio 桥接、121 个语义化工具 + 通用 REST 发现/调用（覆盖平台全部功能）、个人 OpenAI 兼容模型网关、走账/预算边界与排障。
- [SDK 与 CLI](sdk/README.md)：`HSIClient`/`HSIClientError`、CLI 命令、MCP stdio 桥接、Token 方式与错误处理。
- [备份、恢复与一致性巡检](docs/backup-restore.md)：备份脚本、`--keep`/`HISPLATFORM_BACKUP_BASE`、manifest 校验、恢复步骤、一致性巡检、`--fix` 风险与个人 API/对象存储加密密钥备份。
- [部署模板说明](deploy/README.md) 与 [脚本索引](scripts/README.md)：`deploy/` 模板占位符/安装参数、`scripts/` 各脚本用途。
- [更新日志](CHANGELOG.md)：按 Keep a Changelog 记录的功能/变更/安全/修复与测试数量。
- [模型就绪矩阵](docs/model-matrix.md)：原生/外部模型 smoke 状态、能力与推理说明。
- [OpenAPI 契约快照](docs/openapi.json)：118 paths（193295 bytes），由 `scripts/export_openapi.py --check` 校验。
- [组会汇报材料](docs/report/组会汇报.md)：讲稿提纲、界面截图与五张图（架构图、数据流程图、泳道图、用例图、技术路线图）。
- [组会汇报幻灯片](docs/report/HISplatform-组会汇报.pptx)：32 页，默认模板、微软雅黑、三线表；20 个界面每个一页（截图 + 功能说明）。
- [环境快照](environment.txt)：conda 环境、Python/Node/MinIO 版本、关键包版本。
- [工作日志 001：平台骨架与后端核心](日志/001-平台骨架与后端核心.md)
- [工作日志 002：前端与交互](日志/002-前端与交互.md)
- [工作日志 003：数据库 3NF 重构](日志/003-数据库3NF重构.md)
- [工作日志 013：BoardUI 前端重构与部署](日志/013-BoardUI前端重构与部署.md)
- [English README](README.md)
