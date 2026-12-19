from __future__ import annotations

import os
import re

try:  # Windows 没有 pwd；只用于读取 /proc
    import pwd  # type: ignore
except ImportError:
    pwd = None

import shutil
import subprocess
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Comparison, Dataset, DatasetVersion, FileRecord, ModelAsset, ModelRegistry, Run, RunGroup, User
from ..services.app_settings import get_app_settings, setting_schema, update_app_settings
from ..services.auth import require_admin
from ..services.model_registry import native_training_schema
from ..services.object_store import get_object_store
from ..services.observability import security_posture
from .serializers import run_summary

router = APIRouter(prefix="/api", tags=["system"])


def gpu_info() -> list[dict]:
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,memory.used,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    rows = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 6:
            continue
        try:
            rows.append(
                {
                    "index": int(parts[0]),
                    "name": parts[1],
                    "memory_total_mb": int(float(parts[2])),
                    "memory_used_mb": int(float(parts[3])),
                    "utilization": int(float(parts[4])),
                    "temperature_c": int(float(parts[5])),
                }
            )
        except ValueError:
            continue
    return rows


def _gpu_processes(session: Session) -> dict[int, list[dict]]:
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        )
    except Exception:
        return {}
    try:
        gpu_rows = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=index,uuid", "--format=csv,noheader"],
            text=True,
            timeout=5,
        )
    except Exception:
        return {}
    uuid_to_index: dict[str, int] = {}
    for line in gpu_rows.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit():
            uuid_to_index[parts[1]] = int(parts[0])

    result: dict[int, list[dict]] = {}
    runs_by_id = {
        run.id: run
        for run in session.scalars(select(Run).where(Run.status.in_(["starting", "running", "cancelling"]))).all()
    }
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4 or not parts[1].isdigit():
            continue
        gpu_index = uuid_to_index.get(parts[0])
        pid = int(parts[1])
        if gpu_index is None:
            continue
        try:
            user = pwd.getpwuid(os.stat(f"/proc/{pid}").st_uid).pw_name if pwd else "unknown"
        except (OSError, KeyError):
            user = "unknown"
        command = ""
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
        except OSError:
            pass
        match = re.search(r"--run-id[ =](\d+)", command)
        run = runs_by_id.get(int(match.group(1))) if match else None
        result.setdefault(gpu_index, []).append({
            "pid": pid,
            "user": user,
            "process_name": parts[2],
            "used_memory_mb": int(float(parts[3])) if parts[3].replace(".", "", 1).isdigit() else 0,
            "command": command[:300],
            "run_id": run.id if run else None,
            "run_name": run.name if run else None,
            "run_status": run.status if run else None,
        })
    return result


def gpu_detail(index: int, session: Session) -> dict:
    gpu = next((item for item in gpu_info() if item["index"] == index), None)
    if gpu is None:
        raise HTTPException(404, "GPU not found")
    processes = _gpu_processes(session).get(index, [])
    gpu["processes"] = processes
    gpu["process_count"] = len(processes)
    return gpu


def _counts(session: Session) -> dict:
    return {
        "datasets": int(session.scalar(
            select(func.count(Dataset.id)).where(Dataset.deleted_at.is_(None))
        ) or 0),
        "dataset_versions": int(session.scalar(
            select(func.count(DatasetVersion.id))
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .where(Dataset.deleted_at.is_(None))
        ) or 0),
        "models": int(session.scalar(
            select(func.count(ModelRegistry.id)).where(ModelRegistry.deleted_at.is_(None))
        ) or 0),
        "model_assets": int(session.scalar(select(func.count(ModelAsset.id))) or 0),
        "runs": int(session.scalar(select(func.count(Run.id))) or 0),
        "running": int(
            session.scalar(select(func.count(Run.id)).where(Run.status.in_(["starting", "running", "cancelling"])))
            or 0
        ),
        "queued": int(session.scalar(select(func.count(Run.id)).where(Run.status == "queued")) or 0),
        "completed": int(session.scalar(select(func.count(Run.id)).where(Run.status == "completed")) or 0),
        "failed": int(session.scalar(select(func.count(Run.id)).where(Run.status == "failed")) or 0),
        "groups": int(session.scalar(select(func.count(RunGroup.id))) or 0),
        "comparisons": int(session.scalar(select(func.count(Comparison.id))) or 0),
    }


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _format_bytes(value: int | float) -> str:
    size = float(value or 0)
    units = ("B", "KB", "MB", "GB", "TB")
    unit = units[0]
    for unit in units:
        if abs(size) < 1024 or unit == units[-1]:
            break
        size /= 1024
    if unit == "B":
        return f"{int(size)} B"
    return f"{size:.1f} {unit}"


