#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

usage() {
  cat <<'EOF'
用法: bash scripts/restore.sh <backup_dir> [--yes] [--force]

从备份目录恢复数据库与对象存储。
  <backup_dir>   scripts/backup.sh 生成的备份目录（相对路径相对于仓库根目录）
  --yes          跳过交互确认（不会跳过运行中进程检查）
  --force        恢复对象时强制重写（即使目标大小/校验一致）

安全措施：
  - 若 API 的 pid 文件（HISPLATFORM_API_PID_FILE 可覆盖，默认 var/api.pid）、
    pgrep 匹配的 uvicorn hsi_platform.main:app 或 python -m hsi_platform.worker
    进程、被占用的 Worker 文件锁（默认 var/worker.lock，可用
    HISPLATFORM_WORKER_LOCK 覆盖）、tmux 会话 hsi-run*，或目标数据库中仍有
    queued/starting/running/cancelling 的 run，始终拒绝恢复。
  - 恢复前校验 manifest、数据库 integrity_check 与非空 sha256、对象文件
    数量/总字节与 manifest（及索引）一致。
  - 先把备份库复制到目标同目录临时文件并再次校验，再把当前库及 -wal/-shm
    完整移入 pre-restore 回滚目录，最后原子重命名替换；任一步失败尝试回滚。
  - 先把当前对象快照到 pre-restore 目录；本地对象恢复先在暂存目录完成并校验
    后再原子切换，失败不修改现有对象；MinIO 恢复失败时用快照尽力回滚对象。
  - 脚本使用 umask 077，创建的回滚目录/数据库权限收紧为 700/600。
EOF
}

BACKUP_DIR=""
ASSUME_YES=0
FORCE_OBJECTS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    --force)
      FORCE_OBJECTS=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "错误：未知参数 $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [ -n "$BACKUP_DIR" ]; then
        echo "错误：只能指定一个备份目录" >&2
        exit 2
      fi
      BACKUP_DIR="$1"
      shift
      ;;
  esac
done

if [ -z "$BACKUP_DIR" ]; then
  usage >&2
  exit 2
fi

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

resolve_path() {
  "$PYTHON" -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"
}

# Refuse to restore while the API process is alive, even with --yes.
# HISPLATFORM_API_PID_FILE is an optional test/ops override; default is var/api.pid.
PID_FILE="${HISPLATFORM_API_PID_FILE:-$ROOT/var/api.pid}"
if [ -f "$PID_FILE" ]; then
  API_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$API_PID" ] && kill -0 "$API_PID" 2>/dev/null; then
    echo "错误：检测到平台 API 正在运行（pid $API_PID）。" >&2
    echo "请先执行：bash scripts/stop.sh 后再恢复。" >&2
    exit 1
  fi
fi

# Detect running API/Worker processes even if pid files are stale/missing.
if command -v pgrep >/dev/null 2>&1; then
  PGREP_OUT="$(pgrep -f 'uvicorn hsi_platform.main:app|hsi_platform[.]worker' 2>/dev/null || true)"
  RUNNING_API_PID=""
  if [ -n "$PGREP_OUT" ]; then
    while IFS= read -r candidate; do
      [ -n "$candidate" ] || continue
      case "$candidate" in
        *[!0-9]*) continue ;;
      esac
      if [ "$candidate" = "$$" ] || [ "$candidate" = "${PPID:-}" ]; then
        continue
      fi
      RUNNING_API_PID="$candidate"
      break
    done <<< "$PGREP_OUT"
  fi
  if [ -n "$RUNNING_API_PID" ]; then
    echo "错误：检测到平台 API 或 Worker 进程正在运行（worker pgrep pid $RUNNING_API_PID）。" >&2
    echo "请先执行：bash scripts/stop.sh 并停止 hisplatform-worker.service 后再恢复。" >&2
    exit 1
  fi
fi

# Refuse if the Worker file lock (fcntl.flock) is currently held.
WORKER_ROOT="${HISPLATFORM_ROOT_DIR:-$ROOT}"
WORKER_LOCK="${HISPLATFORM_WORKER_LOCK:-$WORKER_ROOT/var/worker.lock}"
if [ -f "$WORKER_LOCK" ]; then
  if ! "$PYTHON" - "$WORKER_LOCK" <<'PY'
import fcntl
import sys

