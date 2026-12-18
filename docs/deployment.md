# 服务器部署手册（单机 Linux）

本文档说明如何把 HISplatform 部署到一台实验室本地服务器/工作站（Linux），让局域网内的浏览器通过 nginx + HTTPS 访问。本文中的命令默认在仓库根目录执行；除特别说明外，路径均使用相对路径或占位符，请替换为实际部署环境的路径/域名。部署相关模板位于 [`deploy/`](../deploy/README.md)，备份与恢复细节见 [`docs/backup-restore.md`](backup-restore.md)。

## 1. 适用范围与部署拓扑

适用场景：

- 单台 Linux 服务器/工作站（物理机或虚拟机），带或不带 NVIDIA GPU；
- 平台后端只监听本机回环地址 `127.0.0.1:8010`，由同机 nginx 在 443 端口提供 HTTPS 反向代理，局域网浏览器访问 `https://<服务器域名或 IP>/`；
- 元数据使用本机 SQLite（`var/hsi.db`）；对象存储使用本地目录 `var/objects`（推荐单机使用）或本机 MinIO（`127.0.0.1:9000`）；
- 训练任务在本机 GPU/CPU 上运行，平台通过 tmux 持久化训练会话；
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
   ├── 对象存储（local: var/objects；MinIO: 127.0.0.1:9000）
   ├── 本机数据/缓存/工作目录（var/、data/）
   ├── tmux 训练会话（hsi-run*）
   └── 外部模型运行时（可选 Docker / 本机 conda 环境）
```

边界说明：

- 本手册面向**单机部署**，不包含多节点计算、负载均衡、高可用、Postgres、Redis/独立任务队列或云存储配置。
- 平台当前是“单个 uvicorn 进程 + 进程内调度器 + 进程内保留策略 worker + SQLite WAL”，不要为同一个仓库启动多个 uvicorn worker 或多个实例，否则调度器、tmux 会话和 SQLite 写入会冲突。
- 对象存储与数据库都不在多机共享存储上；不要把一个仓库目录挂给多台服务器同时写。
- 多节点/云/负载均衡扩展方向见第 12 节。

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
| `var/logs/` | `api.log`、`minio.log`、备份日志等 |
| `var/backups/` | 默认备份基准目录（可由 `HISPLATFORM_BACKUP_BASE` 或安装参数覆盖） |
| `var/cache/`、`var/work/` | 数据集缓存与训练工作目录 |
| `data/` | 数据集源文件、文献 PDF 等本地数据 |

权限示例（把占位符替换为实际用户/组；仓库目录本身需可读写）：

```bash
sudo install -d -m 755 -o <app-user> -g <app-group> /opt/hisplatform
# 如果仓库与 var/data 已存在，按需修正属主（先确认不会误改其它文件）：
sudo chown -R <app-user>:<app-group> var data
chmod 600 .env
chmod 700 var/backups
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

# 可观测性与告警（令牌请使用随机长字符串，不要复用密码）
HISPLATFORM_ACCESS_LOG_ENABLED=true
HISPLATFORM_LOG_JSON=false
HISPLATFORM_METRICS_ENABLED=true
HISPLATFORM_METRICS_TOKEN=<随机长令牌>
# HISPLATFORM_ALERT_WEBHOOK_URL=https://<webhook-host>/<path>
# HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS=60
# HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS=300

# 个人 API Key 加密（Fernet）。留空时自动生成 var/agent-llm.key（权限 600）；
# 建议显式设置随机长字符串并单独妥善备份，恢复数据库时必须使用同一密钥才能解密旧 Key。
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

