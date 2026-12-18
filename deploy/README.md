# deploy/ 部署文件说明

本目录存放单机/多节点 Linux 服务器部署所需的 systemd、nginx、logrotate 模板与安装脚本。完整单机操作步骤见 [`docs/deployment.md`](../docs/deployment.md)，独立 Worker 与多节点/负载均衡/PostgreSQL 扩展见 [`docs/scaling.md`](../docs/scaling.md)，备份恢复细节见 [`docs/backup-restore.md`](../docs/backup-restore.md)。

## 目录结构

```text
deploy/
├── README.md                              本说明
├── install-systemd.sh                     systemd / logrotate / 可选 nginx 配置安装脚本
├── systemd/
│   ├── hisplatform.service.in             API 服务单元模板（非 root、自动重启、日志追加）
│   ├── hisplatform-worker.service.in      独立后台 Worker 单元模板（调度/自动任务/保留/告警）
│   ├── hisplatform.service.d-worker.conf.in  --with-worker 时写入 API 的 drop-in（关闭内置调度器）
│   ├── hisplatform-backup.service.in      每日备份 oneshot 服务模板
│   └── hisplatform-backup.timer.in        每日 03:30 触发的备份 timer 模板
├── nginx/
│   ├── hisplatform.conf.in                单机 80->443、TLS、反向代理、SSE/WebSocket、大文件上传、/metrics 仅本机模板
│   └── hisplatform-lb.conf.in             可选多节点 API 负载均衡模板（ip_hash；手动渲染，见 docs/scaling.md）
├── logrotate/
│   └── hisplatform.in                     var/logs/*.log 轮转模板（含 API/Worker 日志）
└── docker/
    └── model-runner/
        └── Dockerfile                     外部模型运行时镜像（由 scripts/build_model_image.sh 构建）
```

## 模板占位符

`install-systemd.sh` 读取模板并替换以下占位符，写入系统目录前会检查是否还有残留 `@...@`（检查仅针对安装脚本实际安装的模板）：

| 占位符 | 来源/默认值 |
| --- | --- |
| `@ROOT@` | 仓库根目录（由脚本位置自动推断，也可用 `--root` 覆盖） |
| `@USER@` / `@GROUP@` | `--user` / `--group`，默认 sudo 用户（否则当前用户）及其主组 |
| `@PYTHON@` | `--python`；默认 `$HOME/miniconda3/envs/hsi-platform/bin/python`，其次目标用户 home 下同名路径，再退回 `python`/`python3` |
| `@HOST@` / `@PORT@` | 读取 `<仓库根>/.env` 的 `HISPLATFORM_API_HOST`（默认 `127.0.0.1`）/ `HISPLATFORM_API_PORT`（默认 `8010`） |
| `@SERVER_NAME@` | `--server-name`（默认 `_`） |
| `@SSL_CERT@` / `@SSL_KEY@` | `--ssl-cert` / `--ssl-key`；未指定时按 `server_name` 使用 `/etc/letsencrypt/live/<server_name>/fullchain.pem` 与 `privkey.pem`，`_` 时使用 `/etc/ssl/certs/hisplatform.crt` 与 `/etc/ssl/private/hisplatform.key` |
| `@BACKUP_BASE@` / `@BACKUP_KEEP@` | `--backup-base`（默认 `<仓库根>/var/backups`，可由 `.env` 中 `HISPLATFORM_BACKUP_BASE` 提供默认值）/ `--backup-keep`（默认 7） |
| `@API_NODE_1@` / `@API_NODE_2@` | 仅 `nginx/hisplatform-lb.conf.in` 使用，替换为实际 API 节点地址（如 `10.0.0.11:8010`）；该模板不被 `install-systemd.sh` 渲染/安装 |

Worker 单元模板复用 `@ROOT@`、`@USER@`、`@GROUP@`、`@PYTHON@`，未新增其他占位符。`nginx/hisplatform-lb.conf.in` 为可选多节点参考模板，需手动替换其中的节点地址与证书/域名占位符，完整步骤见 [`docs/scaling.md`](../docs/scaling.md)。

## 安装与预览

```bash
# 仅预览渲染结果，不写 /etc，不需要 root
bash deploy/install-systemd.sh --dry-run
bash deploy/install-systemd.sh --dry-run --with-worker
bash deploy/install-systemd.sh --dry-run --with-nginx \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key

# 正式安装（需要 root；会写入 systemd、logrotate，并可选写入 nginx 配置/Worker 单元）
sudo bash deploy/install-systemd.sh \
  --with-nginx --with-worker \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key \
  --backup-base "$PWD/var/backups" \
  --backup-keep 7
```

其他常用选项：`--user`、`--group`、`--python`、`--with-worker`、`--no-start`、`--root`。`--help` 可查看全部说明。非 root 且未指定 `--dry-run` 时脚本会提示使用 sudo 并以退出码 1 结束；脚本不会读取、保存或打印 sudo 密码。

## 独立 Worker（`--with-worker`，可选）

适合把训练调度、自动任务、保留清理与告警检查从 API 进程拆出（单机部署推荐的第一步）：