path = sys.argv[1]
try:
    with open(path, "r+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit(1)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
except FileNotFoundError:
    pass
except OSError:
    # 无权限打开锁文件时保守拒绝恢复。
    sys.exit(1)
PY
  then
    echo "错误：检测到后台 Worker 持有文件锁：$WORKER_LOCK。" >&2
    echo "请先停止 hisplatform-worker.service 或 python -m hsi_platform.worker 后再恢复。" >&2
    exit 1
  fi
fi
WORKER_PID_FILE="${HISPLATFORM_WORKER_PID_FILE:-$WORKER_ROOT/var/worker.pid}"
if [ -f "$WORKER_PID_FILE" ]; then
  WORKER_PID="$(cat "$WORKER_PID_FILE" 2>/dev/null || true)"
  if [ -n "$WORKER_PID" ] && kill -0 "$WORKER_PID" 2>/dev/null; then
    echo "错误：检测到后台 Worker 正在运行（pid $WORKER_PID）。" >&2
    echo "请先停止 hisplatform-worker.service 或 python -m hsi_platform.worker 后再恢复。" >&2
    exit 1
  fi
fi

# Refuse while any tmux run session exists.
if command -v tmux >/dev/null 2>&1; then
  TMUX_SESSIONS="$(tmux list-sessions -F '#{session_name}' 2>/dev/null || true)"
  if [ -z "$TMUX_SESSIONS" ]; then
    TMUX_SESSIONS="$(tmux list-sessions 2>/dev/null || true)"
  fi
  if [ -n "$TMUX_SESSIONS" ]; then
    while IFS= read -r session_line; do
      [ -n "$session_line" ] || continue
      session_name="${session_line%%:*}"
      session_name="${session_name#"${session_name%%[![:space:]]*}"}"
      session_name="${session_name%"${session_name##*[![:space:]]}"}"
      case "$session_name" in
        hsi-run*)
          echo "错误：检测到运行中的 tmux 会话：$session_name。" >&2
          echo "请等待实验结束或先执行 bash scripts/stop.sh 后再恢复。" >&2
          exit 1
          ;;
      esac
    done <<< "$TMUX_SESSIONS"
  fi
fi

if [ ! -d "$BACKUP_DIR" ]; then
  echo "错误：备份目录不存在：$BACKUP_DIR" >&2
  exit 2
fi
if [ ! -f "$BACKUP_DIR/manifest.json" ]; then
  echo "错误：备份目录缺少 manifest.json：$BACKUP_DIR" >&2
  exit 2
fi
BACKUP_DB="$BACKUP_DIR/hsi.db"
if [ ! -f "$BACKUP_DB" ]; then
  echo "错误：备份目录缺少 hsi.db：$BACKUP_DIR" >&2
  exit 2
fi

# Validate manifest, DB integrity/sha256, and object count/bytes before any
# modification. Prints: DB_SHA256, OBJ_COUNT, OBJ_BYTES on three lines.
if ! VALIDATION="$("$PYTHON" - "$BACKUP_DIR" "$BACKUP_DB" <<'PY'
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

backup_dir = Path(sys.argv[1])
manifest_path = backup_dir / "manifest.json"
db_path = Path(sys.argv[2])


def fail(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


try:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
except Exception as exc:
    fail(f"manifest.json 无法解析：{exc}")
if not isinstance(manifest, dict):
    fail("manifest.json 格式无效")

database = manifest.get("database")
if not isinstance(database, dict):
    fail("manifest.json 缺少 database 字段")
expected_sha = str(database.get("sha256") or "").strip().lower()
if not expected_sha:
    fail("manifest.json 缺少非空的 database.sha256")

try:
    con = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = con.execute("PRAGMA integrity_check").fetchone()
    finally:
        con.close()
except Exception as exc:
    fail(f"无法校验备份数据库：{exc}")
if not row or row[0] != "ok":
    fail(f"备份数据库 integrity_check 失败：{row}")

db_size = db_path.stat().st_size
if database.get("size_bytes") is not None:
    try:
        expected_db_size = int(database["size_bytes"])
    except (TypeError, ValueError):
        fail("manifest.json 的 database.size_bytes 无效")
    if expected_db_size != db_size:
        fail(f"备份 hsi.db 大小与 manifest 不一致（{db_size} != {expected_db_size}）")
actual_sha = sha256_file(db_path)
if actual_sha != expected_sha:
    fail("备份 hsi.db 的 sha256 与 manifest.json 不一致")

objects_meta = manifest.get("objects")
if not isinstance(objects_meta, dict):
    fail("manifest.json 缺少 objects 字段")
if "count" not in objects_meta or "bytes" not in objects_meta:
    fail("manifest.json 缺少 objects.count 或 objects.bytes")


def non_negative_int(value, name: str) -> int:
    if value is None or isinstance(value, bool):
        fail(f"manifest.json 的 {name} 无效")
    try:
        number = int(value)
    except (TypeError, ValueError):
        fail(f"manifest.json 的 {name} 无效")
    if number < 0:
        fail(f"manifest.json 的 {name} 不能为负数")
    return number


expected_count = non_negative_int(objects_meta.get("count"), "objects.count")
expected_bytes = non_negative_int(objects_meta.get("bytes"), "objects.bytes")
if objects_meta.get("dir") not in (None, "", "objects"):
    fail("manifest.json 的 objects.dir 无效")

objects_dir = backup_dir / "objects"
actual_count = 0
actual_bytes = 0
actual_files: dict[str, int] = {}
if objects_dir.is_dir():
    for dirpath, dirnames, filenames in os.walk(objects_dir, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not (base / name).is_symlink()
        )
        for name in sorted(filenames):
            path = base / name
            try:
                info = path.lstat()
            except OSError as exc:
                fail(f"无法读取备份对象 {path}：{exc}")
            if stat.S_ISLNK(info.st_mode):
                fail(f"备份 objects 目录中出现符号链接：{path}")
            if not stat.S_ISREG(info.st_mode):
                continue
            actual_count += 1
            actual_bytes += info.st_size
            actual_files[path.relative_to(objects_dir).as_posix()] = info.st_size
elif expected_count != 0 or expected_bytes != 0:
    fail(f"manifest 记录了 {expected_count} 个对象，但缺少 {objects_dir} 目录")

if actual_count != expected_count:
    fail(
        f"备份 objects 实际文件数量与 manifest 不一致（实际 {actual_count}，"
        f"期望 {expected_count}）"
    )
if actual_bytes != expected_bytes:
    fail(
        f"备份 objects 实际总字节与 manifest 不一致（实际 {actual_bytes}，"
        f"期望 {expected_bytes}）"
    )

index_rel = objects_meta.get("index") or objects_meta.get("index_file")
index_sha = str(objects_meta.get("index_sha256") or "").strip().lower()
if index_rel:
    if not isinstance(index_rel, str) or os.path.isabs(index_rel):
        fail("manifest.json 的 objects.index 路径无效")
    index_path = (backup_dir / index_rel).resolve()
    try:
        index_path.relative_to(backup_dir.resolve())
    except ValueError:
        fail("manifest.json 的 objects.index 路径越界")
    if not index_path.is_file():
        fail(f"manifest 引用的对象索引不存在：{index_rel}")
    if index_sha and sha256_file(index_path) != index_sha:
        fail("对象索引 objects_index.json 的 sha256 与 manifest 不一致")
    try:
        index_payload = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception as exc:
        fail(f"对象索引无法解析：{exc}")
    raw_entries = index_payload.get("objects") if isinstance(index_payload, dict) else None
    if isinstance(raw_entries, list):
        entries = {
            str(item.get("key")): item
            for item in raw_entries
            if isinstance(item, dict) and item.get("key")
        }
    elif isinstance(raw_entries, dict):
        entries = {
            str(key): value
            for key, value in raw_entries.items()
            if isinstance(value, dict)
        }
    else:
        entries = {}
    if len(entries) != expected_count:
        fail(
            f"对象索引条目数与 manifest 不一致（索引 {len(entries)}，"
            f"期望 {expected_count}）"
        )
    index_bytes = 0
    for key, entry in entries.items():
        if not str(entry.get("sha256") or "").strip():
            fail(f"对象索引缺少 sha256：{key}")
        try:
            entry_size = int(entry.get("size"))
        except (TypeError, ValueError):
            fail(f"对象索引 size 无效：{key}")
        if entry_size < 0:
            fail(f"对象索引 size 无效：{key}")
        index_bytes += entry_size
        if key not in actual_files:
            fail(f"对象索引中的 key 在 objects/ 中不存在：{key}")
        if actual_files[key] != entry_size:
            fail(
                f"对象文件大小与索引不一致：{key}（{actual_files[key]} != {entry_size}）"
            )
    if index_bytes != expected_bytes:
        fail(
            f"对象索引总字节与 manifest 不一致（索引 {index_bytes}，"
            f"期望 {expected_bytes}）"
        )
    if set(entries) != set(actual_files):
        fail("对象索引的 key 集合与 objects/ 实际文件不一致")
elif index_sha:
    fail("manifest 记录了 objects.index_sha256 但缺少 objects.index")

print(expected_sha)
print(expected_count)
print(expected_bytes)
PY
)"; then
  exit 1
fi

VALIDATION_LINES=()
mapfile -t VALIDATION_LINES <<< "$VALIDATION"
if [ "${#VALIDATION_LINES[@]}" -lt 3 ]; then
  echo "错误：备份校验输出异常。" >&2
  exit 1
fi
DB_SHA256="${VALIDATION_LINES[0]//$'\r'/}"
OBJ_COUNT="${VALIDATION_LINES[1]//$'\r'/}"
OBJ_BYTES="${VALIDATION_LINES[2]//$'\r'/}"

# Load only plain KEY=VALUE entries we need; environment variables win over .env.
ENV_DATABASE_URL=""
ENV_STORAGE_BACKEND=""
ENV_LOCAL_OBJECTS_DIR=""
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
    esac
  done < "$ROOT/.env"
fi

DATABASE_URL="${HISPLATFORM_DATABASE_URL:-${ENV_DATABASE_URL:-sqlite:///var/hsi.db}}"
STORAGE_BACKEND="${HISPLATFORM_STORAGE_BACKEND:-${ENV_STORAGE_BACKEND:-local}}"
LOCAL_OBJECTS_DIR="${HISPLATFORM_LOCAL_OBJECTS_DIR:-${ENV_LOCAL_OBJECTS_DIR:-var/objects}}"

case "$DATABASE_URL" in
  sqlite:///*)
    DB_PATH="${DATABASE_URL#sqlite:///}"
    ;;
  *)
    echo "错误：恢复脚本仅支持 SQLite 数据库，当前为：$DATABASE_URL" >&2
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
BACKUP_DIR="$(resolve_path "$BACKUP_DIR")"
BACKUP_DB="$BACKUP_DIR/hsi.db"
DB_PATH="$(resolve_path "$DB_PATH")"
LOCAL_OBJECTS_DIR="$(resolve_path "$LOCAL_OBJECTS_DIR")"
BACKEND_LOWER="$(printf '%s' "$STORAGE_BACKEND" | tr '[:upper:]' '[:lower:]')"

