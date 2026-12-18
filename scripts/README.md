# scripts/ 脚本索引

本目录按用途分类存放环境安装、数据导入、运行维护、备份巡检、模型处理与开发/CI 脚本。所有脚本都会根据自身位置自动推断仓库根目录，命令默认在仓库根目录执行；Python 脚本需要已激活 `hsi-platform` conda 环境（或设置 `PYTHONPATH=backend`）。服务器部署请看 [`docs/deployment.md`](../docs/deployment.md)（模板说明见 [`deploy/README.md`](../deploy/README.md)，独立 Worker/多节点扩展见 [`docs/scaling.md`](../docs/scaling.md)），备份恢复细节请看 [`docs/backup-restore.md`](../docs/backup-restore.md)。

## 环境与安装

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `setup_env.sh` | 检查/创建 conda 环境 `hsi-platform`（缺失时从 `HIS_test` 克隆），执行 `pip install -e ".[dev]"`，检查 torch/CUDA，并在缺少 `node_modules` 时安装前端依赖 | `bash scripts/setup_env.sh` |
| `setup_minio.sh` | 下载 MinIO 官方二进制到 `var/bin/minio`（已存在则跳过） | `bash scripts/setup_minio.sh` |
| `docker_preflight.sh` | 检查 `docker` 可执行文件、当前用户是否在 `docker` 组、是否可连接 Docker daemon | `bash scripts/docker_preflight.sh` |

## 数据

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `ingest_all_datasets.py` | 从 `HISPLATFORM_DATASET_SOURCE_ROOT`（默认 `data/dataset`）扫描本地高光谱数据集并导入数据库/对象存储 | `python scripts/ingest_all_datasets.py [--source DIR] [--only NAME ...] [--force]` |
| `import_history.py` | 扫描历史实验目录，把历史结果作为 run/产物导入平台；默认只扫描（dry-run），需 `--apply` 才写入 | `python scripts/import_history.py --dry-run`<br>`python scripts/import_history.py --apply --limit 20` |
| `enrich_papers.py` | 从 PDF 文本与 Crossref/arXiv 补全论文缺失元数据（作者、期刊、年份、DOI、摘要等）；`--offline` 不访问网络 | `PYTHONPATH=backend python scripts/enrich_papers.py --limit 20 --workers 4`<br>`PYTHONPATH=backend python scripts/enrich_papers.py --offline` |
| `backfill_paper_content.py` | 为已有论文记录回填抽取文本、文本指纹与 CAS 分区标签等派生数据 | `PYTHONPATH=backend python scripts/backfill_paper_content.py` |
| `backfill_run_owner.py` | 把没有 `owner_id` 的历史 run 归属到第一个管理员账号 | `python scripts/backfill_run_owner.py` |
| `copy_model_literature.py` | 把本机模型文献 PDF 复制到 `data/literature`（PDF 为本地资产，不提交 Git；源文件不存在时跳过） | `python scripts/copy_model_literature.py` |

## 运行与运维

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `start.sh` | 加载 `.env`；按需启动 MinIO（`HISPLATFORM_STORAGE_BACKEND=minio`）、构建前端（`frontend/dist` 缺失或源文件更新时），后台启动 uvicorn（`var/api.pid`），日志追加到 `var/logs/api.log`，并轮询 `/api/health` | `bash scripts/start.sh` |
| `stop.sh` | 根据 `var/api.pid` 停止 API，并调用 `stop_minio.sh` 停止脚本启动的 MinIO | `bash scripts/stop.sh` |
| `start_minio.sh` | 启动本地 MinIO（默认 API `127.0.0.1:9000`、控制台 `127.0.0.1:9001`、数据目录 `var/minio-data`，pid `var/minio.pid`，日志 `var/logs/minio.log`） | `bash scripts/start_minio.sh` |
| `stop_minio.sh` | 停止 `var/minio.pid` 对应的 MinIO，并清理残留的本地 MinIO server 进程 | `bash scripts/stop_minio.sh` |

> 生产环境若使用 `deploy/install-systemd.sh` 安装的 systemd 服务，请用 `systemctl` 启停 `hisplatform.service`，不要同时运行 `scripts/start.sh`。若安装时使用 `--with-worker`，会额外安装 `hisplatform-worker.service`（并向 API 写入 drop-in 将 `HISPLATFORM_EMBEDDED_SCHEDULER=false`），此时需同时启停两个服务（如 `systemctl restart hisplatform.service hisplatform-worker.service`）；Worker 日志写入 `var/logs/worker.log`，通过 `var/worker.lock` 与内置调度器互斥。systemd 单元只管理 API/Worker，不启动 MinIO（使用 MinIO 后端时需自行作为独立服务管理）。

