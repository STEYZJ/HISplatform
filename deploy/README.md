# deploy/ 部署文件说明

本目录存放单机 Linux 服务器部署所需的 systemd、nginx、logrotate 模板与安装脚本。完整操作步骤见 [`docs/deployment.md`](../docs/deployment.md)，备份恢复细节见 [`docs/backup-restore.md`](../docs/backup-restore.md)。

## 目录结构

```text
deploy/
├── README.md                         本说明
├── install-systemd.sh                systemd / logrotate / 可选 nginx 配置安装脚本
├── systemd/
│   ├── hisplatform.service.in        API 服务单元模板（非 root、自动重启、日志追加）
│   ├── hisplatform-backup.service.in 每日备份 oneshot 服务模板
│   └── hisplatform-backup.timer.in   每日 03:30 触发的备份 timer 模板
├── nginx/
│   └── hisplatform.conf.in           80->443、TLS、反向代理、SSE/WebSocket、大文件上传、/metrics 仅本机模板
├── logrotate/
│   └── hisplatform.in                var/logs/*.log 轮转模板
└── docker/
    └── model-runner/
        └── Dockerfile                外部模型运行时镜像（由 scripts/build_model_image.sh 构建）
```

## 模板占位符

`install-systemd.sh` 读取模板并替换以下占位符，写入系统目录前会检查是否还有残留 `@...@`：

| 占位符 | 来源/默认值 |
| --- | --- |
| `@ROOT@` | 仓库根目录（由脚本位置自动推断，也可用 `--root` 覆盖） |
| `@USER@` / `@GROUP@` | `--user` / `--group`，默认 sudo 用户（否则当前用户）及其主组 |
| `@PYTHON@` | `--python`；默认 `$HOME/miniconda3/envs/hsi-platform/bin/python`，其次目标用户 home 下同名路径，再退回 `python`/`python3` |
| `@HOST@` / `@PORT@` | 读取 `<仓库根>/.env` 的 `HISPLATFORM_API_HOST`（默认 `127.0.0.1`）/ `HISPLATFORM_API_PORT`（默认 `8010`） |
| `@SERVER_NAME@` | `--server-name`（默认 `_`） |
| `@SSL_CERT@` / `@SSL_KEY@` | `--ssl-cert` / `--ssl-key`；未指定时按 `server_name` 使用 `/etc/letsencrypt/live/<server_name>/fullchain.pem` 与 `privkey.pem`，`_` 时使用 `/etc/ssl/certs/hisplatform.crt` 与 `/etc/ssl/private/hisplatform.key` |
| `@BACKUP_BASE@` / `@BACKUP_KEEP@` | `--backup-base`（默认 `<仓库根>/var/backups`，可由 `.env` 中 `HISPLATFORM_BACKUP_BASE` 提供默认值）/ `--backup-keep`（默认 7） |

## 安装与预览

```bash
# 仅预览渲染结果，不写 /etc，不需要 root
bash deploy/install-systemd.sh --dry-run
bash deploy/install-systemd.sh --dry-run --with-nginx \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key

# 正式安装（需要 root；会写入 systemd、logrotate，并可选写入 nginx 配置）
sudo bash deploy/install-systemd.sh \
  --with-nginx \
  --server-name <服务器域名或IP> \
  --ssl-cert /etc/ssl/hisplatform/server.crt \
  --ssl-key /etc/ssl/hisplatform/server.key \
  --backup-base "$PWD/var/backups" \
  --backup-keep 7
```

其他常用选项：`--user`、`--group`、`--python`、`--no-start`、`--root`。`--help` 可查看全部说明。非 root 且未指定 `--dry-run` 时脚本会提示使用 sudo 并以退出码 1 结束；脚本不会读取、保存或打印 sudo 密码。

## 安装目标

| 模板 | 安装目标 |
| --- | --- |
| `systemd/hisplatform.service.in` | `/etc/systemd/system/hisplatform.service` |
| `systemd/hisplatform-backup.service.in` | `/etc/systemd/system/hisplatform-backup.service` |
| `systemd/hisplatform-backup.timer.in` | `/etc/systemd/system/hisplatform-backup.timer` |
| `logrotate/hisplatform.in` | `/etc/logrotate.d/hisplatform` |
| `nginx/hisplatform.conf.in`（仅 `--with-nginx`） | `/etc/nginx/conf.d/hisplatform.conf` |

nginx 配置安装前如果目标文件已存在，会先备份为 `/etc/nginx/conf.d/hisplatform.conf.bak.<时间戳>`；`nginx -t` 校验失败时会还原备份（或删除新文件）并以非 0 退出。安装完成后脚本执行 `systemctl daemon-reload`，enable API 服务与备份 timer，并默认启动/重启 API 服务、启动备份 timer（可用 `--no-start` 跳过启动）。

## 注意事项

- **不要给 API 单元添加 `PrivateTmp`**：平台通过 tmux 持久化训练会话，需要共享 `/tmp`；模板中已注释说明。
- **MinIO 不在 API 单元内**：`hisplatform.service` 只运行 uvicorn。使用 MinIO 后端时需将 MinIO 作为独立服务管理并确保先于 API 启动；单机推荐 `HISPLATFORM_STORAGE_BACKEND=local`。
- **nginx `map` 上下文**：`map $http_upgrade $connection_upgrade` 只能放在 `http {}` 上下文；标准 Debian/Ubuntu 的 `/etc/nginx/conf.d/*.conf` 正位于 http 上下文内。如果自定义 nginx 结构，请自行调整并确保只定义一次该 map。
- **TLS 证书**：`--with-nginx` 正式安装前会检查证书/私钥文件存在；请先用 certbot 或 openssl 自签准备证书，详见 `docs/deployment.md` 第 7 节。
- **日志轮转**：logrotate 模板包含 `su @USER@ @GROUP@` 供 root 运行的 logrotate 切换用户；`copytruncate` 不会创建新文件，轮转副本沿用原日志文件权限，如需收紧请调整 `var/logs/*.log` 权限或 umask。
- **模型镜像上下文**：`deploy/docker/model-runner/` 随本次目录整理从仓库根迁移而来；`scripts/build_model_image.sh` 会把 conda-pack 生成的 `mamba_test_env.tar.gz` 放在该目录并构建镜像，生成的 tar.gz 已被 `.gitignore` 忽略（`deploy/docker/model-runner/*.tar.gz`）。
- **不要提交** `.env`、TLS 私钥、MinIO 密钥、webhook 令牌或 `.tar.gz` 到大文件仓库；所有占位符在实际部署时替换为本地值。
