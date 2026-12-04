from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import (
    Dataset,
    DatasetVersion,
    ModelAsset,
    ModelRegistry,
    Paper,
    PaperTag,
    Run,
)
from ..adapters import load_adapter_files
from ..papers import duplicate_groups


def _count(session: Session, model, *where) -> int:
    statement = select(func.count()).select_from(model)
    if where:
        statement = statement.where(*where)
    return int(session.scalar(statement) or 0)


def platform_overview(session: Session) -> dict[str, Any]:
    status_rows = session.execute(
        select(Run.status, func.count()).group_by(Run.status)
    ).all()
    statuses = {str(status): int(count) for status, count in status_rows}
    missing_papers = _count(
        session,
        Paper,
        (Paper.doi == "") | (Paper.venue == "") | (Paper.year.is_(None)) | (Paper.authors == ""),
    )
    return {
        "datasets": _count(session, Dataset, Dataset.deleted_at.is_(None)),
        "dataset_versions": _count(session, DatasetVersion),
        "models": _count(session, ModelRegistry, ModelRegistry.deleted_at.is_(None)),
        "model_assets": _count(session, ModelAsset),
        "papers": _count(session, Paper),
        "papers_missing_metadata": missing_papers,
        "runs": sum(statuses.values()),
        "runs_by_status": statuses,
        "running": statuses.get("running", 0),
        "queued": statuses.get("queued", 0),
        "completed": statuses.get("completed", 0),
        "failed": statuses.get("failed", 0),
        "recent_runs": [
            {
                "id": run.id,
                "name": run.name,
                "status": run.status,
                "model": run.model_record.name if run.model_record else "",
                "dataset": run.dataset_version.dataset.name
                if run.dataset_version and run.dataset_version.dataset
                else "",
                "oa": (run.metrics or {}).get("oa"),
                "created_at": run.created_at.isoformat() if run.created_at else None,
            }
            for run in session.scalars(select(Run).order_by(Run.id.desc()).limit(8)).all()
        ],
        "adapters": len(load_adapter_files(get_settings().adapters_dir)),
    }


def platform_health(session: Session) -> dict[str, Any]:
    overview = platform_overview(session)
    issues: list[dict[str, Any]] = []
    recommendations: list[str] = []

    if overview["papers_missing_metadata"]:
        issues.append({
            "severity": "warning",
            "area": "文献",
            "message": f"{overview['papers_missing_metadata']} 篇论文缺少 DOI、期刊、年份或作者",
            "action": "让 agent 执行文献自动补全（adapt_literature_batch）",
            "link": "/papers",
        })
    inactive = session.scalars(
        select(Paper).where(Paper.status == "unread").order_by(Paper.id.desc()).limit(5)
    ).all()
    if inactive:
        issues.append({
            "severity": "info",
            "area": "文献",
            "message": f"有 {_count(session, Paper, Paper.status == 'unread')} 篇论文仍是未读状态",
            "action": "挑一篇加入阅读队列",
            "link": "/papers",
        })

    bad_versions = session.execute(
        select(Dataset.name, DatasetVersion.status)
        .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
        .where(DatasetVersion.status != "ready", Dataset.deleted_at.is_(None))
        .limit(10)
    ).all()
    for name, status in bad_versions:
        issues.append({
            "severity": "warning",
            "area": "数据集",
            "message": f"{name} 的最新版本状态为 {status}",
            "action": "用 agent 分析该数据集并生成桥接或补齐 ground truth",
            "link": "/datasets",
        })

    failed_recent = _count(
        session,
        Run,
        Run.status == "failed",
        Run.created_at >= datetime.now(timezone.utc) - timedelta(days=7),
    )
    if failed_recent:
        issues.append({
            "severity": "warning",
            "area": "实验",
            "message": f"最近 7 天有 {failed_recent} 个失败实验",
            "action": "让 agent 汇总失败原因并给出重试建议",
            "link": "/runs?status=failed",
        })
    if overview["running"] or overview["queued"]:
        issues.append({
            "severity": "info",
            "area": "实验",
            "message": f"当前 {overview['running']} 个训练中、{overview['queued']} 个排队",
            "action": "查看当前队列",
            "link": "/runs",
        })
    if overview["completed"] >= 3:
        recommendations.append("用对比中心比较同数据集上完成实验最好的 2–4 个模型")
    if overview["papers"] >= 5:
        recommendations.append("打开知识库，查看高频作者/期刊/关键词，寻找下一组实验假设")

    stuck_models = session.scalars(
        select(ModelRegistry)
        .where(
            ModelRegistry.status.in_(["failed", "error", "needs_env", "missing"]),
            ModelRegistry.deleted_at.is_(None),
        )
        .limit(10)
    ).all()
    for model in stuck_models:
        issues.append({
            "severity": "warning",
            "area": "模型",
            "message": f"{model.name} 状态为 {model.status}",
            "action": "让 agent 分析适配器或运行 doctor",
            "link": f"/models/{model.id}",
        })

    try:
        duplicates = duplicate_groups(session)
    except Exception:
        duplicates = []
    if duplicates:
        issues.append({
            "severity": "warning",
            "area": "文献",
            "message": f"检测到 {len(duplicates)} 组疑似重复文献",
            "action": "在论文库中核对重复项",
            "link": "/papers",
        })

    score = max(0, 100 - 12 * len([item for item in issues if item["severity"] == "warning"]))
    return {
        "score": score,
        "overview": overview,
        "issues": issues,
        "recommendations": recommendations,
    }