# Refuse if the target database still records an active run.
if [ -f "$DB_PATH" ]; then
  ACTIVE_RUNS="$("$PYTHON" - "$DB_PATH" <<'PY'
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

path = sys.argv[1]
count = 0
check_path = path
temp_dir = None
try:
    if os.path.exists(path + "-wal") or os.path.exists(path + "-shm"):
        # Query a private copy so WAL/SHM are not modified before the
        # pre-restore snapshot moves them verbatim.
        temp_dir = tempfile.mkdtemp(prefix="hsi-restore-check-")
        check_path = os.path.join(temp_dir, "hsi.db")
        shutil.copy2(path, check_path)
        for suffix in ("-wal", "-shm"):
            source = path + suffix
            if os.path.exists(source):
                shutil.copy2(source, check_path + suffix)
    uri = Path(check_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        try:
            rows = con.execute(
                "SELECT id FROM runs WHERE status IN ('queued','starting','running','cancelling')"
            ).fetchall()
            count = len(rows)
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                print(f"警告：无法检查活动 run：{exc}", file=sys.stderr)
    finally:
        con.close()
except Exception as exc:
    print(f"警告：无法读取目标数据库检查活动 run：{exc}", file=sys.stderr)
finally:
    if temp_dir is not None:
        shutil.rmtree(temp_dir, ignore_errors=True)
print(count)
PY
)"
  ACTIVE_RUNS="${ACTIVE_RUNS//$'\n'/}"
  ACTIVE_RUNS="${ACTIVE_RUNS//$'\r'/}"
  case "$ACTIVE_RUNS" in
    ''|*[!0-9]*) ACTIVE_RUNS=0 ;;
  esac
  if [ "$ACTIVE_RUNS" -gt 0 ]; then
    echo "错误：目标数据库仍有 $ACTIVE_RUNS 个活动 run（queued/starting/running/cancelling）。" >&2
    echo "请等待运行结束并再次执行 bash scripts/stop.sh 后再恢复。" >&2
    exit 1
  fi
