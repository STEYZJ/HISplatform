from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select

from .api.serializers import dataset_summary, model_summary, paper_summary, run_summary
from .config import get_settings
from .db import get_session_factory, init_db
from .models import Dataset, ModelRegistry, Paper, Run, utcnow
from .schemas import PaperUpdate
from .services.adapters import doctor, load_adapter
from .services.agent.agent_datasets import (
    dataset_compatibility,
    prepare_bridge_for_adapter,
)
from .services.agent.agent_models import adapter_analysis
from .services.agent.health import knowledge_summary, platform_health, platform_overview
from .services.agent.literature import enrich_paper, missing_fields, paper_content_excerpt
from .services.model_registry import sync_all_models
from .services.papers import apply_update
from .services.retention import run_retention


def _json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _session():
    init_db()
    return get_session_factory()()


def _paper(session, paper_id: int) -> Paper:
    paper = session.get(Paper, paper_id)
    if paper is None:
        raise SystemExit(f"论文不存在: {paper_id}")
    return paper


def _models(session):
    return session.scalars(
        select(ModelRegistry).where(ModelRegistry.deleted_at.is_(None))
    ).all()


def cmd_overview(args) -> None:
    with _session() as session:
        _json(platform_overview(session))


def cmd_health(args) -> None:
    with _session() as session:
        _json(platform_health(session))


def cmd_papers_missing(args) -> None:
    with _session() as session:
        rows = session.scalars(
            select(Paper)
            .where(
                or_(
                    Paper.authors == "",
                    Paper.venue == "",
                    Paper.year.is_(None),
                    Paper.doi == "",
                    Paper.abstract == "",
                )
            )
            .order_by(Paper.updated_at.desc())
            .limit(args.limit)
        ).all()
        _json([
            {
                "id": paper.id,
                "title": paper.title,
                "missing": missing_fields(paper),
                "doi": paper.doi,
                "venue": paper.venue,
                "year": paper.year,
            }
            for paper in rows
        ])


def cmd_papers_context(args) -> None:
    with _session() as session:
        paper = _paper(session, args.id)
        payload = paper_summary(session, paper)
        payload.pop("abstract", None)
        payload["abstract"] = paper.abstract
        payload["missing_fields"] = missing_fields(paper)
        payload["content_excerpt"] = paper_content_excerpt(session, paper, 4000)
        payload["file_path"] = paper.file.object_key if paper.file else ""
        _json(payload)


def cmd_papers_apply(args) -> None:
    raw = args.fields
    if raw.startswith("@"):
        raw = Path(raw[1:]).read_text(encoding="utf-8")
    fields = json.loads(raw)
    if not isinstance(fields, dict):
        raise SystemExit("fields 必须是 JSON 对象")
    with _session() as session:
        paper = _paper(session, args.id)
        update = PaperUpdate(**fields)
        apply_update(paper, update)
        paper.updated_at = utcnow()
        session.commit()
        _json(paper_summary(session, paper))


def cmd_papers_enrich(args) -> None:
    with _session() as session:
        paper = _paper(session, args.id)
        result = enrich_paper(session, paper, online=True)
        session.commit()
        _json({"result": result, "paper": paper_summary(session, paper)})


def cmd_datasets_list(args) -> None:
    with _session() as session:
        rows = session.scalars(
            select(Dataset)
            .where(Dataset.deleted_at.is_(None))
            .order_by(Dataset.name)
        ).all()
        _json([dataset_summary(session, row) for row in rows])


def cmd_datasets_compatibility(args) -> None:
    with _session() as session:
        dataset = session.get(Dataset, args.id)
        if dataset is None:
            raise SystemExit(f"数据集不存在: {args.id}")
        _json(dataset_compatibility(session, dataset))


def cmd_datasets_bridge(args) -> None:
    with _session() as session:
        _json(
            prepare_bridge_for_adapter(
                session,
                args.dataset_id,
                model_id=args.model_id,
                alias=args.alias or "",
            )
        )


def cmd_models_list(args) -> None:
    with _session() as session:
        _json([model_summary(session, model, include_counts=False) for model in _models(session)])


def _find_model(session, *, model_id: int | None = None, slug: str = ""):
    model = session.get(ModelRegistry, model_id) if model_id else session.scalar(
        select(ModelRegistry).where(ModelRegistry.slug == slug)
    )
    if model is None:
        raise SystemExit(f"模型不存在: {model_id or slug}")
    return model


