# 服务器部署手册（单机 Linux）

本文档说明如何把 HISplatform 部署到一台实验室本地服务器/工作站（Linux），让局域网内的浏览器通过 nginx + HTTPS 访问。本文中的命令默认在仓库根目录执行；除特别说明外，路径均使用相对路径或占位符，请替换为实际部署环境的路径/域名。部署相关模板位于 [`deploy/`](../deploy/README.md)，备份与恢复细节见 [`docs/backup-restore.md`](backup-restore.md)，独立 Worker/多节点/负载均衡扩展见 [`docs/scaling.md`](scaling.md)。

## 1. 适用范围与部署拓扑

适用场景：

- 单台 Linux 服务器/工作站（物理机或虚拟机），带或不带 NVIDIA GPU；
- 平台后端只监听本机回环地址 `127.0.0.1:8010`，由同机 nginx 在 443 端口提供 HTTPS 反向代理，局域网浏览器访问 `https://<服务器域名或 IP>/`；
- 元数据使用本机 SQLite（`var/hsi.db`）；对象存储使用本地目录 `var/objects`（推荐单机使用）或本机 MinIO（`127.0.0.1:9000`）；
- 训练任务在本机 GPU/CPU 上运行，平台通过 tmux 持久化训练会话；
- 默认由 API 进程内嵌调度器；如希望拆出后台任务，可使用 systemd 独立 Worker（`--with-worker`，见 5.6 节）；
- 使用 systemd 守护 API、每日定时备份与日志轮转。

请求拓扑：

```text
局域网浏览器
   │ HTTPS 443（HTTP 80 仅用于 301 跳转与 ACME 校验）
   ▼
nginx（同机，443）
   │ 反向代理 + WebSocket/SSE + 大文件流式上传
   ▼
uvicorn / FastAPI（127.0.0.1:8010，systemd 运行，非 root 用户）
   ├── SQLite（var/hsi.db）
   ├── 对象存储（local: var/objects；MinIO: 127.0.0.1:9000；默认经 HISENC1 应用层加密）
   ├── 本机数据/缓存/工作目录（var/、data/）
   ├── tmux 训练会话（hsi-run*）
   ├── 外部模型运行时（默认 Docker 沙箱 / 显式 host 回退）
   └── 可选独立 Worker（python -m hsi_platform.worker，var/worker.lock 互斥）
```

边界说明：

- 本手册默认**单机部署**，不展开多节点计算、负载均衡、高可用、PostgreSQL、外部任务队列或云存储；单机可选拆分独立 Worker（5.6 节），多节点/LB/PostgreSQL 扩展模板见 [`docs/scaling.md`](scaling.md) 和第 13 节。
- 默认是“单个 uvicorn 进程 + 进程内调度器/保留策略/告警/自动任务 + SQLite WAL”；使用 `--with-worker` 时改为“API + 独立 Worker（`hisplatform.service.d/worker.conf` 关闭 API 内置调度器）”，两者通过 `var/worker.lock` 互斥。不要为同一个仓库启动多个 uvicorn worker 或多个 API/Worker 实例，否则 tmux 会话、调度和 SQLite 写入会冲突。
- 对象存储与数据库都不在多机共享存储上；不要把一个仓库目录挂给多台服务器同时写（多节点方案见 `docs/scaling.md`）。

## 2. 前置条件

| 组件 | 要求/说明 |
| --- | --- |
| 操作系统 | 常见 Linux 发行版（如 Ubuntu 22.04/24.04 等），需有 `systemd`、`bash`、`git`、`curl`、`sudo` |
| Python / conda | Python 3.10+；项目使用 conda 环境 `hsi-platform`（`scripts/setup_env.sh` 默认从已有环境 `HIS_test` 克隆，见 5.1） |
| Node.js | Node 22（仅用于构建前端 `frontend/dist`；后端静态托管构建产物） |
| GPU（可选） | NVIDIA 驱动与 `nvidia-smi`；没有 GPU 时可使用 CPU 或相应模型配置 |
| tmux | 训练会话持久化必需 |
| sqlite3 CLI（可选） | 备份优先使用 `sqlite3 .backup`；缺失时回退到 Python `sqlite3` backup API |
| nginx | 反向代理、TLS 终止与静态请求转发；`--with-nginx` 时必需 |
| logrotate | 日志轮转（多数发行版默认安装并由系统定时器触发） |
| TLS 证书 | certbot（Let's Encrypt）或自签证书，见第 7 节 |
| 磁盘空间 | 至少容纳数据集、对象存储、工作目录、缓存与备份；备份大致需要与数据库 + 对象总量相当的额外空间（见第 8 节） |

MinIO 仅在选择 `HISPLATFORM_STORAGE_BACKEND=minio` 时需要：`scripts/setup_minio.sh` 可把官方二进制下载到 `var/bin/minio`。单机部署通常更推荐 `local` 后端，少一个常驻服务与端口面。

## 3. 目录、用户与权限建议

- 建议把仓库放在非公开、路径稳定的位置，例如 `/opt/hisplatform`（也可以使用现有目录，只要该目录对运行服务用户可读写且不在 Web 服务器公开目录中）。
- 不建议用 `root` 运行 API；使用已有的运维/实验用户（下文用 `<app-user>:<app-group>` 表示），该用户需要有 conda 环境、仓库目录以及 `var/`、`data/` 的写权限。
- `.env` 只保存在服务器本地，权限设为 `600`，不要提交到 Git；`.env` 中的 MinIO 密钥、访问令牌、密码等使用占位符替换，不要写入文档或日志。
- `var/`、`data/` 需要运行用户可写；备份目录建议 `700`，备份文件由脚本以 `umask 077` 生成（目录 `700`、文件 `600`）。

建议的目录布局（均在仓库根目录下）：

| 路径 | 用途 |
| --- | --- |
| `.env` | 本机配置（权限 `600`，不提交） |
| `scripts/` | 环境、数据、备份、启停脚本（见 [`scripts/README.md`](../scripts/README.md)） |
| `deploy/` | systemd/nginx/logrotate 模板与安装脚本 |
| `frontend/dist/` | 前端构建产物，由后端直接托管 |
| `var/hsi.db`（含 `-wal`/`-shm`） | SQLite 主库 |
| `var/objects/` | `local` 后端对象存储目录 |
| `var/minio-data/` | MinIO 后端数据目录（使用 MinIO 时） |
| `var/logs/` | `api.log`、`minio.log`、`worker.log`、备份日志等 |
| `var/backups/` | 默认备份基准目录（可由 `HISPLATFORM_BACKUP_BASE` 或安装参数覆盖） |
| `var/cache/`、`var/work/` | 数据集缓存与训练工作目录 |
| `var/agent-llm.key` | 未设置 `HISPLATFORM_AGENT_SECRET_KEY` 时自动生成的 Fernet 密钥（权限 `600`，解密个人 API Key 与 MFA 密钥），需单独备份 |
| `var/storage-encryption.key` | 未设置 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 时自动生成的对象存储加密密钥（权限 `600`，解密 `HISENC1` 对象），需单独备份 |
| `var/worker.lock` | 独立 Worker/内置调度器文件锁（`fcntl.flock`，记录 PID，权限 `600`） |
| `data/` | 数据集源文件、文献 PDF 等本地数据 |

权限示例（把占位符替换为实际用户/组；仓库目录本身需可读写）：

```bash
sudo install -d -m 755 -o <app-user> -g <app-group> /opt/hisplatform
# 如果仓库与 var/data 已存在，按需修正属主（先确认不会误改其它文件）：
sudo chown -R <app-user>:<app-group> var data
chmod 600 .env
chmod 700 var/backups
# 自动生成的密钥文件 (var/agent-llm.key、var/storage-encryption.key) 应为 600 且属主为服务用户
chmod 600 var/agent-llm.key var/storage-encryption.key 2>/dev/null || true
```

## 4. 首次部署

以下步骤默认从仓库根目录执行。

### 4.1 获取代码并准备 .env

```bash
# 将仓库克隆/更新到部署目录，例如 /opt/hisplatform
git clone <仓库地址> /opt/hisplatform
cd /opt/hisplatform
git checkout <部署分支或发布标签>
cp .env.example .env
chmod 600 .env
```

编辑 `.env`。下面是服务器部署时建议关注的关键项（值仅为示例/占位符，请按实际环境与当前 `.env.example` 为准）：

```dotenv
HISPLATFORM_DATABASE_URL=sqlite:///var/hsi.db
HISPLATFORM_API_HOST=127.0.0.1
HISPLATFORM_API_PORT=8010

# 单机推荐 local；如果使用 MinIO，改为 minio 并配置下方 MinIO 项
HISPLATFORM_STORAGE_BACKEND=local
# HISPLATFORM_LOCAL_OBJECTS_DIR=var/objects

# 对象存储静态加密（AES-256-GCM 分块 HISENC1，默认开启，兼容历史明文对象）
# 密钥留空时自动生成 var/storage-encryption.key（权限 600）；必须与备份分开妥善保存
HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true
# HISPLATFORM_STORAGE_ENCRYPTION_KEY=<随机长字符串>

# MinIO 后端示例（务必替换默认密钥；控制台/API 默认仅监听本机）
# HISPLATFORM_MINIO_ENDPOINT=127.0.0.1:9000
# HISPLATFORM_MINIO_ACCESS_KEY=<minio-access-key>
# HISPLATFORM_MINIO_SECRET_KEY=<minio-secret-key>
# HISPLATFORM_MINIO_BUCKET=hsi-platform
# HISPLATFORM_MINIO_SECURE=false
# HISPLATFORM_MINIO_DATA_DIR=var/minio-data

# HTTPS 环境务必开启 Secure Cookie；同机 nginx 反代时信任本机回环代理头
HISPLATFORM_AUTH_COOKIE_SECURE=true
HISPLATFORM_TRUSTED_PROXIES=127.0.0.1
HISPLATFORM_SECURITY_HEADERS_ENABLED=true
HISPLATFORM_HSTS_ENABLED=true
# 可选：覆盖默认 CSP（/orca* 路径自动跳过 CSP）；跨域部署才配置 JSON 数组
# HISPLATFORM_CONTENT_SECURITY_POLICY=default-src 'self'; ...
# HISPLATFORM_CORS_ORIGINS=

# MFA / OIDC SSO（默认关闭；启用 OIDC 时回调需与提供方登记一致）
HISPLATFORM_MFA_ISSUER=HISplatform
# HISPLATFORM_OIDC_ENABLED=false
# HISPLATFORM_OIDC_PROVIDER_NAME=SSO
# HISPLATFORM_OIDC_ISSUER=https://<idp-issuer>
# HISPLATFORM_OIDC_CLIENT_ID=<client-id>
# HISPLATFORM_OIDC_CLIENT_SECRET=<client-secret>
# HISPLATFORM_OIDC_REDIRECT_URI=https://<domain>/api/auth/oidc/callback
# HISPLATFORM_OIDC_SCOPES="openid profile email"
# HISPLATFORM_OIDC_AUTO_CREATE_USERS=true
# HISPLATFORM_OIDC_DEFAULT_ROLE=researcher
# HISPLATFORM_OIDC_ADMIN_GROUP=<可选管理员组>

# 运行完成/失败通知：用户 Webhook/邮箱在账号设置中配置；邮件需要平台级 SMTP
# HISPLATFORM_SMTP_HOST=smtp.<domain>
# HISPLATFORM_SMTP_PORT=587
# HISPLATFORM_SMTP_USERNAME=<smtp-user>
# HISPLATFORM_SMTP_PASSWORD=<smtp-password>
# HISPLATFORM_SMTP_FROM=<smtp-from@domain>
# HISPLATFORM_SMTP_STARTTLS=true
# HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS=8
# 通知 Webhook 默认拒绝回环/私网/链路本地/保留/组播/未指定地址（SSRF 防护，且禁用重定向）；
# 如确有内网通知接收端，显式配置允许的主机/IP/CIDR（逗号分隔）：
# HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS=

# 可观测性与告警（令牌请使用随机长字符串，不要复用密码）
HISPLATFORM_ACCESS_LOG_ENABLED=true
HISPLATFORM_LOG_JSON=false
HISPLATFORM_METRICS_ENABLED=true
HISPLATFORM_METRICS_TOKEN=<随机长令牌>
# HISPLATFORM_ALERT_WEBHOOK_URL=https://<webhook-host>/<path>
# HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS=60
# HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS=300

# 个人 API Key 与 MFA 密钥加密（Fernet）。留空时自动生成 var/agent-llm.key（权限 600）；
# 建议显式设置随机长字符串并单独妥善备份，恢复数据库时必须使用同一密钥才能解密旧 Key/密文。
# HISPLATFORM_AGENT_SECRET_KEY=<随机长字符串>

# 备份基准目录与保留份数（安装脚本/备份脚本读取；systemd unit 环境变量优先于 .env）
# HISPLATFORM_BACKUP_BASE=var/backups
# HISPLATFORM_BACKUP_KEEP=7

# 配额与限流（0 表示关闭对应限制；按实验室人数/GPU 情况设置）
HISPLATFORM_RATE_LIMIT_ENABLED=true
HISPLATFORM_API_RATE_LIMIT_PER_MINUTE=600
HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE=60
HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE=30
HISPLATFORM_USER_STORAGE_QUOTA_GB=0
HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER=0

# 调度与训练/运行时
# true（默认）：调度器/自动任务/保留清理运行在 API 进程内；
# 使用 --with-worker 时安装脚本的 drop-in 会设为 false，由独立 Worker 运行
HISPLATFORM_EMBEDDED_SCHEDULER=true
HISPLATFORM_MAX_CONCURRENT_RUNS=1
HISPLATFORM_DEFAULT_DEVICE=auto
# 默认 docker 沙箱；仅受信任环境显式改为 host（安全警告会提示）
HISPLATFORM_MODEL_RUNTIME=docker
```

