#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
  cat <<'EOF'
用法: sudo bash deploy/install-systemd.sh [选项]

把 HISplatform 的 systemd 单元、logrotate 配置以及可选的 nginx 反向代理配置
安装到系统目录。安装前请先阅读 docs/deployment.md。

选项：
  --dry-run              只打印将生成的配置内容与路径，不写 /etc，不需要 root
  --with-nginx           同时安装 nginx 配置到 /etc/nginx/conf.d/hisplatform.conf
  --with-worker          同时安装独立后台 Worker（hisplatform-worker.service）：调度器、自动任务、
                         保留清理与告警检查从 API 进程拆分，并通过 drop-in 关闭 API 内置调度器
  --server-name NAME     nginx server_name（默认 _）
  --ssl-cert PATH        TLS 证书路径（默认 /etc/letsencrypt/live/<server_name>/fullchain.pem）
  --ssl-key PATH         TLS 私钥路径（默认 /etc/letsencrypt/live/<server_name>/privkey.pem）
  --python PATH          API 使用的 Python 解释器（默认 $HOME/miniconda3/envs/hsi-platform/bin/python，
                         其次目标用户 home 下的同名路径，再退回 command -v python / python3）
  --backup-base DIR      定时备份基准目录（默认 <仓库根>/var/backups；可被 .env 中
                         HISPLATFORM_BACKUP_BASE 作为默认值）
  --backup-keep N        定时备份保留最近 N 份时间戳备份（默认 7；0 表示不清理）
  --user USER            服务运行用户（默认 sudo 用户；否则当前用户）
  --group GROUP          服务运行用户组（默认该用户的主组）
  --no-start             安装并 enable，但不立即启动/重启服务与备份 timer
  --root DIR             覆盖自动推断的仓库根目录（可选，主要用于测试）
  -h, --help             显示本帮助

说明：
  - 脚本自动以本文件上一级目录作为仓库根目录；
  - 从 <仓库根>/.env 读取 HISPLATFORM_API_HOST（默认 127.0.0.1）、
    HISPLATFORM_API_PORT（默认 8010）、HISPLATFORM_BACKUP_BASE / HISPLATFORM_BACKUP_KEEP
    作为默认值，命令行参数优先；
  - 写入 /etc/systemd/system/hisplatform.service、
    hisplatform-backup.service、hisplatform-backup.timer 与 /etc/logrotate.d/hisplatform；
  - 若指定 --with-nginx，已有 /etc/nginx/conf.d/hisplatform.conf 会先备份为
    .bak.<时间戳>，nginx -t 校验失败时自动还原并退出非 0；
  - 脚本不会读取、保存或打印 sudo 密码；需要 root 时请自行使用 sudo 运行。
EOF
}