- 额外安装 `systemd/hisplatform-worker.service.in` 到 `/etc/systemd/system/hisplatform-worker.service`，执行 `python -m hsi_platform.worker`，日志追加到 `var/logs/worker.log`；
- 写入 drop-in `/etc/systemd/system/hisplatform.service.d/worker.conf`（来自 `systemd/hisplatform.service.d-worker.conf.in`），设置 `HISPLATFORM_EMBEDDED_SCHEDULER=false`，API 进程不再启动内置调度器/自动任务/保留清理/告警；
- API 与 Worker 通过 `var/worker.lock` 文件锁互斥，同一数据目录只允许一个调度器持有者；停止 Worker 时 API 不会自动接管调度，需重启 API 或手动启动另一个 Worker；
- 安装脚本会 enable `hisplatform-worker.service`，默认同时启动/重启 `hisplatform.service` 与 `hisplatform-worker.service`（`--no-start` 仅 enable 不启动）；停止/启动时请同时操作两个服务：`systemctl stop|start|restart hisplatform.service hisplatform-worker.service`，查看状态用 `systemctl status hisplatform.service hisplatform-worker.service`，日志用 `tail -f var/logs/worker.log`。

多节点扩展（可选）：`nginx/hisplatform-lb.conf.in` 提供多 API 节点负载均衡参考（`ip_hash` 使 Orca `/orca/ws` 粘滞到同一节点）；需手动渲染到 nginx。多节点应共享 PostgreSQL（`pip install -e ".[postgres]"`，先在 staging 验证迁移/事务）与 MinIO/S3 等共享对象存储，只运行一个 Worker 实例，并确保所有节点使用同一 `HISPLATFORM_AGENT_SECRET_KEY` 与 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`（或同一密钥文件），否则个人 API Key 与已加密对象无法跨节点解密。详见 [`docs/scaling.md`](../docs/scaling.md)。

## 安装目标

| 模板 | 安装目标 |
| --- | --- |
| `systemd/hisplatform.service.in` | `/etc/systemd/system/hisplatform.service` |
| `systemd/hisplatform-worker.service.in`（仅 `--with-worker`） | `/etc/systemd/system/hisplatform-worker.service` |
| `systemd/hisplatform.service.d-worker.conf.in`（仅 `--with-worker`） | `/etc/systemd/system/hisplatform.service.d/worker.conf` |
| `systemd/hisplatform-backup.service.in` | `/etc/systemd/system/hisplatform-backup.service` |
| `systemd/hisplatform-backup.timer.in` | `/etc/systemd/system/hisplatform-backup.timer` |
| `logrotate/hisplatform.in` | `/etc/logrotate.d/hisplatform` |
| `nginx/hisplatform.conf.in`（仅 `--with-nginx`） | `/etc/nginx/conf.d/hisplatform.conf` |
| `nginx/hisplatform-lb.conf.in` | 不自动安装；可选多节点 LB 参考模板，手动渲染并校验 |

nginx 配置安装前如果目标文件已存在，会先备份为 `/etc/nginx/conf.d/hisplatform.conf.bak.<时间戳>`；`nginx -t` 校验失败时会还原备份（或删除新文件）并以非 0 退出。安装完成后脚本执行 `systemctl daemon-reload`，enable API 服务与备份 timer（使用 `--with-worker` 时同时 enable Worker 服务），并默认启动/重启 API 服务、Worker 服务与备份 timer（可用 `--no-start` 跳过启动）。

## 注意事项

- **不要给 API/Worker 单元添加 `PrivateTmp`**：平台通过 tmux 持久化训练会话，需要共享 `/tmp`；API 模板中已注释说明。
- **MinIO 不在 systemd 单元内**：`hisplatform.service` 只运行 uvicorn，`hisplatform-worker.service` 只运行后台 Worker；使用 MinIO 后端时需将 MinIO 作为独立服务管理并确保先于 API/Worker 启动；单机推荐 `HISPLATFORM_STORAGE_BACKEND=local`。
- **加密密钥与备份**：`var/agent-llm.key`（或 `HISPLATFORM_AGENT_SECRET_KEY`）与 `var/storage-encryption.key`（或 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`）不在备份脚本产物内，请与数据库备份分开离线保存；丢失密钥会导致旧个人 API Key/MFA 密文或已加密对象无法解密。备份产物为解密后的明文，备份盘请使用磁盘/卷加密保护。
- **nginx `map` 上下文**：`map $http_upgrade $connection_upgrade` 只能放在 `http {}` 上下文；标准 Debian/Ubuntu 的 `/etc/nginx/conf.d/*.conf` 正位于 http 上下文内。如果自定义 nginx 结构，请自行调整并确保只定义一次该 map；LB 模板同样包含该 map，不要与单机模板同时启用。
- **TLS 证书**：`--with-nginx` 正式安装前会检查证书/私钥文件存在；请先用 certbot 或 openssl 自签准备证书，详见 `docs/deployment.md` 第 7 节。
- **日志轮转**：logrotate 模板包含 `su @USER@ @GROUP@` 供 root 运行的 logrotate 切换用户；`var/logs/*.log` 同时覆盖 API 与 Worker 日志，`copytruncate` 不会创建新文件，轮转副本沿用原日志文件权限，如需收紧请调整 `var/logs/*.log` 权限或 umask。
- **模型镜像上下文**：`deploy/docker/model-runner/` 随目录整理从仓库根迁移而来；`scripts/build_model_image.sh` 会把 conda-pack 生成的 `mamba_test_env.tar.gz` 放在该目录并构建镜像，生成的 tar.gz 已被 `.gitignore` 忽略（`deploy/docker/model-runner/*.tar.gz`）。
- **不要提交** `.env`、TLS 私钥、MinIO 密钥、webhook 令牌、加密密钥或 `.tar.gz` 到大文件仓库；所有占位符在实际部署时替换为本地值。
