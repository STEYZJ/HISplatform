#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

usage() {
  cat <<'EOF'
用法: bash scripts/backup.sh [--dest DIR] [--keep N]

备份 SQLite 数据库与对象存储中的全部对象。
  --dest DIR   备份目标目录（默认 <HISPLATFORM_BACKUP_BASE 或 var/backups>/<UTC时间戳>/，
               相对路径相对于仓库根目录）
  --keep N     备份成功后保留最近 N 份时间戳备份（默认读取 HISPLATFORM_BACKUP_KEEP，
               未设置时为 0 即不清理；N<=0 禁用清理）。仅清理严格匹配
               YYYYMMDDTHHMMSSZ 的目录，跳过 pre-restore-* 等非时间戳目录和当前目标。
               仅在未显式指定 --dest，或 --dest 目录名本身是 UTC 时间戳时生效。

环境变量：
  HISPLATFORM_BACKUP_BASE  备份基准目录（默认 var/backups；.env 同名项也可，进程环境变量优先）
  HISPLATFORM_BACKUP_KEEP  默认保留份数（--keep 优先）

说明：
  - 从 .env 读取 HISPLATFORM_DATABASE_URL / HISPLATFORM_STORAGE_BACKEND /
    HISPLATFORM_LOCAL_OBJECTS_DIR / HISPLATFORM_BACKUP_BASE / HISPLATFORM_BACKUP_KEEP；
    同名环境变量优先于 .env。
  - 备份内容为 hsi.db、objects/、objects_index.json 和 manifest.json；
    不会复制 .env 或凭据。
  - SQLite 优先使用 sqlite3 CLI 的 .backup，不可用时回退到 Python sqlite3
    backup API，并执行 PRAGMA integrity_check。
  - 对象备份是增量的：目标 objects/ 中大小相同的文件会按源/索引 sha256 校验，
    内容不一致时重新下载；同时写出逐对象 key/size/sha256 索引。
  - 拒绝危险目标：备份目录不能是数据库所在目录、不能包含数据库或对象目录、
    不能位于对象存储目录内，也不能让 hsi.db 覆盖当前库或其 -wal/-shm。
  - 脚本使用 umask 077，创建的备份目录/文件权限收紧为 700/600。
EOF
}

START_TS="$(date +%s)"
UTC_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

DEST=""
DEST_EXPLICIT=0
CLI_KEEP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dest)
      if [ $# -lt 2 ]; then
        echo "错误：--dest 需要目录参数" >&2
        exit 2
      fi
      DEST="$2"
      DEST_EXPLICIT=1
      shift 2
      ;;
    --dest=*)
      DEST="${1#--dest=}"
      DEST_EXPLICIT=1
      shift
      ;;
    --keep)
      if [ $# -lt 2 ]; then
        echo "错误：--keep 需要整数参数" >&2
        exit 2
      fi
      CLI_KEEP="$2"
      shift 2
      ;;
    --keep=*)
      CLI_KEEP="${1#--keep=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "错误：未知参数 $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# Load only plain KEY=VALUE entries we need; environment variables win over .env.
ENV_DATABASE_URL=""
ENV_STORAGE_BACKEND=""
ENV_LOCAL_OBJECTS_DIR=""
ENV_BACKUP_BASE=""
ENV_BACKUP_KEEP=""
if [ -f "$ROOT/.env" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      ''|'#'*) continue ;;
    esac
    case "$line" in
      *=*) ;;
      *) continue ;;
    esac
    key="${line%%=*}"
    val="${line#*=}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    case "$key" in
      HISPLATFORM_DATABASE_URL) ENV_DATABASE_URL="$val" ;;
      HISPLATFORM_STORAGE_BACKEND) ENV_STORAGE_BACKEND="$val" ;;
      HISPLATFORM_LOCAL_OBJECTS_DIR) ENV_LOCAL_OBJECTS_DIR="$val" ;;
      HISPLATFORM_BACKUP_BASE) ENV_BACKUP_BASE="$val" ;;
      HISPLATFORM_BACKUP_KEEP) ENV_BACKUP_KEEP="$val" ;;
    esac
  done < "$ROOT/.env"
fi

BACKUP_BASE="${HISPLATFORM_BACKUP_BASE:-${ENV_BACKUP_BASE:-var/backups}}"
if [ -z "$BACKUP_BASE" ]; then
  BACKUP_BASE="var/backups"