fi

if [ "$ASSUME_YES" != "1" ]; then
  if [ ! -t 0 ]; then
    echo "错误：非交互环境请显式传入 --yes 确认恢复。" >&2
    exit 1
  fi
  printf "确认从 %s 恢复？将覆盖当前数据库与对象存储 [y/N] " "$BACKUP_DIR"
  read -r ANSWER
  case "$ANSWER" in
    y|Y|yes|YES) ;;
    *)
      echo "已取消恢复。"
      exit 1
      ;;
  esac
fi

UTC_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
if [ -n "${HISPLATFORM_PRE_RESTORE_DIR:-}" ]; then
  PRE_DIR="${HISPLATFORM_PRE_RESTORE_DIR}"
else
  PRE_DIR="$ROOT/var/backups/pre-restore-$UTC_STAMP"
  if [ -e "$PRE_DIR" ]; then
    PRE_DIR="$ROOT/var/backups/pre-restore-$UTC_STAMP-$$"
  fi
fi
if ! mkdir -p "$PRE_DIR"; then
  echo "错误：无法创建恢复前回滚目录：$PRE_DIR" >&2
  exit 1
fi
chmod 700 "$PRE_DIR" 2>/dev/null || true
echo "创建恢复前快照/回滚目录：$PRE_DIR"

