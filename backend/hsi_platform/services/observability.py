"""可观测性、安全响应头、请求追踪与告警服务。

本模块集中放置与请求生命周期相关的通用能力：
* X-Request-ID 的生成/校验与 contextvar 传递；
* 可信代理场景下的真实客户端 IP 解析；
* 安全响应头与 CSP/HSTS；
* 访问日志与结构化 JSON 日志配置；
* Prometheus 文本格式指标（不依赖 prometheus_client）；
* 健康详情、安全配置巡检与告警 Webhook 后台线程。
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import shutil
import threading
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Callable, Iterable

import httpx
import psutil
from sqlalchemy import func, select, text

from ..config import get_settings
from ..db import get_session_factory
from ..models import FileRecord, Run
from .object_store import get_object_store
from .run_queue import get_scheduler

logger = logging.getLogger(__name__)
access_logger = logging.getLogger("hsi_platform.access")

ACCESS_LOGGER_NAME = "hsi_platform.access"
REQUEST_ID_HEADER = "x-request-id"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TRUSTED_PROXIES_CACHE_SIZE = 16
_KNOWN_RUN_STATUSES = (
    "queued",
    "starting",
    "running",
    "cancelling",
    "completed",
    "failed",
    "cancelled",
)

_request_id_var: ContextVar[str] = ContextVar("hsi_request_id", default="")


# ---------------------------------------------------------------------------
# Request ID
# ---------------------------------------------------------------------------
def get_request_id() -> str:
    return _request_id_var.get()


def set_request_id(request_id: str):
    return _request_id_var.set(request_id)


def reset_request_id(token) -> None:
    _request_id_var.reset(token)


def sanitize_request_id(value: str | None) -> str:
    """接受合法的客户端请求 ID，否则生成新的 uuid4 hex。"""
    candidate = (value or "").strip()
    if candidate and _REQUEST_ID_RE.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


def resolve_request_id(value: str | None) -> str:
    return sanitize_request_id(value)


def _header_from_list(headers: Iterable[tuple[bytes, bytes]], name: str) -> str:
    target = name.lower().encode("latin-1")
    for key, value in headers or ():
        try:
            if key.lower() == target:
                return value.decode("latin-1", "replace")
        except Exception:
            continue
    return ""


def _scope_header(scope: dict, name: str) -> str:
    return _header_from_list(scope.get("headers") or (), name)


# ---------------------------------------------------------------------------
# Trusted proxies / client IP
# ---------------------------------------------------------------------------
@lru_cache(maxsize=_TRUSTED_PROXIES_CACHE_SIZE)
def _parse_trusted_proxies_cached(raw: str) -> tuple[Any, ...]:
    networks: list[Any] = []
    for item in raw.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            networks.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            logger.warning("忽略无效的可信代理配置项: %s", candidate)
    return tuple(networks)


def parse_trusted_proxies(settings: Any | None = None) -> list[Any]:
    settings = settings or get_settings()
    raw = str(getattr(settings, "trusted_proxies", "") or "")
    return list(_parse_trusted_proxies_cached(raw))


def _is_trusted_proxy(host: str, networks: Iterable[Any]) -> bool:
    try:
        address = ipaddress.ip_address((host or "").strip())
    except ValueError:
        return False
    for network in networks:
        try:
            if address in network:
                return True
        except TypeError:
            continue
    return False


def _valid_ip(value: str) -> str | None:
    candidate = (value or "").strip()
    if not candidate:
        return None
    # 某些代理会附带端口，例如 1.2.3.4:5678；仅在无 IPv6 冒号歧义时剥离。
    if candidate.count(":") == 1 and "." in candidate:
        candidate = candidate.split(":", 1)[0].strip()
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return candidate


def is_trusted_peer(host: str, settings: Any | None = None) -> bool:
    """直连来源是否在 trusted_proxies 列表中。"""
    settings = settings or get_settings()
    networks = parse_trusted_proxies(settings)
    return bool(networks) and _is_trusted_proxy(str(host or ""), networks)


def trusted_forwarded_proto(
    peer_host: str,
    header_value: str,
    settings: Any | None = None,
) -> str:
    """仅当直连来源是可信代理时才采信 X-Forwarded-Proto。"""
    if not is_trusted_peer(peer_host, settings):
        return ""
    return (header_value or "").split(",", 1)[0].strip().lower()


def resolve_client_ip(
    peer_host: str,
    header_getter: Callable[[str], str],
    settings: Any | None = None,
) -> str:
    """在可信代理场景下解析真实客户端 IP，否则原样返回直连地址。

    从 X-Forwarded-For 右侧向左遍历并跳过可信代理，返回第一个非可信代理地址：
    标准代理链 ``client, proxy1, proxy2`` 的最右侧是最近一跳，客户端伪造的左侧
    条目不会生效；若所有条目都是可信代理，则回退到 X-Real-IP 或直连地址。
    """
    settings = settings or get_settings()
    networks = parse_trusted_proxies(settings)
    if not networks or not _is_trusted_proxy(peer_host, networks):
        return peer_host
    forwarded = header_getter("x-forwarded-for") or ""
    if forwarded:
        for part in reversed(forwarded.split(",")):
            valid = _valid_ip(part)
            if not valid:
                continue
            if _is_trusted_proxy(valid, networks):
                continue
            return valid
    real_ip = _valid_ip(header_getter("x-real-ip") or "")
    if real_ip and not _is_trusted_proxy(real_ip, networks):
        return real_ip
    return peer_host


# ---------------------------------------------------------------------------
# Security response headers
# ---------------------------------------------------------------------------
STATIC_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
)
HSTS_HEADER = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")


def is_orca_path(path: str) -> bool:
    return path == "/orca" or path.startswith("/orca/")


def is_csp_exempt_path(path: str) -> bool:
    """Orca Web 客户端与 FastAPI Swagger UI 自带脚本/样式，跳过严格 CSP。"""
    path = path or ""
    if is_orca_path(path):
        return True
    if path == "/api/docs" or path.startswith("/api/docs/") or path.startswith("/api/docs?"):
        return True
    return path in {"/api/openapi.json", "/api/docs/oauth2-redirect"}


def build_security_headers(
    settings: Any,
    path: str,
    scheme: str = "http",
    forwarded_proto: str = "",
) -> list[tuple[bytes, bytes]]:
    if not bool(getattr(settings, "security_headers_enabled", True)):
        return []
    headers: list[tuple[bytes, bytes]] = list(STATIC_SECURITY_HEADERS)
    if not is_csp_exempt_path(path or ""):
        csp = str(getattr(settings, "content_security_policy", "") or "").strip()
        if csp:
            headers.append((b"content-security-policy", csp.encode("latin-1", "replace")))
    is_https = (scheme or "").lower() == "https"
    if not is_https and forwarded_proto:
        first = forwarded_proto.split(",", 1)[0].strip().lower()
        is_https = first == "https"
    if bool(getattr(settings, "hsts_enabled", True)) and is_https:
        headers.append(HSTS_HEADER)
    return headers


def merge_asgi_headers(
    existing: Iterable[tuple[bytes, bytes]],
    additions: Iterable[tuple[bytes, bytes]],
) -> list[tuple[bytes, bytes]]:
    additions = list(additions)
    override_keys = {key.lower() for key, _ in additions}
    merged = [
        (key, value)
        for key, value in (existing or ())
        if key.lower() not in override_keys
    ]
    merged.extend(additions)
    return merged


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
class _DropPlatformRecordsFilter(logging.Filter):
    """当 hsi_platform 使用独立 JSON handler 时，避免 root handler 重复输出。"""

    def filter(self, record: logging.LogRecord) -> bool:
        name = record.name or ""
        return not (name == "hsi_platform" or name.startswith("hsi_platform."))


class JsonLogFormatter(logging.Formatter):
    """输出单行 JSON 日志，包含 timestamp/level/logger/message/request_id。"""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        # 访问日志在 log_json 模式下已经是完整的 JSON 行，直接透传避免二次包裹。
        if record.name == ACCESS_LOGGER_NAME and message.lstrip().startswith("{"):
            try:
                parsed = json.loads(message)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict) and parsed.get("logger") == ACCESS_LOGGER_NAME:
                return message
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
            "request_id": getattr(record, "request_id", None) or get_request_id(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                payload.setdefault(key, value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(settings: Any | None = None) -> None:
    """按配置切换 hsi_platform 的 JSON/文本日志，重复调用不会叠加 handler。"""
    settings = settings or get_settings()
    log_json = bool(getattr(settings, "log_json", False))
    platform_logger = logging.getLogger("hsi_platform")
    root_logger = logging.getLogger()

    for handler in list(platform_logger.handlers):
        if getattr(handler, "_hsi_json_handler", False):
            platform_logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    for handler in list(root_logger.handlers):
        handler.filters = [
            item for item in handler.filters if not isinstance(item, _DropPlatformRecordsFilter)
        ]

    if log_json:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        handler.setLevel(logging.INFO)
        handler._hsi_json_handler = True  # type: ignore[attr-defined]
        platform_logger.addHandler(handler)
        platform_logger.setLevel(logging.INFO)
        # 保持 propagate=True 以便测试/外部 handler 仍能观察日志记录；
        # 默认 basicConfig 的 root handler 通过过滤器跳过，防止重复输出。
        for root_handler in list(root_logger.handlers):
            if getattr(root_handler, "_hsi_default_handler", False):
                root_handler.addFilter(_DropPlatformRecordsFilter())
    else:
        platform_logger.setLevel(logging.NOTSET)


def _write_access_log(
    settings: Any,
    *,
    method: str,
    path: str,
    status: int,
    duration_seconds: float,
    client_ip: str,
    request_id: str,
) -> None:
    if not bool(getattr(settings, "access_log_enabled", True)):
        return
    duration_ms = round(max(0.0, duration_seconds) * 1000.0, 2)
    # 不记录 query string，避免 token/搜索内容等敏感信息进入日志。
    safe_path = (path or "")[:512]
    if bool(getattr(settings, "log_json", False)):
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": "INFO",
            "logger": ACCESS_LOGGER_NAME,
            "message": f"{method} {safe_path} {status} {duration_ms:.2f}ms",
            "request_id": request_id,
            "method": method,
            "path": safe_path,
            "status": int(status),
            "duration_ms": duration_ms,
            "client_ip": client_ip or "",
        }
        access_logger.info(json.dumps(payload, ensure_ascii=False))
    else:
        access_logger.info(
            "%s %s %s %.2fms ip=%s request_id=%s",
            method,
            safe_path,
            status,
            duration_ms,
            client_ip or "-",
            request_id,
        )


# ---------------------------------------------------------------------------
# Metrics (Prometheus text exposition)
# ---------------------------------------------------------------------------
_PROCESS_STARTED_AT = time.time()
_metrics_lock = threading.Lock()
_http_requests_total: dict[tuple[str, str, int], int] = {}
_http_duration: dict[tuple[str, str], list[float]] = {}
_UUID_SEGMENT_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_DIGITS_SEGMENT_RE = re.compile(r"^\d+$")
_HEX_SEGMENT_RE = re.compile(r"^[0-9a-fA-F]{16,}$")


def reset_metrics() -> None:
    with _metrics_lock:
        _http_requests_total.clear()
        _http_duration.clear()


def _normalize_path_segment(segment: str) -> str:
    if not segment:
        return segment
    if (
        _DIGITS_SEGMENT_RE.fullmatch(segment)
        or _UUID_SEGMENT_RE.fullmatch(segment)
        or _HEX_SEGMENT_RE.fullmatch(segment)
        or len(segment) > 100
    ):
        return ":id"
    return segment


_API_METRIC_ROOTS = {
    "auth",
    "users",
    "agent",
    "system",
    "gpus",
    "storage",
    "dashboard",
    "settings",
    "meta",
    "health",
    "datasets",
    "dataset-versions",
    "splits",
    "split-presets",
    "models",
    "model-assets",
    "runs",
    "groups",
    "comparisons",
    "papers",
    "knowledge",
    "files",
    "search",
    "audit-logs",
    "client-errors",
    "openapi.json",
    "docs",
}


def normalize_path_group(path: str) -> str:
    """将路径中的数字/UUID/长十六进制段归一化为 :id，控制指标基数。"""
    path = path or "/"
    if path.startswith("/api/"):
        parts = path.split("/")[1:]
        root = parts[1] if len(parts) > 1 else ""
        if root not in _API_METRIC_ROOTS:
            return "/api/:other"
        normalized: list[str] = []
        for index, part in enumerate(parts):
            if index == 1:
                normalized.append(part)
            else:
                normalized.append(_normalize_path_segment(part))
        return "/" + "/".join(normalized)
    if is_orca_path(path):
        return "/orca"
    if path.startswith("/assets/"):
        return "/assets"
    if path.startswith("/fonts/"):
        return "/fonts"
    if path.startswith("/literature/"):
        return "/literature"
    return path[:200] or "/"


def record_http_request(
    method: str,
    path_group: str,
    status: int,
    duration_seconds: float,
) -> None:
    method = (method or "GET").upper()
    status = int(status)
    duration = max(0.0, float(duration_seconds))
    with _metrics_lock:
        group = path_group or "/"
        if len(_http_requests_total) >= 500:
            existing = {existing_key[1] for existing_key in _http_requests_total}
            if group not in existing:
                group = "/api/:other"
        key = (method, group, status)
        _http_requests_total[key] = _http_requests_total.get(key, 0) + 1
        duration_key = (method, group)
        bucket = _http_duration.get(duration_key)
        if bucket is None:
            bucket = [0.0, 0.0]
            _http_duration[duration_key] = bucket
        bucket[0] += duration
        bucket[1] += 1.0


def _escape_label_value(value: Any) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )


def _format_metric_value(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == int(value):
            return str(int(value))
        return f"{value:.6f}".rstrip("0").rstrip(".") or "0"
    return str(value)


def _metric_line(
    name: str,
    labels: dict[str, Any] | None,
    value: Any,
) -> str:
    if labels:
        label_text = ",".join(
            f'{key}="{_escape_label_value(val)}"' for key, val in labels.items()
        )
        return f"{name}{{{label_text}}} {_format_metric_value(value)}"
    return f"{name} {_format_metric_value(value)}"


def _append_metric_header(
    lines: list[str],
    name: str,
    metric_type: str,
    help_text: str,
) -> None:
    lines.append(f"# HELP {name} {help_text}")
    lines.append(f"# TYPE {name} {metric_type}")


def disk_snapshot(settings: Any | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    try:
        usage = shutil.disk_usage(settings.root_dir)
        total = int(usage.total)
        used = int(usage.used)
        free = int(usage.free)
        percent_used = round(used / total * 100, 1) if total > 0 else 0.0
        warn_threshold = int(getattr(settings, "disk_warn_percent", 85))
        critical_threshold = int(getattr(settings, "disk_critical_percent", 95))
        if percent_used >= critical_threshold:
            level = "critical"
        elif percent_used >= warn_threshold:
            level = "warning"
        else:
            level = "ok"
        return {
            "ok": True,
            "total_bytes": total,
            "used_bytes": used,
            "free_bytes": free,
            "percent_used": percent_used,
            "level": level,
            "warn_threshold_percent": warn_threshold,
            "critical_threshold_percent": critical_threshold,
        }
    except Exception as exc:  # 磁盘检查失败不能影响指标接口可用性
        return {
            "ok": False,
            "error": str(exc),
            "total_bytes": 0,
            "used_bytes": 0,
            "free_bytes": 0,
            "percent_used": 0.0,
            "level": "unknown",
            "warn_threshold_percent": int(getattr(settings, "disk_warn_percent", 85)),
            "critical_threshold_percent": int(getattr(settings, "disk_critical_percent", 95)),
        }


def object_store_health() -> dict[str, Any]:
    try:
        health = get_object_store().health()
        if not isinstance(health, dict):
            return {"backend": "unknown", "ready": bool(health), "detail": ""}
        return dict(health)
    except Exception as exc:
        return {"backend": "unknown", "ready": False, "detail": str(exc)[:300]}


def database_ping() -> tuple[bool, str]:
    session = None
    try:
        session = get_session_factory()()
        session.execute(text("SELECT 1"))
        return True, ""
    except Exception as exc:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        return False, str(exc)[:300]
    finally:
        if session is not None:
            session.close()


def _collect_db_metrics() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "status_counts": {status: 0 for status in _KNOWN_RUN_STATUSES},
        "running": 0,
        "queued": 0,
        "storage_objects": 0,
        "storage_bytes": 0,
    }
    session = None
    try:
        session = get_session_factory()()
        session.execute(text("SELECT 1"))
        result["ok"] = True
        for status, count in session.execute(
            select(Run.status, func.count(Run.id)).group_by(Run.status)
        ).all():
            key = str(status or "unknown")
            result["status_counts"][key] = int(count or 0)
        result["running"] = int(
            session.scalar(
                select(func.count(Run.id)).where(
                    Run.status.in_(("starting", "running", "cancelling"))
                )
            )
            or 0
        )
        result["queued"] = int(
            session.scalar(select(func.count(Run.id)).where(Run.status == "queued")) or 0
        )
        stored = session.execute(
            select(func.count(FileRecord.id), func.coalesce(func.sum(FileRecord.size), 0))
        ).one()
        result["storage_objects"] = int(stored[0] or 0)
        result["storage_bytes"] = int(stored[1] or 0)
    except Exception as exc:
        result["ok"] = False
        logger.warning("采集数据库指标失败: %s", exc)
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
    finally:
        if session is not None:
            session.close()
    return result


def render_metrics(settings: Any | None = None) -> str:
    """渲染 Prometheus 文本格式指标；任何依赖失败都降级返回可用部分。"""
    settings = settings or get_settings()
    with _metrics_lock:
        request_items = sorted(_http_requests_total.items())
        duration_items = sorted(_http_duration.items())

    lines: list[str] = []

    _append_metric_header(
        lines,
        "hsi_http_requests_total",
        "counter",
        "HTTP 请求总数",
    )
    for (method, path_group, status), count in request_items:
        lines.append(
            _metric_line(
                "hsi_http_requests_total",
                {"method": method, "path_group": path_group, "status": status},
                count,
            )
        )

    _append_metric_header(
        lines,
        "hsi_http_request_duration_seconds",
        "summary",
        "HTTP 请求耗时（秒）",
    )
    for (method, path_group), (total, count) in duration_items:
        labels = {"method": method, "path_group": path_group}
        lines.append(
            _metric_line("hsi_http_request_duration_seconds_sum", labels, float(total))
        )
        lines.append(
            _metric_line(
                "hsi_http_request_duration_seconds_count", labels, int(count)
            )
        )

    _append_metric_header(lines, "hsi_uptime_seconds", "gauge", "进程运行时长（秒）")
    lines.append(
        _metric_line(
            "hsi_uptime_seconds", None, max(0.0, time.time() - _PROCESS_STARTED_AT)
        )
    )

    resident_memory = 0
    try:
        resident_memory = int(psutil.Process().memory_info().rss)
    except Exception:
        resident_memory = 0
    _append_metric_header(
        lines, "hsi_process_resident_memory_bytes", "gauge", "进程常驻内存（字节）"
    )
    lines.append(
        _metric_line("hsi_process_resident_memory_bytes", None, resident_memory)
    )

    db_metrics = _collect_db_metrics()
    _append_metric_header(lines, "hsi_db_available", "gauge", "数据库是否可用（1/0）")
    lines.append(_metric_line("hsi_db_available", None, 1 if db_metrics["ok"] else 0))
    _append_metric_header(lines, "hsi_db_runs", "gauge", "按状态统计的运行任务数")
    status_counts = db_metrics["status_counts"]
    ordered_statuses = list(_KNOWN_RUN_STATUSES) + sorted(
        status for status in status_counts if status not in _KNOWN_RUN_STATUSES
    )
    for status in ordered_statuses:
        lines.append(
            _metric_line(
                "hsi_db_runs",
                {"status": status},
                int(status_counts.get(status, 0)),
            )
        )

    _append_metric_header(lines, "hsi_storage_objects", "gauge", "文件记录数量")
    lines.append(
        _metric_line("hsi_storage_objects", None, db_metrics["storage_objects"])
    )
    _append_metric_header(lines, "hsi_storage_bytes", "gauge", "文件记录总大小（字节）")
    lines.append(_metric_line("hsi_storage_bytes", None, db_metrics["storage_bytes"]))

    disk = disk_snapshot(settings)
    _append_metric_header(lines, "hsi_disk_free_bytes", "gauge", "数据目录所在磁盘剩余空间（字节）")
    lines.append(_metric_line("hsi_disk_free_bytes", None, int(disk.get("free_bytes", 0))))
    _append_metric_header(lines, "hsi_disk_used_percent", "gauge", "数据目录所在磁盘使用率（百分比）")
    lines.append(
        _metric_line("hsi_disk_used_percent", None, float(disk.get("percent_used", 0.0)))
    )
    _append_metric_header(lines, "hsi_disk_level", "gauge", "磁盘水位级别（1 表示当前级别）")
    disk_level = str(disk.get("level", "unknown"))
    emitted_levels = ("ok", "warning", "critical")
    for level in emitted_levels:
        lines.append(
            _metric_line("hsi_disk_level", {"level": level}, 1 if disk_level == level else 0)
        )
    if disk_level not in emitted_levels:
        lines.append(_metric_line("hsi_disk_level", {"level": disk_level}, 1))

    store = object_store_health()
    _append_metric_header(lines, "hsi_object_store_ready", "gauge", "对象存储是否就绪（1/0）")
    lines.append(
        _metric_line(
            "hsi_object_store_ready", None, 1 if store.get("ready") else 0
        )
    )
    _append_metric_header(lines, "hsi_queue_running", "gauge", "正在运行的队列任务数")
    lines.append(_metric_line("hsi_queue_running", None, db_metrics["running"]))
    _append_metric_header(lines, "hsi_queue_queued", "gauge", "排队中的队列任务数")
    lines.append(_metric_line("hsi_queue_queued", None, db_metrics["queued"]))

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
class ObservabilityMiddleware:
    """纯 ASGI 中间件：请求 ID、可信代理、安全响应头、访问日志与指标。

    使用 ASGI send 包装器而不是缓冲响应，因此不会破坏 SSE/长连接；同时可以
    覆盖路由内抛出的未处理异常（返回带安全头的 500 JSON）。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "")
        raw_headers = scope.get("headers") or []
        request_id = resolve_request_id(_header_from_list(raw_headers, REQUEST_ID_HEADER))
        token = _request_id_var.set(request_id)

        try:
            def header_getter(name: str) -> str:
                return _header_from_list(raw_headers, name)

            client = scope.get("client")
            peer_host = client[0] if client else ""
            real_ip = resolve_client_ip(peer_host, header_getter, settings)
            if real_ip and real_ip != peer_host:
                port = client[1] if client and len(client) > 1 else 0
                scope["client"] = (real_ip, port)

            scheme = str(scope.get("scheme") or "http")
            forwarded_proto = trusted_forwarded_proto(
                peer_host, header_getter("x-forwarded-proto"), settings
            )
            additions = build_security_headers(settings, path, scheme, forwarded_proto)
            additions = list(additions) + [
                (REQUEST_ID_HEADER.encode("ascii"), request_id.encode("latin-1"))
            ]

            state: dict[str, Any] = {"started": False, "status": 500}
            started = time.perf_counter()

            async def send_wrapper(message):
                if message.get("type") == "http.response.start":
                    state["started"] = True
                    state["status"] = int(message.get("status", 200))
                    message = dict(message)
                    message["headers"] = merge_asgi_headers(
                        message.get("headers") or (), additions
                    )
                await send(message)

            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                logger.exception(
                    "处理请求时发生未捕获异常: %s %s request_id=%s",
                    method,
                    path,
                    request_id,
                )
                if state["started"]:
                    raise
                body = json.dumps(
                    {"detail": "服务器内部错误", "request_id": request_id},
                    ensure_ascii=False,
                ).encode("utf-8")
                await send_wrapper(
                    {
                        "type": "http.response.start",
                        "status": 500,
                        "headers": [
                            (b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    }
                )
                await send_wrapper({"type": "http.response.body", "body": body})
            finally:
                duration = max(0.0, time.perf_counter() - started)
                status = int(state["status"]) if state["started"] else 500
                current_client = scope.get("client")
                client_host = current_client[0] if current_client else peer_host
                try:
                    record_http_request(
                        method, normalize_path_group(path), status, duration
                    )
                except Exception:
                    logger.exception("记录 HTTP 指标失败")
                try:
                    _write_access_log(
                        settings,
                        method=method,
                        path=path,
                        status=status,
                        duration_seconds=duration,
                        client_ip=client_host,
                        request_id=request_id,
                    )
                except Exception:
                    logger.exception("写入访问日志失败")
        finally:
            _request_id_var.reset(token)


# ---------------------------------------------------------------------------
# Health / security posture
# ---------------------------------------------------------------------------
def scheduler_snapshot() -> dict[str, Any]:
    try:
        scheduler = get_scheduler()
        running_value = getattr(scheduler, "is_running", None)
        if running_value is None:
            thread = getattr(scheduler, "_thread", None)
            running = bool(thread is not None and thread.is_alive())
        else:
            running = bool(running_value)
        return {"ok": True, "running": running}
    except Exception as exc:
        return {"ok": False, "running": False, "error": str(exc)[:300]}


def collect_detailed_health(settings: Any | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    db_ok = False
    db_detail = ""
    queue_running = 0
    queue_queued = 0
    session = None
    try:
        session = get_session_factory()()
        session.execute(text("SELECT 1"))
        db_ok = True
        db_detail = "ok"
        queue_running = int(
            session.scalar(
                select(func.count(Run.id)).where(
                    Run.status.in_(("starting", "running", "cancelling"))
                )
            )
            or 0
        )
        queue_queued = int(
            session.scalar(select(func.count(Run.id)).where(Run.status == "queued")) or 0
        )
    except Exception as exc:
        db_ok = False
        # 不在匿名健康检查中暴露数据库路径/连接串/原始异常文本。
        db_detail = f"error: {type(exc).__name__}"
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
    finally:
        if session is not None:
            session.close()

    store = object_store_health()
    store_ok = bool(store.get("ready"))
    disk = disk_snapshot(settings)
    disk_ok = bool(disk.get("ok")) and disk.get("level") != "critical"
    scheduler = scheduler_snapshot()
    scheduler.update({"running_runs": queue_running, "queued_runs": queue_queued})

    checks = {
        "database": {"ok": db_ok, "detail": db_detail or ("ok" if db_ok else "error")},
        "object_store": {
            "ok": store_ok,
            "backend": store.get("backend", "unknown"),
            "detail": store.get("detail", "") if store_ok else "unavailable",
        },
        "scheduler": scheduler,
        "disk": {
            "ok": disk_ok,
            "level": disk.get("level", "unknown"),
            "percent_used": disk.get("percent_used", 0.0),
            "free_bytes": disk.get("free_bytes", 0),
            "warn_threshold_percent": disk.get("warn_threshold_percent", 85),
            "critical_threshold_percent": disk.get("critical_threshold_percent", 95),
        },
    }
    if not disk.get("ok"):
        checks["disk"]["error"] = disk.get("error", "disk check failed")

    overall_ok = db_ok and store_ok and disk_ok and bool(scheduler.get("ok", True))
    return {"ok": overall_ok, "checks": checks}


def security_posture(settings: Any | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    warnings: list[str] = []
    if bool(settings.auth_disabled):
        warnings.append("认证已禁用（HISPLATFORM_AUTH_DISABLED=true），仅适用于本地测试，请勿用于生产环境")
    if not bool(settings.auth_cookie_secure):
        warnings.append(
            "认证 Cookie 未启用 Secure 标志（HISPLATFORM_AUTH_COOKIE_SECURE=false），请在生产 HTTPS 环境启用"
        )
    exposed_host = str(settings.api_host).strip() in {"0.0.0.0", "::", ""}
    if exposed_host:
        if not bool(settings.auth_cookie_secure):
            warnings.append(
                f"服务监听所有网卡（HISPLATFORM_API_HOST={settings.api_host}）且 Cookie 未启用 Secure，"
                "存在会话劫持风险，请启用 HTTPS 并设置 HISPLATFORM_AUTH_COOKIE_SECURE=true"
            )
        if bool(settings.metrics_enabled) and not str(settings.metrics_token or "").strip():
            warnings.append(
                f"服务监听所有网卡（HISPLATFORM_API_HOST={settings.api_host}）且未配置 "
                "HISPLATFORM_METRICS_TOKEN，/metrics 仅允许本机回环地址访问"
            )
        if not parse_trusted_proxies(settings):
            warnings.append(
                f"服务监听所有网卡（HISPLATFORM_API_HOST={settings.api_host}）但未配置 "
                "HISPLATFORM_TRUSTED_PROXIES，反向代理部署时可能无法识别真实客户端 IP"
            )
    if bool(settings.auth_cookie_secure) and not parse_trusted_proxies(settings):
        warnings.append(
            "已启用 HTTPS Cookie Secure，但未配置 HISPLATFORM_TRUSTED_PROXIES；"
            "如通过同机 nginx 反向代理，请设置为本机回环地址（127.0.0.1）以识别真实客户端 IP"
        )
    if not bool(settings.rate_limit_enabled):
        warnings.append("通用 API 限流已关闭（HISPLATFORM_RATE_LIMIT_ENABLED=false）")
    if not bool(settings.security_headers_enabled):
        warnings.append("安全响应头已关闭（HISPLATFORM_SECURITY_HEADERS_ENABLED=false）")
    if str(settings.model_runtime).strip().lower() == "host":
        warnings.append(
            "模型运行时为 host 模式（HISPLATFORM_MODEL_RUNTIME=host），请确认服务器隔离与资源限制"
        )
    return {
        "api_host": settings.api_host,
        "auth_disabled": bool(settings.auth_disabled),
        "cookie_secure": bool(settings.auth_cookie_secure),
        "security_headers_enabled": bool(settings.security_headers_enabled),
        "csp_enabled": bool(
            settings.security_headers_enabled
            and str(settings.content_security_policy or "").strip()
        ),
        "hsts_enabled": bool(settings.hsts_enabled),
        "trusted_proxies_configured": bool(parse_trusted_proxies(settings)),
        "metrics_enabled": bool(settings.metrics_enabled),
        "metrics_token_configured": bool(str(settings.metrics_token or "").strip()),
        "rate_limit_enabled": bool(settings.rate_limit_enabled),
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Alerting
# ---------------------------------------------------------------------------
_alert_lock = threading.Lock()
_alert_last_sent: dict[str, float] = {}
_alert_worker_lock = threading.Lock()
_shared_alert_worker: "AlertWorker | None" = None


def _now() -> float:
    """告警节流时钟，便于测试 monkeypatch。"""
    return time.monotonic()


def reset_alert_throttle() -> None:
    with _alert_lock:
        _alert_last_sent.clear()


def collect_alerts(settings: Any | None = None) -> list[dict[str, Any]]:
    """执行一次健康检查并生成告警列表（不发送 Webhook）。"""
    settings = settings or get_settings()
    alerts: list[dict[str, Any]] = []

    disk = disk_snapshot(settings)
    if not disk.get("ok"):
        alerts.append(
            {
                "type": "disk",
                "level": "critical",
                "title": "磁盘状态检查失败",
                "message": f"无法读取数据目录磁盘信息: {disk.get('error', '')}",
                "details": {
                    "root_dir": str(settings.root_dir),
                    "error": disk.get("error", ""),
                },
            }
        )
    else:
        level = disk.get("level")
        if level == "critical":
            alerts.append(
                {
                    "type": "disk",
                    "level": "critical",
                    "title": "磁盘空间严重不足",
                    "message": (
                        f"磁盘已使用 {disk.get('percent_used', 0):.1f}%，剩余 "
                        f"{disk.get('free_bytes', 0)} 字节，请立即清理或迁移数据"
                    ),
                    "details": {
                        "percent_used": disk.get("percent_used"),
                        "free_bytes": disk.get("free_bytes"),
                        "total_bytes": disk.get("total_bytes"),
                        "threshold_percent": disk.get("critical_threshold_percent"),
                    },
                }
            )
        elif level == "warning":
            alerts.append(
                {
                    "type": "disk",
                    "level": "warning",
                    "title": "磁盘空间不足",
                    "message": (
                        f"磁盘已使用 {disk.get('percent_used', 0):.1f}%，剩余 "
                        f"{disk.get('free_bytes', 0)} 字节，建议尽快清理"
                    ),
                    "details": {
                        "percent_used": disk.get("percent_used"),
                        "free_bytes": disk.get("free_bytes"),
                        "total_bytes": disk.get("total_bytes"),
                        "threshold_percent": disk.get("warn_threshold_percent"),
                    },
                }
            )

    store = object_store_health()
    if not store.get("ready"):
        alerts.append(
            {
                "type": "object_store",
                "level": "critical",
                "title": "对象存储不可用",
                "message": (
                    f"对象存储后端 {store.get('backend', 'unknown')} 未就绪: "
                    f"{store.get('detail', '')}"
                ),
                "details": {
                    "backend": store.get("backend", "unknown"),
                    "detail": store.get("detail", ""),
                },
            }
        )

    db_ok, db_detail = database_ping()
    if not db_ok:
        alerts.append(
            {
                "type": "database",
                "level": "critical",
                "title": "数据库不可用",
                "message": f"数据库连接检查失败: {db_detail}",
                "details": {"error": db_detail},
            }
        )

    return alerts


def _send_alert_webhook(url: str, alert: dict[str, Any]) -> None:
    payload = {
        "type": alert.get("type", ""),
        "level": alert.get("level", ""),
        "title": alert.get("title", ""),
        "message": alert.get("message", ""),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "details": alert.get("details") or {},
    }
    try:
        response = httpx.post(url, json=payload, timeout=5)
        status = getattr(response, "status_code", None)
        if isinstance(status, int) and status >= 400:
            logger.warning(
                "告警 Webhook 返回异常状态 %s: type=%s level=%s",
                status,
                payload["type"],
                payload["level"],
            )
    except Exception:
        logger.warning(
            "告警 Webhook 发送失败: type=%s level=%s",
            payload["type"],
            payload["level"],
            exc_info=True,
        )


def run_alert_check(
    settings: Any | None = None,
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """执行一次告警检查，按 key 节流后发送 Webhook，并返回检测到的 alert 列表。"""
    settings = settings or get_settings()
    alerts = collect_alerts(settings)
    url = str(getattr(settings, "alert_webhook_url", "") or "").strip()
    min_interval = int(getattr(settings, "alert_min_interval_seconds", 300) or 0)
    current = _now() if now is None else float(now)

    for alert in alerts:
        if not url:
            logger.warning(
                "告警[%s] %s: %s",
                alert.get("level"),
                alert.get("title"),
                alert.get("message"),
            )
            continue
        key = f"{alert.get('type')}:{alert.get('level')}"
        with _alert_lock:
            last = _alert_last_sent.get(key)
            if last is not None and min_interval > 0 and current - last < min_interval:
                continue
            _alert_last_sent[key] = current
        _send_alert_webhook(url, alert)
    return alerts


class AlertWorker:
    """守护线程：启动后立即执行一次告警检查，之后按配置周期执行。"""

    def __init__(self, interval_seconds: float | None = None) -> None:
        if interval_seconds is None:
            settings = get_settings()
            interval_seconds = getattr(settings, "alert_check_interval_seconds", 60)
        self.interval_seconds = max(0.05, float(interval_seconds or 60))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._stop_timed_out = False

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def stop_timed_out(self) -> bool:
        return bool(self._stop_timed_out and self.is_running)

    def _execute(self) -> list[dict[str, Any]] | None:
        try:
            return run_alert_check()
        except Exception:
            logger.exception("告警检查执行失败")
            return None

    def _loop(self) -> None:
        self._execute()
        while not self._stop_event.wait(self.interval_seconds):
            self._execute()

    def start(self) -> "AlertWorker":
        global _shared_alert_worker
        with _alert_worker_lock:
            active = _shared_alert_worker
            if active is not None and active is not self and active.is_running:
                logger.info("AlertWorker 已运行，复用现有实例")
                return active
            if self.is_running:
                return self
            self._stop_timed_out = False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="hsi-alert-worker",
                daemon=True,
            )
            self._thread.start()
            _shared_alert_worker = self
            logger.info("AlertWorker 已启动（interval=%.1fs）", self.interval_seconds)
            return self

    def stop(self, timeout: float = 10.0) -> bool:
        global _shared_alert_worker
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, float(timeout)))
            if thread.is_alive():
                self._stop_timed_out = True
                logger.warning(
                    "AlertWorker 在 %.1fs 内未停止，保留线程引用", timeout
                )
                return False
        self._thread = None
        self._stop_timed_out = False
        with _alert_worker_lock:
            if _shared_alert_worker is self:
                _shared_alert_worker = None
        logger.info("AlertWorker 已停止")
        return True


def start_alert_worker(interval_seconds: float | None = None) -> AlertWorker:
    global _shared_alert_worker
    with _alert_worker_lock:
        worker = _shared_alert_worker
        if worker is None:
            worker = AlertWorker(interval_seconds=interval_seconds)
            _shared_alert_worker = worker
        elif interval_seconds is not None and not worker.is_running:
            worker.interval_seconds = max(0.05, float(interval_seconds))
    return worker.start()


def stop_alert_worker(timeout: float = 10.0) -> bool:
    global _shared_alert_worker
    with _alert_worker_lock:
        worker = _shared_alert_worker
    if worker is None:
        return True
    stopped = worker.stop(timeout=timeout)
    if stopped:
        with _alert_worker_lock:
            if _shared_alert_worker is worker:
                _shared_alert_worker = None
    return stopped