DRY_RUN=0
WITH_NGINX=0
WITH_WORKER=0
NO_START=0
SERVER_NAME=""
SSL_CERT=""
SSL_KEY=""
PYTHON_ARG=""
BACKUP_BASE_ARG=""
BACKUP_KEEP_ARG=""
USER_ARG=""
GROUP_ARG=""
ROOT_ARG=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --with-nginx)
      WITH_NGINX=1
      shift
      ;;
    --with-worker)
      WITH_WORKER=1
      shift
      ;;
    --no-start)
      NO_START=1
      shift
      ;;
    --server-name)
      if [ $# -lt 2 ]; then
        echo "错误：--server-name 需要参数" >&2
        exit 2
      fi
      SERVER_NAME="$2"
      shift 2
      ;;
    --server-name=*)
      SERVER_NAME="${1#--server-name=}"
      shift
      ;;
    --ssl-cert)
      if [ $# -lt 2 ]; then
        echo "错误：--ssl-cert 需要参数" >&2
        exit 2
      fi
      SSL_CERT="$2"
      shift 2
      ;;
    --ssl-cert=*)
      SSL_CERT="${1#--ssl-cert=}"
      shift
      ;;
    --ssl-key)
      if [ $# -lt 2 ]; then
        echo "错误：--ssl-key 需要参数" >&2
        exit 2
      fi
      SSL_KEY="$2"
      shift 2
      ;;
    --ssl-key=*)
      SSL_KEY="${1#--ssl-key=}"
      shift
      ;;
    --python)
      if [ $# -lt 2 ]; then
        echo "错误：--python 需要参数" >&2
        exit 2
      fi
      PYTHON_ARG="$2"
      shift 2
      ;;
    --python=*)
      PYTHON_ARG="${1#--python=}"
      shift
      ;;
    --backup-base)
      if [ $# -lt 2 ]; then
        echo "错误：--backup-base 需要参数" >&2
        exit 2
      fi
      BACKUP_BASE_ARG="$2"
      shift 2
      ;;
    --backup-base=*)
      BACKUP_BASE_ARG="${1#--backup-base=}"
      shift
      ;;
    --backup-keep)
      if [ $# -lt 2 ]; then
        echo "错误：--backup-keep 需要参数" >&2
        exit 2
      fi
      BACKUP_KEEP_ARG="$2"
      shift 2
      ;;
    --backup-keep=*)
      BACKUP_KEEP_ARG="${1#--backup-keep=}"
      shift
      ;;
    --user)
      if [ $# -lt 2 ]; then
        echo "错误：--user 需要参数" >&2
        exit 2
      fi
      USER_ARG="$2"
      shift 2
      ;;
    --user=*)
      USER_ARG="${1#--user=}"
      shift
      ;;
    --group)
      if [ $# -lt 2 ]; then
        echo "错误：--group 需要参数" >&2
        exit 2
      fi
      GROUP_ARG="$2"
      shift 2
      ;;
    --group=*)
      GROUP_ARG="${1#--group=}"
      shift
      ;;
    --root)
      if [ $# -lt 2 ]; then
        echo "错误：--root 需要参数" >&2
        exit 2
      fi
      ROOT_ARG="$2"
      shift 2
      ;;
    --root=*)
      ROOT_ARG="${1#--root=}"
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

if [ -n "$ROOT_ARG" ]; then
  if [ ! -d "$ROOT_ARG" ]; then
    echo "错误：--root 目录不存在：$ROOT_ARG" >&2
    exit 2
  fi
  ROOT="$(cd "$ROOT_ARG" && pwd)"
fi

if [ "$DRY_RUN" = "0" ] && [ "$(id -u)" -ne 0 ]; then
  echo "错误：安装到系统目录需要 root 权限。请使用 sudo 运行，或先用 --dry-run 预览。" >&2
  exit 1
fi

# Read only the plain KEY=VALUE entries we need; never source .env as root.
ENV_API_HOST=""
ENV_API_PORT=""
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
      HISPLATFORM_API_HOST) ENV_API_HOST="$val" ;;
      HISPLATFORM_API_PORT) ENV_API_PORT="$val" ;;
      HISPLATFORM_BACKUP_BASE) ENV_BACKUP_BASE="$val" ;;
      HISPLATFORM_BACKUP_KEEP) ENV_BACKUP_KEEP="$val" ;;
    esac
  done < "$ROOT/.env"
fi

if [ -n "$USER_ARG" ]; then
  RUN_USER="$USER_ARG"
elif [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != "root" ]; then
  RUN_USER="$SUDO_USER"
else
  RUN_USER="$(id -un)"
fi
if ! id "$RUN_USER" >/dev/null 2>&1; then
  echo "错误：用户不存在：$RUN_USER" >&2
  exit 2
fi
if [ -n "$GROUP_ARG" ]; then
  RUN_GROUP="$GROUP_ARG"
else
  RUN_GROUP="$(id -gn "$RUN_USER")"
fi
if ! getent group "$RUN_GROUP" >/dev/null 2>&1; then
  echo "错误：用户组不存在：$RUN_GROUP" >&2
  exit 2