HAS_BACKUP_OBJECTS=0
if [ -d "$BACKUP_DIR/objects" ]; then
  HAS_BACKUP_OBJECTS=1
elif [ "$OBJ_COUNT" != "0" ] || [ "$OBJ_BYTES" != "0" ]; then
  echo "错误：manifest 记录了对象但缺少 $BACKUP_DIR/objects 目录。" >&2
  exit 2
fi

# Snapshot current objects before touching the database. Object restore
# failures must not leave DB and object store inconsistent, so snapshot
# failures abort before any mutation.
if [ "$HAS_BACKUP_OBJECTS" = "1" ]; then
  if [ "$BACKEND_LOWER" = "local" ]; then
    if [ -d "$LOCAL_OBJECTS_DIR" ]; then
      if ! cp -al "$LOCAL_OBJECTS_DIR" "$PRE_DIR/objects" 2>/dev/null; then
        rm -rf "$PRE_DIR/objects" 2>/dev/null || true
        if ! cp -a "$LOCAL_OBJECTS_DIR" "$PRE_DIR/objects" 2>/dev/null; then
          rm -rf "$PRE_DIR/objects" 2>/dev/null || true
          echo "错误：无法创建当前本地对象快照，已中止恢复（未修改数据库/对象）。" >&2
          exit 1
        fi
      fi
    else
      mkdir -p "$PRE_DIR/objects"
    fi
  elif [ "$BACKEND_LOWER" = "minio" ]; then
    if ! "$PYTHON" "$ROOT/scripts/backup_objects.py" --dest "$PRE_DIR/objects" --quiet >/dev/null; then
      echo "错误：无法创建当前 MinIO 对象快照，已中止恢复（未修改数据库/对象）。" >&2
      exit 1
    fi
  fi
fi

echo "[1/2] 恢复数据库..."
DB_DIR="$(dirname "$DB_PATH")"
if ! mkdir -p "$DB_DIR"; then
  echo "错误：无法创建数据库目录：$DB_DIR" >&2
  exit 1
fi

TMP_DB=""
MOVED_OLD_SUFFIXES=()
DB_REPLACED=0
STAGE_OBJECTS=""
OLD_OBJECTS_MOVED=""

cleanup_exit() {
  if [ -n "${TMP_DB:-}" ] && [ -e "$TMP_DB" ]; then
    rm -f "$TMP_DB" 2>/dev/null || true
  fi
  if [ -n "${STAGE_OBJECTS:-}" ] && [ -e "$STAGE_OBJECTS" ]; then
    rm -rf "$STAGE_OBJECTS" 2>/dev/null || true
  fi
}
trap cleanup_exit EXIT

