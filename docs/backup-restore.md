# 备份、恢复与一致性巡检

本文档说明 HISplatform 的数据备份、恢复流程，以及数据库与对象存储的一致性巡检。文档中的路径均相对于仓库根目录；脚本会在内部解析仓库根目录，不需要在命令里写死绝对路径。当前数据库迁移 head 为 `0005`（47 张 ORM 业务表；SQLite 连同 `alembic_version` 共 48 张表）。

## 1. 备份内容与原则

一次完整备份包含以下内容：

| 备份路径 | 说明 |
| --- | --- |
| `hsi.db` | SQLite 主库的热备副本（通过 sqlite3 `.backup` 或 Python `sqlite3.backup` 生成，已执行 `PRAGMA integrity_check`） |
| `objects/` | 对象存储中所有对象，按原 object key 的目录结构保存；启用对象存储加密时通过 `EncryptedObjectStore` 解密读取，归档为**明文对象**（见下方原则） |
| `objects_index.json` | 逐对象索引：每个 key 的明文 `size`、`sha256`（MinIO 还会记录 `etag`），用于增量校验与恢复校验 |
| `manifest.json` | 备份时间、数据库大小/非空 SHA-256、对象数量/总字节、对象索引名称与索引 SHA-256、存储后端名称 |

原则：

- **不复制 `.env`、访问令牌、私钥等凭据**；备份只包含数据库、对象字节、索引与 manifest。
- **个人 API Key 与 MFA 依赖独立加密密钥**：`user_llm_configs.api_key_encrypted`、`users.mfa_secret_encrypted` 随 `hsi.db` 备份，但解密它们的 Fernet 密钥不在备份内。密钥优先来自 `HISPLATFORM_AGENT_SECRET_KEY`（经 Settings 读取进程环境或 `.env`，环境变量优先，经 SHA-256 派生），未设置时自动生成 `var/agent-llm.key`（权限 `600`）。请把环境变量值或 `var/agent-llm.key` 与数据库备份**分开妥善备份**（保密存放，不要提交 Git 或放进备份目录）；如果恢复数据库时更换/丢失了密钥，旧密文将无法解密，用户需要重新保存 API Key，MFA 密钥无法解密时可用恢复码或管理员重置（历史用量账本仍保留）。
- **对象存储加密与备份明文**：`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true`（默认）时，对象写入底层存储为 AES-256-GCM 分块 `HISENC1` 密文；`scripts/backup_objects.py` 通过 `get_object_store()`（`EncryptedObjectStore`）的 `download_to()` 读取，因此 `objects/` 归档是**解密后的明文**，`objects_index.json`/`manifest.json` 记录的是明文逻辑大小与 SHA-256。备份目标目录/卷/异地副本需自行启用磁盘或存储加密。备份同样不包含对象存储加密密钥：`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或自动生成的 `var/storage-encryption.key`（权限 `600`）必须**单独妥善备份**（与备份目录分开、权限 `600`、不要提交 Git）；丢失/更换密钥后已有 `HISENC1` 密文无法解密，没有原密钥时恢复/读取已有加密对象会失败（抛出 `StorageDecryptError`）。历史无 `HISENC1` 魔数的明文对象仍可兼容读取。恢复脚本写入备份中的明文对象时，会按当前存储配置重新加密（`restore_objects.py` 通过 `EncryptedObjectStore.put_file()`）；如果绕过脚本直接复制或恢复已有加密对象，必须使用同一密钥，否则无法解密。
- **最稳妥的备份/恢复时机**：先停止 API（脚本部署用 `bash scripts/stop.sh`；systemd 部署用 `sudo systemctl stop hisplatform.service`；使用独立 Worker 时还要 `sudo systemctl stop hisplatform-worker.service`）并等待所有运行中的 run 结束，再进行备份或恢复，即冷备份/冷恢复。`backup.sh` 可以在运行中做 SQLite 热备，但对象可能正在被写入；`restore.sh` 会强制拒绝在 API 进程、独立 Worker 进程/文件锁/PID 文件、活动 run（含 `queued`/`starting`/`running`/`cancelling`）或 tmux 会话存在时恢复。仍建议在低写入窗口执行备份，并在恢复前彻底停止 API 与 Worker。
- 默认使用本地对象存储时，未启用加密时 `objects/` 是 `var/objects` 的完整明文副本；启用默认加密时脚本仍通过 `EncryptedObjectStore` 读取并写出解密明文。使用 MinIO 后端时，脚本通过 `list_keys()` + `download_to()` 从 bucket 流式下载所有对象（启用加密时为解密数据），不会一次性把大文件读入内存。
- 对象备份是增量的：目标 `objects/` 中已存在且大小相同的文件会进一步校验内容，而不是仅凭大小跳过：
  - 未启用加密的本地后端通过源文件 SHA-256 与目标文件 SHA-256 比较；不一致则重新下载覆盖。
  - 启用加密时底层本地/MinIO 对象均经 `EncryptedObjectStore` 读取，`stat()` 提供解密后的明文 `sha256`/`size`，内容判定按明文进行。
  - MinIO（未提供明文 `sha256` 时）优先使用 `stat()` 的 `etag` 与上次索引中的 `etag` 比对；无法确认内容一致时会重新下载并计算 SHA-256。
  - 新下载的对象在落盘后计算 SHA-256 并写入索引，避免在下载前额外整文件读取；大对象增量备份主要成本是校验读取（加密对象还需解密），请预留足够磁盘 I/O 时间。
- 备份会占用与数据库 + 对象存储大致相等的磁盘空间，请提前检查可用空间。
- 配置来自 `.env` 中的 `HISPLATFORM_DATABASE_URL`、`HISPLATFORM_STORAGE_BACKEND`、`HISPLATFORM_LOCAL_OBJECTS_DIR`、`HISPLATFORM_STORAGE_ENCRYPTION_ENABLED`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY`、`HISPLATFORM_BACKUP_BASE`、`HISPLATFORM_BACKUP_KEEP`；同名环境变量优先于 `.env`。相对路径相对于仓库根目录解析。备份基准目录默认 `var/backups`（即 `<仓库根>/var/backups`），可用 `HISPLATFORM_BACKUP_BASE` 覆盖。
- 如果配置为 MinIO 但 MinIO 不可用，平台默认会回退本地存储；备份、恢复和一致性巡检脚本都会检测到 `local-fallback` / `ready=false` 并拒绝继续，避免生成/恢复到错误位置。
- 脚本开头设置 `umask 077`，新创建的备份目录/回滚目录权限为 `700`，数据库、对象、索引和 manifest 文件权限为 `600`（尽力而为，已有目录/文件也会显式收紧主要项）。