fi

HOST="${HISPLATFORM_API_HOST:-${ENV_API_HOST:-127.0.0.1}}"
PORT="${HISPLATFORM_API_PORT:-${ENV_API_PORT:-8010}}"
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "错误：HISPLATFORM_API_PORT 不是有效端口：$PORT" >&2
  exit 2
fi

if [ -z "$SERVER_NAME" ]; then
  SERVER_NAME="_"
fi

if [ -n "$PYTHON_ARG" ]; then
  PYTHON_BIN="$PYTHON_ARG"
else
  USER_HOME="$(getent passwd "$RUN_USER" 2>/dev/null | cut -d: -f6 || true)"
  PYTHON_BIN=""
  for candidate in \
    "$HOME/miniconda3/envs/hsi-platform/bin/python" \
    "${USER_HOME:-$HOME}/miniconda3/envs/hsi-platform/bin/python"
  do
    if [ -x "$candidate" ]; then
      PYTHON_BIN="$candidate"
      break
    fi
  done
  if [ -z "$PYTHON_BIN" ]; then
    if command -v python >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v python)"
    elif command -v python3 >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v python3)"
    fi
  fi
fi
if [ -z "$PYTHON_BIN" ]; then
  echo "错误：未找到 Python 解释器，请通过 --python PATH 指定。" >&2
  exit 2