def _storage(session: Session) -> dict:
    settings = get_settings()
    store = get_object_store()
    db_size = 0
    if settings.database_url.startswith("sqlite:///"):
        db_path = Path(settings.database_url.replace("sqlite:///", "", 1))
        if db_path.is_file():
            db_size = db_path.stat().st_size
    stored = session.execute(
        select(func.count(FileRecord.id), func.coalesce(func.sum(FileRecord.size), 0))
    ).one()
    warnings: list[str] = []
    try:
        usage = shutil.disk_usage(settings.root_dir)
        total = int(usage.total)
        used = int(usage.used)
        free = int(usage.free)
        percent_used = round(used / total * 100, 1) if total > 0 else 0.0
        warn_threshold = int(settings.disk_warn_percent)
        critical_threshold = int(settings.disk_critical_percent)
        if percent_used >= critical_threshold:
            level = "critical"
        elif percent_used >= warn_threshold:
            level = "warning"
        else:
            level = "ok"
        disk = {
            "total": total,
            "used": used,
            "free": free,
            "percent_used": percent_used,
            "level": level,
            "warn_threshold_percent": warn_threshold,
            "critical_threshold_percent": critical_threshold,
        }
        if level == "critical":
            warnings.append(
                f"磁盘空间严重不足：已使用 {percent_used:.1f}%（剩余 {_format_bytes(free)}），请立即清理或迁移数据"
            )
        elif level == "warning":
            warnings.append(
                f"磁盘空间不足：已使用 {percent_used:.1f}%（剩余 {_format_bytes(free)}），建议尽快清理"
            )
    except Exception:
        disk = {}
    return {
        "backend": store.health(),
        "database_bytes": db_size,
        "object_count": int(stored[0] or 0),
        "object_bytes": int(stored[1] or 0),
        "disk": disk,
        "warnings": warnings,
        "paths": {
            "root": ".",
            "var": "var",
            "cache": _relative(settings.cache_dir, settings.root_dir),
            "work": _relative(settings.work_dir, settings.root_dir),
        },
    }


def _tmux_sessions(session: Session) -> dict:
    available = bool(shutil.which("tmux"))
    sessions = []
    if available:
        try:
            output = subprocess.check_output(
                [
                    "tmux", "list-sessions", "-F",
                    "#{session_name}\t#{session_created}\t#{session_attached}\t#{session_windows}",
                ],
                text=True,
                timeout=5,
                stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError):
            output = ""
        runs = {
            run.tmux_session: run
            for run in session.scalars(select(Run).where(Run.tmux_session.isnot(None))).all()
        }
        for line in output.splitlines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            name = parts[0]
            run = runs.get(name)
            owner = session.get(User, run.owner_id) if run and run.owner_id else None
            sessions.append({
                "name": name,
                "created_at": int(parts[1]) if parts[1].isdigit() else None,
                "attached": parts[2] == "1",
                "windows": int(parts[3]) if parts[3].isdigit() else 0,
                "run_id": run.id if run else None,
                "run_name": run.name if run else None,
                "run_status": run.status if run else None,
                "owner": {
                    "id": owner.id,
                    "username": owner.username,
                    "display_name": owner.display_name,
                } if owner else None,
            })
    return {"available": available, "sessions": sorted(sessions, key=lambda item: item["name"])}


@router.get("/system/tmux")
def tmux_sessions(session: Session = Depends(get_db)):
    return _tmux_sessions(session)


@router.get("/system")
def system_info(session: Session = Depends(get_db)):
    settings = get_settings()
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "counts": _counts(session),
        "storage": _storage(session),
        "gpus": gpu_info(),
        "settings": {
            "max_concurrent_runs": settings.max_concurrent_runs,
            "default_device": settings.default_device,
            "model_runtime": settings.model_runtime,
            "docker_image": settings.docker_image,
            "dataset_source_root": str(settings.dataset_source_root),
            "external_repos_root": str(settings.external_repos_root),
            "api_host": settings.api_host,
            "api_port": settings.api_port,
        },
        "security": security_posture(settings),
    }


@router.get("/gpus")
def gpus():
    return gpu_info()


@router.get("/gpus/{index}")
def gpu_detail_endpoint(index: int, session: Session = Depends(get_db)):
    return gpu_detail(index, session)


@router.get("/storage")
def storage(session: Session = Depends(get_db)):
    return _storage(session)


@router.get("/meta/training-schema")
def training_schema():
    return {
        "native": native_training_schema(),
        "metrics": ["oa", "aa", "kappa"],
        "statuses": ["queued", "starting", "running", "cancelling", "completed", "failed", "cancelled"],
    }