## 2. 备份命令

```bash
bash scripts/backup.sh
# 输出到默认目录：<HISPLATFORM_BACKUP_BASE 或 var/backups>/<UTC时间戳>/

bash scripts/backup.sh --dest var/backups/manual-2026-01-01
# 指定备份目录（相对路径相对于仓库根目录）

bash scripts/backup.sh --keep 7
# 备份成功后在默认基准目录中仅保留最近 7 份时间戳备份

# 指向挂载盘/占位路径（请按实际环境替换）
# HISPLATFORM_BACKUP_BASE=<备份挂载目录>/hisplatform-backups bash scripts/backup.sh --keep 7
```

### 2.1 目标目录安全校验

脚本在创建目录或删除任何文件前会解析 `DB_PATH`、`DEST`、`LOCAL_OBJECTS_DIR` 的真实绝对路径（`os.path.realpath`），并在以下任一危险关系下直接报错退出 `2`：

- `DEST/hsi.db` 与当前数据库 `DB_PATH` 相同，或与 `DB_PATH-wal`、`DB_PATH-shm` 相同；
- `DEST` 等于数据库所在目录；
- `DEST` 包含当前数据库文件（例如 `--dest var`）；
- `DEST` 位于对象存储目录内或等于对象存储目录；
- `DEST` 包含对象存储目录（例如 `--dest var` 会让对象备份覆盖源目录）。

因此 `bash scripts/backup.sh --dest var` 或 `--dest <数据库所在目录>` 会被拒绝且不会删除真实数据库；请使用 `var/backups/<名称>` 等独立子目录。

### 2.2 脚本步骤