fi
case "$PYTHON_BIN" in
  /*) ;;
  *)
    if command -v "$PYTHON_BIN" >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v "$PYTHON_BIN")"
    fi
    ;;
esac
if [ "$DRY_RUN" = "0" ] && [ ! -x "$PYTHON_BIN" ]; then
  echo "错误：Python 解释器不可执行：$PYTHON_BIN" >&2
  exit 2
fi

BACKUP_BASE="${BACKUP_BASE_ARG:-${HISPLATFORM_BACKUP_BASE:-${ENV_BACKUP_BASE:-$ROOT/var/backups}}}"
if [ -z "$BACKUP_BASE" ]; then
  BACKUP_BASE="$ROOT/var/backups"
fi
case "$BACKUP_BASE" in
  /*) ;;
  *) BACKUP_BASE="$ROOT/$BACKUP_BASE" ;;
esac
if command -v realpath >/dev/null 2>&1; then
  BACKUP_BASE="$(realpath -m "$BACKUP_BASE")"
fi

BACKUP_KEEP="${BACKUP_KEEP_ARG:-${HISPLATFORM_BACKUP_KEEP:-${ENV_BACKUP_KEEP:-7}}}"
if ! [[ "$BACKUP_KEEP" =~ ^-?[0-9]+$ ]]; then
  echo "错误：--backup-keep / HISPLATFORM_BACKUP_KEEP 必须是整数：$BACKUP_KEEP" >&2
  exit 2
fi

if [ -z "$SSL_CERT" ] && [ -z "$SSL_KEY" ]; then
  if [ "$SERVER_NAME" != "_" ]; then
    SSL_CERT="/etc/letsencrypt/live/$SERVER_NAME/fullchain.pem"
    SSL_KEY="/etc/letsencrypt/live/$SERVER_NAME/privkey.pem"
  else
    SSL_CERT="/etc/ssl/certs/hisplatform.crt"
    SSL_KEY="/etc/ssl/private/hisplatform.key"
  fi
elif [ -z "$SSL_CERT" ] || [ -z "$SSL_KEY" ]; then
  echo "错误：--ssl-cert 与 --ssl-key 必须同时提供。" >&2
  exit 2
fi
case "$SSL_CERT" in
  /*) ;;
  *) SSL_CERT="$PWD/$SSL_CERT" ;;
esac
case "$SSL_KEY" in
  /*) ;;
  *) SSL_KEY="$PWD/$SSL_KEY" ;;
esac

TEMPLATES=(
  "$ROOT/deploy/systemd/hisplatform.service.in"
  "$ROOT/deploy/systemd/hisplatform-backup.service.in"
  "$ROOT/deploy/systemd/hisplatform-backup.timer.in"
  "$ROOT/deploy/logrotate/hisplatform.in"
)
if [ "$WITH_NGINX" = "1" ]; then
  TEMPLATES+=("$ROOT/deploy/nginx/hisplatform.conf.in")
fi
if [ "$WITH_WORKER" = "1" ]; then
  TEMPLATES+=(
    "$ROOT/deploy/systemd/hisplatform-worker.service.in"
    "$ROOT/deploy/systemd/hisplatform.service.d-worker.conf.in"
  )
fi
for template in "${TEMPLATES[@]}"; do
  if [ ! -f "$template" ]; then
    echo "错误：模板不存在：$template" >&2
    exit 1
  fi
done

if [ "$DRY_RUN" = "0" ]; then
  if ! command -v systemctl >/dev/null 2>&1; then
    echo "错误：未找到 systemctl，当前系统可能未使用 systemd。" >&2
    exit 1
  fi
  if [ "$WITH_NGINX" = "1" ]; then
    if ! command -v nginx >/dev/null 2>&1; then
      echo "错误：指定了 --with-nginx，但未找到 nginx 可执行文件。" >&2
      exit 1
    fi
    if [ ! -d /etc/nginx/conf.d ]; then
      echo "错误：/etc/nginx/conf.d 不存在，请先安装 nginx 并确认其配置结构。" >&2
      exit 1
    fi
    if [ ! -f "$SSL_CERT" ]; then
      echo "错误：TLS 证书不存在：$SSL_CERT（请先准备 certbot 证书或自签证书）" >&2
      exit 1
    fi
    if [ ! -f "$SSL_KEY" ]; then
      echo "错误：TLS 私钥不存在：$SSL_KEY（请先准备 certbot 私钥或自签私钥）" >&2
      exit 1
    fi
  fi
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hsi-install-systemd.XXXXXX")"
cleanup_tmp() {
  rm -rf "$TMP_DIR"
}
trap cleanup_tmp EXIT

render_template() {
  local src="$1"
  local dst="$2"
  local line
  : > "$dst"
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line//@ROOT@/$ROOT}"
    line="${line//@USER@/$RUN_USER}"
    line="${line//@GROUP@/$RUN_GROUP}"
    line="${line//@PYTHON@/$PYTHON_BIN}"
    line="${line//@HOST@/$HOST}"
    line="${line//@PORT@/$PORT}"
    line="${line//@SERVER_NAME@/$SERVER_NAME}"
    line="${line//@SSL_CERT@/$SSL_CERT}"
    line="${line//@SSL_KEY@/$SSL_KEY}"
    line="${line//@BACKUP_BASE@/$BACKUP_BASE}"
    line="${line//@BACKUP_KEEP@/$BACKUP_KEEP}"
    printf '%s\n' "$line" >> "$dst"
  done < "$src"
  if grep -nE '@[A-Z][A-Z0-9_]*@' "$dst" >&2; then
    echo "错误：模板 $src 渲染后仍有未替换占位符。" >&2
    exit 1
  fi
}

render_template "$ROOT/deploy/systemd/hisplatform.service.in" "$TMP_DIR/hisplatform.service"
render_template "$ROOT/deploy/systemd/hisplatform-backup.service.in" "$TMP_DIR/hisplatform-backup.service"
render_template "$ROOT/deploy/systemd/hisplatform-backup.timer.in" "$TMP_DIR/hisplatform-backup.timer"
render_template "$ROOT/deploy/logrotate/hisplatform.in" "$TMP_DIR/hisplatform.logrotate"
if [ "$WITH_NGINX" = "1" ]; then
  render_template "$ROOT/deploy/nginx/hisplatform.conf.in" "$TMP_DIR/hisplatform.conf"
fi
if [ "$WITH_WORKER" = "1" ]; then
  render_template "$ROOT/deploy/systemd/hisplatform-worker.service.in" "$TMP_DIR/hisplatform-worker.service"
  render_template "$ROOT/deploy/systemd/hisplatform.service.d-worker.conf.in" "$TMP_DIR/worker-dropin.conf"
fi

if [ "$DRY_RUN" = "1" ]; then
  echo "================ [dry-run] 安装参数 ================"
  echo "ROOT=$ROOT"
  echo "USER=$RUN_USER GROUP=$RUN_GROUP"
  echo "PYTHON=$PYTHON_BIN"
  echo "HOST=$HOST PORT=$PORT"
  echo "BACKUP_BASE=$BACKUP_BASE BACKUP_KEEP=$BACKUP_KEEP"
  echo "SERVER_NAME=$SERVER_NAME"
  echo "SSL_CERT=$SSL_CERT"
  echo "SSL_KEY=$SSL_KEY"
  echo "================ [dry-run] /etc/systemd/system/hisplatform.service ================"
  cat "$TMP_DIR/hisplatform.service"
  echo "================ [dry-run] /etc/systemd/system/hisplatform-backup.service ================"
  cat "$TMP_DIR/hisplatform-backup.service"
  echo "================ [dry-run] /etc/systemd/system/hisplatform-backup.timer ================"
  cat "$TMP_DIR/hisplatform-backup.timer"
  if [ "$WITH_WORKER" = "1" ]; then
    echo "================ [dry-run] /etc/systemd/system/hisplatform-worker.service ================"
    cat "$TMP_DIR/hisplatform-worker.service"
    echo "================ [dry-run] /etc/systemd/system/hisplatform.service.d/worker.conf ================"
    cat "$TMP_DIR/worker-dropin.conf"
  fi
  echo "================ [dry-run] /etc/logrotate.d/hisplatform ================"
  cat "$TMP_DIR/hisplatform.logrotate"
  if [ "$WITH_NGINX" = "1" ]; then
    echo "================ [dry-run] /etc/nginx/conf.d/hisplatform.conf ================"
    cat "$TMP_DIR/hisplatform.conf"
  else
    echo "================ [dry-run] 未指定 --with-nginx，跳过 nginx 配置 ================"
  fi
  echo "dry-run 完成：未写入任何系统目录。"
  exit 0
fi

for dir in "$ROOT/var" "$ROOT/var/logs" "$ROOT/var/backups" "$ROOT/var/objects" "$ROOT/var/work" "$ROOT/var/cache" "$ROOT/data"; do
  if [ ! -d "$dir" ]; then
    mkdir -p "$dir"
  fi
  chown "$RUN_USER:$RUN_GROUP" "$dir" 2>/dev/null || true
  chmod 700 "$dir" 2>/dev/null || true
done
# Tighten secret/runtime files even if they already existed before install.
if [ -f "$ROOT/.env" ]; then
  chown "$RUN_USER:$RUN_GROUP" "$ROOT/.env" 2>/dev/null || true
  chmod 600 "$ROOT/.env" 2>/dev/null || true
fi
for path in "$ROOT"/var/*.db "$ROOT"/var/*.db-wal "$ROOT"/var/*.db-shm "$ROOT"/var/*.key; do
  if [ -e "$path" ]; then
    chown "$RUN_USER:$RUN_GROUP" "$path" 2>/dev/null || true
    chmod 600 "$path" 2>/dev/null || true
  fi
done
if [ -d "$ROOT/var/logs" ]; then
  for path in "$ROOT"/var/logs/*.log; do
    if [ -e "$path" ]; then
      chown "$RUN_USER:$RUN_GROUP" "$path" 2>/dev/null || true
      chmod 600 "$path" 2>/dev/null || true
    fi
  done
fi
if [ -d "$ROOT/var/backups" ]; then
  chmod -R go-rwx "$ROOT/var/backups" 2>/dev/null || true
fi

install -m 0644 "$TMP_DIR/hisplatform.service" /etc/systemd/system/hisplatform.service
install -m 0644 "$TMP_DIR/hisplatform-backup.service" /etc/systemd/system/hisplatform-backup.service
install -m 0644 "$TMP_DIR/hisplatform-backup.timer" /etc/systemd/system/hisplatform-backup.timer
mkdir -p /etc/logrotate.d
install -m 0644 "$TMP_DIR/hisplatform.logrotate" /etc/logrotate.d/hisplatform
if [ "$WITH_WORKER" = "1" ]; then
  install -m 0644 "$TMP_DIR/hisplatform-worker.service" /etc/systemd/system/hisplatform-worker.service
  mkdir -p /etc/systemd/system/hisplatform.service.d
  install -m 0644 "$TMP_DIR/worker-dropin.conf" /etc/systemd/system/hisplatform.service.d/worker.conf
fi

systemctl daemon-reload
systemctl enable hisplatform.service
systemctl enable hisplatform-backup.timer
if [ "$WITH_WORKER" = "1" ]; then
  systemctl enable hisplatform-worker.service
fi

if [ "$NO_START" = "0" ]; then
  if systemctl is-active --quiet hisplatform.service; then
    systemctl restart hisplatform.service
    echo "已重启 hisplatform.service。"
  else
    systemctl start hisplatform.service
    echo "已启动 hisplatform.service。"
  fi
  if systemctl is-active --quiet hisplatform-backup.timer; then
    systemctl restart hisplatform-backup.timer
  else
    systemctl start hisplatform-backup.timer
  fi
  echo "已启用并启动 hisplatform-backup.timer。"
  if [ "$WITH_WORKER" = "1" ]; then
    if systemctl is-active --quiet hisplatform-worker.service; then
      systemctl restart hisplatform-worker.service
    else
      systemctl start hisplatform-worker.service
    fi
    echo "已启用并启动 hisplatform-worker.service。"
  fi
else
  echo "已安装并 enable systemd 单元；--no-start 指定，未启动服务与备份 timer。"
fi

if [ "$WITH_NGINX" = "1" ]; then
  NGINX_TARGET="/etc/nginx/conf.d/hisplatform.conf"
  NGINX_BACKUP=""
  if [ -f "$NGINX_TARGET" ]; then
    NGINX_BACKUP="${NGINX_TARGET}.bak.$(date +%Y%m%d%H%M%S)"
    if [ -e "$NGINX_BACKUP" ]; then
      NGINX_BACKUP="${NGINX_BACKUP}.$$"
    fi
    cp -a "$NGINX_TARGET" "$NGINX_BACKUP"
    echo "已备份现有 nginx 配置到 $NGINX_BACKUP。"
  fi
  install -m 0644 "$TMP_DIR/hisplatform.conf" "$NGINX_TARGET"
  if ! nginx -t; then
    echo "错误：nginx -t 校验失败，正在还原原配置。" >&2
    if [ -n "$NGINX_BACKUP" ]; then
      mv -f "$NGINX_BACKUP" "$NGINX_TARGET"
      echo "已还原：$NGINX_TARGET" >&2
    else
      rm -f "$NGINX_TARGET"
      echo "已删除新写入的配置：$NGINX_TARGET" >&2
    fi
    exit 1
  fi
  echo "nginx -t 校验通过。"
  if systemctl is-active --quiet nginx; then
    systemctl reload nginx
    echo "nginx 已重载配置。"
  else
    systemctl enable --now nginx
    echo "nginx 已启动并设置开机自启。"
  fi
fi

echo "安装完成。常用命令："
echo "  systemctl status hisplatform.service"
echo "  journalctl -u hisplatform.service -f"
echo "  tail -f $ROOT/var/logs/api.log"
echo "  systemctl list-timers hisplatform-backup.timer"
echo "  journalctl -u hisplatform-backup.service"