# 训练/运行时
HISPLATFORM_MAX_CONCURRENT_RUNS=1
HISPLATFORM_DEFAULT_DEVICE=auto
HISPLATFORM_MODEL_RUNTIME=host
```

注意：

- `HISPLATFORM_MODEL_RUNTIME` 可填写 `host` 或 `docker`；外部模型建议使用 Docker 运行时（见第 10 节）。
- `HISPLATFORM_API_HOST` 保持 `127.0.0.1`，不要改成 `0.0.0.0` 直接暴露后端端口；对外统一由 nginx 443 提供服务。
- `HISPLATFORM_AUTH_COOKIE_SECURE=true` 需要浏览器通过 HTTPS 访问；如果临时只在本机 HTTP 调试，可先保持注释/`false`，正式启用 HTTPS 后再改为 `true` 并重启服务。
- `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 表示只有来自本机回环的 nginx 才允许覆盖 `X-Forwarded-*`（应用到限流、审计和真实客户端 IP 解析）；不要在不可信网络中放开过宽的代理范围。
- 同源 nginx 部署无需 CORS，保持 `HISPLATFORM_CORS_ORIGINS` 为空；仅在确有跨域需求时配置 JSON 数组，不要使用通配符。
- 安全响应头默认开启（CSP、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`，以及 HTTPS 下的 HSTS）；`/orca*` 路径自动跳过 CSP 以兼容 Orca 内嵌客户端。如自定义 CSP 导致页面或 Orca 异常，可调整 `HISPLATFORM_CONTENT_SECURITY_POLICY` 或暂时设 `HISPLATFORM_SECURITY_HEADERS_ENABLED=false` 排查。
- `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS`（个人 API Base URL 允许指向本机/内网/保留地址的主机/IP/CIDR 逗号白名单；默认拒绝 SSRF 目标，连接本地 Ollama/vLLM 网关时显式配置）；`HISPLATFORM_AGENT_SECRET_KEY` 用于加密保存用户的个人模型 API Key。未设置时会自动生成 `var/agent-llm.key`（权限 `600`）。请把环境变量值或该 key 文件与数据库备份分开妥善保管；更换/丢失密钥后，数据库中的旧密文无法解密，用户需要重新保存 API Key。不要提交该 key 文件或 .env。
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
- 写入 `/etc/logrotate.d/hisplatform`，轮转 `var/logs/*.log`；
- 执行 `systemctl daemon-reload`，`enable` 服务与备份 timer，并默认启动/重启 `hisplatform.service`、启动 `hisplatform-backup.timer`；
- 如果指定 `--with-nginx`：先备份已有 `/etc/nginx/conf.d/hisplatform.conf` 为 `.bak.<时间戳>`，安装新配置并运行 `nginx -t`；校验失败会自动还原并退出非 0。校验通过后重载（或启动）nginx。

常用选项：

- `--user <user>` / `--group <group>`：服务运行用户/组（默认 sudo 用户；不要默认用 root）。
- `--python <path>`：API 使用的 Python（默认 `$HOME/miniconda3/envs/hsi-platform/bin/python`，其次目标用户 home 下同名路径，再退回 `python`/`python3`）。
- `--backup-base <dir>` / `--backup-keep <N>`：定时备份基准目录与保留份数（默认仓库 `var/backups`、保留 7 份）。安装脚本优先使用命令行参数，其次环境变量，其次 `.env` 中的同名项。
- `--no-start`：只安装并 enable，不立即启动/重启服务与 timer，便于手工检查。
- `--root <dir>`：覆盖自动推断的仓库根目录（主要用于测试）。

### 5.3 运行用户与 systemd 加固说明

- `hisplatform.service` 以 `User=@USER@` / `Group=@GROUP@` 非 root 运行，`WorkingDirectory` 为仓库根，`EnvironmentFile=-<仓库根>/.env` 加载环境变量。
- `ExecStart` 使用 `--host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log`：后端不自行解析代理头，命中 `HISPLATFORM_TRUSTED_PROXIES` 的可信代理才由应用层处理转发头；访问日志由应用中间件统一记录（不含 query），关闭 uvicorn 自带访问日志避免重复和令牌泄露。
- 已启用 `NoNewPrivileges=true`、`ProtectSystem=full`、`ProtectKernelTunables=true`、`ProtectControlGroups=true`、`RestrictSUIDSGID=true`、`LimitNOFILE=65536`；`ReadWritePaths` 显式允许仓库内 `var/` 与 `data/` 写入。
- **不要启用 `PrivateTmp`**：平台通过 tmux 启动训练任务，需要与 /tmp 共享；启用私有 /tmp 会导致 tmux/子进程路径或临时文件不可见。
- `ProtectSystem=full` 只把 `/usr`、`/boot`、`/etc` 等系统目录设为只读，`/opt`、`/srv`、`/data*`、`/home` 仍可写；部署在 `/opt/hisplatform` 等路径即可。若将来你启用更严格的 `ProtectHome`，需按模板注释评估是否设置 `ProtectHome=false`。
- 模板未强制限制服务可访问的其它目录；如需进一步隔离，可按实际部署路径扩展 `ReadWritePaths`/`ReadOnlyPaths`，并自行验证 tmux、Docker socket（使用 Docker 模型运行时）等需求。
- `StandardOutput`/`StandardError` 追加到 `var/logs/api.log`；`scripts/start.sh` 也改为追加写日志（`>>`），避免重启覆盖历史日志。

### 5.4 日志与状态

```bash
systemctl status hisplatform.service
journalctl -u hisplatform.service -f
tail -f var/logs/api.log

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
sudo systemctl disable --now hisplatform-backup.timer   # 仅在改用 cron 等其它备份方式时
```

- `scripts/start.sh` / `scripts/stop.sh` 仍可用于开发/排查，但它们管理的是 `var/api.pid`（uvicorn）和 MinIO；systemd 的 uvicorn 不会写该 pid 文件。二者不要同时运行。
- **MinIO 后端注意**：`hisplatform.service` 只启动 API，不会启动 MinIO（`scripts/start.sh` 里的 MinIO 启动逻辑不在 systemd 单元中）。如果 `.env` 使用 `HISPLATFORM_STORAGE_BACKEND=minio`，请把 MinIO 作为独立服务管理（推荐官方 MinIO systemd 服务或容器，绑定 `127.0.0.1:9000` 与控制台 `127.0.0.1:9001`，并确保先于 API 启动）；单机更简单可靠的选择是 `HISPLATFORM_STORAGE_BACKEND=local`。
- 停止/重启 API 前先确认没有正在运行的训练任务（`tmux ls` 检查 `hsi-run*` 会话）；systemd 停止服务时会清理其服务 cgroup 内的进程，可能影响该服务派生的训练进程。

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

- `--keep N` 只清理严格匹配 `YYYYMMDDTHHMMSSZ` 的目录；`pre-restore-*`、`manual-*` 以及当前正在写入的备份目标永远不会被删除；
- `--keep 0` 或负数表示关闭清理（默认值 0）；
- 清理失败只打印警告，不会让本次备份失败；
- 每个时间戳备份目录都包含完整的对象副本（备份内部对同目录是增量校验，但不同时间戳目录之间不共享对象），因此保留份数会显著影响磁盘占用，请结合 `du -sh var/backups` 调整 `--keep`。

### 8.3 恢复演练

恢复会覆盖当前数据库与对象存储，**必须先停止服务并确认没有运行中的训练**。systemd 部署时：

```bash
sudo systemctl stop hisplatform.service
# 如使用 MinIO 后端且 MinIO 为独立服务，请保持/或按其依赖关系确认 MinIO 可用；
# 恢复脚本要求源备份为完整备份目录，并在 var/backups 留下 pre-restore-* 回滚目录。

bash scripts/restore.sh var/backups/<时间戳> --yes
# 需要强制重写对象时（校验仍会执行）：
# bash scripts/restore.sh var/backups/<时间戳> --yes --force

sudo systemctl start hisplatform.service
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
python scripts/check_consistency.py
```

恢复前请先阅读 [`docs/backup-restore.md`](backup-restore.md) 的恢复前检查与手动回滚步骤（恢复失败可在 `pre-restore-*` 目录找回原库和对象）。`pre-restore-*` 不会被 `--keep` 自动清理，确认新环境稳定后请手工清理旧回滚目录。

### 8.4 外接盘/NAS 与异地备份建议

- 若把备份放到外接盘或 NAS，先挂载到固定目录并确保 `<app-user>` 可写；用 `--backup-base <挂载目录>/hisplatform-backups` 安装 timer，或手动运行 `HISPLATFORM_BACKUP_BASE=<挂载目录>/hisplatform-backups bash scripts/backup.sh --keep 7`。
- 外接盘/NAS 不应与数据库/对象目录位于同一个易失磁盘上；定期把至少一份完整备份复制到另一台机器或离线介质，并记录恢复步骤。
- 备份目录权限保持 `700`，备份文件 `600`；不要把备份目录放在 nginx 可静态访问的公开目录中。
- 恢复脚本在本地对象存储后端下会尝试用硬链接做 `pre-restore` 对象快照，要求 `pre-restore` 目录与对象目录在同一文件系统（默认 `var/backups` 与 `var/objects` 同在仓库 `var/` 下满足）；如果调整了 `HISPLATFORM_PRE_RESTORE_DIR`，请留意该限制（详见 backup-restore 文档）。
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

## 9. 监控与告警

### 9.1 健康检查

- `GET /api/health`：轻量存活检查，返回 `{"ok": true, "app": ..., "version": ..., "request_id": ...}`，适合 systemd/nginx/外部探活。
- `GET /api/health/detailed`：详细健康状态，无需登录，始终返回 HTTP 200，由 JSON 的 `ok` 字段表示整体状态；`ok` 仅在数据库可用、对象存储 `ready`、磁盘非 `critical` 且调度器正常时为 `true`。返回的 `checks` 包含：
  - `database`：`ok`、`detail`；
  - `object_store`：`ok`、`backend`、`detail`；
  - `scheduler`：`ok`、`running`、`running_runs`、`queued_runs`；
  - `disk`：`ok`、`level`（`ok`/`warning`/`critical`）、`percent_used`、`free_bytes`、`warn_threshold_percent`、`critical_threshold_percent`；
  - 顶层还有 `request_id`（并响应 `X-Request-ID` 头）。
- 磁盘水位：平台默认 `disk_warn_percent=85`、`disk_critical_percent=95`，在 `/api/system`、`/api/dashboard`、`/api/storage` 与详细健康接口中返回 `warnings`/`level`；请同时用 `df -h`、磁盘监控和告警通道监控 `var/`、`data/`、备份盘与系统盘。
- `/api/system` 的 `security` 段汇总当前安全姿态（监听地址、Cookie Secure、安全响应头/CSP/HSTS、可信代理、metrics token、限流开关等），并在 `warnings` 中提示认证禁用、Cookie 未 Secure、监听 `0.0.0.0`、未配置 metrics token/可信代理、关闭限流、host 运行时等风险；部署后请查看并逐项消除警告。

```bash
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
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

平台启动后台告警线程：启动后立即检查一次，之后默认每 60 秒检查（`HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS`）。当前检查项包括：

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
- **外部模型与反序列化**：外部模型脚本默认以服务用户权限直接运行，checkpoint 加载存在信任边界；尽量把外部模型运行时切换为 Docker（构建并检查 `deploy/docker/model-runner/Dockerfile`，使用 `scripts/docker_preflight.sh` 与 `scripts/build_model_image.sh`），只挂载必要的只读数据/模型目录并限制容器权限。不要加载来源不明的 checkpoint。
- **配额与限流**：按实验室人数/GPU 设置 `HISPLATFORM_MAX_CONCURRENT_RUNS`、`HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`、`HISPLATFORM_USER_STORAGE_QUOTA_GB`、上传/API 限流；定期查看审计日志与异常登录。
- **备份安全**：备份目录 `700`、文件 `600`；不复制 `.env` 到备份内；定期做恢复演练与异地副本；确认磁盘水位告警可达。
- **依赖与系统更新**：定期更新系统与 Python/Node 依赖，关注安全公告；升级前先备份（见第 11 节）。
- **日志**：`api.log`/访问日志可能包含路径、用户名与操作信息；限制读取权限、按 logrotate 轮转，不把日志上传到公开服务。需要接入日志平台时可设置 `HISPLATFORM_LOG_JSON=true` 输出单行 JSON（含 `request_id`）并通过 `HISPLATFORM_ACCESS_LOG_ENABLED` 控制访问日志；应用结构日志中不记录 query string。
- **个人 API 密钥**：用户 API Key 以 Fernet 密文存入数据库，接口只返回 `****abcd` 掩码；确保 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key` 与数据库备份同等保密并单独备份，不要放进公开目录或提交 Git。

### 10.1 限流与配额调优

通用 API 限流中间件默认开启（`HISPLATFORM_RATE_LIMIT_ENABLED=true`），按身份（优先登录 token 的哈希，否则真实客户端 IP；可信代理生效时使用 `X-Forwarded-For`/`X-Real-IP` 解析结果）计数：

- `general`：`HISPLATFORM_API_RATE_LIMIT_PER_MINUTE`（默认 600/min），覆盖 `/api/*` 常规请求；
- `heavy`：`HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE`（默认 60/min），覆盖非 GET/HEAD/OPTIONS 写请求；
- `upload`：`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`（默认 30/min），覆盖上传/导入路径（`/upload`、`/upload-archive`、`/import-package`、`/import-local`、`datasets/ingest`）。
- 同一请求可同时计入 general 与 heavy/upload，任一桶超限即返回 429，并带 `Retry-After` 与 `X-RateLimit-Limit/Remaining/Reset`；`/api/health`、`/api/health/detailed`、`/api/auth/status`、`/api/auth/login`、`/api/auth/setup`、`/api/auth/logout` 及非 `/api` 静态路径不消耗额度；SSE 算单个请求。限流状态在进程内存中，重启清空。桶配额设为 `0` 可关闭对应桶（或 `HISPLATFORM_RATE_LIMIT_ENABLED=false` 全部关闭）。

配额：

- 存储配额 `HISPLATFORM_USER_STORAGE_QUOTA_GB`（默认 `0` 不限）：按数据集 owner 的数据集文件与 split、run owner 的产物/checkpoint、论文 owner 的 PDF 统计，FileRecord 去重；在数据集上传/源目录入库、论文上传/压缩包/本地导入、模型包导入入口检查，超限返回 413。`GET /api/auth/quota` 返回当前用户已用/配额/剩余与分类明细（管理员可用 `user_id` 查询他人）。注意：模型包解压到 `var/model_packages/` 的占用目前不登记为 FileRecord，因此只在导入入口做配额检查，暂不计入已用统计；历史无 owner 的共享数据不计入个人配额。
- 活动实验并发 `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`（默认 `0` 不限）：统计 `queued`/`starting`/`running`/`cancelling` 状态的 run；批量创建（按 seed 数）、重试、创建推理 run 前检查，超限返回 429。与全局 `HISPLATFORM_MAX_CONCURRENT_RUNS` 叠加生效。
- 调优建议：按实验室人数和 GPU 数设置；若前端轮询或大数据集操作触发 429，可适度调高 general/heavy/upload；若希望限制个人占用磁盘/排队，设置存储配额与每用户并发，并在设置后提醒用户用 `/api/auth/quota` 自查。修改配置后需重启服务。

## 11. 升级流程与回滚

### 11.1 升级步骤

```bash
# 0. 确认当前没有需要保留的运行中任务（或等待其结束），先完整备份
bash scripts/backup.sh --keep 7

# 1. 拉取新代码（或切换到发布标签）
git status --short
git pull --ff-only
# 或：git fetch --tags && git checkout <release-tag>

# 2. 如 Python 依赖有变化，更新环境（setup_env.sh 会重新 pip install -e ".[dev]"）
bash scripts/setup_env.sh

# 3. 如前端有变化，重新构建
(cd frontend && npm ci && npm run build)

# 4. 重启服务（启动时 init_db 会自动执行 Alembic 升级到 head）
sudo systemctl restart hisplatform.service
sudo systemctl status hisplatform.service --no-pager
```

如果部署时使用了 `--with-nginx` 且本次修改了 nginx 模板/需要改配置，重新按第 5.2 节运行安装脚本（会备份旧配置并校验 `nginx -t`）。若修改了安装参数（例如备份基准目录/保留份数），也重新运行安装脚本。

升级后验证：

```bash
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS https://<server-name>/api/health
curl -fsS http://127.0.0.1:8010/api/health/detailed
python scripts/check_consistency.py
journalctl -u hisplatform.service -n 200 --no-pager
```

再登录 Web 界面检查数据集、实验、模型与上传/日志流功能。数据库迁移在 `init_db()` 启动时自动执行；**升级前备份是必须的**，不要手工删除 `alembic_version` 或遗留表。

### 11.2 回滚

如果升级后无法启动或数据/接口异常：

1. 停止服务：`sudo systemctl stop hisplatform.service`（并确认无运行中的训练会话/tmux 会话）。
2. 如需回退代码：用 Git 切回上一个发布标签/提交并重新构建前端、按需重装依赖（注意旧代码可能不兼容新库结构，因此必须同时恢复升级前备份的数据库与对象）。
3. 恢复备份：
   ```bash
   bash scripts/restore.sh var/backups/<升级前时间戳> --yes
   ```
   恢复脚本会先校验 manifest/integrity/SHA-256，并把当前库/对象快照到 `pre-restore-<UTC时间戳>/` 作为回滚点。
4. 启动服务并验证：
   ```bash
   sudo systemctl start hisplatform.service
   curl -fsS http://127.0.0.1:8010/api/health
   python scripts/check_consistency.py
   ```
5. 如果恢复中途失败，按 [`docs/backup-restore.md`](backup-restore.md) 的手动回滚步骤使用 `pre-restore-*` 目录恢复原库/对象。
6. 若恢复了旧数据库且个人 API 报解密失败，确认 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key` 与备份时一致；不一致时只能让用户重新保存 API Key（历史走账记录保留）。

### 11.3 部署后检查清单

```bash
sudo systemctl status hisplatform.service --no-pager
systemctl list-timers hisplatform-backup.timer --all --no-pager
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
# 本机抓取 metrics（若设置了 HISPLATFORM_METRICS_TOKEN 请加 Authorization 头）
curl -fsS http://127.0.0.1:8010/metrics | head
sudo nginx -t
sudo logrotate -d /etc/logrotate.d/hisplatform
```

逐项确认：`/api/health/detailed.ok=true`（磁盘 warning 时可接受但应尽快清理）；`/api/system.security.warnings` 中没有 `auth_disabled`、`cookie_secure`、监听 `0.0.0.0`、metrics token、trusted proxies、rate_limit、host runtime 等意外项；本机 `curl http://127.0.0.1:8010/metrics` 可用而经 nginx 从局域网访问返回 403；`hisplatform-backup.timer` 已启用且 `var/backups` 有可用备份；已单独备份 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`；`.env` 权限 600、备份目录 700。

## 12. 故障排查

| 现象 | 排查与处理 |
| --- | --- |
| 服务起不来（`systemctl status` failed） | `journalctl -u hisplatform.service -n 100 --no-pager`、`tail -n 100 var/logs/api.log`；核对 `--python` 路径是否可执行、`hsi-platform` conda 环境是否存在、`.env` 权限与内容；端口被占用执行 `sudo ss -ltnp \| grep 8010`；确保没有旧的 `scripts/start.sh` 进程同时占用；确认 `var/`、`data/`、`var/logs` 属主/权限允许服务用户写入 |
| 502/504 Bad Gateway | nginx 启动了但后端未就绪/端口不对：`systemctl status hisplatform.service`、`curl -v http://127.0.0.1:8010/api/health`、`sudo nginx -t`、检查 `PORT` 在 `.env` 与 nginx 配置是否一致 |
| 浏览器 403/404 | 检查访问域名/IP 与 nginx `server_name`、证书 SAN；`/metrics` 对非本机来源返回 403 是预期行为；前端 404 可能是未构建 `frontend/dist`（执行 `cd frontend && npm ci && npm run build` 后重启）；确认请求走 `/api/...` 与 SPA fallback；检查 `HISPLATFORM_TRUSTED_PROXIES` 和登录 Cookie 状态 |
| 登录后仍反复跳登录/401 | 启用 HTTPS 后确认 `HISPLATFORM_AUTH_COOKIE_SECURE=true` 且浏览器确实通过 HTTPS 访问；反过来，如果暂时用 HTTP 调试，`true` 会导致 Cookie 不发送；检查浏览器是否拦截 Cookie、后端日志/审计事件、系统时间是否正确 |
| 上传返回 413 或连接中断 | 413 也可能来自用户存储配额：查看响应详情与 `GET /api/auth/quota`，由管理员调整 `HISPLATFORM_USER_STORAGE_QUOTA_GB`（模型包只在导入入口检查，暂不计入已用统计）；确认 nginx 配置为 `client_max_body_size 6g` 且已 `reload`；确认后端 5 GB 单文件上限、`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`；检查磁盘空间、`proxy_request_buffering off` 与超时；大文件上传建议有线网络并关注浏览器超时 |
| 接口返回 429（非登录接口） | 触发通用 API 限流（general 600/min、heavy 写 60/min、upload 30/min）；查看响应 `Retry-After` 与 `X-RateLimit-*` 头；等待窗口恢复或在 `.env` 调整 `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE` / `HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE` / `HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE`（设为 0 关闭对应桶）；注意 bot/脚本按身份计数，限流状态在内存中重启清空；若所有客户端 IP 都解析为 127.0.0.1，检查 `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` 与 nginx 转发头 |
| 个人 API / AI 工作流报错 | `400`：未配置/配置停用/API Key 解密失败或参数校验失败，前往「智能体 → 个人 API 与走账」重新保存并测试连接；`402`：本月预算已用尽（`monthly_budget` 按 UTC 自然月与配置币种统计），调整预算或等待下月；`404`：目标论文/数据集/模型/实验不存在；`502`：上游 LLM 服务返回错误或网络/响应异常，检查 Base URL、模型名、服务商状态与账号额度（错误信息已做密钥脱敏）。恢复数据库后若所有密钥解密失败，核对 `HISPLATFORM_AGENT_SECRET_KEY` / `var/agent-llm.key` 是否与备份前一致 |
| `/metrics` 返回 403/401/404 | 403：来源非本机回环（未配置 token 时后端仅允许 loopback，且 nginx 模板对 `/metrics` 只 allow 127.0.0.1/::1）；401：配置了 `HISPLATFORM_METRICS_TOKEN` 但缺少或错误的 Authorization Bearer（不支持 `?token=`）；404：`HISPLATFORM_METRICS_ENABLED=false`。同机 Prometheus 直接抓 `127.0.0.1:8010` 并配置 `authorization`，远程抓取需在可信内网修改 nginx allow/deny 并启用 token |
| 页面样式/Orca 异常或 CSP 报错 | 安全响应头默认开启且 CSP 会作用于非 `/orca*` 路径，`/orca*` 自动跳过 CSP；查看浏览器控制台 CSP 报错，必要时调整 `HISPLATFORM_CONTENT_SECURITY_POLICY`（保留 `frame-src 'self'`、`connect-src 'self' ws: wss:` 等）或临时关闭 `HISPLATFORM_SECURITY_HEADERS_ENABLED` 排查；HSTS 仅在 HTTPS 或 `X-Forwarded-Proto: https` 时下发；如果嵌入 Orca 依赖 WebSocket/iframe，确认 nginx `Upgrade`/`Connection` 与 `frame-ancestors 'self'` |
| SSE 日志流断开/页面不更新 | 确认 nginx 有 `proxy_http_version 1.1`、`Upgrade`/`Connection` 配置、`proxy_buffering off`、`proxy_read_timeout 3600s`；检查中间防火墙/NAT 空闲超时；刷新页面通常可重新连接；训练本身在 tmux 会话中继续运行，可在“运行”页面或 `tmux ls` 查看；检查 `journalctl -u nginx` 与 api.log |
| WebSocket（Orca 等）连接失败 | 确认 `map $http_upgrade $connection_upgrade` 位于 http 上下文且未与其它配置重复变量；确认 location 中设置了 `Upgrade`/`Connection` 与 `proxy_http_version 1.1`；检查浏览器控制台与 nginx 错误日志 |
| 权限/属主错误（Permission denied） | 以服务用户检查 `ls -ld var data var/logs var/backups .env`；需要时修正 `chown -R <app-user>:<app-group> var data`（保留 `.env` 的 `600`）；logrotate 的 `su` 与文件属主保持一致；确认证书/私钥可被 nginx master 读取 |
| 端口被占用 | `sudo ss -ltnp \| grep -E ':(8010\|80\|443)\b'`；停止旧的脚本进程/重复服务；确认 `.env` 中 `HISPLATFORM_API_PORT` 与安装时渲染的端口一致 |
| 磁盘满/备份失败 | `df -h`、`du -sh var/* data/*`；优先清理过期时间戳备份（手动 `backup.sh --keep N` 只清理严格时间戳目录；`pre-restore-*` 需确认后手工清理）、旧缓存 `var/cache`、旧训练工作目录与平台保留策略；不要删除正在使用的数据库/WAL；扩展磁盘或把备份迁移到外接盘/NAS 后重新安装 timer 的 `--backup-base` |
| MinIO 相关报错/对象存储回退 | `tail -n 100 var/logs/minio.log`、检查 `127.0.0.1:9000` 与凭据/桶；确保 MinIO 作为独立服务先于 API 启动；备份/恢复/巡检检测到 `local-fallback` 会拒绝继续，修复 MinIO 或临时切换到 `local` 后端（切换对象后端前先完整备份并确认对象迁移方案） |
| 备份/恢复被拒绝 | 查看脚本 stderr：恢复要求 API、uvicorn 进程、`hsi-run*` tmux 会话和活动 run 都不存在，先停止 systemd 服务并等待训练结束；危险 `--dest` 会拒绝覆盖数据库/对象目录；MinIO 回退会拒绝；manifests/哈希不一致时不要手工篡改备份 |
| systemd 加固导致路径不可写 | 检查单元中的 `ProtectSystem=full` 与 `ReadWritePaths`；项目应放在 `/opt`、`/srv` 或其它非 `/usr`、`/boot`、`/etc` 路径；不要把仓库放到 `/etc` 下；不要把 `PrivateTmp` 加回来（tmux 训练需要共享 /tmp）；如移动了仓库，重新运行安装脚本更新路径 |

## 13. 单机部署局限与后续扩展

当前方案的明确边界：

- **单实例**：一个 uvicorn 进程、一个进程内调度器/保留 worker、一个 SQLite 数据库、本地/MinIO 单机对象存储；不支持多副本或多 API 实例同时写。
- **SQLite 并发**：适合实验室规模，但高并发写入/长事务会受单写者限制；没有多节点共享文件系统/数据库。
- **任务队列**：训练调度、日志/SSE、保留策略和告警检查都在 API 进程内；重启 API 会中断进程内 worker（tmux 训练会话另论），没有独立任务队列/远程 GPU worker。
- **高可用**：nginx 到单后端；没有负载均衡、健康检查自动摘除/切换、主从复制或异地自动容灾；备份需要人工/外部脚本复制到异地。
- **可观测性栈**：平台提供 `/metrics`、`/api/health/detailed`、请求 ID、结构化 JSON 日志与告警 Webhook，但不内置 Prometheus/Grafana/告警接收端与集中日志；需要实验室自行部署并配置抓取、存储与告警。
- **安全隔离**：外部模型默认以服务用户权限运行，Docker 运行时是可选缓解；没有多租户强隔离/行级安全/API 细粒度令牌体系。

后续扩展方向（超出本文档部署脚本范围）：

1. 多节点/高并发：把 SQLite 迁移到 PostgreSQL，API/worker 无状态化并引入独立任务队列/调度器（如 Redis/Celery 或专用队列），共享对象存储（MinIO/S3）；
2. 训练扩展：增加远程 GPU worker，调度器按资源/标签分发；Docker/容器隔离训练，只挂载必要的只读数据/模型；
3. 高可用与备份：多实例 + 负载均衡 + 共享存储，数据库 PITR/异地副本、备份校验自动化；
4. 可观测性：Prometheus/Grafana/Alertmanager、集中日志与错误追踪、审计/客户端错误看板；
5. 发布工程：镜像构建/版本标签化、自动化部署流水线与回滚编排（目前提供 tag 发布工作流与部署脚本/Linux systemd 模板）。

---

相关文档： [`docs/backup-restore.md`](backup-restore.md)、[`deploy/README.md`](../deploy/README.md)、[`scripts/README.md`](../scripts/README.md)、[`docs/architecture.md`](architecture.md)。