1. 在目标目录中生成临时库（`<dest>/.hsi.db.tmp.<pid>`）并热备 SQLite：优先使用 `sqlite3` CLI 的 `.backup`，不可用或校验失败时回退到 Python `sqlite3` backup API；随后执行 `PRAGMA integrity_check`，结果必须为 `ok`，最后才替换 `<dest>/hsi.db`。
2. 调用 `scripts/backup_objects.py --dest <dest>/objects --index <dest>/objects_index.json` 备份对象存储。该辅助脚本可以单独运行：

   ```bash
   python scripts/backup_objects.py --dest var/backups/manual-2026-01-01/objects
   ```

   它会向 stdout 输出 JSON 统计（对象数、字节数、下载/跳过数量、后端名称、索引路径），进度输出到 stderr；默认在 `--dest` 的同级目录写 `objects_index.json`。
3. **交叉校验数据库引用**：读取 `files.object_key` 与 `objects_index.json` 中的对象键集合比较；若数据库引用了未出现在对象备份中的对象（例如备份期间对象被删除或缺失），脚本报错并以非 `0` 退出，不生成 `manifest.json`，避免产生“成功但缺对象”的备份。
4. 生成 `<dest>/manifest.json`，记录数据库大小与 SHA-256、对象数量/总字节、对象索引名与索引 SHA-256，并打印备份路径、对象数量/字节数和耗时。

脚本成功退出码为 `0`；参数/配置/危险目标错误返回 `2`；数据库或对象备份失败返回非 `0`（例如 `1`）。

### 2.3 备份保留与轮转（`--keep`）

`backup.sh` 支持在备份成功后清理旧的时间戳备份目录：

```bash
bash scripts/backup.sh --keep 7
```

规则与优先级：

- 基准目录：`HISPLATFORM_BACKUP_BASE`（进程环境变量优先于 `.env`；默认 `var/backups`）。未显式指定 `--dest` 时，目标为 `<基准目录>/<UTC时间戳>/`（时间戳格式 `YYYYMMDDTHHMMSSZ`，例如 `20260101T033000Z`）。
- 保留份数：`--keep N` 优先于环境变量 `HISPLATFORM_BACKUP_KEEP`，再其次 `.env` 中同名项，默认 `0`（不清理）。`N <= 0` 禁用清理；非整数参数会报错并以退出码 `2` 结束。
- 仅在本次备份成功生成 manifest 后执行清理；清理失败只打印警告，不会让本次备份失败或改变其退出码。
- **作用范围**：
  - 未显式指定 `--dest` 时：在 `HISPLATFORM_BACKUP_BASE`（或默认 `var/backups`）中清理；
  - 显式指定 `--dest` 且 `dest` 的目录名严格匹配 `^\d{8}T\d{6}Z$` 且其父目录就是 `HISPLATFORM_BACKUP_BASE`（解析后的真实路径）时：在该基准目录中清理；
  - 显式指定 `--dest` 不在基准目录内或目录名不匹配该模式（例如 `manual-2026-01-01`、`pre-restore-...`）：跳过清理并打印提示，不会删除任何目录。
- **只删除严格匹配时间戳的目录**：非目录、符号链接、`pre-restore-*`、`manual-*` 等其它名称一律跳过；按目录名倒序保留最新 `N` 份；当前正在写入的目标目录永久跳过，即使它比其它目录旧（此时实际保留数可能为 `N+1`）；为防误删，若候选目录包含当前数据库或对象存储目录也会跳过并警告。
- `pre-restore-*` 回滚目录不会由 `--keep` 清理，确认环境稳定后请手工处理。
- 备份 manifest 结构未改变（未新增字段），恢复脚本仍按原校验逻辑工作。
- 每个时间戳目录都包含一份完整的对象副本（备份内部的增量校验只针对同一目标目录）；保留多份会线性放大占用，请结合 `du -sh <基准目录>` 调整 `--keep` 与基准目录容量。

### 2.4 Cron 与 systemd timer 示例

在 crontab 中先进入仓库根目录，再运行脚本；日志写入仓库内的 `var/logs/backup.log`（请把 `<仓库根目录>` 替换为本地实际进入仓库的命令，例如通过 `~` 进入用户目录下的仓库，不要提交机器相关的绝对路径）：

```cron
# 每天 UTC 03:00 备份一次，保留最近 7 份时间戳备份
0 3 * * * cd <仓库根目录> && bash scripts/backup.sh --keep 7 >> var/logs/backup.log 2>&1
```

如果使用 `deploy/install-systemd.sh` 部署，推荐改用 systemd timer（不要同时再配置同一任务的 cron，避免并发备份）：