def knowledge_summary(session: Session) -> dict[str, Any]:
    papers = session.scalars(select(Paper).order_by(Paper.id.desc())).all()
    authors: Counter[str] = Counter()
    venues: Counter[str] = Counter()
    years: Counter[str] = Counter()
    for paper in papers:
        for name in re.split(r"[,;，；]|\band\b", paper.authors or ""):
            name = re.sub(r"\bet\s+al\.?", "", name, flags=re.I).strip(" .-")
            if len(name) >= 2:
                authors[" ".join(name.split())] += 1
        if paper.venue:
            venues[paper.venue] += 1
        if paper.year:
            years[str(paper.year)] += 1
    missing = _count(
        session,
        Paper,
        (Paper.doi == "") | (Paper.venue == "") | (Paper.year.is_(None)) | (Paper.authors == ""),
    )
    return {
        "papers": len(papers),
        "papers_missing_metadata": missing,
        "top_authors": authors.most_common(10),
        "top_venues": venues.most_common(10),
        "years": sorted(years.items()),
        "tags": [
            {"name": name, "count": int(count)}
            for name, count in session.execute(
                select(PaperTag.name, func.count())
                .group_by(PaperTag.name)
                .order_by(func.count().desc())
                .limit(12)
            ).all()
        ],
    }


def recommend_experiments(session: Session, dataset_id: int | None = None) -> dict[str, Any]:
    specs = load_adapter_files(get_settings().adapters_dir)
    datasets = session.scalars(
        select(Dataset)
        .where(Dataset.deleted_at.is_(None))
        .order_by(Dataset.name)
        .limit(50)
    ).all()
    if dataset_id is not None:
        datasets = [item for item in datasets if item.id == dataset_id]
    recommendations = []
    for dataset in datasets:
        models = []
        for spec in specs:
            if not spec.accepts_dataset(dataset.slug):
                continue
            best = session.scalar(
                select(Run)
                .where(Run.status == "completed", Run.model_record.has(slug=spec.slug))
                .order_by(Run.id.desc())
                .limit(1)
            )
            models.append({
                "model": spec.name,
                "slug": spec.slug,
                "tried": best is not None,
                "last_run_id": best.id if best else None,
                "last_oa": (best.metrics or {}).get("oa") if best else None,
            })
        tried = [item for item in models if item["tried"]]
        untried = [item for item in models if not item["tried"]]
        recommendations.append({
            "dataset": {"id": dataset.id, "slug": dataset.slug, "name": dataset.name},
            "supported_models": len(models),
            "tried_models": len(tried),
            "untried_sample": [item["model"] for item in untried[:6]],
            "suggestion": (
                "优先补齐未尝试的强基线，再对已完成模型做多种子重复"
                if untried else "该数据集上的模型已覆盖，建议做超参或多种子对比"
            ),
        })
    return {"items": recommendations[:20]}