rollback_db() {
  local suffix
  local dst
  local src
  if [ "$DB_REPLACED" = "1" ]; then
    rm -f "$DB_PATH" "$DB_PATH-wal" "$DB_PATH-shm" 2>/dev/null || true
  fi
  if [ "${#MOVED_OLD_SUFFIXES[@]}" -gt 0 ]; then
    for suffix in "${MOVED_OLD_SUFFIXES[@]}"; do
      src="$PRE_DIR/hsi.db$suffix"
      dst="$DB_PATH$suffix"
      if [ -e "$src" ]; then
        if ! mv -f "$src" "$dst"; then
          echo "错误：回滚移动失败：$src -> $dst" >&2
        fi
      fi
    done
  fi
  if [ -n "${TMP_DB:-}" ] && [ -e "$TMP_DB" ]; then
    rm -f "$TMP_DB" 2>/dev/null || true
  fi
  TMP_DB=""
  DB_REPLACED=0
}

verify_db_checksum() {
  "$PYTHON" - "$1" "$2" <<'PY'
import hashlib
import sqlite3
import sys

path = sys.argv[1]
expected = sys.argv[2].strip().lower()
try:
    con = sqlite3.connect(path)
    try:
        row = con.execute("PRAGMA integrity_check").fetchone()
    finally:
        con.close()
except Exception as exc:
    print(f"错误：数据库校验失败：{exc}", file=sys.stderr)
    sys.exit(1)
if not row or row[0] != "ok":
    print(f"错误：数据库 integrity_check 失败：{row}", file=sys.stderr)
    sys.exit(1)
digest = hashlib.sha256()
with open(path, "rb") as handle:
    while chunk := handle.read(1024 * 1024):
        digest.update(chunk)
if digest.hexdigest() != expected:
    print("错误：数据库 sha256 与备份 manifest 不一致", file=sys.stderr)
    sys.exit(1)
PY
}

rollback_objects() {
  if [ "$BACKEND_LOWER" = "local" ]; then
    if [ -n "${STAGE_OBJECTS:-}" ] && [ -e "$STAGE_OBJECTS" ]; then
      rm -rf "$STAGE_OBJECTS" 2>/dev/null || true
      STAGE_OBJECTS=""
    fi
    if [ -n "${OLD_OBJECTS_MOVED:-}" ] && [ -e "$OLD_OBJECTS_MOVED" ]; then
      rm -rf "$LOCAL_OBJECTS_DIR" 2>/dev/null || true
      if mv -f "$OLD_OBJECTS_MOVED" "$LOCAL_OBJECTS_DIR"; then
        echo "已恢复原对象目录：$LOCAL_OBJECTS_DIR" >&2
      else
        echo "错误：对象目录回滚失败，请手动从 $OLD_OBJECTS_MOVED 恢复。" >&2
      fi
      OLD_OBJECTS_MOVED=""
    fi
  elif [ "$BACKEND_LOWER" = "minio" ]; then
    if [ -d "$PRE_DIR/objects" ]; then
      if ! "$PYTHON" "$ROOT/scripts/restore_objects.py" "$PRE_DIR/objects" --force >/dev/null; then
        echo "错误：MinIO 对象回滚失败，请手动从 $PRE_DIR/objects 恢复。" >&2
      fi
    else
      echo "错误：缺少对象回滚快照，请检查 MinIO 对象状态。" >&2
    fi
  fi
}

# For the local object backend, restore into a sibling staging directory
# pre-populated with hardlinks to the current objects (preserving skip logic)
# and swap atomically only after verification. On failure the live objects are
# untouched.
if [ "$HAS_BACKUP_OBJECTS" = "1" ] && [ "$BACKEND_LOWER" = "local" ]; then
  OBJECTS_PARENT="$(dirname "$LOCAL_OBJECTS_DIR")"
  if ! mkdir -p "$OBJECTS_PARENT"; then
    echo "错误：无法创建对象目录父目录：$OBJECTS_PARENT" >&2
    exit 1
  fi
  if ! STAGE_OBJECTS="$(mktemp -d "$OBJECTS_PARENT/.objects.restore.XXXXXX")"; then
    STAGE_OBJECTS=""
    echo "错误：无法创建对象恢复暂存目录：$OBJECTS_PARENT" >&2
    exit 1
  fi
  chmod 700 "$STAGE_OBJECTS" 2>/dev/null || true
  if [ -d "$LOCAL_OBJECTS_DIR" ]; then
    if ! cp -al "$LOCAL_OBJECTS_DIR/." "$STAGE_OBJECTS/" 2>/dev/null; then
      if ! cp -a "$LOCAL_OBJECTS_DIR/." "$STAGE_OBJECTS/" 2>/dev/null; then
        rm -rf "$STAGE_OBJECTS" 2>/dev/null || true
        STAGE_OBJECTS=""
        echo "错误：无法准备对象恢复暂存目录，已中止恢复（未修改数据库/对象）。" >&2
        exit 1
      fi
    fi
  fi