fi
KEEP="${CLI_KEEP:-${HISPLATFORM_BACKUP_KEEP:-${ENV_BACKUP_KEEP:-0}}}"
if ! [[ "$KEEP" =~ ^-?[0-9]+$ ]]; then
  echo "错误：--keep / HISPLATFORM_BACKUP_KEEP 必须是整数：$KEEP" >&2
  exit 2
fi
if [ -z "$DEST" ]; then
  DEST="${BACKUP_BASE%/}/$UTC_STAMP"
fi

DATABASE_URL="${HISPLATFORM_DATABASE_URL:-${ENV_DATABASE_URL:-sqlite:///var/hsi.db}}"
STORAGE_BACKEND="${HISPLATFORM_STORAGE_BACKEND:-${ENV_STORAGE_BACKEND:-local}}"
LOCAL_OBJECTS_DIR="${HISPLATFORM_LOCAL_OBJECTS_DIR:-${ENV_LOCAL_OBJECTS_DIR:-var/objects}}"

# Activate the project conda environment when available.
if [ -f "$HOME/miniconda3/etc/profile.d/conda.sh" ]; then
  set +u
  # shellcheck disable=SC1091
  source "$HOME/miniconda3/etc/profile.d/conda.sh"
  conda activate hsi-platform >/dev/null 2>&1 || true
  set -u
fi
if command -v python >/dev/null 2>&1; then
  PYTHON="python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="python3"
else
  echo "错误：未找到 python，请先激活 hsi-platform 环境。" >&2
  exit 2
fi

case "$DATABASE_URL" in
  sqlite:///*)
    DB_PATH="${DATABASE_URL#sqlite:///}"
    ;;
  *)
    echo "错误：备份脚本仅支持 SQLite 数据库，当前为：$DATABASE_URL" >&2
    exit 2
    ;;