注意：

- `HISPLATFORM_MODEL_RUNTIME` 默认 `docker`（外部模型默认在 Docker 沙箱运行，见第 10 节）；只有受信任环境需要显式回退 `host`，此时 `/api/system` 的 `security.warnings` 会提示风险。首次使用 Docker 运行时需构建/检查镜像（`scripts/build_model_image.sh`、`scripts/docker_preflight.sh`）。
- `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` 默认开启对象存储透明加密（AES-256-GCM 分块 `HISENC1`）：`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 留空时自动生成 `var/storage-encryption.key`（权限 `600`），兼容读取历史明文对象；启用加密时 MinIO 预签名 URL 返回空（`presigned_url()=None`），读取需经平台接口。**密钥必须与备份分开妥善备份**：丢失或更换后已有加密对象读取会抛 `StorageDecryptError` 无法解密；`scripts/backup.sh` 归档的对象是解密后的明文（除非备份卷/磁盘本身加密），详见第 8 节和 [`docs/backup-restore.md`](backup-restore.md)。
- `HISPLATFORM_OIDC_*` 默认关闭（`HISPLATFORM_OIDC_ENABLED=false`）。启用后 `GET /api/auth/oidc/login` 使用 issuer 的 `.well-known/openid-configuration` 与 PKCE，提供方登记的 Redirect URI 必须与 `HISPLATFORM_OIDC_REDIRECT_URI` 完全一致，本站点回调固定为 `https://<domain>/api/auth/oidc/callback`（把 `<domain>` 换成实际对外域名/IP，需与 nginx `server_name`、证书和浏览器地址一致）；部署在 nginx 后需配置 `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 与 `HISPLATFORM_AUTH_COOKIE_SECURE=true`，并确保外部访问 URL 与证书/域名一致。`HISPLATFORM_OIDC_AUTO_CREATE_USERS`（默认 `true`）、`HISPLATFORM_OIDC_DEFAULT_ROLE`（默认 `researcher`）和 `HISPLATFORM_OIDC_ADMIN_GROUP`（按 `groups` claim 映射 admin）控制账号创建与授权；`HISPLATFORM_OIDC_CLIENT_SECRET` 只放 `.env`/受限环境，不要提交。账号绑定规则：已绑定的 `sub` 始终复用；仅当 ID Token 的 `email_verified` 为 `true` 时才按邮箱绑定/更新本地账号邮箱；不再按用户名/preferred_username 自动绑定已有账号（避免冒充本地管理员），未验证邮箱不会写入账号或用于绑定。
- MFA 为账号级 TOTP（6 位、30 秒，支持前后 1 个窗口）+ 8 个一次性恢复码；`HISPLATFORM_MFA_ISSUER` 默认 `HISplatform`。TOTP 密钥以 Fernet 密文存入 `users.mfa_secret_encrypted`，与个人 API Key 共用 `HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key`，该密钥丢失会导致 MFA 密钥与个人 API Key 无法解密（可用恢复码/管理员重置），需与备份分开保管。
- 通知：用户在账号设置配置 Webhook/邮箱与成功/失败开关；平台级 SMTP 需同时设置 `HISPLATFORM_SMTP_HOST` 和 `HISPLATFORM_SMTP_FROM` 才会发送邮件（`HISPLATFORM_SMTP_STARTTLS=true` 时使用 STARTTLS，有用户名时登录），`HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` 默认 8 秒；通知失败只记日志不重试、不影响 run。Webhook URL 校验与发送均执行 SSRF 防护：拒绝内嵌凭据、非 http(s)、解析后指向回环/私网/链路本地/保留/组播/未指定地址的主机，发送时禁用重定向（`follow_redirects=False`）；内网通知接收端需显式配置 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR 逗号分隔）才允许。
- `HISPLATFORM_API_HOST` 保持 `127.0.0.1`，不要改成 `0.0.0.0` 直接暴露后端端口；对外统一由 nginx 443 提供服务。
- `HISPLATFORM_AUTH_COOKIE_SECURE=true` 需要浏览器通过 HTTPS 访问；如果临时只在本机 HTTP 调试，可先保持注释/`false`，正式启用 HTTPS 后再改为 `true` 并重启服务。
- `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 表示只有来自本机回环的 nginx 才允许覆盖 `X-Forwarded-*`（应用到限流、审计和真实客户端 IP 解析）；不要在不可信网络中放开过宽的代理范围。
- 同源 nginx 部署无需 CORS，保持 `HISPLATFORM_CORS_ORIGINS` 为空；仅在确有跨域需求时配置 JSON 数组，不要使用通配符。
- 安全响应头默认开启（CSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`，以及 HTTPS 下的 HSTS）；`/orca*` 路径自动跳过 CSP 以兼容 Orca 内嵌客户端。如自定义 CSP 导致页面或 Orca 异常，可调整 `HISPLATFORM_CONTENT_SECURITY_POLICY` 或暂时设 `HISPLATFORM_SECURITY_HEADERS_ENABLED=false` 排查。
- 外部 Agent（用户自己电脑上安装的 Orca / Claude Code / Codex / OpenCode 等）不需要在服务器额外安装或启动每用户运行时，也没有新增必填环境变量；用户通过 HTTPS 访问现有 `/api/mcp` 与 `/api/agent/gateway/v1/*`。若只使用用户自装 Agent，可将 `HISPLATFORM_AGENT_ORCA_MODE=off` 关闭内嵌共享 Orca 自动启动（不影响 MCP/网关/平台智能体）。内嵌共享 Orca 的接口、代理与 WebSocket 仅管理员可用（前端 Orca 页签仅管理员可见），MCP 的 Orca 工具与模型包导入/doctor 仅管理员，`retry_agent_task` 仅任务创建者或管理员；个人 API、工作流、平台智能体会话与外部 Agent 接入仍对编辑者开放。相关配置与 Token scope 说明见第 7.6 节和 [`docs/external-agent.md`](external-agent.md)。
- `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS`（个人 API Base URL 允许指向本机/内网/保留地址的主机/IP/CIDR 逗号白名单；默认拒绝 SSRF 目标，连接本地 Ollama/vLLM 网关时显式配置）与 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（通知 Webhook 内网白名单，主机/IP/CIDR 逗号分隔）；`HISPLATFORM_AGENT_SECRET_KEY` 用于加密保存用户的个人模型 API Key 与 MFA TOTP 密钥，现由 pydantic Settings 读取，因此直接 uvicorn、systemd `EnvironmentFile` 与 `.env` 均生效（进程环境变量优先于 `.env`）。未设置时会自动生成 `var/agent-llm.key`（权限 `600`）。请把环境变量值或该 key 文件与数据库备份分开妥善保管；更换/丢失密钥后，数据库中的旧密文无法解密，用户需要重新保存 API Key。不要提交该 key 文件或 .env。
- `HISPLATFORM_BACKUP_BASE` / `HISPLATFORM_BACKUP_KEEP` 提供默认备份目录与保留份数；systemd 备份 unit 中的 `Environment=HISPLATFORM_BACKUP_BASE=...` 作为进程环境变量优先于 `.env`。
- 不要提交 `.env`，也不要把真实密钥写进命令历史、脚本或聊天记录。

### 4.2 安装后端依赖

```bash
bash scripts/setup_env.sh
```

该脚本会：

- 在 conda 中检查 `hsi-platform` 环境；不存在时从 `HIS_test` 克隆（如果你的机器没有 `HIS_test`，请先准备 Python 3.10 conda 环境，再安装项目）；
- 执行 `pip install -e ".[dev]"`；
- 检查 torch/CUDA 可用性；
- 安装前端 `node_modules`（若尚未安装）。

如果 conda 不在 `$HOME/miniconda3` 或环境路径不同，请先按本机 conda 安装方式初始化，并在第 5 节的安装脚本中用 `--python` 指向 `hsi-platform` 环境的 Python（例如 `<conda环境路径>/bin/python`）。

### 4.3 构建前端

```bash
cd frontend
npm ci
npm run build
cd ..
```

需要 Node 22。构建产物输出到 `frontend/dist/`，后端会直接托管 SPA（`/` 与 `/assets`）。修改前端代码后需要重新构建；`scripts/start.sh` 在开发态也会在 `frontend/dist/index.html` 缺失或源文件较新时自动构建。

### 4.4 初始化管理员与首次启动验证

先用脚本方式启动一次，确认本机可运行（此时不要同时启用 systemd 服务）：

```bash
bash scripts/start.sh
curl -fsS http://127.0.0.1:8010/api/health
```

首次访问平台需要创建管理员。推荐在本机通过 SSH 端口转发用浏览器打开 `http://127.0.0.1:8010/`，按页面提示设置管理员账号密码，避免把密码写进命令行历史：

```bash
ssh -L 8010:127.0.0.1:8010 <user>@<server>
# 然后在本地浏览器打开 http://127.0.0.1:8010/
```

如果必须在服务器本机用 curl 初始化，使用占位符替换密码，并注意清理 shell 历史：

```bash
curl -fsS -X POST http://127.0.0.1:8010/api/auth/setup \
  -H 'Content-Type: application/json' \
  -d '{"username":"<admin>","display_name":"<显示名>","password":"<强密码>"}'
```

验收通过后停止脚本启动的进程（否则会与 systemd 抢占 8010 端口）：

```bash
bash scripts/stop.sh
```

注意：`scripts/stop.sh` 同时会停止由 `scripts/start_minio.sh` 启动的 MinIO；如果选择 MinIO 后端并准备交给独立服务管理，请确认其启动方式后再停止。

## 5. systemd 安装与日常运维

### 5.1 准备 TLS 证书

`--with-nginx` 会在安装 nginx 配置前检查证书和私钥文件存在。可先按第 7 节生成自签证书或申请 Let's Encrypt 证书。使用自签示例路径 `/etc/ssl/hisplatform/server.crt` 与 `/etc/ssl/hisplatform/server.key`；使用 certbot 时通常是 `/etc/letsencrypt/live/<domain>/fullchain.pem` 与 `privkey.pem`。