fi

# Stage the new database in the same directory (same filesystem) and validate
# before touching the live database.
TMP_DB="$(mktemp "$DB_DIR/.hsi.db.restore.XXXXXX")" || {
  echo "错误：无法在数据库目录创建临时文件：$DB_DIR" >&2
  exit 1
}
if ! cp "$BACKUP_DB" "$TMP_DB"; then
  echo "错误：复制备份数据库到临时文件失败。" >&2
  rm -f "$TMP_DB"
  TMP_DB=""
  exit 1
fi
chmod 600 "$TMP_DB" 2>/dev/null || true
if ! verify_db_checksum "$TMP_DB" "$DB_SHA256"; then
  echo "错误：暂存数据库校验失败，未修改当前数据库。" >&2
  rm -f "$TMP_DB"
  TMP_DB=""
  exit 1
fi

# Move the current database and its WAL/SHM into the rollback directory.
move_failed=0
for suffix in "" "-wal" "-shm"; do
  src="$DB_PATH$suffix"
  if [ -e "$src" ]; then
    dst="$PRE_DIR/hsi.db$suffix"
    if ! mv -f "$src" "$dst"; then
      echo "错误：移动当前数据库文件失败：$src" >&2
      move_failed=1
      break
    fi
    MOVED_OLD_SUFFIXES+=("$suffix")
  fi
done
if [ "$move_failed" = "1" ]; then
  echo "尝试回滚已移动的旧数据库文件..." >&2
  rollback_db
  exit 1
fi

if ! mv -f "$TMP_DB" "$DB_PATH"; then
  echo "错误：替换数据库文件失败，尝试回滚..." >&2
  rollback_db
  exit 1
fi
TMP_DB=""
DB_REPLACED=1
rm -f "$DB_PATH-wal" "$DB_PATH-shm" 2>/dev/null || true
chmod 600 "$DB_PATH" 2>/dev/null || true

if ! verify_db_checksum "$DB_PATH" "$DB_SHA256"; then
  echo "错误：恢复后的数据库校验失败，尝试回滚旧库..." >&2
  rollback_db
  exit 1
fi

echo "[2/2] 恢复对象..."
RESTORE_FAILED=0
if [ -d "$BACKUP_DIR/objects" ]; then
  if [ "$FORCE_OBJECTS" = "1" ]; then
    RESTORE_CMD=("$PYTHON" "$ROOT/scripts/restore_objects.py" "$BACKUP_DIR/objects" --force)
  else
    RESTORE_CMD=("$PYTHON" "$ROOT/scripts/restore_objects.py" "$BACKUP_DIR/objects")
  fi
  if [ -n "${STAGE_OBJECTS:-}" ]; then
    if ! HISPLATFORM_LOCAL_OBJECTS_DIR="$STAGE_OBJECTS" "${RESTORE_CMD[@]}"; then
      RESTORE_FAILED=1
    fi
  elif ! "${RESTORE_CMD[@]}"; then
    RESTORE_FAILED=1
  fi
else
  if [ "$OBJ_COUNT" != "0" ] || [ "$OBJ_BYTES" != "0" ]; then
    echo "错误：manifest 记录了对象但缺少 $BACKUP_DIR/objects 目录。" >&2
    RESTORE_FAILED=1
  else
    echo "备份中没有 objects 目录（manifest 对象数为 0），跳过对象恢复。"
  fi
fi

if [ "$RESTORE_FAILED" = "1" ]; then
  echo "错误：对象恢复失败，尝试回滚对象与数据库..." >&2
  rollback_objects
  rollback_db
  echo "已尝试回滚对象与数据库（如回滚失败请按 $PRE_DIR 手动恢复）。" >&2
  exit 1
fi

# Verify restored object count/content sizes in the target store (for local
# restores this verifies the staged directory before swapping it live).
VERIFY_ENV=("env")
if [ -n "${STAGE_OBJECTS:-}" ]; then
  VERIFY_ENV+=("HISPLATFORM_LOCAL_OBJECTS_DIR=$STAGE_OBJECTS")
fi
if ! "${VERIFY_ENV[@]}" "$PYTHON" - "$ROOT" "$BACKUP_DIR" "$OBJ_COUNT" "$OBJ_BYTES" <<'PY'
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
backup_dir = Path(sys.argv[2])
expected_count = int(sys.argv[3])
expected_bytes = int(sys.argv[4])
sys.path.insert(0, str(root / "backend"))