- `hisplatform-backup.service` 以服务用户执行 `scripts/backup.sh --keep <N>`，unit 中设置 `HISPLATFORM_BACKUP_BASE=<基准目录>`；
- `hisplatform-backup.timer` 使用 `OnCalendar=*-*-* 03:30:00`、`Persistent=true`、`RandomizedDelaySec=15min`；
- 安装脚本参数 `--backup-base <DIR>` / `--backup-keep <N>` 决定 unit 的基准目录和保留份数（默认 `<仓库根>/var/backups` 与 `7`）；unit 的 `Environment=HISPLATFORM_BACKUP_BASE=...` 作为进程环境变量传入，优先级高于 `.env`，修改后请重新运行安装脚本或编辑 unit 后 `systemctl daemon-reload`；
- 查看/手动运行：

```bash
systemctl list-timers --all | grep hisplatform
journalctl -u hisplatform-backup.service -n 100 --no-pager
sudo systemctl start hisplatform-backup.service
```

- 定时备份输出默认进入 systemd journal；如果手工通过 cron 写入 `var/logs/backup.log`，该日志也会被 `/etc/logrotate.d/hisplatform` 按 `var/logs/*.log` 规则轮转（见第 6 节）。
- 请保留至少一份可用于恢复的完整备份；备份目录中的对象可能很大，清理前确认不需要回滚。

## 3. 恢复步骤

### 3.1 恢复前准备

1. 最稳妥：停止平台并等待运行中的 run 结束（脚本部署用 `bash scripts/stop.sh`；systemd 部署用 `sudo systemctl stop hisplatform.service`；使用独立 Worker 时还要 `sudo systemctl stop hisplatform-worker.service` 并确认其已停止，并确认没有运行中的训练/`hsi-run*` tmux 会话）。恢复脚本会拒绝以下任一情况，即使传入 `--yes`：
   - `HISPLATFORM_API_PID_FILE`（默认 `var/api.pid`）指向的 API 进程仍存活；
   - `pgrep` 检测到运行中的 `uvicorn hsi_platform.main:app` 或 `python -m hsi_platform.worker` 进程（排除脚本自身/父进程）；
   - Worker 文件锁（默认 `var/worker.lock`，可用 `HISPLATFORM_WORKER_LOCK` 覆盖）被 `flock` 持有（无法打开锁文件时也保守拒绝）；Worker PID 文件（默认 `var/worker.pid`，可用 `HISPLATFORM_WORKER_PID_FILE` 覆盖）指向存活进程；
   - 存在前缀为 `hsi-run` 的 tmux 会话（若系统没有 `tmux` 会跳过检查）；
   - 目标 SQLite 数据库可读且 `runs` 表中存在 `queued`、`starting`、`running` 或 `cancelling` 状态的 run（仅 `queued` 尚未启动的 run 也会阻断恢复）。
2. 确认备份目录包含 `manifest.json`、`hsi.db`、`objects/`（对象数为 0 时可无）和 `objects_index.json`（新备份）。恢复前校验会拒绝以下情况：
   - manifest 无法解析或缺少 `database.sha256`（必须非空）；
   - 备份数据库 `PRAGMA integrity_check` 非 `ok`，大小或 SHA-256 与 manifest 不一致；
   - `objects.count` / `objects.bytes` 缺失、为负数，或 `objects/` 实际普通文件数量/总字节与 manifest 不一致，或包含符号链接；
   - manifest 引用的对象索引缺失、索引 SHA-256 不一致、索引条目数/总字节/大小/key 集合与实际对象不一致，或索引条目缺少非空 `sha256`；
   - 旧备份没有对象索引时，至少严格执行对象数量/总字节校验；恢复对象时退化为大小相同即跳过。
3. 确认密钥可用：恢复环境中的 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key` 应与备份前一致（否则旧 API Key/MFA 密文无法解密）；启用对象存储加密时，确认 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key`（若需要读取/复用已有加密对象或保留原加密状态）。注意备份 `objects/` 中保存的是解密后的明文；如果只恢复备份中的对象，`restore_objects.py` 会按当前密钥重新加密，但已有原始存储中的密文仍依赖原密钥。

### 3.2 执行恢复

