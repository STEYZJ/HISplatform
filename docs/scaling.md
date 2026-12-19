# 扩展与多节点部署说明

本文档说明 HISplatform 从单机部署扩展到独立 Worker、多 API 节点/负载均衡与云环境时的架构边界与步骤。默认部署请优先使用 [`docs/deployment.md`](deployment.md) 的单机方案。

## 1. 当前架构边界

- 默认单机模式：SQLite + 本地/MinIO 对象存储；API 进程内置 `RunScheduler`、`AgentTaskWorker`、`RetentionWorker`、`AlertWorker`；训练由 runner 子进程（tmux 或 process）执行。默认单机单 API 部署仍是推荐方式，以下 Worker/多节点属于可选扩展。
- 调度互斥：内置调度器与独立 Worker 通过 `var/worker.lock`（`fcntl.flock`）互斥；同一数据目录只允许一个调度器拥有者。**该锁是本地文件锁，只约束同一主机/同一数据目录的进程**：多台主机共享同一数据库/对象存储时锁彼此不可见，若两台主机各起一个 Worker 会同时调度；必须由编排层保证全局只有一个 Worker。
- API 版本别名：HTTP 层支持 `/api/v1/...` 透明重写到 `/api/...`，并在响应补 `X-API-Version: v1`；各节点无需额外配置，客户端可统一使用版本化路径（内部路由/OpenAPI 仍为 `/api/...`）。
- SQLite 为单机单写入者，不适合多台机器共享；多 API 节点需使用共享数据库。当前自动化测试路径为 SQLite，PostgreSQL 需先在 staging 验证 Alembic 迁移（当前 `0001`–`0005`，47 张 ORM 业务表）与事务行为；通过 `pyproject.toml` 的可选 extra `pip install -e ".[postgres]"` 安装 `psycopg`，应用层 `_ensure_sqlite_columns` 仅用于 SQLite 旧库。
- 对象存储静态加密默认开启（`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`，AES-256-GCM 分块 `HISENC1`）：多节点必须共享同一 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或同一份只读 `var/storage-encryption.key`），否则跨节点读取对方写入的密文对象会抛 `StorageDecryptError`；历史明文对象仍可兼容读取，启用加密时 `presigned_url()` 返回 `None`。
- Orca 内嵌客户端为单机共享运行时；多节点时 `/orca/ws` 需要粘滞到同一 API 节点（示例 LB 使用 `ip_hash`），大规模使用建议单独部署 Orca 入口或限制单节点。
- 外部 Agent 接入：`POST /api/mcp` 与 `/api/agent/gateway/v1/*` 本身是无状态 HTTP 端点，Token/会话、用户 `UserLLMConfig` 与用量账本持久化在共享数据库（月度预算由配置与账本计算），可路由到任意 API 节点；MCP 工具通过进程内 ASGI 转发到**当前节点**的同一 FastAPI 应用，因此复用该节点的角色、配额、内存限流与审计逻辑（用户/Token/会话状态来自数据库）。模型网关同样使用数据库账本（单写入者边界：SQLite 单机只建议单节点，多节点需 PostgreSQL），但并发预算预留沿用进程内内存锁/键控（与平台原生智能体、网关共用同一进程内原子检查+预留；跨节点同用户并发预算仍需后续共享状态）；上游模型 SSE 流式响应需要反向代理保持 `proxy_buffering off` 与较长读超时（现有 LB 模板已配置），长连接存在时扩缩容/摘除节点需考虑连接排空；内嵌 Orca 的 `/orca/ws` 粘滞要求仅针对共享 Orca，与用户自装外部 Agent 无关。共享 Orca 的状态/配对/启停接口、`/orca` HTTP 代理与 WebSocket 仅管理员可用（researcher 返回 403/WS 1008），MCP 的 Orca 工具随之仅管理员可用；`retry_agent_task` 仅任务创建者或管理员可调用。
- 平台定位单实验室内共享工作区；数据库中原有资源按团队共享（角色权限控制读写），文件下载需要登录，破坏性操作按管理员/owner 权限规则执行。当前未启用数据库级多租户 RLS；若需要按组织隔离，需迁移到 PostgreSQL 并新增 `tenant_id` 与 RLS 策略，属于独立架构改造。自动伸缩也不是开箱即用：限流/登录失败状态、配额检查锁与 LLM 预算预留在进程内存中，需要网关或共享存储；仪表盘活动日期聚合已按 SQLite/PostgreSQL 方言适配，但 PostgreSQL 仍应先在 staging 验证迁移与事务。