def _activity_date_expressions(dialect_name: str | None):
    """Return (day_expr, year_expr) group expressions for the active dialect."""
    name = (dialect_name or "").lower()
    if name in {"postgres", "postgresql"}:
        return (
            func.to_char(Run.created_at, "YYYY-MM-DD"),
            func.to_char(Run.created_at, "YYYY"),
        )
    return (
        func.strftime("%Y-%m-%d", Run.created_at),
        func.strftime("%Y", Run.created_at),
    )


def _run_activity(session: Session, owner_id: int | None = None) -> dict:
    today = date.today()
    year = today.year
    start = datetime(year, 1, 1, tzinfo=timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    owner_filter = [Run.owner_id == owner_id] if owner_id is not None else []
    dialect_name = getattr(getattr(session.get_bind(), "dialect", None), "name", "sqlite")
    day_expr, year_expr = _activity_date_expressions(dialect_name)
    rows = session.execute(
        select(day_expr, func.count(Run.id))
        .where(Run.created_at >= start, Run.created_at < end, *owner_filter)
        .group_by(day_expr)
    ).all()
    daily = {str(day): int(count) for day, count in rows if day}
    monthly = [0] * 12
    active_days = []
    for day_text, count in daily.items():
        if count <= 0:
            continue
        day = date.fromisoformat(day_text)
        monthly[day.month - 1] += count
        active_days.append(day)
    active_days.sort()
    longest_streak = 0
    current_streak = 0
    previous_day = None
    for day in active_days:
        if previous_day is not None and (day - previous_day).days == 1:
            current_streak += 1
        else:
            current_streak = 1
        longest_streak = max(longest_streak, current_streak)
        previous_day = day
    total = sum(daily.values())
    peak_day = None
    if daily:
        peak_text, peak_count = max(daily.items(), key=lambda item: item[1])
        peak_day = {"date": peak_text, "count": int(peak_count)}

    yearly_rows = session.execute(
        select(year_expr, func.count(Run.id))
        .where(*owner_filter)
        .group_by(year_expr)
    ).all()
    yearly_map = {int(value): int(count) for value, count in yearly_rows if value}
    yearly = [
        {"year": item_year, "count": yearly_map.get(item_year, 0)}
        for item_year in range(year - 4, year + 1)
    ]

    previous_start = datetime(year - 1, 1, 1, tzinfo=timezone.utc)
    try:
        previous_end = datetime(year - 1, today.month, today.day, tzinfo=timezone.utc) + timedelta(days=1)
    except ValueError:
        previous_end = datetime(year - 1, 12, 31, tzinfo=timezone.utc) + timedelta(days=1)
    previous_total = int(session.scalar(
        select(func.count(Run.id)).where(
            Run.created_at >= previous_start,
            Run.created_at < previous_end,
            *owner_filter,
        )
    ) or 0)
    delta_percent = None
    if previous_total > 0:
        delta_percent = (total - previous_total) / previous_total * 100

    return {
        "year": year,
        "total": total,
        "previous_total": previous_total,
        "delta_percent": delta_percent,
        "daily": daily,
        "monthly": [{"month": index + 1, "count": count} for index, count in enumerate(monthly)],
        "yearly": yearly,
        "active_days": len(active_days),
        "longest_streak": longest_streak,
        "peak_day": peak_day,
    }


def _activity_users(session: Session) -> list[dict]:
    users = session.scalars(
        select(User).where(User.is_active.is_(True)).order_by(User.username)
    ).all()
    return [
        {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "activity": _run_activity(session, user.id),
        }
        for user in users
    ]


@router.get("/dashboard")
def dashboard(session: Session = Depends(get_db)):
    recent = session.scalars(select(Run).order_by(Run.id.desc()).limit(8)).all()
    running = session.scalars(
        select(Run).where(Run.status.in_(["queued", "starting", "running", "cancelling"])).order_by(Run.id)
    ).all()
    completed = session.scalars(
        select(Run).where(Run.status == "completed").order_by(Run.id.desc()).limit(200)
    ).all()
    best = sorted(
        [run for run in completed if (run.summary or {}).get("metrics", {}).get("oa") is not None],
        key=lambda run: (run.summary or {}).get("metrics", {}).get("oa", -1),
        reverse=True,
    )[:8]
    return {
        "counts": _counts(session),
        "activity": _run_activity(session),
        "activity_users": _activity_users(session),
        "storage": _storage(session),
        "gpus": gpu_info(),
        "tmux": _tmux_sessions(session),
        "recent_runs": [run_summary(session, run) for run in recent],
        "running_runs": [run_summary(session, run) for run in running],
        "best_runs": [run_summary(session, run) for run in best],
    }


@router.get("/settings")
def platform_settings(
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    return {"values": get_app_settings(session), "schema": setting_schema()}


@router.patch("/settings")
def patch_platform_settings(
    payload: dict,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    try:
        values = update_app_settings(session, payload, user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"values": values, "schema": setting_schema()}