```bash
bash scripts/restore.sh var/backups/<时间戳>
# 非交互环境或确认跳过提示：
bash scripts/restore.sh var/backups/<时间戳> --yes
# 强制重新写入所有对象（仍然执行进程检查与校验）：
bash scripts/restore.sh var/backups/<时间戳> --yes --force
```

恢复流程：

- 交互确认（`--yes` 仅跳过确认，不跳过运行中检查）。
- 创建恢复前快照/回滚目录：默认 `var/backups/pre-restore-<UTC时间戳>/`（同一秒冲突时追加 PID；测试/运维可用环境变量 `HISPLATFORM_PRE_RESTORE_DIR` 指定确切目录）。目录权限 `700`。
  - **在修改数据库前快照当前对象**：本地对象存储优先使用 `cp -al` 硬链接快照到 `<pre>/objects`（失败回退普通 `cp -a`；启用加密时快照的是原始 `HISENC1` 密文文件）；MinIO 后端调用 `backup_objects.py` 快照到 `<pre>/objects`（经 `EncryptedObjectStore` 读取，启用加密时为明文）。**对象快照失败会直接中止恢复，不修改数据库或对象**（不再告警后继续）。
- **数据库替换顺序**：
  1. 先把 `BACKUP_DB` 复制到目标数据库同目录的临时文件（`mktemp <db_dir>/.hsi.db.restore.XXXXXX`，确保与原库同一文件系统、权限 `600`），再次执行 `PRAGMA integrity_check` 与 manifest SHA-256 校验；失败则删除临时文件，不触碰当前库。
  2. 把当前 `DB_PATH` 及其 `-wal`、`-shm`（若存在）完整移动到 `<pre>/hsi.db`、`<pre>/hsi.db-wal`、`<pre>/hsi.db-shm`。
  3. 用 `mv -f` 将同目录临时库原子重命名替换到 `DB_PATH`，随后确认没有旧 `-wal/-shm` 残留并再次校验完整性/SHA-256。
  4. 任一步失败都会尝试把已移动的旧库及 `-wal/-shm` 移回原位并退出非 `0`（若回滚也失败，按 `$PRE` 手动恢复）。
- **本地对象恢复（先在暂存目录验证再原子切换）**：
  - 在 `HISPLATFORM_LOCAL_OBJECTS_DIR`（默认 `var/objects`）同级创建 `.objects.restore.XXXXXX` 暂存目录（权限 `700`），先复制当前对象目录（`cp -al` 硬链接，失败回退 `cp -a`）以保留跳过逻辑；现有 `var/objects` 不被修改。
  - 调用 `scripts/restore_objects.py <backup>/objects` 并以 `HISPLATFORM_LOCAL_OBJECTS_DIR=<暂存目录>` 指向暂存目录恢复对象（未加密直接复制；启用默认加密时按当前密钥重新加密写入；按索引 SHA-256/大小跳过或重写；`--force` 透传）。
  - 对暂存目录按 manifest 对象数量/大小/总字节校验；校验通过后才与 `var/objects` 原子切换（旧目录先移到 `<pre>/objects-live-before-swap`，切换成功后删除；失败则还原旧目录）。
  - 恢复/校验/切换任一步失败：清理暂存目录、现有对象保持不变（或还原旧对象目录），并回滚数据库。
- **MinIO 对象恢复**：
  - 调用 `scripts/restore_objects.py <backup>/objects` 直接写入当前 bucket（`--force` 透传；启用加密时重新加密；按明文 SHA-256/etag 校验跳过或重写）。
  - 恢复后校验对象数量/大小/总字节；失败时尝试用 `<pre>/objects` 快照执行 `restore_objects.py ... --force` 尽力回滚对象，**并回滚数据库**。MinIO 回滚是 best-effort：恢复期间新写入且原快照中不存在的对象可能残留为孤儿对象，需要按巡检结果清理或人工确认；旧数据库与原有对象的一致性优先恢复。
- 打印恢复前快照路径与“重启平台”提示。

### 3.3 手动回滚

如果恢复中途失败或恢复后发现需要退回恢复前状态，可按 `pre-restore` 快照手动回滚：