try:
    from hsi_platform.services.object_store import get_object_store
except Exception as exc:
    print(f"错误：无法加载对象存储模块校验恢复结果：{exc}", file=sys.stderr)
    sys.exit(1)

try:
    store = get_object_store()
    keys = sorted(str(key) for key in store.list_keys())
except Exception as exc:
    print(f"错误：恢复后无法列举对象存储校验数量：{exc}", file=sys.stderr)
    sys.exit(1)

if len(keys) != expected_count:
    print(
        f"错误：恢复后对象数量与 manifest 不一致（实际 {len(keys)}，期望 {expected_count}）",
        file=sys.stderr,
    )
    sys.exit(1)

objects_dir = backup_dir / "objects"
expected_sizes: dict[str, int] = {}
if objects_dir.is_dir():
    for dirpath, dirnames, filenames in os.walk(objects_dir, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames if not (base / name).is_symlink()
        ]
        for name in filenames:
            path = base / name
            if path.is_symlink() or not path.is_file():
                continue
            expected_sizes[path.relative_to(objects_dir).as_posix()] = path.stat().st_size

if len(expected_sizes) != expected_count:
    print(
        f"错误：备份对象文件数与 manifest 不一致（{len(expected_sizes)} != {expected_count}）",
        file=sys.stderr,
    )
    sys.exit(1)

keys_set = set(keys)
missing = sorted(set(expected_sizes) - keys_set)
if missing:
    print(f"错误：恢复后缺少对象：{missing[:5]}", file=sys.stderr)
    sys.exit(1)
total_bytes = 0
for key, expected_size in expected_sizes.items():
    try:
        actual_size = int(store.object_size(key))
    except Exception as exc:
        print(f"错误：恢复后无法读取对象大小 {key}：{exc}", file=sys.stderr)
        sys.exit(1)
    if actual_size != expected_size:
        print(
            f"错误：恢复后对象大小不一致：{key}（{actual_size} != {expected_size}）",
            file=sys.stderr,
        )
        sys.exit(1)
    total_bytes += actual_size
if total_bytes != expected_bytes:
    print(
        f"错误：恢复后对象总字节与 manifest 不一致（{total_bytes} != {expected_bytes}）",
        file=sys.stderr,
    )
    sys.exit(1)
print(f"对象数量/大小校验通过：{len(keys)} 个对象，{total_bytes} 字节")
PY
then
  echo "错误：恢复后对象校验失败，尝试回滚对象与数据库..." >&2
  rollback_objects
  rollback_db
  exit 1
fi

# Local backend: atomically swap the verified staging directory into place.
if [ -n "${STAGE_OBJECTS:-}" ]; then
  if [ -e "$LOCAL_OBJECTS_DIR" ]; then
    OLD_OBJECTS_MOVED="$PRE_DIR/objects-live-before-swap"
    rm -rf "$OLD_OBJECTS_MOVED" 2>/dev/null || true
    if ! mv "$LOCAL_OBJECTS_DIR" "$OLD_OBJECTS_MOVED"; then
      OLD_OBJECTS_MOVED=""
      echo "错误：切换对象目录失败，尝试回滚数据库..." >&2
      rollback_db
      exit 1
    fi
    if ! mv "$STAGE_OBJECTS" "$LOCAL_OBJECTS_DIR"; then
      echo "错误：切换新对象目录失败，恢复原对象目录并回滚数据库..." >&2
      mv -f "$OLD_OBJECTS_MOVED" "$LOCAL_OBJECTS_DIR" 2>/dev/null || true
      OLD_OBJECTS_MOVED=""
      rollback_db
      exit 1
    fi
    STAGE_OBJECTS=""
    rm -rf "$OLD_OBJECTS_MOVED" 2>/dev/null || true
    OLD_OBJECTS_MOVED=""
  else
    if ! mv "$STAGE_OBJECTS" "$LOCAL_OBJECTS_DIR"; then
      echo "错误：切换新对象目录失败，尝试回滚数据库..." >&2
      rollback_db
      exit 1
    fi
    STAGE_OBJECTS=""
  fi
fi

echo "恢复前快照/回滚目录：$PRE_DIR"
echo "恢复完成。请执行以下命令重启平台："
echo "  bash scripts/start.sh"