## 2. 单机拆分：API + 独立 Worker（推荐第一步）

适合一台服务器上把后台调度从 API 进程拆出，降低 API 重启影响、便于单独限制 Worker 资源：

1. `.env` 确认共享配置（DB、对象存储、`HISPLATFORM_AGENT_SECRET_KEY`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`/共享密钥文件、模型运行时等）；API 与 Worker 必须读写同一密钥配置。
2. 二选一：
   - 使用安装脚本同时安装 Worker：`sudo bash deploy/install-systemd.sh --with-worker ...`（会写入 `hisplatform-worker.service` 以及 `hisplatform.service.d/worker.conf`，自动设置 API 的 `HISPLATFORM_EMBEDDED_SCHEDULER=false`）。
   - 手工安装：设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false`（API 不再启动内置调度器/自动任务/保留/告警），把 `deploy/systemd/hisplatform-worker.service.in` 渲染到 `/etc/systemd/system/hisplatform-worker.service` 并 `systemctl enable --now hisplatform-worker.service`。
3. 检查日志：API 日志不应出现调度器启动；`var/logs/worker.log` 出现 “HISplatform Worker 已启动”；`var/worker.lock` 存在且只有一个进程持有（文件记录 PID，权限 `600`）。
4. 停止 API 不会中断已排队 run 与自动任务的继续执行（Worker 独立运行）；停止 Worker 时 API 不会自动接管（需重启 API 或手动启动另一个 Worker）。同一台机器不要同时保留 API 内置调度器和独立 Worker；锁会阻止第二个拥有者启动，但日志/状态仍应核对。

环境变量：

- `HISPLATFORM_EMBEDDED_SCHEDULER=true|false`（默认 `true`）：API 是否嵌入调度器。
- 独立 Worker 入口：`PYTHONPATH=backend python -m hsi_platform.worker`（需要与 API 相同的 `.env`、Python 环境与项目目录权限）。

## 3. 多节点 API + 负载均衡（可选）

拓扑：

```text
                        ┌─ nginx / LB (443, TLS) ─┐
                        │   ip_hash / 会话粘滞     │
                        ▼                         ▼
                 API 节点 A (8010)         API 节点 B (8010)
                 embedded_scheduler=false  embedded_scheduler=false
                        │                         │
                        └──────┬──────────────────┘
                               ▼
            共享 PostgreSQL（或先单机 SQLite 仅做多进程测试）
            共享对象存储（MinIO/S3）
                               ▲
                               │
                   Worker 节点（单实例，持有 worker 锁）
                  python -m hsi_platform.worker
```

步骤：