```bash
# 先确保平台已停止（脚本部署；systemd 部署用 sudo systemctl stop hisplatform.service
# 及 sudo systemctl stop hisplatform-worker.service（如使用））
bash scripts/stop.sh

# 假设 PRE 是恢复时输出的快照/回滚目录
PRE=var/backups/pre-restore-<UTC时间戳>
rm -f var/hsi.db var/hsi.db-wal var/hsi.db-shm
cp -a "$PRE/hsi.db" var/hsi.db
[ -f "$PRE/hsi.db-wal" ] && cp -a "$PRE/hsi.db-wal" var/hsi.db-wal
[ -f "$PRE/hsi.db-shm" ] && cp -a "$PRE/hsi.db-shm" var/hsi.db-shm

# 本地对象存储：本地 pre-restore 快照是原始文件（启用对象存储加密时是 HISENC1 密文），
# 直接整体复制回去即可；不要对原始密文快照运行 restore_objects.py（会被当作明文再次加密）
rm -rf var/objects && cp -a "$PRE/objects" var/objects

# 重启并巡检（使用独立 Worker 时随后再启动 Worker）
bash scripts/start.sh
python scripts/check_consistency.py
```

注意：本地 `pre-restore` 快照是 `var/objects` 的原始文件副本（默认加密时为密文），回滚需原样复制回 `var/objects` 并保持同一 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key`；若未启用加密，原样复制同样是正确做法。MinIO 后端的 `<pre>/objects` 是 `backup_objects.py` 生成的解密明文副本，可用 `restore_objects.py "$PRE/objects" --force` 恢复（启用加密时按当前密钥重新加密）；脚本自动回滚 MinIO 失败或手工回滚后，可能残留恢复期间新写入的孤儿对象，可用 `python scripts/check_consistency.py --json` 检查并人工确认处理。

### 3.4 重启平台

```bash
# 脚本部署：
bash scripts/start.sh
# systemd 部署：
# sudo systemctl start hisplatform.service
# 使用独立 Worker 时，确认 API 健康后再启动 Worker：
# sudo systemctl start hisplatform-worker.service
```

恢复后建议执行一次一致性巡检（见下一节）。systemd 部署时还要确认 `/api/health` 与 `/api/health/ready`（或 `/readyz`）正常并查看 `journalctl -u hisplatform.service`（以及使用 Worker 时的 `journalctl -u hisplatform-worker.service`）。启动 API 时 `init_db()` 会自动执行到当前迁移 head `0005`（47 张 ORM 业务表；SQLite 含 `alembic_version` 共 48 张表）。建议同时检查两类密钥：`HISPLATFORM_AGENT_SECRET_KEY`/`var/agent-llm.key` 与 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key` 是否与备份前一致，以及备份目录外是否保存了它们的离线副本；恢复后抽查一个文件/对象的 `/api/files/{id}` 下载确认可读取解密。

## 4. 本地对象存储与 MinIO 说明

- **`HISPLATFORM_STORAGE_BACKEND=local`**：对象位于 `HISPLATFORM_LOCAL_OBJECTS_DIR`（默认 `var/objects`）。未启用对象存储加密时，备份直接读取该目录下的明文文件，恢复时写入暂存目录并校验后原子切换；默认 `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` 时，底层文件是 `HISENC1` 密文，备份/恢复/文件接口通过 `EncryptedObjectStore` 透明解密/重新加密（`backup_objects.py` 下载解密明文，`restore_objects.py` 用当前密钥重新加密写入；巡检通过同一存储包装做存在性/列举检查，不读取对象内容）。恢复前的 `pre-restore` 对象快照和恢复暂存目录默认与 `var/objects` 同属 `var/`，使用硬链接时要求 `HISPLATFORM_PRE_RESTORE_DIR` 与 `var/objects` 位于同一文件系统；硬链接失败会自动回退完整复制。注意本地 `pre-restore` 快照是原始文件（默认加密时为密文），手工回滚应原样复制回 `var/objects`，不要用 `restore_objects.py` 二次加密。
- **`HISPLATFORM_STORAGE_BACKEND=minio`**：对象位于 MinIO bucket（默认 `hsi-platform`，由 `.env` 配置）。备份前请确保 MinIO 正在运行；脚本按 bucket 内实际对象键下载（启用加密时为解密后的明文），恢复时按相同键上传（启用加密时由 `EncryptedObjectStore` 加密）。MinIO 不可用且平台回退 `local-fallback`（或 `health().ready == false`）时，备份/恢复脚本会中止。恢复前 MinIO 对象快照失败会中止恢复；恢复失败时用快照尽力回滚 MinIO 对象并回滚数据库，可能残留少量期间新写入的孤儿对象（见 3.2/3.3）。
- 恢复不会修改 `.env` 或 MinIO 连接配置；如果备份来自另一套存储后端（例如备份时是本地存储，恢复目标是 MinIO），对象会按当前配置上传到当前后端（并按当前加密配置加密），manifest 中的后端字段仅作记录。
- 恢复数据库不会恢复加密密钥：请确保恢复环境中的 `HISPLATFORM_AGENT_SECRET_KEY` 与备份前一致，或已把备份前的 `var/agent-llm.key` 恢复到 `var/`（权限 `600`，属主为服务用户）；否则个人 API Key/MFA 密文无法解密（个人 API 提示重新保存 Key，MFA 可用恢复码/管理员重置）。对象存储加密密钥 `HISPLATFORM_STORAGE_ENCRYPTION_KEY`/`var/storage-encryption.key` 同样需保持一致才能读取已有 `HISENC1` 密文；如果密钥不匹配/丢失，读取已有加密对象会抛 `StorageDecryptError`，历史明文对象仍可读取。`restore.sh` 只恢复 `hsi.db` 与对象存储，不会修改/覆盖 key 文件。
- 备份归档中的对象是明文（因为读取经过 `EncryptedObjectStore` 解密），请自行保护备份存储；不要把备份放到公开目录或未加密的可疑共享盘。
- 不要手工把 `.env`、数据库连接串、MinIO 密钥、`HISPLATFORM_AGENT_SECRET_KEY`、`var/agent-llm.key`、`HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key` 等复制进备份目录或提交到 Git。