### 5.2 预览与安装

先 dry-run 检查渲染结果（不需要 root，也不会写 `/etc`）：

```bash
bash deploy/install-systemd.sh --dry-run
bash deploy/install-systemd.sh --dry-run --with-nginx \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key
# 如需独立 Worker，可额外加 --with-worker 预览 worker unit 与 drop-in
bash deploy/install-systemd.sh --dry-run --with-worker
```

确认输出中没有残留 `@...@` 占位符、路径与用户正确后，用 sudo 安装（确保没有正在运行的 `scripts/start.sh` 实例）：

```bash
sudo bash deploy/install-systemd.sh \
  --with-nginx \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key \
  --backup-base "$PWD/var/backups" \
  --backup-keep 7
```

安装脚本会：

- 生成并写入 `/etc/systemd/system/hisplatform.service`、`hisplatform-backup.service`、`hisplatform-backup.timer`；
- 如指定 `--with-worker`：额外写入 `/etc/systemd/system/hisplatform-worker.service` 与 `/etc/systemd/system/hisplatform.service.d/worker.conf`（drop-in 设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false`，关闭 API 内置调度器），enable 并默认启动/重启 Worker；Worker 日志追加到 `var/logs/worker.log`。不加 `--with-worker` 时保持默认单进程内嵌调度器；
- 写入 `/etc/logrotate.d/hisplatform`，轮转 `var/logs/*.log`；
- 收紧权限：把仓库内 `var`、`var/logs`、`var/backups`、`var/objects`、`var/work`、`var/cache`、`data` 设为服务用户 `700`，`.env`、`var/*.db*`、`var/*.key` 与 `var/logs/*.log` 设为 `600`，`var/backups` 递归去除组/其他权限；
- 执行 `systemctl daemon-reload`，`enable` 服务与备份 timer，并默认启动/重启 `hisplatform.service`、启动 `hisplatform-backup.timer`；
- 如果指定 `--with-nginx`：先备份已有 `/etc/nginx/conf.d/hisplatform.conf` 为 `.bak.<时间戳>`，安装新配置并运行 `nginx -t`；校验失败会自动还原并退出非 0。校验通过后重载（或启动）nginx。

常用选项：

- `--with-worker`：同时安装并启用独立后台 Worker（调度器、自动任务、保留清理、告警），通过 drop-in 关闭 API 内置调度器；详见 5.6 节。
- `--user <user>` / `--group <group>`：服务运行用户/组（默认 sudo 用户；不要默认用 root）。
- `--python <path>`：API/Worker 使用的 Python（默认 `$HOME/miniconda3/envs/hsi-platform/bin/python`，其次目标用户 home 下同名路径，再退回 `python`/`python3`）。
- `--backup-base <dir>` / `--backup-keep <N>`：定时备份基准目录与保留份数（默认仓库 `var/backups`、保留 7 份）。安装脚本优先使用命令行参数，其次环境变量，其次 `.env` 中的同名项。
- `--no-start`：只安装并 enable，不立即启动/重启服务与 timer，便于手工检查。
- `--root <dir>`：覆盖自动推断的仓库根目录（主要用于测试）。

### 5.3 运行用户与 systemd 加固说明

- `hisplatform.service` 以 `User=@USER@` / `Group=@GROUP@` 非 root 运行，`WorkingDirectory` 为仓库根，`EnvironmentFile=-<仓库根>/.env` 加载环境变量。
- `ExecStart` 使用 `--host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log`：后端不自行解析代理头，命中 `HISPLATFORM_TRUSTED_PROXIES` 的可信代理才由应用层处理转发头；访问日志由应用中间件统一记录（不含 query），关闭 uvicorn 自带访问日志避免重复和令牌泄露。
- 已启用 `NoNewPrivileges=true`、`ProtectSystem=full`、`ProtectKernelTunables=true`、`ProtectControlGroups=true`、`RestrictSUIDSGID=true`、`LimitNOFILE=65536`、`UMask=0077`（API、Worker、备份 unit 与 API worker drop-in 均设置）；`ReadWritePaths` 显式允许仓库内 `var/` 与 `data/` 写入。
- **不要启用 `PrivateTmp`**：平台通过 tmux 启动训练任务，需要与 /tmp 共享；启用私有 /tmp 会导致 tmux/子进程路径或临时文件不可见。
- `ProtectSystem=full` 只把 `/usr`、`/boot`、`/etc` 等系统目录设为只读，`/opt`、`/srv`、`/data*`、`/home` 仍可写；部署在 `/opt/hisplatform` 等路径即可。若将来你启用更严格的 `ProtectHome`，需按模板注释评估是否设置 `ProtectHome=false`。
- 模板未强制限制服务可访问的其它目录；如需进一步隔离，可按实际部署路径扩展 `ReadWritePaths`/`ReadOnlyPaths`，并自行验证 tmux、Docker socket（使用 Docker 模型运行时）等需求。
- `StandardOutput`/`StandardError` 追加到 `var/logs/api.log`；`scripts/start.sh` 也改为追加写日志（`>>`），避免重启覆盖历史日志。
- `hisplatform-worker.service` 使用同样的非 root 用户、`WorkingDirectory`、`EnvironmentFile`、`PYTHONPATH`、`UMask=0077` 与加固项，`ExecStart=@PYTHON@ -m hsi_platform.worker`，日志追加到 `var/logs/worker.log`，`KillSignal=SIGTERM`、`TimeoutStopSec=30`；它同样需要 `var/` 与 `data/` 写权限以及共享的数据库/对象存储/密钥配置。

### 5.4 日志与状态

```bash
systemctl status hisplatform.service
journalctl -u hisplatform.service -f
tail -f var/logs/api.log

# 使用 --with-worker 时
systemctl status hisplatform-worker.service
journalctl -u hisplatform-worker.service -f
tail -f var/logs/worker.log
ls -l var/worker.lock

# 定时备份 timer/服务
systemctl list-timers --all | grep hisplatform
ls -la var/backups/
journalctl -u hisplatform-backup.service -n 100 --no-pager
```

### 5.5 启停、更新与脚本的关系

systemd 部署后，日常启停请使用 systemd，不要同时用 `scripts/start.sh` 再起一个进程：

```bash
sudo systemctl start hisplatform.service
sudo systemctl stop hisplatform.service
sudo systemctl restart hisplatform.service
sudo systemctl status hisplatform.service
# 使用 --with-worker 时：
sudo systemctl start hisplatform-worker.service
sudo systemctl stop hisplatform-worker.service
sudo systemctl restart hisplatform-worker.service
sudo systemctl status hisplatform-worker.service
sudo systemctl disable --now hisplatform-backup.timer   # 仅在改用 cron 等其它备份方式时
```

- `scripts/start.sh` / `scripts/stop.sh` 仍可用于开发/排查，但它们管理的是 `var/api.pid`（uvicorn）和 MinIO；systemd 的 uvicorn 不会写该 pid 文件。二者不要同时运行（独立 Worker 也不会由脚本启停）。
- **MinIO 后端注意**：`hisplatform.service` 只启动 API，不会启动 MinIO（`scripts/start.sh` 里的 MinIO 启动逻辑不在 systemd 单元中）。如果 `.env` 使用 `HISPLATFORM_STORAGE_BACKEND=minio`，请把 MinIO 作为独立服务管理（推荐官方 MinIO systemd 服务或容器，绑定 `127.0.0.1:9000` 与控制台 `127.0.0.1:9001`，并确保先于 API 启动）；单机更简单可靠的选择是 `HISPLATFORM_STORAGE_BACKEND=local`。
- 停止/重启 API 前先确认没有正在运行的训练任务（`tmux ls` 检查 `hsi-run*` 会话）；systemd 停止服务时会清理其服务 cgroup 内的进程，可能影响该服务派生的训练进程。使用独立 Worker 时，停止 Worker 后 API 不会自动接管调度，需要重启 API（恢复内置调度器）或再启动一个 Worker。

### 5.6 独立 Worker（可选）

默认单机部署仍使用 API 进程内调度器（`HISPLATFORM_EMBEDDED_SCHEDULER=true`）。如希望 API 重启不打断排队/自动任务，或单独限制后台任务资源，可把调度器、`AgentTaskWorker`、`RetentionWorker`、`AlertWorker` 拆到独立 Worker：

- 推荐安装方式（与 API 共用同一仓库、`.env`、Python 环境和 `var/`、`data/` 权限）：

```bash
sudo bash deploy/install-systemd.sh --with-worker
# 需要同时安装 nginx 时合并 --with-nginx 等参数；先加 --dry-run 预览
```

  脚本会安装 `/etc/systemd/system/hisplatform-worker.service` 和 `/etc/systemd/system/hisplatform.service.d/worker.conf`（drop-in 设置 `Environment=HISPLATFORM_EMBEDDED_SCHEDULER=false` 与 `UMask=0077`），并默认启动 Worker；之后 API 不再启动内置调度器，但仍提供 HTTP 服务与业务接口。

- 手工方式：在 `.env` 设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false`，把 `deploy/systemd/hisplatform-worker.service.in` 按同目录其它 unit 的方式渲染到 `/etc/systemd/system/hisplatform-worker.service`，`systemctl daemon-reload && systemctl enable --now hisplatform-worker.service`；同时确保 API 进程的环境也为 `false`（修改 `.env` 后重启 API）。
- 互斥与日志：API 内置调度器与独立 Worker 都通过 `var/worker.lock` 的 `fcntl.flock` 抢占同一把锁；API 若发现锁已被 Worker 持有，会记录 warning 并跳过内置调度器/自动任务/保留清理；Worker 若抢锁失败会记录错误并以退出码 1 退出。Worker 日志追加到 `var/logs/worker.log`，启动成功后包含“HISplatform Worker 已启动”日志；`var/worker.lock` 记录当前持有者的 PID（权限 `600`）。
- 启停与更新：`systemctl stop hisplatform-worker.service` 发送 `SIGTERM`，Worker 停止调度/后台线程并释放锁；停止 Worker 后 API 不会自动接管，需要重启 API 或手动再启动 Worker。升级时建议先备份，再停止 Worker 与 API，更新代码/依赖/前端，先启动 API 让 `init_db()` 执行 Alembic 迁移，再启动 Worker；或重启两者后检查迁移日志。两者必须使用相同的 `.env`、数据库/对象存储配置、`HISPLATFORM_AGENT_SECRET_KEY`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或共享的密钥文件）和模型运行时配置。
- 单机范围内 Worker 无需额外端口；锁只对同机同数据目录生效，多主机部署必须由编排层保证只有一个 Worker（见 [`docs/scaling.md`](scaling.md)）。

## 6. 防火墙与端口

只对局域网/外部放行 80 与 443（以及管理用 SSH），不要暴露 `8010`、`9000`、`9001`、`5173` 等内部端口。以 `ufw` 为例（按实际发行版防火墙工具调整）：

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

检查监听地址（后端与 MinIO 应只监听 `127.0.0.1`）：

```bash
sudo ss -ltnp | grep -E ':(80|443|8010|9000|9001)\b'
```

- `127.0.0.1:8010`：uvicorn API（只允许本机 nginx 访问）。
- `127.0.0.1:9000` / `127.0.0.1:9001`：MinIO API/控制台（仅本机；控制台需要时使用 SSH 隧道访问）。
- `0.0.0.0:80` / `0.0.0.0:443`（或 `[::]`）：nginx 对外入口。
- 如果服务器还有其它防火墙（云安全组、机房网关），同样只放行 80/443/SSH；局域网访问说明见第 7.4 节。

## 7. nginx 与 TLS

### 7.1 模板行为

`deploy/nginx/hisplatform.conf.in` 安装到 `/etc/nginx/conf.d/hisplatform.conf`（标准 Debian/Ubuntu nginx 的 `conf.d/*.conf` 位于 `http {}` 上下文内；`map` 指令只能放在 http 上下文，模板顶部已包含 `map $http_upgrade $connection_upgrade`，如你的 nginx 配置结构不同，请把该 `map` 移到 `http {}` 内并确保只定义一次）。

模板提供：

- 80 -> 301 跳转到 HTTPS；保留 `/.well-known/acme-challenge/` 给 certbot webroot 续期；
- 443 `ssl` + `http2`，TLS 1.2/1.3；`server_tokens off`；
- `client_max_body_size 6g`，`proxy_request_buffering off`，`proxy_buffering off`，`proxy_read_timeout 3600s` / `proxy_send_timeout 3600s`；
- 持久转发 `Host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`、`X-Forwarded-Host`；
- `Upgrade` / `Connection` 透传，支持 WebSocket/SSE；
- `location = /metrics` 仅允许 `127.0.0.1` / `::1` 访问，其它来源返回 403（Prometheus 建议在同机抓取；若需要远程抓取见第 9 节）；
- 反向代理到 `http://127.0.0.1:8010`（由安装脚本的 `PORT` 渲染）。

本模板面向单机单 API。需要多 API 节点/负载均衡时使用 `deploy/nginx/hisplatform-lb.conf.in`（`ip_hash` 粘滞 Orca WebSocket）并阅读 [`docs/scaling.md`](scaling.md)；默认单机方案不启用 LB/PostgreSQL。

### 7.2 自签证书（局域网/测试）

适合没有公网域名、仅局域网 IP/主机名访问的实验室环境。把 `<server-name>` 与 `<lan-ip>` 替换为实际值（证书 SAN 要包含浏览器访问使用的名字；用 IP 访问就加 IP）：

```bash
sudo install -d -m 700 /etc/ssl/hisplatform
sudo openssl req -x509 -newkey rsa:4096 -sha256 -days 825 -nodes \
  -keyout /etc/ssl/hisplatform/server.key \
  -out /etc/ssl/hisplatform/server.crt \
  -subj "/CN=<server-name>" \
  -addext "subjectAltName=DNS:<server-name>,IP:<lan-ip>"
sudo chmod 600 /etc/ssl/hisplatform/server.key
sudo chmod 644 /etc/ssl/hisplatform/server.crt
```

然后使用安装脚本并传入 `--ssl-cert /etc/ssl/hisplatform/server.crt --ssl-key /etc/ssl/hisplatform/server.key`。浏览器首次访问会提示自签证书不受信任；确认指纹后继续，或把该证书作为受信任 CA 导入实验室客户端。`HISPLATFORM_AUTH_COOKIE_SECURE=true` 在自签 HTTPS 下同样生效（浏览器信任/例外后 cookie 可正常发送）。

### 7.3 Let's Encrypt / certbot

如果有可解析到服务器的域名（局域网内部 DNS 也可，但 Let's Encrypt 公共签发需要公网可达或使用 DNS-01；内网服务器通常更适合自签或内部 CA）：

```bash
sudo apt-get update && sudo apt-get install -y certbot
# 独立模式首次签发（要求 80 端口暂时空闲；若 nginx 已在监听，先用 webroot 或临时停 nginx）
sudo certbot certonly --standalone -d <domain> \
  --deploy-hook "systemctl reload nginx"
```

或者把域名解析/验证交给已有 webroot（需要 `/var/www/html` 可写并由 nginx 的 80 server 提供 `/.well-known/acme-challenge/`）：

```bash
sudo mkdir -p /var/www/html
sudo certbot certonly --webroot -w /var/www/html -d <domain> \
  --deploy-hook "systemctl reload nginx"
```

使用签发路径安装：

```bash
sudo bash deploy/install-systemd.sh \
  --with-nginx \
  --server-name <domain> \
  --ssl-cert /etc/letsencrypt/live/<domain>/fullchain.pem \
  --ssl-key /etc/letsencrypt/live/<domain>/privkey.pem
```

certbot 通常自带自动续期 timer（如 `certbot.timer`）；可用 `sudo certbot renew --dry-run` 验证，续期后的 reload 由 deploy-hook（或发行版 hook）完成，不需要重新运行安装脚本。若省略 `--ssl-cert/--ssl-key` 且 `--server-name` 不是 `_`，安装脚本会默认使用上述 Let's Encrypt 路径，但文件必须已经存在。

### 7.4 局域网访问

- 建议给服务器配置固定内网 IP 与内部 DNS 名称（或在客户端 hosts 添加记录），访问 `https://<server-name>/`。
- `server_name` 应与浏览器地址一致；如果直接用 IP 访问，把 `--server-name` 设为该 IP 或在证书 SAN 中包含 IP，否则证书名不匹配。
- 局域网客户端只需能访问 80/443；不要开放后端 8010 或 MinIO 9000/9001 给局域网。
- 大文件上传（平台支持单文件最高 5GB）：模板已设置 `client_max_body_size 6g`、关闭请求/响应缓冲并放长超时。请同时确认服务器磁盘与 /tmp/工作目录空间、浏览器网络稳定性以及后端上传配额/限流配置。
- SSE/WebSocket：模板已配置 `proxy_http_version 1.1`、`Upgrade`/`Connection` 与 `proxy_buffering off`；如果中间还有防火墙/NAT/代理，请把空闲连接超时调到大于平台最长日志流时长，或依赖前端自动重连（训练本身在 tmux 中继续运行）。

### 7.5 nginx 配置修改与校验

```bash
sudo nginx -t
sudo systemctl reload nginx
sudo journalctl -u nginx -n 100 --no-pager
```

手工修改 `/etc/nginx/conf.d/hisplatform.conf` 前先备份；如果通过 `install-systemd.sh --with-nginx` 重新安装，脚本会自动保留 `.bak.<时间戳>`。

### 7.6 外部 Agent 接入（MCP 与个人模型网关，可选）

外部 Agent 指用户在自己的电脑/终端上安装的 Agent（Orca、Claude Code、Codex、OpenCode 等），服务器只提供 HTTPS API，不需要安装或运行每个用户的 Agent 运行时；内嵌「Orca 智能体」页签仍是仅管理员可见/可用的服务器共享运行时（非管理员接口/代理 403、WebSocket 1008），二者边界见 [`docs/external-agent.md`](external-agent.md)。

- **网络与反向代理**：无需新增端口或 systemd 服务，现有 nginx 443 模板已将 `/api/...` 反代到 `127.0.0.1:8010`，并配置 `proxy_buffering off`、`proxy_read_timeout 3600s` 等，可直接支持 `/api/mcp` 与 `/api/agent/gateway/v1/chat/completions` 的 SSE 流式响应；如使用自建反代，务必关闭响应缓冲并放宽读超时，且只暴露 443、不要直接暴露 8010。
- **Token 与权限**：用户在「我的账号 → API Token」新建「外部 Agent 接入（读写 + 模型网关）」预设（`read,write,agent`）；MCP 与模型网关需要 `agent` scope，普通 `read,write` Token 仍可用于 SDK/API 但不能调用这两类端点。Token 明文只显示一次，保存后不可再查看；提醒用户不要把含 `hsi_pat_...` 的 MCP/Agent 配置提交到仓库或共享目录，泄露后立即在账户设置撤销。viewer 仅能使用 MCP 只读工具，写工具按角色拒绝；模型网关与 `GET /api/agent/external/config` 仅编辑者可用。模型包导入/doctor 与全部 Orca 工具仅管理员可用；`retry_agent_task` 仅任务创建者或管理员；共享 Orca 的接口、代理与 WebSocket 仅管理员（前端 Orca 页签仅管理员可见）。
- **模型网关与账本**：网关使用该用户在「个人 API 与走账」保存并加密的上游 API Key/模型与月度预算（OpenAI 兼容服务商；Anthropic/Google 不转换），调用记入个人 `agent_usage_events`，日志/错误脱敏 Key；不需要平台级额外 API Key。
- **可选关闭内嵌 Orca**：若实验室只使用用户自装 Agent，可在 `.env` 设置 `HISPLATFORM_AGENT_ORCA_MODE=off`（或按需手动停止 Orca 实例）以避免服务器侧共享运行时占用资源；MCP、个人模型网关、平台智能体与 SDK 不依赖 Orca。共享 Orca 仅管理员可用（researcher 访问接口/代理得到 403、WebSocket 以 1008 关闭），普通用户请使用平台智能体或外部 Agent。
- **升级与数据**：外部 Agent 接入复用既有 `api_tokens.scopes` 与 `agent_usage_events`，不新增数据库迁移（仍 `0001`–`0005`）；升级后无需新增环境变量，按第 11 节正常更新后端/前端并重启即可。

## 8. 备份、恢复、定时任务与日志轮转

### 8.1 定时备份（systemd timer）

`install-systemd.sh` 会安装：

- `hisplatform-backup.service`：`Type=oneshot`，以服务用户运行 `scripts/backup.sh --keep @BACKUP_KEEP@`，并设置 `HISPLATFORM_BACKUP_BASE=@BACKUP_BASE@`；
- `hisplatform-backup.timer`：`OnCalendar=*-*-* 03:30:00`、`Persistent=true`、`RandomizedDelaySec=15min`（每日 03:30 左右执行，关机错过会在开机后补跑）。

默认保留 7 份由 `--backup-keep` 指定；默认基准目录为 `<仓库根>/var/backups`（可用 `--backup-base` 修改）。**修改 systemd timer 的基准目录请重新运行安装脚本（或编辑 unit 后 `systemctl daemon-reload`）**：unit 中的 `Environment=HISPLATFORM_BACKUP_BASE=...` 会作为进程环境变量传给脚本，优先级高于 `.env`。手动运行 `scripts/backup.sh` 时则读取环境变量/`.env` 的 `HISPLATFORM_BACKUP_BASE` 与 `HISPLATFORM_BACKUP_KEEP`。

手动触发/查看：

```bash
sudo systemctl start hisplatform-backup.service
journalctl -u hisplatform-backup.service -n 100 --no-pager
systemctl list-timers --all | grep hisplatform
```

### 8.2 手动备份与保留轮转

```bash
# 默认输出到 var/backups/<UTC时间戳>/，不清理旧备份
bash scripts/backup.sh

# 保留最近 7 份时间戳备份（仅删除严格匹配 YYYYMMDDTHHMMSSZ 的目录）
bash scripts/backup.sh --keep 7

# 使用自定义基准目录（绝对路径请按实际挂载点/占位符替换）
HISPLATFORM_BACKUP_BASE=/mnt/hisplatform-backups bash scripts/backup.sh --keep 7
```

具体保留规则、目录安全校验、manifest 与增量校验见 [`docs/backup-restore.md`](backup-restore.md)。要点：

- 备份完成对象归档后会把数据库 `files.object_key` 与对象备份索引交叉校验；若数据库引用了对象备份中缺失的 key，本次备份失败且不写 `manifest.json`；

- `--keep N` 只清理严格匹配 `YYYYMMDDTHHMMSSZ` 的目录；`pre-restore-*`、`manual-*` 以及当前正在写入的备份目标永远不会被删除；
- `--keep 0` 或负数表示关闭清理（默认值 0）；
- 清理失败只打印警告，不会让本次备份失败；
- 每个时间戳备份目录都包含完整的对象副本（备份内部对同目录是增量校验，但不同时间戳目录之间不共享对象），因此保留份数会显著影响磁盘占用，请结合 `du -sh var/backups` 调整 `--keep`；
- **密钥必须单独备份**：备份不包含 `.env`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key`、`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key` 等密钥文件或环境变量；请把两类密钥与备份分开、保密保存（权限 `600`，不要放进备份目录/Git/nginx 静态目录），并在异地副本中一并妥善保管；
- **备份中的对象是明文**：启用对象存储加密时，`scripts/backup.sh` 通过 `EncryptedObjectStore` 读取并写入 `objects/`，归档内容是解密后的明文（除非备份卷/磁盘本身启用了加密）；备份目录需放在受控存储或加密卷上。

### 8.3 恢复演练

恢复会覆盖当前数据库与对象存储，**必须先停止 API 和独立 Worker（使用独立 Worker 时）并确认没有运行中的训练/排队任务**。`restore.sh` 会拒绝 API 进程、`uvicorn hsi_platform.main:app` 或 `python -m hsi_platform.worker` 进程、被持有的 `var/worker.lock`、存活的 `var/worker.pid`、`hsi-run*` tmux 会话，以及目标库中 `queued`/`starting`/`running`/`cancelling` 的 run。恢复前还会校验 manifest/integrity/SHA-256 与对象数量/总字节，并在修改数据库前快照当前对象（本地硬链接/复制，MinIO 用 `backup_objects.py`）；**对象快照失败会中止恢复，不修改数据库**。本地对象先恢复到同级暂存目录并校验后原子切换（失败不修改现有对象）；MinIO 恢复失败会尽力用快照回滚对象并回滚数据库（可能残留新写入的孤儿对象）。systemd 部署时：

```bash
sudo systemctl stop hisplatform.service
# 使用 --with-worker 时也要停止 Worker，否则它可能继续认领任务/写库：
sudo systemctl stop hisplatform-worker.service
# 如使用 MinIO 后端且 MinIO 为独立服务，请保持/或按其依赖关系确认 MinIO 可用；
# 恢复脚本要求源备份为完整备份目录，并在 var/backups 留下 pre-restore-* 回滚目录。

bash scripts/restore.sh var/backups/<时间戳> --yes
# 需要强制重写对象时（校验仍会执行）：
# bash scripts/restore.sh var/backups/<时间戳> --yes --force

# 先启动 API（init_db 会执行迁移），确认健康后再启动 Worker（如使用）
sudo systemctl start hisplatform.service
sudo systemctl start hisplatform-worker.service
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
python scripts/check_consistency.py
```

恢复前请先阅读 [`docs/backup-restore.md`](backup-restore.md) 的恢复前检查与手动回滚步骤（恢复失败可在 `pre-restore-*` 目录找回原库和对象）。`pre-restore-*` 不会被 `--keep` 自动清理，确认新环境稳定后请手工清理旧回滚目录。若启用对象存储加密，恢复前需确认 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key` 与备份前一致（或明确知道备份中的对象是明文、当前会按新密钥重新加密）；若复用已有加密对象而密钥不匹配，会出现 `StorageDecryptError`。个人 API/MFA 密钥（`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key`）也需与备份前一致，否则旧 API Key/MFA 密文无法解密。

### 8.4 外接盘/NAS 与异地备份建议

- 若把备份放到外接盘或 NAS，先挂载到固定目录并确保 `<app-user>` 可写；用 `--backup-base <挂载目录>/hisplatform-backups` 安装 timer，或手动运行 `HISPLATFORM_BACKUP_BASE=<挂载目录>/hisplatform-backups bash scripts/backup.sh --keep 7`。
- 外接盘/NAS 不应与数据库/对象目录位于同一个易失磁盘上；定期把至少一份完整备份复制到另一台机器或离线介质，并记录恢复步骤。
- 备份目录权限保持 `700`，备份文件 `600`；不要把备份目录放在 nginx 可静态访问的公开目录中。
- 恢复脚本在本地对象存储后端下优先用硬链接做 `pre-restore` 对象快照与恢复暂存目录，要求 `pre-restore` 目录与对象目录在同一文件系统（默认 `var/backups`/`var/objects` 同在仓库 `var/` 下满足；硬链接失败会回退完整复制）；如果调整了 `HISPLATFORM_PRE_RESTORE_DIR` 或对象目录到不同文件系统，请留意空间与耗时（详见 backup-restore 文档）。
- 备份前检查可用空间：`df -h` 与 `du -sh var/hsi.db var/objects var/minio-data var/backups`；对象和多份快照可能占用大量空间。

### 8.5 日志轮转

`install-systemd.sh` 会安装 `/etc/logrotate.d/hisplatform`（模板见 `deploy/logrotate/hisplatform.in`）：

- 轮转 `<仓库根>/var/logs/*.log`，阈值 `size 20M`，保留 `rotate 14`，启用 `compress`、`delaycompress`、`copytruncate`、`missingok`、`notifempty`；
- `copytruncate` 不创建新文件（没有 `create` 指令），轮转副本沿用原日志文件权限；如需更严格权限，请先 `chmod 640`/`600` 收紧 `var/logs/*.log`（或调整应用 umask）；
- 模板包含 `su @USER@ @GROUP@`，用于 root 运行的 logrotate 切换到应用用户读取/轮转日志；如果你的发行版/自定义 wrapper 不允许 `su`，删除该行并确保 logrotate 以 root 运行即可；
- 发行版通常由 `logrotate.timer` 或 cron 每日调用 `/etc/logrotate.d/*`。手动检查配置（调试模式不修改文件）：

```bash
sudo logrotate -d /etc/logrotate.d/hisplatform
# 需要立即强制轮转时（确认无异常后再执行）：
sudo logrotate -f /etc/logrotate.d/hisplatform
```

`scripts/start.sh` 与 systemd 单元都追加写 `var/logs/api.log`，配合 copytruncate 不会因重启清空日志。平台自身的保留策略还会清理过期审计/临时目录/旧训练工作目录；`api.log` 等主要日志由 logrotate 管理。

### 8.6 密钥备份与对象存储加密

- **必须单独备份的密钥**（均不随 `scripts/backup.sh` 备份，也不应写入 Git/nginx 静态目录/备份目录）：
  - 对象存储加密密钥：`HISPLATFORM_STORAGE_ENCRYPTION_KEY`，或未设置时自动生成的 `var/storage-encryption.key`（权限 `600`）。默认 `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`，用于 AES-256-GCM 分块 `HISENC1` 对象加解密。
  - 个人 API/MFA 加密密钥：`HISPLATFORM_AGENT_SECRET_KEY`，或未设置时自动生成的 `var/agent-llm.key`（权限 `600`），用于解密 `user_llm_configs.api_key_encrypted` 与 `users.mfa_secret_encrypted`。
- 建议把环境变量值或密钥文件与数据库/对象备份分开保管（例如离线介质或独立密钥库），并保留至少一份离线副本；若更换密钥，要同时保留旧密钥以读取旧密文/对象。密钥丢失或更换后：已有加密对象读取会抛出 `StorageDecryptError` 无法解密；旧 API Key/MFA 密文无法解密（用户需重新保存 API Key，或使用恢复码/管理员重置 MFA）。历史无 `HISENC1` 魔数的明文对象仍可被兼容读取。
- 备份脚本通过 `EncryptedObjectStore` 读取对象，因此 `var/backups/<ts>/objects/` 中是**解密后的明文**（manifest 与 `objects_index.json` 也记录明文大小/SHA-256）；请确保备份目标卷/磁盘/异地副本本身启用磁盘或存储加密。若绕过脚本直接复制 `var/objects` 或 MinIO bucket 中的密文来“恢复”，或没有原密钥时尝试恢复/读取已有加密对象，必须同时具备原 `var/storage-encryption.key`/`HISPLATFORM_STORAGE_ENCRYPTION_KEY`，否则会失败（`StorageDecryptError`）。
- 启用加密时 MinIO 预签名 URL 返回空（`presigned_url()` 返回 `None`）；依赖直链下载的脚本/前端需改用平台文件接口。恢复后请用 `/api/health`、`GET /api/files/{id}` 抽查对象可读，并运行 `python scripts/check_consistency.py`。

## 9. 监控与告警

### 9.1 健康检查

- `GET /api/health`：轻量存活检查，返回 `{"ok": true, "app": ..., "version": ..., "request_id": ...}`，保持兼容，适合 systemd/nginx/外部探活。
- `GET /api/health/live` 与 `GET /livez`：存活探针，进程可响应即返回 HTTP 200（`status=alive`），不检查依赖，不进入 OpenAPI schema、不消耗通用 API 限流。
- `GET /api/health/ready` 与 `GET /readyz`：就绪探针，执行数据库 `SELECT 1` 并检查对象存储 `health().ready`；两者均正常返回 HTTP 200（`status=ready`），任一异常返回 HTTP 503（`status=not_ready`，`checks.database/object_store` 标明 ok），响应不包含内部错误、连接串或密钥；不进入 OpenAPI schema、不消耗通用 API 限流。适合 LB/编排器摘除故障节点。
- `GET /api/health/detailed`：详细健康状态，无需登录，始终返回 HTTP 200，由 JSON 的 `ok` 字段表示整体状态并附带 `status`（`ok`/`degraded`）；`ok` 仅在数据库可用、对象存储 `ready`、磁盘非 `critical` 且调度器正常时为 `true`。返回的 `checks` 包含：
  - `database`：`ok`、`detail`；
  - `object_store`：`ok`、`backend`、`detail`；
  - `scheduler`：`ok`、`running`、`running_runs`、`queued_runs`；
  - `disk`：`ok`、`level`（`ok`/`warning`/`critical`）、`percent_used`、`free_bytes`、`warn_threshold_percent`、`critical_threshold_percent`；
  - 顶层还有 `request_id`（并响应 `X-Request-ID` 头）。
- 磁盘水位：平台默认 `disk_warn_percent=85`、`disk_critical_percent=95`，在 `/api/system`、`/api/dashboard`、`/api/storage` 与详细健康接口中返回 `warnings`/`level`；请同时用 `df -h`、磁盘监控和告警通道监控 `var/`、`data/`、备份盘与系统盘。
- `/api/system` 的 `security` 段汇总当前安全姿态（监听地址、Cookie Secure、安全响应头/CSP/HSTS、可信代理、metrics token、限流开关等），并在 `warnings` 中提示认证禁用、Cookie 未 Secure、监听 `0.0.0.0`、未配置 metrics token/可信代理、关闭限流、显式使用 `HISPLATFORM_MODEL_RUNTIME=host` 等风险（默认运行时为 `docker`）；部署后请查看并逐项消除警告。
- 使用独立 Worker 时，`/api/health/detailed` 的 `scheduler.running` 只反映 API 进程内的调度线程（关闭内置调度器后为 `false` 属预期），请同时用 `systemctl status hisplatform-worker.service` 与 `var/logs/worker.log` 确认 Worker 正常，并检查 `var/worker.lock` 只有一个持有者。

```bash
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
curl -fsS http://127.0.0.1:8010/api/health/live
curl -fsS http://127.0.0.1:8010/api/health/ready
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
```

### 9.2 Prometheus `/metrics`

平台默认启用 `HISPLATFORM_METRICS_ENABLED=true`（关闭后 `/metrics` 返回 404），在 `/metrics` 暴露 Prometheus 文本指标（`hsi_*` 命名空间）：HTTP 请求计数/耗时（按 method/path_group/status 聚合，ID 段归一化为 `:id`）、进程 uptime/常驻内存、数据库可用性、按状态统计的 run 数与队列数、文件记录数量/总大小、磁盘剩余/使用率/水位级别、对象存储 ready 等。安全约定：

- nginx 模板的 `location = /metrics` 只允许 `127.0.0.1` / `::1` 访问，其它来源 403；后端只监听 `127.0.0.1:8010`；
- `.env` 中 `HISPLATFORM_METRICS_TOKEN` 留空时，后端只允许本机回环来源访问 `/metrics`（非回环来源返回 403）；
- 设置 `HISPLATFORM_METRICS_TOKEN=<随机长令牌>` 后，访问 `/metrics` 必须通过 `Authorization: Bearer <token>` 提供令牌（不接受 `?token=` 查询参数，避免令牌进入访问日志/代理日志），缺失或不匹配返回 401；
- `/metrics` 不属于 `/api/`，不参与通用 API 限流；不要在公开网络暴露 `/metrics`，不要把令牌提交到 Git 或写入 URL 日志。

同机 Prometheus 抓取示例（抓取本机回环后端，避免依赖 nginx ACL；如果设置了令牌请保留 `authorization` 段）：

```yaml
scrape_configs:
  - job_name: hisplatform
    scrape_interval: 30s
    metrics_path: /metrics
    # 仅当 .env 设置了 HISPLATFORM_METRICS_TOKEN 时需要：
    authorization:
      type: Bearer
      credentials: "<HISPLATFORM_METRICS_TOKEN>"
    static_configs:
      - targets: ["127.0.0.1:8010"]
```

如果 Prometheus 不在同一台机器上，请将其放在可信内网或 VPN 中，通过修改 nginx `allow/deny` 与设置 `HISPLATFORM_METRICS_TOKEN` 双重保护，并确保 8010/9000/9001 仍然不直接对外暴露。健康检查可使用 Prometheus blackbox exporter 或外部监控访问 `https://<server-name>/api/health`。

### 9.3 告警 Webhook

`.env` 中配置：

```dotenv
HISPLATFORM_ALERT_WEBHOOK_URL=https://<webhook-host>/<path>
HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS=60
HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS=300
```

平台在持有 `var/worker.lock` 的调度器进程内启动后台告警线程（默认 API 内嵌；使用 `--with-worker` 时在 `hisplatform-worker.service` 进程内，API 不再运行）：启动后立即检查一次，之后默认每 60 秒检查（`HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS`）。当前检查项包括：

- `disk`：磁盘水位达到 `warning` 或 `critical`，或磁盘检查失败；
- `object_store`：对象存储未就绪；
- `database`：数据库连接检查失败。

配置了 `HISPLATFORM_ALERT_WEBHOOK_URL` 时，平台对每个告警用 HTTP POST 发送 JSON（请求超时 5 秒；非 2xx 或网络错误只记录警告日志，不重试），按 `type:level` 在 `HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS`（默认 300 秒）内节流重复通知。未配置 URL 时只写告警日志，不发起外部请求。

Webhook 请求体示例：

```json
{
  "type": "disk",
  "level": "warning",
  "title": "磁盘空间不足",
  "message": "磁盘已使用 87.2%，剩余 123456789 字节，建议尽快清理",
  "timestamp": "2026-01-01T03:30:00.123456+00:00",
  "details": {
    "percent_used": 87.2,
    "free_bytes": 123456789,
    "total_bytes": 1000000000,
    "threshold_percent": 85
  }
}
```

字段说明：`type` 为 `disk` / `object_store` / `database`，`level` 为 `warning` / `critical`，`title` 为简短标题，`message` 为说明文本，`timestamp` 为 UTC ISO 时间，`details` 为与告警类型相关的附加信息（例如磁盘百分比/阈值/字节数、对象存储后端与错误详情、数据库错误信息）。接收端应快速返回 2xx、实现幂等，并在接收日志中**不要记录包含凭据的完整 URL 查询串**；接入钉钉/飞书/Slack 时按其签名/格式要求做网关转换。接收端应校验来源网络/TLS，避免把告警接口暴露给不可信来源。

## 10. 安全建议

- **只用 HTTPS 访问**：`HISPLATFORM_AUTH_COOKIE_SECURE=true`、`HISPLATFORM_HSTS_ENABLED=true`（HSTS 只应在 HTTPS 稳定后开启），nginx 80 只做跳转与 ACME 校验。应用默认开启安全响应头（`HISPLATFORM_SECURITY_HEADERS_ENABLED=true`，含 CSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`，HTTPS 下加 HSTS）；如你的前端/嵌入组件需要调整 CSP，可在 `.env` 配置 `HISPLATFORM_CONTENT_SECURITY_POLICY` 后重启并充分测试。
- **可信代理**：`HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 让限流与审计看到真实客户端 IP；不要配置 `0.0.0.0/0`，也不要让不可信来源直连 8010。
- **最小暴露面**：防火墙只放行 80/443/SSH；保持后端/MinIO/控制台的默认内部端口（8010/9000/9001/5173）只绑定本机，不要通过改默认端口的方式直接暴露到局域网；后端与 MinIO 绑定 `127.0.0.1`。同源部署无需 CORS；仅在确有跨域访问需求时配置 `HISPLATFORM_CORS_ORIGINS`（JSON 数组），不要使用通配符。
- **凭据管理**：`.env` 权限 `600`，仓库不提交 `.env`、令牌、私钥、sudo 密码；替换 `.env.example` 中所有默认/示例值（尤其 MinIO 密钥、管理员初始密码）；不同服务使用不同随机口令。
- **运行权限**：systemd 以非 root 用户运行并启用基本加固（`NoNewPrivileges`、`ProtectSystem=full` 等）；不要为图方便用 root 启动服务或把整个仓库全盘开放。
- **外部模型与反序列化**：外部模型默认使用 `HISPLATFORM_MODEL_RUNTIME=docker` 沙箱运行（构建并检查 `deploy/docker/model-runner/Dockerfile`，使用 `scripts/docker_preflight.sh` 与 `scripts/build_model_image.sh`）。容器仅挂载模型源码只读、物化数据只读、适配器 `sandbox_links` 只读与 run 工作目录读写，启用 `--network=none`、`--ipc=private`、`--cap-drop=ALL`、`--security-opt=no-new-privileges`、`--read-only`、tmpfs `/tmp` 与 pids 限制，`docker_extra_args` 中的危险隔离覆盖参数会被过滤；仅在受信任环境显式回退 `host`（external 脚本、checkpoint 加载以服务用户权限运行，存在信任边界）。模型包导入/doctor 仅管理员，doctor 在 `python -I` 隔离子进程执行。原生 PyTorch checkpoint 以 `weights_only=True` 加载，SVM joblib 反序列化前拒绝导入包/不可信来源；仍不要加载来源不明的 checkpoint。
- **认证与令牌**：启用 HTTPS 与 Secure Cookie；OIDC 客户端密钥、SMTP 密码等只放 `.env`/受限环境，OIDC Redirect URI 必须精确匹配 `https://<domain>/api/auth/oidc/callback`；OIDC 仅按已验证邮箱（`email_verified=true`）绑定已有账号，不按用户名自动绑定；密码修改、MFA 启用/停用与管理员重置会撤销该用户其他会话（保留当前会话）。提醒用户保存 MFA 恢复码、不要泄露 `hsi_pat_...` 个人 API Token（只在创建时显示一次，可设过期/撤销）；按需在账号设置配置 Webhook 与通知邮箱（默认拒绝内网/回环 Webhook 目标，防 SSRF）。
- **Agent 与共享 Orca**：共享 Orca 接口/代理/WebSocket 与 MCP Orca 工具仅管理员；模型包导入/doctor 仅管理员；`retry_agent_task` 仅任务创建者或管理员；平台原生智能体拒绝读取 `var/`（仅 `var/model_packages` 与任务目录）和密钥/凭据文件，CLI 默认只读、后台任务按类型受控写，ZCode/Orca 子进程环境已移除密钥变量。文件下载需登录，内联预览仅允许安全图片/PDF/纯文本，HTML/SVG/JS 等强制附件并带 `nosniff`；审计详情中的 token/api_key/password 等查询参数会脱敏，审计总数使用 SQL `count()`。
- **发布门禁**：`.github/workflows/release.yml` 在构建发布前运行测试/安全检查 job（OpenAPI 契约检查 + pytest），通过后才构建 Python dist 与前端包并发布 Release。
- **配额与限流**：按实验室人数/GPU 设置 `HISPLATFORM_MAX_CONCURRENT_RUNS`、`HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`、`HISPLATFORM_USER_STORAGE_QUOTA_GB`、上传/API 限流；定期查看审计日志与异常登录。
- **备份安全**：备份目录 `700`、文件 `600`；不复制 `.env` 到备份内；启用对象存储加密时备份归档对象为明文，需确保备份卷/磁盘/异地副本本身加密；`var/storage-encryption.key`/`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 与 `var/agent-llm.key`/`HISPLATFORM_AGENT_SECRET_KEY` 必须与备份分开妥善保存；定期做恢复演练与异地副本；确认磁盘水位告警可达。
- **依赖与系统更新**：定期更新系统与 Python/Node 依赖，关注安全公告；升级前先备份（见第 11 节）。
- **日志**：`api.log`/`worker.log`/访问日志可能包含路径、用户名与操作信息；限制读取权限、按 logrotate 轮转，不把日志上传到公开服务。需要接入日志平台时可设置 `HISPLATFORM_LOG_JSON=true` 输出单行 JSON（含 `request_id`）并通过 `HISPLATFORM_ACCESS_LOG_ENABLED` 控制访问日志；应用结构日志中不记录 query string。
- **个人 API/MFA 与对象存储密钥**：用户 API Key 与 MFA TOTP 密钥以 Fernet 密文存入数据库，接口只返回 `****abcd` 掩码；确保 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key` 与数据库备份同等保密并单独备份，不要放进公开目录或提交 Git。对象存储加密主密钥 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key` 同理，丢失将导致已有 `HISENC1` 对象无法解密（`StorageDecryptError`）。

### 10.1 限流与配额调优

通用 API 限流中间件默认开启（`HISPLATFORM_RATE_LIMIT_ENABLED=true`），按真实客户端 IP（经可信代理 `HISPLATFORM_TRUSTED_PROXIES` 解析 `X-Forwarded-For`/`X-Real-IP`，不信任请求自带 Cookie/Bearer 字符串以防随机 token 绕过）计数：

- `general`：`HISPLATFORM_API_RATE_LIMIT_PER_MINUTE`（默认 600/min），覆盖 `/api/*` 常规请求；
- `heavy`：`HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE`（默认 60/min），覆盖非 GET/HEAD/OPTIONS 写请求；
- `upload`：`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`（默认 30/min），覆盖上传/导入路径（`/upload`、`/upload-archive`、`/import-package`、`/import-bundle`、`/import-local`、`datasets/ingest`）。
- 同一请求可同时计入 general 与 heavy/upload，任一桶超限即返回 429，并带 `Retry-After` 与 `X-RateLimit-Limit/Remaining/Reset`；`/api/health`、`/api/health/live`、`/api/health/ready`、`/api/auth/status`、`/api/auth/login`、`/api/auth/setup`、`/api/auth/logout` 及非 `/api` 静态路径不消耗额度（`/livez`、`/readyz` 非 `/api` 路径同样豁免）；`/api/health/detailed` 保留通用限流；SSE 算单个请求。限流状态在进程内存中，重启清空。桶配额设为 `0` 可关闭对应桶（或 `HISPLATFORM_RATE_LIMIT_ENABLED=false` 全部关闭）。

配额：

- 存储配额 `HISPLATFORM_USER_STORAGE_QUOTA_GB`（默认 `0` 不限）：按数据集 owner 的数据集文件与 split、run owner 的产物/checkpoint、论文 owner 的 PDF 统计，FileRecord 去重；在数据集上传/源目录入库、论文上传/压缩包/本地导入、模型包导入入口检查，超限返回 413。`GET /api/auth/quota` 返回当前用户已用/配额/剩余与分类明细（管理员可用 `user_id` 查询他人）。注意：模型包解压到 `var/model_packages/` 的占用目前不登记为 FileRecord，因此只在导入入口做配额检查，暂不计入已用统计；历史无 owner 的共享数据不计入个人配额。
- 活动实验并发 `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`（默认 `0` 不限）：统计 `queued`/`starting`/`running`/`cancelling` 状态的 run；批量创建（按 seed 数）、重试、创建推理 run 前检查，超限返回 429。与全局 `HISPLATFORM_MAX_CONCURRENT_RUNS` 叠加生效。存储/并发配额检查在进程内共享互斥锁，降低同进程并发上传/创建的 check-then-act 竞争（多节点仍需外部协调，见 `docs/scaling.md`）。
- 调优建议：按实验室人数和 GPU 数设置；若前端轮询或大数据集操作触发 429，可适度调高 general/heavy/upload；若希望限制个人占用磁盘/排队，设置存储配额与每用户并发，并在设置后提醒用户用 `/api/auth/quota` 自查。修改配置后需重启服务。

## 11. 升级流程与回滚

### 11.1 升级步骤

```bash
# 0. 确认没有需要保留的运行中任务（或等待其结束）；确认两类密钥已单独妥善备份，然后完整备份
bash scripts/backup.sh --keep 7
# 密钥：HISPLATFORM_STORAGE_ENCRYPTION_KEY / var/storage-encryption.key
#       HISPLATFORM_AGENT_SECRET_KEY / var/agent-llm.key

# 1. 使用独立 Worker 时，先停止 Worker 与 API（未安装 Worker 可忽略 Worker 命令）
sudo systemctl stop hisplatform-worker.service
sudo systemctl stop hisplatform.service

# 2. 拉取新代码（或切换到发布标签）
git status --short
git pull --ff-only
# 或：git fetch --tags && git checkout <release-tag>

# 3. 如 Python 依赖有变化，更新环境（setup_env.sh 会重新 pip install -e ".[dev]"）
bash scripts/setup_env.sh

# 4. 如前端有变化，重新构建
(cd frontend && npm ci && npm run build)

# 5. 先启动 API（启动时 init_db 自动执行 Alembic 升级到 head，当前为 0005）
sudo systemctl start hisplatform.service
sudo systemctl status hisplatform.service --no-pager

# 6. 使用独立 Worker 时，确认 API 健康后再启动 Worker
sudo systemctl start hisplatform-worker.service
sudo systemctl status hisplatform-worker.service --no-pager
```

如果部署时使用了 `--with-nginx` 且本次修改了 nginx 模板/需要改配置，重新按第 5.2 节运行安装脚本（会备份旧配置并校验 `nginx -t`）。若修改了安装参数（例如备份基准目录/保留份数），也重新运行安装脚本。

升级后验证：

```bash
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
curl -fsS http://127.0.0.1:8010/api/health/live
curl -fsS http://127.0.0.1:8010/api/health/ready
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
python scripts/check_consistency.py
journalctl -u hisplatform.service -n 200 --no-pager
# 使用独立 Worker 时：
systemctl status hisplatform-worker.service --no-pager
tail -n 100 var/logs/worker.log
ls -l var/worker.lock
# SQLite 可核对迁移版本为 0005（当前迁移 head；项目共 47 张 ORM 业务表，含 alembic_version 共 48 张表）
sqlite3 var/hsi.db 'select version_num from alembic_version;' 2>/dev/null || true
```

再登录 Web 界面检查数据集、实验、模型与上传/日志流功能；启用对象存储加密时抽查对象读取/下载（文件接口）确认可解密。数据库迁移在 `init_db()` 启动时自动执行（当前 head `0005`）；**升级前备份是必须的**，且不要删除或覆盖两类密钥文件，不要手工删除 `alembic_version` 或遗留表。

### 11.2 回滚

如果升级后无法启动或数据/接口异常：

1. 停止服务：`sudo systemctl stop hisplatform-worker.service`（如使用）与 `sudo systemctl stop hisplatform.service`（并确认无运行中的训练会话/tmux 会话）。
2. 如需回退代码：用 Git 切回上一个发布标签/提交并重新构建前端、按需重装依赖（注意旧代码可能不兼容新库结构，因此必须同时恢复升级前备份的数据库与对象）。
3. 恢复备份：
   ```bash
   bash scripts/restore.sh var/backups/<升级前时间戳> --yes
   ```
   恢复脚本会先校验 manifest/integrity/SHA-256，并把当前库/对象快照到 `pre-restore-<UTC时间戳>/` 作为回滚点。
4. 启动服务并验证（先 API 后 Worker）：
   ```bash
   sudo systemctl start hisplatform.service
   sudo systemctl start hisplatform-worker.service   # 如使用独立 Worker
   curl -fsS http://127.0.0.1:8010/api/health
   python scripts/check_consistency.py
   ```
5. 如果恢复中途失败，按 [`docs/backup-restore.md`](backup-restore.md) 的手动回滚步骤使用 `pre-restore-*` 目录恢复原库/对象。
6. 若恢复了旧数据库且个人 API/MFA 报解密失败，确认 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key` 与备份时一致；不一致时只能让用户重新保存 API Key（历史走账保留），MFA 可用恢复码或管理员重置。若对象存储加密启用了旧密钥且无法读取已有对象，确认 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key` 与生成该批对象时一致，否则读取会报 `StorageDecryptError`。

### 11.3 部署后检查清单

```bash
sudo systemctl status hisplatform.service --no-pager
sudo systemctl status hisplatform-worker.service --no-pager   # 使用独立 Worker 时
systemctl list-timers hisplatform-backup.timer --all --no-pager
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://127.0.0.1:8010/api/health/live
curl -fsS http://127.0.0.1:8010/api/health/ready
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
# 本机抓取 metrics（若设置了 HISPLATFORM_METRICS_TOKEN 请加 Authorization 头）
curl -fsS http://127.0.0.1:8010/metrics | head
python scripts/check_consistency.py
sudo nginx -t
sudo logrotate -d /etc/logrotate.d/hisplatform
ls -l var/storage-encryption.key var/agent-llm.key 2>/dev/null || true
```

逐项确认：`/api/health/live` 与 `/api/health/ready` 返回 200，`/api/health/detailed.ok=true` 且 `status=ok`（磁盘 warning 时可接受但应尽快清理；关闭 API 内置调度器后 `scheduler.running=false` 属预期）；`/api/system.security.warnings` 中没有 `auth_disabled`、`cookie_secure`、监听 `0.0.0.0`、metrics token、trusted proxies、rate_limit、显式 `model_runtime=host` 等意外项；本机 `curl http://127.0.0.1:8010/metrics` 可用而经 nginx 从局域网访问返回 403；`hisplatform-backup.timer` 已启用且 `var/backups` 有可用备份；已单独备份 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key` 与 `HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key`；使用独立 Worker 时 `hisplatform-worker.service` active、`var/logs/worker.log` 有启动日志、`var/worker.lock` 唯一持有；SQLite 迁移版本为 `0005`；`.env` 权限 600、`var/` 状态目录 700、备份目录 700、数据库/日志/密钥文件 600、systemd 单元包含 `UMask=0077`；如启用外部 Agent，可用含 `read,write,agent` scope 的 Token 验证 `POST https://<server-name>/api/mcp` 的 `initialize`/`tools/list` 与网关 `GET https://<server-name>/api/agent/gateway/v1/models`（流式可检查 SSE 不被缓冲）；Orca 接口/页签仅管理员可见可用。

## 12. 故障排查

| 现象 | 排查与处理 |
| --- | --- |
| 服务起不来（`systemctl status` failed） | `journalctl -u hisplatform.service -n 100 --no-pager`、`tail -n 100 var/logs/api.log`；核对 `--python` 路径是否可执行、`hsi-platform` conda 环境是否存在、`.env` 权限与内容；端口被占用执行 `sudo ss -ltnp \| grep 8010`；确保没有旧的 `scripts/start.sh` 进程同时占用；确认 `var/`、`data/`、`var/logs` 属主/权限允许服务用户写入 |
| 502/504 Bad Gateway | nginx 启动了但后端未就绪/端口不对：`systemctl status hisplatform.service`、`curl -v http://127.0.0.1:8010/api/health`、`sudo nginx -t`、检查 `PORT` 在 `.env` 与 nginx 配置是否一致 |
| 浏览器 403/404 | 检查访问域名/IP 与 nginx `server_name`、证书 SAN；`/metrics` 对非本机来源返回 403 是预期行为；前端 404 可能是未构建 `frontend/dist`（执行 `cd frontend && npm ci && npm run build` 后重启）；确认请求走 `/api/...` 与 SPA fallback；检查 `HISPLATFORM_TRUSTED_PROXIES` 和登录 Cookie 状态 |
| 登录后仍反复跳登录/401 | 启用 HTTPS 后确认 `HISPLATFORM_AUTH_COOKIE_SECURE=true` 且浏览器确实通过 HTTPS 访问；反过来，如果暂时用 HTTP 调试，`true` 会导致 Cookie 不发送；检查浏览器是否拦截 Cookie、后端日志/审计事件、系统时间是否正确 |
| 上传返回 413 或连接中断 | 413 也可能来自用户存储配额：查看响应详情与 `GET /api/auth/quota`，由管理员调整 `HISPLATFORM_USER_STORAGE_QUOTA_GB`（模型包只在导入入口检查，暂不计入已用统计）；确认 nginx 配置为 `client_max_body_size 6g` 且已 `reload`；确认后端 5 GB 单文件上限、`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`；检查磁盘空间、`proxy_request_buffering off` 与超时；大文件上传建议有线网络并关注浏览器超时 |
| 接口返回 429（非登录接口） | 触发通用 API 限流（general 600/min、heavy 写 60/min、upload 30/min）；查看响应 `Retry-After` 与 `X-RateLimit-*` 头；等待窗口恢复或在 `.env` 调整 `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE` / `HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE` / `HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`（设为 0 关闭对应桶）；注意 bot/脚本按客户端 IP 计数，限流状态在内存中重启清空；若所有客户端 IP 都解析为 127.0.0.1，检查 `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 与 nginx 转发头 |
| 个人 API / AI 工作流报错 | `400`：未配置/配置停用/API Key 解密失败或参数校验失败，前往「智能体 → 个人 API 与走账」重新保存并测试连接；`402`：本月预算已用尽（`monthly_budget` 按 UTC 自然月与配置币种统计），调整预算或等待下月；`404`：目标论文/数据集/模型/实验不存在；`502`：上游 LLM 服务返回错误或网络/响应异常，检查 Base URL、模型名、服务商状态与账号额度（错误信息已做密钥脱敏）。恢复数据库后若所有密钥解密失败，核对 `HISPLATFORM_AGENT_SECRET_KEY` / `var/agent-llm.key` 是否与备份前一致；外部 Agent 模型网关使用同样的 OpenAI 风格错误 |
| 外部 Agent 接入失败（MCP/网关） | `403`：Token 缺少 `agent` scope（需新建「外部 Agent 接入」Token）或用户是 viewer（网关/外部配置不可用；MCP 写工具被角色拒绝）；`400`：网关当前服务商不是 OpenAI 兼容或未配置个人 API；`402`：个人月度预算不足；`502`：上游 LLM 错误；stdio 客户端检查 `HISPLATFORM_BASE_URL` 可达、Token 有效与 Python 版本；流式中断检查 nginx `proxy_buffering off`/超时；详见 [`docs/external-agent.md`](external-agent.md) |
| 独立 Worker/调度异常 | 先确认是否使用 `--with-worker`：`systemctl status hisplatform-worker.service`、`journalctl -u hisplatform-worker.service -n 200 --no-pager`、`tail -n 100 var/logs/worker.log`；检查 `var/worker.lock`（`ls -l`/`cat` 记录 PID）与 `ps`，确保只有一个 Worker/内置调度器持有锁。Worker 报“另一个调度器/Worker 已持有”是互斥保护；API 日志提示锁被占用时 API 会跳过内置调度器。未指定 `--with-worker` 时 API 默认内嵌调度器，不要额外启动 Worker；停止 Worker 后 API 不会自动接管，需要重启 API 或重新启动 Worker。修改 `.env` 后同时重启 API 与 Worker |
| OIDC / MFA / API Token 登录问题 | 检查 `HISPLATFORM_OIDC_ENABLED`、issuer/client/redirect URI 是否完整，`HISPLATFORM_OIDC_REDIRECT_URI` 必须与 IdP 登记的 `https://<domain>/api/auth/oidc/callback` 完全一致；确认服务器时间准确（TOTP/ID Token 校验）、`HISPLATFORM_TRUSTED_PROXIES=127.0.0.1`、`HISPLATFORM_AUTH_COOKIE_SECURE=true` 与 HTTPS 域名一致；查看 `var/logs/api.log` 与审计事件。OIDC 仅按 `email_verified=true` 的邮箱绑定已有账号且不再按用户名自动绑定，未验证邮箱不会写入/绑定；密码修改、MFA 启用/停用或管理员重置后其他会话会失效，需要重新登录。MFA 验证码错误检查设备时间/密钥，恢复码只能使用一次；API Token 需用 `Authorization: Bearer hsi_pat_...`，确认未过期/未撤销且用户未被停用；调用 MCP/网关还需 Token 含 `agent` scope（旧 `read,write` Token 需重建） |
| 运行通知未收到 | Webhook/邮箱需用户在账号设置开启对应开关（`notify_on_success`/`notify_on_failure`）并填写地址；邮件还需平台设置 `HISPLATFORM_SMTP_HOST` 与 `HISPLATFORM_SMTP_FROM`，检查网络可达、端口/STARTTLS/认证与防火墙；若 Webhook 指向内网/回环地址会被 SSRF 防护拒绝（保存返回 400/发送失败），确需内部地址请在 `.env` 配置 `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`（主机/IP/CIDR 逗号分隔）；重定向不会跟随；通知失败只写 warning 日志（不重试），查看 `var/logs/api.log`/`worker.log` 和接收端日志；Webhook 接收端应返回 2xx |
| 对象读取报 StorageDecryptError/对象打不开 | 检查 `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED` 与 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key` 是否与写入该对象时一致、文件权限是否可读（600 且属主为服务用户）；丢失/更换存储密钥后已有 `HISENC1` 密文无法解密，需恢复原密钥文件；历史无 `HISENC1` 头的明文对象仍可读取。不要用 `restore`/备份脚本直接读取原始密文；备份归档是经平台解密后的明文。启用加密时预签名 URL 为空，使用 `/api/files/{id}` 或 `/download` |
| `/metrics` 返回 403/401/404 | 403：来源非本机回环（未配置 token 时后端仅允许 loopback，且 nginx 模板对 `/metrics` 只 allow 127.0.0.1/::1）；401：配置了 `HISPLATFORM_METRICS_TOKEN` 但缺少或错误的 Authorization Bearer（不支持 `?token=`）；404：`HISPLATFORM_METRICS_ENABLED=false`。同机 Prometheus 直接抓 `127.0.0.1:8010` 并配置 `authorization`，远程抓取需在可信内网修改 nginx allow/deny 并启用 token |
| 页面样式/Orca 异常或 CSP 报错 | 安全响应头默认开启且 CSP 会作用于非 `/orca*` 路径，`/orca*` 自动跳过 CSP；查看浏览器控制台 CSP 报错，必要时调整 `HISPLATFORM_CONTENT_SECURITY_POLICY`（保留 `frame-src 'self'`、`connect-src 'self' ws: wss:` 等）或临时关闭 `HISPLATFORM_SECURITY_HEADERS_ENABLED` 排查；HSTS 仅在 HTTPS 或 `X-Forwarded-Proto: https` 时下发；如果嵌入 Orca 依赖 WebSocket/iframe，确认 nginx `Upgrade`/`Connection` 与 `frame-ancestors 'self'` |
| SSE 日志流断开/页面不更新 | 确认 nginx 有 `proxy_http_version 1.1`、`Upgrade`/`Connection` 配置、`proxy_buffering off`、`proxy_read_timeout 3600s`；检查中间防火墙/NAT 空闲超时；刷新页面通常可重新连接；训练本身在 tmux 会话中继续运行，可在“运行”页面或 `tmux ls` 查看；检查 `journalctl -u nginx` 与 api.log |
| WebSocket（Orca 等）连接失败 | 确认 `map $http_upgrade $connection_upgrade` 位于 http 上下文且未与其它配置重复变量；确认 location 中设置了 `Upgrade`/`Connection` 与 `proxy_http_version 1.1`；检查浏览器控制台与 nginx 错误日志 |
| 权限/属主错误（Permission denied） | 以服务用户检查 `ls -ld var data var/logs var/backups .env`；需要时修正 `chown -R <app-user>:<app-group> var data`（保留 `.env` 的 `600`）；确认 `var/agent-llm.key`、`var/storage-encryption.key` 为 `600` 且属主为服务用户；logrotate 的 `su` 与文件属主保持一致；确认证书/私钥可被 nginx master 读取 |
| 端口被占用 | `sudo ss -ltnp \| grep -E ':(8010\|80\|443)\b'`；停止旧的脚本进程/重复服务；确认 `.env` 中 `HISPLATFORM_API_PORT` 与安装时渲染的端口一致 |
| 磁盘满/备份失败 | `df -h`、`du -sh var/* data/*`；优先清理过期时间戳备份（手动 `backup.sh --keep N` 只清理严格时间戳目录；`pre-restore-*` 需确认后手工清理）、旧缓存 `var/cache`、旧训练工作目录与平台保留策略；不要删除正在使用的数据库/WAL；扩展磁盘或把备份迁移到外接盘/NAS 后重新安装 timer 的 `--backup-base` |
| MinIO 相关报错/对象存储回退 | `tail -n 100 var/logs/minio.log`、检查 `127.0.0.1:9000` 与凭据/桶；确保 MinIO 作为独立服务先于 API 启动；备份/恢复/巡检检测到 `local-fallback` 会拒绝继续，修复 MinIO 或临时切换到 `local` 后端（切换对象后端前先完整备份并确认对象迁移方案） |
| 备份/恢复被拒绝 | 查看脚本 stderr：恢复要求 API、`uvicorn`/`hsi_platform.worker` 进程、Worker 文件锁（`var/worker.lock`）、Worker PID（`var/worker.pid`）、`hsi-run*` tmux 会话和目标库中 `queued`/`starting`/`running`/`cancelling` run 均不存在，先停止 API 与 Worker 并等待/清理活动任务；备份若提示数据库引用的对象未出现在对象备份中，先修复对象存储/一致性再备份；危险 `--dest` 会拒绝覆盖数据库/对象目录；MinIO 回退会拒绝；manifests/哈希/对象数量不一致时不要手工篡改备份；对象快照失败会中止恢复（数据库未改）；本地对象恢复失败不修改现有对象，MinIO 回滚失败可能残留新孤儿对象，需按巡检确认；密钥丢失导致的解密失败需先恢复对应密钥 |
| `readyz`/`/api/health/ready` 返回 503 | 查看响应 `checks.database.ok` 与 `checks.object_store.ok`（响应不暴露详细错误）：数据库不可用时检查 `var/hsi.db` 权限/磁盘/迁移/是否为只读文件系统；对象存储不可用时检查 MinIO 服务/凭据/bucket 或 `var/objects` 目录权限与磁盘空间；`/api/health/live` 仍为 200 说明 API 进程本身存活 |
| Orca/模型包/任务重试返回 403 或 Orca WebSocket 关闭 1008 | 共享 Orca 接口、代理、WebSocket 与 MCP Orca 工具仅管理员；模型包导入/doctor 仅管理员；`retry_agent_task` 仅任务创建者或管理员；前端 Orca 页签仅管理员可见，普通研究员请使用平台智能体或外部 Agent |
| 模型包导入返回 409 | 同 slug 的 `var/model_packages/<slug>` 或 `adapters/imported_<slug>.yaml` 已存在，平台拒绝覆盖；删除旧包/适配器或使用新 slug 后重试 |
| systemd 加固导致路径不可写 | 检查单元中的 `ProtectSystem=full` 与 `ReadWritePaths`；项目应放在 `/opt`、`/srv` 或其它非 `/usr`、`/boot`、`/etc` 路径；不要把仓库放到 `/etc` 下；不要把 `PrivateTmp` 加回来（tmux 训练需要共享 /tmp）；如移动了仓库，重新运行安装脚本更新路径 |

## 13. 单机部署局限与后续扩展

当前方案的明确边界：

- **默认为单机单 API**：一个 uvicorn 进程（默认内嵌调度器/自动任务/保留清理/告警）、一个 SQLite 数据库、本地/MinIO 单机对象存储；可用 `--with-worker` 把后台任务拆到同机独立 Worker（`var/worker.lock` 互斥），但仍是单机 SQLite/单写入者，不支持多副本或多 API 实例同时写。
- **SQLite 并发**：适合实验室规模，但高并发写入/长事务会受单写者限制；没有多节点共享文件系统/数据库（多节点需按 `docs/scaling.md` 迁移 PostgreSQL 并验证）。
- **任务队列**：默认调度/自动任务/保留/告警在 API 进程内；可选独立 Worker 可避免 API 重启打断调度，但没有外部消息队列/远程 GPU worker；停止 Worker 后 API 不会自动接管调度（需重启 API 或启动另一 Worker），`var/worker.lock` 也只对同机生效。
- **高可用**：nginx 到单后端；没有负载均衡、健康检查自动摘除/切换、主从复制或异地自动容灾；备份需要人工/外部脚本复制到异地。多 API + nginx LB 模板（`deploy/nginx/hisplatform-lb.conf.in`）与扩展步骤见 `docs/scaling.md`，但默认单机方案不启用。
- **可观测性栈**：平台提供 `/api/health/live`、`/api/health/ready`（及 `/livez`、`/readyz`）、`/metrics`、`/api/health/detailed`、请求 ID、结构化 JSON 日志、告警 Webhook 与运行通知，但不内置 Prometheus/Grafana/告警接收端与集中日志；需要实验室自行部署并配置抓取、存储与告警。
- **安全隔离与加密**：外部模型默认在 Docker 沙箱运行（最小只读挂载、断网、私有 IPC、只读根文件系统、cap-drop、no-new-privileges；显式 `host` 回退为高风险）；对象存储默认 AES-256-GCM 应用层加密（`HISENC1`，密钥丢失即不可解密、`presigned_url` 禁用、备份归档为明文），数据库文件本身未做应用层加密，依赖磁盘/卷加密；平台有个人 API Token（`read`/`write`/`agent` scope 及 MCP/网关端点级校验）/MFA/OIDC/会话撤销/共享 Orca 管理员边界，但仍没有多租户强隔离/行级安全/按每个 REST 接口的细粒度 scope 授权/自动化密钥轮换。当前仍为共享实验室工作区模型（资源团队共享、文件下载需登录、破坏性操作按管理员/owner 规则），主动学习、K-fold/空间交叉验证、不确定性/校准、预处理链、外部适配器统一 split 对齐与断点续训属于后续路线图。

后续扩展方向（超出本文档部署脚本范围，参考 [`docs/scaling.md`](scaling.md)）：

1. 多节点/高并发：把 SQLite 迁移到 PostgreSQL（可选依赖 `pip install -e ".[postgres]"`，先在 staging 验证 Alembic 迁移与事务），API/worker 无状态化并引入独立任务队列/调度器（如 Redis/Celery 或专用队列），共享对象存储（MinIO/S3）并共享同一套加密密钥；
2. 训练扩展：增加远程 GPU worker，调度器按资源/标签分发；Docker/容器隔离训练，只挂载必要的只读数据/模型；
3. 高可用与备份：多实例 + 负载均衡 + 共享存储，数据库 PITR/异地副本、备份校验自动化；
4. 可观测性：Prometheus/Grafana/Alertmanager、集中日志与错误追踪、审计/客户端错误看板；
5. 发布工程：镜像构建/版本标签化、自动化部署流水线与回滚编排（目前提供 tag 发布工作流与部署脚本/Linux systemd 模板；release 工作流已内置 OpenAPI 检查 + pytest 测试门禁，通过后才构建发布）。

---

相关文档： [`docs/backup-restore.md`](backup-restore.md)、[`docs/scaling.md`](scaling.md)、[`deploy/README.md`](../deploy/README.md)、[`scripts/README.md`](../scripts/README.md)、[`docs/architecture.md`](architecture.md)。