1. **共享对象存储**：使用外部/MinIO（`HISPLATFORM_STORAGE_BACKEND=minio`），所有 API/Worker 指向同一 endpoint/bucket；本地 `var/objects` 不能跨主机共享。启用默认对象存储加密时，所有节点必须使用同一密钥配置（见第 3 步），且不要依赖 MinIO 预签名直链（加密下 `presigned_url()` 返回 `None`）。
2. **共享数据库**：多机部署需使用 PostgreSQL（SQLite 不能跨主机共享）。安装可选依赖：`pip install -e ".[postgres]"`（见 `pyproject.toml` 的 `postgres` extra），配置 `HISPLATFORM_DATABASE_URL=postgresql+psycopg://user:pass@host/hisplatform`；先在 staging 运行 `python -m pytest tests/test_migrations.py` 与 `alembic upgrade head`（当前 head `0005`，47 张 ORM 表）验证。旧 SQLite 数据可通过导出/导入脚本迁移（`scripts/check_consistency.py` 核对对象存储）。
3. **统一加密密钥**：所有节点必须共用同一 `HISPLATFORM_AGENT_SECRET_KEY`（或共享只读 `var/agent-llm.key`），否则个人 API Key 与 MFA 密文无法互解；同时必须共用同一 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或同一份只读共享 `var/storage-encryption.key`），否则跨节点读取 `HISENC1` 密文对象会因密钥不一致抛出 `StorageDecryptError`。密钥通过受限 EnvironmentFile/密钥管理注入，不写入仓库、镜像或日志，并纳入离线备份；历史明文对象仍可兼容读取，但所有节点应保持相同 `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED` 设置（默认 `true`）。
4. **只启动一个 Worker**：所有 API 节点设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false`，Worker 只在一个节点/容器运行；`var/worker.lock` 是**本地文件锁，只能约束同机**，无法协调跨主机调度，多机需保证编排层只调度一个 Worker 实例（例如 Kubernetes `replicas: 1` + `strategy: Recreate`，或 systemd 单节点）；不要在多个主机同时启动 Worker。
5. **负载均衡**：基于 `deploy/nginx/hisplatform-lb.conf.in` 渲染 upstream；会话 Cookie、API Token、用户 LLM 配置与用量账本存数据库，API 无本地会话状态，但 Orca WebSocket 代理需要粘滞（模板默认 `ip_hash`；也可按部署使用专用入口）。外部 Agent 的 `/api/mcp` 与 `/api/agent/gateway/v1/*` 可跨节点路由；MCP 工具只转发到接收请求的同一节点 API，网关流式 SSE 依赖模板的 `proxy_buffering off`/长超时，且进程内预算预留不跨节点共享。
6. **健康检查与就绪探针**：LB/编排器存活检查使用 `GET /api/health/live`（或 `/livez`），就绪检查使用 `GET /api/health/ready`（或 `/readyz`）：就绪探针执行数据库查询并检查对象存储 `ready`，任一失败返回 503 且不泄露内部错误/密钥，成功返回 200；这两个探针不进入 OpenAPI schema、不消耗通用 API 限流额度。`GET /api/health` 保持轻量存活语义；`/api/health/detailed` 返回详细检查并带 `status`（`ok`/`degraded`）；Prometheus 抓取各节点 `/api/health/detailed` 与 `/metrics`（配置 `HISPLATFORM_METRICS_TOKEN`）。API 节点关闭内置调度器后其 `/api/health/detailed` 的 `scheduler.running=false` 属预期，需另行监控 Worker 进程/日志。
7. **限流与配额**：通用/登录限流为进程内存状态；多节点部署需要网关层（nginx `limit_req`、云 WAF）或引入共享 Redis 限流（当前未内置 Redis 依赖）。单机单节点不受影响；登录限流/告警节流、配额检查的进程内锁同样不跨节点共享。`/api/runs/import-bundle` 计入 upload 桶，`/api/health/live|ready`、`/livez`、`/readyz` 就绪/存活探针豁免限流。
8. **API 版本与健康检查**：`/api/v1/...` 别名为应用层 HTTP 中间件，对所有 API 节点一致生效并返回 `X-API-Version: v1`；无需在 LB 层做路径改写。
9. **备份**：只需在一个节点/独立定时任务运行 `scripts/backup.sh`（针对共享数据库与对象存储；SQLite 不再适用时需调整备份脚本为数据库 dump/快照）；备份脚本经 `EncryptedObjectStore` 读出的对象归档为明文，备份目标/异地在恢复前需确保卷/存储加密，并单独保存两类加密密钥。

## 4. 云与自动伸缩（参考）

- API 进程尽量无状态：会话、调度队列、用量账本在数据库，对象在共享存储；可基于 CPU/请求量水平扩容 API 副本（Kubernetes Deployment/HPA 或云容器服务）。
- Worker 不能水平扩容：同一套数据库/对象存储只能有一个调度器拥有者；以单副本 Deployment/StatefulSet（`Recreate` 策略）运行，并限制资源；训练 GPU 并发由 `HISPLATFORM_MAX_CONCURRENT_RUNS` 与 GPU 设备选择控制。
- GPU 训练节点：当前平台通过本机 `nvidia-smi` 与子进程调度，未内置远程 GPU Worker 协议；若需要跨机 GPU 池，需要把 runner 拆到 GPU 节点并通过共享存储/队列通信（属于后续架构扩展）。
- 自动伸缩注意：Orca 内嵌运行时/终端与 tmux 会话依赖本机，不适合随 API 副本弹性扩缩；建议将 Orca 固定在单独节点或仅单副本启用。只使用外部 Agent（用户自装）时可通过 `HISPLATFORM_AGENT_ORCA_MODE=off` 关闭共享 Orca，API 副本更接近无状态；`/api/mcp` 与网关请求正常走任意节点，但网关 SSE 长连接与进程内预算预留仍按单节点状态处理（多节点同用户并发预算需共享状态或在网关侧限制）。
- 云上静态加密：对象存储默认启用应用层 AES-256-GCM 分块加密（`HISENC1`，`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`），所有节点必须共享同一 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或同一份只读 `var/storage-encryption.key`，否则跨节点对象不可解密（`StorageDecryptError`）；兼容历史明文对象；启用加密时 `presigned_url()` 返回 `None`，不能依赖 S3 预签名链接。数据库文件/SQLite 本身未做应用层加密，静态加密仍依赖托管磁盘/数据库加密（EBS/KMS/PostgreSQL TDE、LUKS/云盘加密等），并配合 HTTPS 终止；个人 API Key/MFA 密文继续由共享的 `HISPLATFORM_AGENT_SECRET_KEY` 保护；备份脚本输出解密明文对象，备份卷/异地副本需额外加密。
- 自动伸缩注意补充：无状态 API 可水平扩副本，但 Orca 需要粘滞、限流/登录失败状态不共享、通知/告警为进程内线程（随持有 `var/worker.lock` 的调度器进程存活）、Worker 不能多副本并发运行；这些边界未被编排层自动解决。

## 5. 单机扩展 checklist

- [ ] API 与 Worker 分离（`--with-worker` 或 `HISPLATFORM_EMBEDDED_SCHEDULER=false`）
- [ ] 使用共享 MinIO/S3（如多节点）
- [ ] 所有节点同一 `HISPLATFORM_AGENT_SECRET_KEY` 与 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或共享密钥文件）
- [ ] 单一 Worker 实例；检查 `var/worker.lock`/日志；多主机由编排层保证单 Worker（本地 flock 不跨主机）
- [ ] API 节点使用相同 `HISPLATFORM_EMBEDDED_SCHEDULER=false` 与加密配置；就绪探针 `/api/health/ready` 在 DB/对象存储可用时返回 200，故障时返回 503
- [ ] nginx LB 渲染并校验 WebSocket/SSE/大文件上传与 Orca 粘滞（外部 Agent 网关 SSE 要求 `proxy_buffering off` 与长超时；MCP/网关跨节点无需粘滞）；LB 健康检查配置 `/api/health/live` 与 `/api/health/ready`（或 `/livez`/`/readyz`），就绪失败自动摘除节点
- [ ] 外部 Agent 使用多节点时确认共享数据库（PostgreSQL）承载 Token/用户配置/账本；如关闭共享 Orca 则设置 `HISPLATFORM_AGENT_ORCA_MODE=off`
- [ ] Prometheus `/metrics` token 与告警 Webhook 配置
- [ ] 备份任务只运行一份；备份卷加密；两类密钥单独离线备份；恢复演练
- [ ] 升级/迁移前备份；升级后跑 `tests/test_migrations.py`、`alembic current`/`upgrade head`（head `0005`）、`check_consistency.py`