## 5. 一致性巡检与安全修复

### 5.1 巡检命令

```bash
python scripts/check_consistency.py
python scripts/check_consistency.py --json
```

巡检不修改数据。对象存储错误会被明确分类：`exists()` 只在对象确实不存在（本地 `FileNotFoundError`，MinIO 404/NoSuchKey）时返回 `False`；网络/权限/超时/回退等异常会向上抛出并由巡检记录，不会当成“对象缺失”。巡检只检查对象存在性/列举与数据库引用，不读取对象内容；若对象存储加密密钥不匹配导致无法解密，通常会在文件读取/备份恢复时表现为 `StorageDecryptError`，需先确认 `HISPLATFORM_STORAGE_ENCRYPTION_KEY` 或 `var/storage-encryption.key`。检查内容：

1. **缺失对象**：遍历 `files` 表中的 `FileRecord`，调用对象存储 `exists()` 检查对象是否存在，统计 `file_record_count`、`missing_object_count`，样本最多 100 条（`id/object_key/filename/size`，并给出 total）。若 `exists()` 抛出异常，该记录不计入缺失，而是记录到 `object_store_error` / `object_store_errors`。
2. **孤儿对象**：通过 `ObjectStore.list_keys()` 列举对象（本地后端递归遍历对象目录，排除符号链接文件和 `.tmp`/`.part` 残留；MinIO 使用 `list_objects_v2` 分页），与 `FileRecord.object_key` 比较，输出 `orphan_object_count` 与最多 100 条样本。
3. **未被引用的 FileRecord**：检查 `Artifact`、`Checkpoint`、`DatasetFile`、`Paper`、`Split` 的 `file_id` 引用；没有引用的记录输出计数和样本（与 `services/files.py` 的 `cleanup_orphan_files` 引用表保持一致）。
4. **不受管理的表**：列出 SQLite 中不属于 `Base.metadata.tables` 的表（排除 `sqlite_sequence`、`alembic_version`），例如旧版本遗留的 `agent_sessions`、`agent_messages` 空表。

结果字段包括 `ok`、`object_store_error`、`objects_listing_available`、`summary` 计数以及各明细结构，可直接用于 `json.dumps(..., ensure_ascii=False, default=str)`。以下情况 `ok` 为 `false`：

- 有缺失对象、未引用 FileRecord 或不受管理的表；
- 任意 `exists()` 调用异常（`object_store_error` 非空，且 `objects_listing_available=false`）；
- `list_keys()` 未实现/不可用/异常（`objects_listing_available=false`，`orphan_objects.error` 记录原因）。