esac
case "$DB_PATH" in
  /*) ;;
  *) DB_PATH="$ROOT/$DB_PATH" ;;
esac
case "$LOCAL_OBJECTS_DIR" in
  /*) ;;
  *) LOCAL_OBJECTS_DIR="$ROOT/$LOCAL_OBJECTS_DIR" ;;
esac

resolve_path() {
  "$PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"
}

DB_PATH="$(resolve_path "$DB_PATH")"
BASE_DIR="$(resolve_path "$BACKUP_BASE")"
DEST="$(resolve_path "$DEST")"
LOCAL_OBJECTS_DIR="$(resolve_path "$LOCAL_OBJECTS_DIR")"

# Retention applies only to the default backup base or an explicitly supplied
# --dest whose basename is exactly a UTC timestamp directory.
RETENTION_DIR=""
if [ "$KEEP" -gt 0 ]; then
  if [ "$DEST_EXPLICIT" = "0" ]; then
    RETENTION_DIR="$BASE_DIR"
  else
    DEST_NAME="$(basename "$DEST")"
    DEST_PARENT="$(resolve_path "$(dirname "$DEST")")"
    # 显式 --dest 只有位于配置的备份基准目录内且目录名为 UTC 时间戳时才允许清理，
    # 避免在共享目录中误删其他时间戳命名的目录。
    if [[ "$DEST_NAME" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] && [ "$DEST_PARENT" = "$BASE_DIR" ]; then
      RETENTION_DIR="$BASE_DIR"
    fi
  fi
fi

if [ ! -f "$DB_PATH" ]; then
  echo "错误：数据库文件不存在：$DB_PATH" >&2
  exit 2
fi

# Refuse dangerous destinations before creating or deleting anything.
if ! "$PYTHON" - "$DB_PATH" "$DEST" "$LOCAL_OBJECTS_DIR" <<'PY'
import os
import sys

db = os.path.realpath(sys.argv[1])
dest = os.path.realpath(sys.argv[2])
objects = os.path.realpath(sys.argv[3])
db_dir = os.path.dirname(db)
dest_db = os.path.realpath(os.path.join(dest, "hsi.db"))
errors: list[str] = []


def within(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:
        return False


protected_db = {db, db + "-wal", db + "-shm"}
if dest_db in protected_db:
    errors.append(f"备份目标 hsi.db 会覆盖当前数据库或其 WAL/SHM：{dest_db}")
if dest == db or dest == db_dir:
    errors.append(f"禁止使用数据库所在目录作为备份目录：{dest}")
if within(db, dest):
    errors.append(f"备份目录包含当前数据库文件：{dest}")
if within(dest, objects):
    errors.append(f"备份目录位于对象存储目录内或等于对象存储目录：{dest}")
if within(objects, dest):
    errors.append(f"备份目录包含对象存储目录（会导致自我覆盖）：{dest}")

if errors:
    for message in errors:
        print(f"错误：{message}", file=sys.stderr)
    sys.exit(1)
PY
then
  exit 2
fi

mkdir -p "$DEST"
chmod 700 "$DEST" 2>/dev/null || true
DEST_DB="$DEST/hsi.db"
TMP_DEST_DB="$DEST/.hsi.db.tmp.$$"

cleanup_tmp_db() {
  rm -f "$TMP_DEST_DB" "$TMP_DEST_DB-wal" "$TMP_DEST_DB-shm"
}
trap cleanup_tmp_db EXIT
cleanup_tmp_db

verify_db() {
  "$PYTHON" - "$1" <<'PY'
import sqlite3
import sys

path = sys.argv[1]
con = sqlite3.connect(path)
try:
    row = con.execute("PRAGMA integrity_check").fetchone()
finally:
    con.close()
if not row or row[0] != "ok":
    print(f"SQLite integrity_check 失败: {row}", file=sys.stderr)
    sys.exit(1)
PY
}

echo "[1/3] 备份 SQLite 数据库..."
CREATED=0
if command -v sqlite3 >/dev/null 2>&1; then
  ESCAPED_TMP_DB="${TMP_DEST_DB//\'/\'\'}"
  if printf ".timeout 30000\n.backup '%s'\n" "$ESCAPED_TMP_DB" | sqlite3 "$DB_PATH" >/dev/null 2>&1; then
    CREATED=1
  fi
fi
if [ "$CREATED" = "1" ]; then
  if ! verify_db "$TMP_DEST_DB"; then
    CREATED=0
  fi
fi
if [ "$CREATED" != "1" ]; then
  echo "使用 Python sqlite3 backup API 回退备份..."
  cleanup_tmp_db
  "$PYTHON" - "$DB_PATH" "$TMP_DEST_DB" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=30)
dst = sqlite3.connect(dst_path)
try:
    src.execute("PRAGMA busy_timeout=30000")
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()
PY
  if ! verify_db "$TMP_DEST_DB"; then
    echo "错误：SQLite 备份完整性校验失败" >&2
    cleanup_tmp_db
    exit 1
  fi
fi
rm -f "$DEST_DB-wal" "$DEST_DB-shm"
mv -f "$TMP_DEST_DB" "$DEST_DB"
rm -f "$TMP_DEST_DB-wal" "$TMP_DEST_DB-shm"
chmod 600 "$DEST_DB" 2>/dev/null || true

echo "[2/3] 备份对象存储..."
OBJECTS_DIR="$DEST/objects"
OBJECTS_INDEX="$DEST/objects_index.json"
mkdir -p "$OBJECTS_DIR"
chmod 700 "$OBJECTS_DIR" 2>/dev/null || true
OBJ_JSON=""
if ! OBJ_JSON="$("$PYTHON" "$ROOT/scripts/backup_objects.py" --dest "$OBJECTS_DIR" --index "$OBJECTS_INDEX")"; then
  echo "错误：对象备份失败，已中止生成 manifest.json。" >&2
  exit 1
fi

echo "[3/3] 生成 manifest.json..."
OBJECT_SUMMARY="$OBJ_JSON" \
BACKUP_DEST="$DEST" \
DEST_DB_PATH="$DEST_DB" \
OBJECTS_INDEX_PATH="$OBJECTS_INDEX" \
STORAGE_BACKEND="$STORAGE_BACKEND" \
"$PYTHON" - <<'PY'
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

obj_summary = json.loads(os.environ.get("OBJECT_SUMMARY") or "{}")
db_path = Path(os.environ["DEST_DB_PATH"])
dest = Path(os.environ["BACKUP_DEST"])
index_path = Path(os.environ["OBJECTS_INDEX_PATH"])


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


if not index_path.is_file():
    raise SystemExit("错误：对象备份索引不存在，无法生成 manifest.json")
try:
    index_relative = index_path.resolve().relative_to(dest.resolve()).as_posix()
except ValueError:
    index_relative = index_path.name

# 交叉校验：备份数据库 files 表中引用的对象键必须全部出现在对象备份索引中，
# 避免备份期间对象被删除/缺失时仍生成“成功”备份。
try:
    index_payload = json.loads(index_path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError) as exc:
    raise SystemExit(f"错误：无法读取对象备份索引：{exc}")
index_objects = index_payload.get("objects")
if isinstance(index_objects, dict):
    backup_keys = {str(key) for key in index_objects.keys()}
elif isinstance(index_objects, list):
    backup_keys = {str(item.get("key")) for item in index_objects if isinstance(item, dict) and item.get("key")}
else:
    backup_keys = set()
import sqlite3 as _sqlite3
_con = _sqlite3.connect(str(db_path))
try:
    _tables = {row[0] for row in _con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "files" in _tables:
        _referenced = {
            str(row[0])
            for row in _con.execute("SELECT object_key FROM files").fetchall()
            if row and row[0]
        }
        _missing = sorted(_referenced - backup_keys)
        if _missing:
            print(
                f"错误：数据库引用的 {len(_missing)} 个对象未出现在对象备份中：{_missing[:5]}",
                file=__import__("sys").stderr,
            )
            raise SystemExit(1)
finally:
    _con.close()

backend = obj_summary.get("backend") or os.environ.get("STORAGE_BACKEND") or "unknown"
manifest = {
    "schema": 1,
    "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    "storage_backend": backend,
    "database": {
        "file": "hsi.db",
        "size_bytes": db_path.stat().st_size,
        "sha256": file_sha256(db_path),
        "integrity_check": "ok",
    },
    "objects": {
        "dir": "objects",
        "backend": backend,
        "count": int(obj_summary.get("object_count", 0)),
        "bytes": int(obj_summary.get("bytes", 0)),
        "downloaded": int(obj_summary.get("downloaded", 0)),
        "skipped": int(obj_summary.get("skipped", 0)),
        "index": index_relative,
        "index_sha256": file_sha256(index_path),
    },
}
tmp = dest / "manifest.json.tmp"
tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
try:
    os.chmod(tmp, 0o600)
except OSError:
    pass
tmp.replace(dest / "manifest.json")
try:
    os.chmod(dest / "manifest.json", 0o600)
except OSError:
    pass
print(
    f"数据库: hsi.db ({manifest['database']['size_bytes']} 字节, "
    f"sha256={manifest['database']['sha256'][:16]}...)"
)
print(
    f"对象: {manifest['objects']['count']} 个, {manifest['objects']['bytes']} 字节, "
    f"后端={backend}"
)
PY

chmod 700 "$DEST" 2>/dev/null || true
chmod 600 "$DEST/manifest.json" 2>/dev/null || true
chmod 600 "$OBJECTS_INDEX" 2>/dev/null || true

if [ "$KEEP" -gt 0 ]; then
  if [ -n "$RETENTION_DIR" ]; then
    echo "[清理] 保留最近 $KEEP 份时间戳备份（目录：$RETENTION_DIR）..."
    if ! "$PYTHON" - "$RETENTION_DIR" "$DEST" "$KEEP" "$DB_PATH" "$LOCAL_OBJECTS_DIR" <<'PY'
import os
import re
import shutil
import sys

base = os.path.realpath(sys.argv[1])
current = os.path.realpath(sys.argv[2])
keep = int(sys.argv[3])
protected = [os.path.realpath(path) for path in sys.argv[4:6]]
timestamp_pattern = re.compile(r"^[0-9]{8}T[0-9]{6}Z$")


def within(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:
        return False


if not os.path.isdir(base):
    sys.exit(0)

candidates = []
for entry in os.scandir(base):
    if not timestamp_pattern.fullmatch(entry.name):
        continue
    try:
        if not entry.is_dir(follow_symlinks=False):
            continue
    except OSError:
        continue
    candidates.append(entry.name)
candidates.sort(reverse=True)

failed = False
for index, name in enumerate(candidates):
    path = os.path.realpath(os.path.join(base, name))
    if path == current:
        continue
    if index < keep:
        continue
    if path == base or not within(path, base):
        continue
    if any(within(protected_path, path) for protected_path in protected):
        print(f"警告：跳过可能包含受保护数据的目录：{path}", file=sys.stderr)
        continue
    try:
        shutil.rmtree(path)
        print(f"已删除旧备份：{path}")
    except OSError as exc:
        failed = True
        print(f"警告：删除旧备份失败 {path}: {exc}", file=sys.stderr)
sys.exit(1 if failed else 0)
PY
    then
      echo "警告：旧备份清理失败，已忽略（不影响本次备份）。" >&2
    fi
  else
    echo "提示：显式指定的 --dest 不在 HISPLATFORM_BACKUP_BASE 内或目录名不是 UTC 时间戳，跳过 --keep 清理。"
  fi
fi

ELAPSED=$(( $(date +%s) - START_TS ))
echo "备份完成：$DEST"
echo "耗时：${ELAPSED}s"
echo "恢复命令：bash scripts/restore.sh \"$DEST\""