## 备份与巡检

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `backup.sh` | 热备 SQLite（`sqlite3 .backup`，回退 Python backup API，并做 `PRAGMA integrity_check`）+ 增量对象备份 + `manifest.json`；拒绝危险 `--dest`，`umask 077`；支持 `--keep N` 清理旧时间戳备份（`N<=0` 禁用） | `bash scripts/backup.sh [--dest DIR] [--keep N]`<br>`HISPLATFORM_BACKUP_BASE=var/backups bash scripts/backup.sh --keep 7` |
| `restore.sh` | 校验 manifest/integrity/SHA-256，拒绝在 API 存活、存在 `hsi-run*` tmux 会话或活动 run 时恢复；先写入 `pre-restore-*` 快照再恢复数据库与对象 | `bash scripts/restore.sh var/backups/<时间戳> [--yes] [--force]` |
| `backup_objects.py` | 仅备份对象存储到指定目录并生成逐对象索引（`backup.sh` 的子步骤，也可单独运行） | `python scripts/backup_objects.py --dest var/backups/<时间戳>/objects` |
| `restore_objects.py` | 仅从备份目录恢复对象到当前对象存储（`restore.sh` 的子步骤，可单独运行） | `python scripts/restore_objects.py var/backups/<时间戳>/objects [--force]` |
| `check_consistency.py` | 巡检 SQLite 与对象存储一致性（缺失对象、孤儿对象、未引用 FileRecord、遗留表）；`--fix` 仅做保守的缺失+未引用 FileRecord 清理，不删对象 | `python scripts/check_consistency.py [--json] [--fix]` |

> 备份产物只包含 `hsi.db`、对象存储对象、`objects_index.json` 与 `manifest.json`，不包含 `.env`、TLS/服务凭据或加密密钥。请将个人 API 加密密钥（`HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`）与对象存储加密密钥（`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key`）与数据库备份分开、离线妥善保存；丢失密钥会导致旧 API Key 或已加密对象无法解密。对象加密启用时备份出的对象为解密后的明文，备份盘请使用磁盘/卷加密保护。

## 模型与迁移

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `vendor_model_code.py` | 把外部对比模型源码复制到 `vendor/models/compare`（排除权重/数据集/产物/日志等），并生成文件校验和与 manifest；源仓库只读 | `python scripts/vendor_model_code.py [--source DIR] [--dest DIR] [--clean]` |
| `backfill_model_assets.py` | 为已完成的历史训练 run 补建缺失的模型资产记录 | `python scripts/backfill_model_assets.py` |
| `build_model_image.sh` | 用 conda-pack 打包 `HISPLATFORM_MODEL_ENV`（默认 `Mamba_test`）环境到 `deploy/docker/model-runner/`，再基于该目录的 `Dockerfile` 构建 `HISPLATFORM_DOCKER_IMAGE`（默认 `hsi-model-runner:cu118`）；会先运行 `docker_preflight.sh` | `bash scripts/build_model_image.sh` |

## 开发与 CI

| 脚本 | 用途 | 常用命令 |
| --- | --- | --- |
| `dev.sh` | 开发模式：启动 MinIO、安装前端依赖、后台运行 Vite（`127.0.0.1`），前台运行 uvicorn `--reload`（`127.0.0.1:8010`） | `bash scripts/dev.sh` |
| `export_openapi.py` | 导出或校验 `docs/openapi.json` 契约快照；`--check` 在快照过期时退出非 0（用于 CI） | `python scripts/export_openapi.py`<br>`python scripts/export_openapi.py --check` |

> 仓库根目录 [`sdk/`](../sdk/README.md) 提供精简 Python SDK / CLI（`sdk/hsi_client.py`，仅依赖标准库与 `httpx`）：使用个人 API Token（`Authorization: Bearer hsi_pat_...`）执行 `health`、`runs list/get/wait`、`datasets upload`、`benchmarks` 导出、`bundle download/import` 等命令；Token 在账户设置创建。服务端内部工具桥仍为 `PYTHONPATH=backend python -m hsi_platform.cli`。