若配置 `HISPLATFORM_STORAGE_BACKEND=minio` 且对象存储健康检查显示 `backend == "local-fallback"`、非 `minio` 或 `ready == false`，脚本直接打印错误并以退出码 `2` 中止，避免在错误后端上巡检/修复（与 `backup_objects.py` / `restore_objects.py` 一致）。

退出码（稳定约定）：

- `0`：没有缺失对象、未引用 FileRecord、不受管理的表，对象存储可正常查询/列举；孤儿对象单独作为警告存在时仍可为 `0`。
- `1`：发现上述任一问题（未带 `--fix` 时）；带 `--fix` 时表示修复后仍有遗留问题；对象列表不可用也会返回非 0。
- `2`：参数、环境或数据库访问错误（包括 MinIO 回退拒绝继续，或修复因对象存储错误被拒绝）。

### 5.2 `--fix` 的使用与风险

```bash
python scripts/check_consistency.py --fix
```

`--fix` 只执行一种保守修复：

- 仅删除 **未被任何引用表引用，且对应对象确实缺失** 的 `FileRecord` 行。
- `repair_missing_unreferenced` 在扫描或删除前重新检查时遇到任何对象存储异常（回退/瞬时错误/权限问题）会返回 `refused=true` 并拒绝删除；不会把异常当成对象缺失。
- CLI 先执行一次 dry-run 得到候选 id，打印将删除的 id 列表；实际删除只允许删除 **dry-run 候选 id 与当前再次检查仍明确缺失的 id 的交集**，并在逐条删除前重新调用 `exists()` 确认对象仍明确不存在（若对象重新出现则跳过；若再次异常则拒绝整次修复），然后提交并重新输出巡检结果。
- **绝不自动删除任何对象文件**；被引用的记录即使对象缺失也不会删除，仍会出现在巡检报告中。
- **不会自动删除孤儿对象、不会删除不受管理的表**（旧表请人工确认后处理）。
- 未被引用但对象仍然存在的记录不会自动删除，避免误删可能仍可复用的对象记录。
- 删除 `FileRecord` 行是数据库写入操作，执行前建议先做一次完整备份（`bash scripts/backup.sh`）。如果是在生产库上操作，建议先停止 API 或确认没有并发上传/删除写入。

`--json --fix` 会输出包含 `before`（修复前报告）、`dry_run`（含 `refused`/`candidate_ids`）、`repair`（实际删除结果或 `refused`）与 `after`（修复后报告）的 JSON 对象。

## 6. 日志轮转与服务器定时任务

- 使用 `deploy/install-systemd.sh` 部署时，会安装 `/etc/logrotate.d/hisplatform`（模板 `deploy/logrotate/hisplatform.in`），轮转 `<仓库根>/var/logs/*.log`（包括独立 Worker 的 `worker.log`）：`size 20M`、`rotate 14`、`compress`、`delaycompress`、`copytruncate`、`missingok`、`notifempty`，并带 `su @USER@ @GROUP@`。
- `copytruncate` 复制并截断原日志文件，不会新建文件（没有 `create` 指令），轮转副本沿用原文件权限；如需更严格权限，请先收紧 `var/logs/*.log` 权限或调整服务 umask。
- 模板中的 `su <user> <group>` 用于以 root 身份运行的 logrotate 切换到应用用户读取/轮转日志；如果你的 wrapper 不支持 `su`，删除该行并保持由 root 运行 logrotate。systemd API/Worker/备份 unit 已设置 `UMask=0077`，安装脚本会把 `.env`、`var/` 状态目录、日志、备份、数据库与密钥文件权限收紧为 `600`/`700`，`copytruncate` 轮转副本沿用收紧后的模式。
- 发行版一般由 `logrotate.timer` 或 cron 每日执行 `/etc/logrotate.d/*`；手动检查配置（调试模式不修改文件）可运行：

```bash
sudo logrotate -d /etc/logrotate.d/hisplatform
# 确认无异常后需要立即强制轮转时：
sudo logrotate -f /etc/logrotate.d/hisplatform
```

- 日志轮转与备份定时任务互不依赖：备份保留由 `scripts/backup.sh --keep N` 或 systemd timer 管理；`pre-restore-*` 目录不会被自动清理；日志由 logrotate 管理。使用 systemd 部署时，不要再为同一个备份任务同时配置 cron；完整服务器部署说明见 [`docs/deployment.md`](deployment.md)。