def cmd_models_analyze(args) -> None:
    with _session() as session:
        model = _find_model(session, model_id=args.id, slug=args.slug)
        spec = load_adapter(model.slug)
        _json({
            "model": model_summary(session, model),
            "adapter": adapter_analysis(spec) if spec else None,
        })


def cmd_models_doctor(args) -> None:
    spec = load_adapter(args.slug)
    if spec is None:
        raise SystemExit(f"没有适配器: {args.slug}")
    _json(doctor(spec))


def cmd_models_sync(args) -> None:
    with _session() as session:
        sync_all_models(session)
        session.commit()
        _json({"ok": True, "models": len(_models(session))})


def cmd_runs_list(args) -> None:
    with _session() as session:
        rows = session.scalars(
            select(Run).order_by(Run.id.desc()).limit(args.limit)
        ).all()
        _json([run_summary(session, run) for run in rows])


def cmd_runs_show(args) -> None:
    with _session() as session:
        run = session.get(Run, args.id)
        if run is None:
            raise SystemExit(f"实验不存在: {args.id}")
        _json(run_summary(session, run, detail=True))


def cmd_knowledge(args) -> None:
    with _session() as session:
        _json(knowledge_summary(session))


def cmd_prune(args) -> None:
    settings = get_settings()
    with _session() as session:
        summary = run_retention(
            session=session,
            settings=settings,
            dry_run=args.dry_run,
            audit_days=args.audit_days,
            temp_hours=args.temp_hours,
            log_days=args.log_days,
            work_days=args.work_days,
        )
    _json(summary)
    if summary.get("errors"):
        raise SystemExit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hsi-cli", description="HISplatform local agent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("overview")
    p.set_defaults(func=cmd_overview)
    p = sub.add_parser("health")
    p.set_defaults(func=cmd_health)

    papers = sub.add_parser("papers").add_subparsers(dest="paper_command", required=True)
    p = papers.add_parser("missing")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_papers_missing)
    p = papers.add_parser("context")
    p.add_argument("--id", type=int, required=True)
    p.set_defaults(func=cmd_papers_context)
    p = papers.add_parser("apply")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--fields", required=True)
    p.set_defaults(func=cmd_papers_apply)
    p = papers.add_parser("enrich")
    p.add_argument("--id", type=int, required=True)
    p.set_defaults(func=cmd_papers_enrich)

    datasets = sub.add_parser("datasets").add_subparsers(dest="dataset_command", required=True)
    p = datasets.add_parser("list")
    p.set_defaults(func=cmd_datasets_list)
    p = datasets.add_parser("compatibility")
    p.add_argument("--id", type=int, required=True)
    p.set_defaults(func=cmd_datasets_compatibility)
    p = datasets.add_parser("bridge")
    p.add_argument("--dataset-id", type=int, required=True)
    p.add_argument("--model-id", type=int, required=True)
    p.add_argument("--alias", default="")
    p.set_defaults(func=cmd_datasets_bridge)

    models = sub.add_parser("models").add_subparsers(dest="model_command", required=True)
    p = models.add_parser("list")
    p.set_defaults(func=cmd_models_list)
    p = models.add_parser("analyze")
    p.add_argument("--id", type=int)
    p.add_argument("--slug", default="")
    p.set_defaults(func=cmd_models_analyze)
    p = models.add_parser("doctor")
    p.add_argument("--slug", required=True)
    p.set_defaults(func=cmd_models_doctor)
    p = models.add_parser("sync")
    p.set_defaults(func=cmd_models_sync)

    runs = sub.add_parser("runs").add_subparsers(dest="run_command", required=True)
    p = runs.add_parser("list")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_runs_list)
    p = runs.add_parser("show")
    p.add_argument("--id", type=int, required=True)
    p.set_defaults(func=cmd_runs_show)

    p = sub.add_parser("knowledge")
    p.set_defaults(func=cmd_knowledge)

    p = sub.add_parser("prune", help="Clean up old audit events, logs and temp files")
    p.add_argument("--dry-run", action="store_true", help="Report without deleting")
    p.add_argument("--audit-days", type=float, default=None)
    p.add_argument("--temp-hours", type=float, default=None)
    p.add_argument("--log-days", type=float, default=None)
    p.add_argument("--work-days", type=float, default=None)
    p.set_defaults(func=cmd_prune)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except SystemExit:
        raise
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
