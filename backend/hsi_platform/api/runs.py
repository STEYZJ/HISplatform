from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, get_session_factory
from ..models import (
    Artifact,
    Checkpoint,
    Dataset,
    DatasetVersion,
    ModelRegistry,
    Run,
    RunGroup,
    RunMetric,
    RunParam,
    RunTag,
    Split,
    User,
    decode_value,
    utcnow,
)
from ..schemas import InferenceRequest, RunBatchDelete, RunCreate
from ..services.adapters import capability_truthy, load_adapter
from ..services.agent.agent_datasets import load_bridge
from ..services.auth import require_admin, require_user
from ..services.object_store import get_object_store
from ..services.quotas import ensure_run_concurrency
from ..services.run_deletion import delete_run_records
from ..services.run_queue import get_scheduler
from ..services.splits import create_split_record
from ..services.records import set_run_params, set_run_tags
from ..services.model_registry import native_training_schema
from .serializers import file_url, run_metrics_payload, run_summary, split_summary

router = APIRouter(prefix="/api", tags=["runs"])

TERMINAL = {"completed", "failed", "cancelled"}


def _default_split_config(version: DatasetVersion) -> dict:
    if version.dataset and version.dataset.slug in {"Botswana", "KSC", "PaviaU", "WHU-Hi-LongKou"}:
        return {"method": "reference", "seed": 42}
    return {"method": "ratio", "train_ratio": 0.1, "val_ratio": 0.1, "seed": 42}


def _resolve_adapter_spec(model: ModelRegistry):
    spec = load_adapter(model.slug)
    if spec is None and model.adapter_file:
        from ..services.adapters import load_adapter_files

        for item in load_adapter_files(Path(model.adapter_file).parent):
            if item.slug == model.slug:
                spec = item
                break
    return spec


def _validate_model_dataset(session: Session, model: ModelRegistry, version: DatasetVersion) -> None:
    if model.deleted_at is not None:
        raise HTTPException(400, "模型已从模型库删除，不能创建新实验")
    if version.dataset is not None and version.dataset.deleted_at is not None:
        raise HTTPException(400, "数据集已删除，不能创建新实验")
    if model.source_type == "native":
        return
    spec = _resolve_adapter_spec(model)
    if spec is not None and version.dataset is not None and not spec.accepts_dataset(version.dataset.slug):
        if load_bridge(spec.slug, version.dataset.slug) is None:
            raise HTTPException(
                400,
                f"Model {model.name} does not support dataset {version.dataset.slug}. "
                f"Supported: {', '.join(spec.supported_datasets)}. "
                "Run the dataset bridge adaptation first.",
            )


def _labeled_only_from_request(request: Request) -> bool:
    """Read the optional ``labeled_only`` flag from the raw JSON body.

    ``InferenceRequest`` deliberately stays unchanged for OpenAPI backwards
    compatibility, so extra body fields are picked up here and persisted in the
    run's runtime params.
    """
    body = getattr(request, "_body", None)
    if not body:
        return True
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return True
    if not isinstance(data, dict) or "labeled_only" not in data:
        return True
    value = data.get("labeled_only")
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on", "是"}:
            return True
        if normalized in {"0", "false", "no", "off", "否", ""}:
            return False
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    raise HTTPException(400, "labeled_only 必须是布尔值")


def _prepare_split(session: Session, payload: RunCreate, version: DatasetVersion) -> Split:
    if payload.split_id is not None:
        split = session.get(Split, payload.split_id)
        if split is None or split.dataset_version_id != version.id:
            raise HTTPException(400, "Split does not belong to the selected dataset version")
        return split
    config = (
        payload.split_config.model_dump()
        if payload.split_config is not None
        else _default_split_config(version)
    )
    try:
        split = create_split_record(session, version, config)
        session.flush()
        return split
    except Exception as exc:
        raise HTTPException(400, f"Could not create split: {exc}") from exc


def _metric_sort_expression(column):
    """Sort by the same test row that Run.metrics displays."""
    return (
        select(column)
        .where(
            RunMetric.run_id == Run.id,
            RunMetric.phase == "test",
            RunMetric.oa.isnot(None),
        )
        .order_by(
            case((RunMetric.epoch == Run.best_epoch, 0), else_=1),
            RunMetric.epoch.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )


@router.get("/runs")
def list_runs(
    status: str | None = None,
    model_id: int | None = None,
    dataset_id: int | None = None,
    version_id: int | None = None,
    group_id: int | None = None,
    stage: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    seed: int | None = None,
    param_key: str | None = None,
    param_value: str | None = None,
    param_filters: str | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
):
    stmt = select(Run)
    count_stmt = select(func.count(Run.id))
    conditions = []
    if status:
        conditions.append(Run.status == status)
    if model_id:
        conditions.append(Run.model_id == model_id)
    if version_id:
        conditions.append(Run.dataset_version_id == version_id)
    if group_id:
        conditions.append(Run.group_id == group_id)
    if stage:
        conditions.append(Run.stage == stage)
    if kind:
        conditions.append(Run.kind == kind)
    if q:
        pattern = f"%{q}%"
        tag_runs = select(RunTag.run_id).where(RunTag.tag.ilike(pattern))
        model_ids = select(ModelRegistry.id).where(or_(
            ModelRegistry.name.ilike(pattern),
            ModelRegistry.slug.ilike(pattern),
        ))
        dataset_ids = select(Dataset.id).where(or_(
            Dataset.name.ilike(pattern),
            Dataset.slug.ilike(pattern),
        ))
        version_ids = select(DatasetVersion.id).where(DatasetVersion.dataset_id.in_(dataset_ids))
        conditions.append(or_(
            Run.name.ilike(pattern),
            Run.stage.ilike(pattern),
            Run.notes.ilike(pattern),
            Run.model_id.in_(model_ids),
            Run.dataset_version_id.in_(version_ids),
            Run.id.in_(tag_runs),
        ))
    if dataset_id:
        version_ids = session.scalars(
            select(DatasetVersion.id).where(DatasetVersion.dataset_id == dataset_id)
        ).all()
        conditions.append(Run.dataset_version_id.in_(version_ids or [-1]))
    if date_from:
        conditions.append(Run.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        conditions.append(Run.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    if seed is not None:
        conditions.append(Run.seed == seed)
    filters: list[tuple[list[str], str]] = []
    if param_filters:
        try:
            parsed = json.loads(param_filters)
            if isinstance(parsed, list):
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    keys = item.get("keys")
                    if not isinstance(keys, list):
                        keys = [item.get("key")]
                    normalized = [str(key) for key in keys if key]
                    if normalized:
                        filters.append((normalized, str(item.get("value", ""))))
        except json.JSONDecodeError:
            filters = []
    if param_key and param_value:
        filters.append(([param_key], param_value))
    for keys, value in filters:
        if not keys or value == "":
            continue
        values = {value}
        try:
            number = float(value)
            values.add(str(int(number)) if number.is_integer() else repr(number))
            values.add(str(number))
        except ValueError:
            pass
        param_runs = select(RunParam.run_id).where(
            RunParam.section == "model",
            RunParam.key.in_(keys),
            RunParam.value_text.in_(values),
        )
        conditions.append(Run.id.in_(param_runs))
    for condition in conditions:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = int(session.scalar(count_stmt) or 0)
    sort_columns = {
        "id": Run.id,
        "name": Run.name,
        "model": ModelRegistry.name,
        "dataset": Dataset.name,
        "owner": User.display_name,
        "status": Run.status,
        "oa": _metric_sort_expression(RunMetric.oa),
        "aa": _metric_sort_expression(RunMetric.aa),
        "kappa": _metric_sort_expression(RunMetric.kappa),
        "seed": Run.seed,
        "stage": Run.stage,
        "duration": Run.duration_sec,
        "created_at": Run.created_at,
        "started_at": Run.started_at,
        "finished_at": Run.finished_at,
    }
    sort_key = sort_by if sort_by in sort_columns else "created_at"
    if sort_key == "model":
        stmt = stmt.outerjoin(ModelRegistry, Run.model_id == ModelRegistry.id)
    elif sort_key == "dataset":
        stmt = stmt.outerjoin(
            DatasetVersion, Run.dataset_version_id == DatasetVersion.id
        ).outerjoin(Dataset, DatasetVersion.dataset_id == Dataset.id)
    elif sort_key == "owner":
        stmt = stmt.outerjoin(User, Run.owner_id == User.id)
    column = sort_columns[sort_key]
    order = column.asc() if str(sort_dir).lower() == "asc" else column.desc()
    if sort_key == "id":
        stmt = stmt.order_by(order)
    else:
        stmt = stmt.order_by(order.nulls_last(), Run.id.desc())
    stmt = stmt.offset(offset).limit(limit)
    runs = session.scalars(stmt).all()
    return {"items": [run_summary(session, run) for run in runs], "total": total}


@router.post("/runs")
def create_runs(payload: RunCreate, session: Session = Depends(get_db), user=Depends(require_user)):
    version = session.get(DatasetVersion, payload.dataset_version_id)
    if version is None:
        raise HTTPException(404, "Dataset version not found")
    model = session.get(ModelRegistry, payload.model_id)
    if model is None:
        raise HTTPException(404, "Model not found")
    _validate_model_dataset(session, model, version)

    params = {**(model.defaults or {}), **(payload.params or {})}
    if model.source_type == "external":
        spec = load_adapter(model.slug)
        if spec is not None:
            try:
                params = spec.validate_params(params)
            except Exception as exc:
                raise HTTPException(400, f"Invalid parameters: {exc}") from exc

    seeds = payload.seeds or [payload.seed + i for i in range(payload.repeats)]
    if len(set(seeds)) != len(seeds):
        raise HTTPException(400, "Seeds must be unique")
    ensure_run_concurrency(session, user, additional_runs=len(seeds))
    split = _prepare_split(session, payload, version)

    group = None
    if len(seeds) > 1:
        group = RunGroup(
            name=payload.name or f"{model.name} × {version.dataset.name if version.dataset else version.id} × {len(seeds)} seeds",
            dataset_version_id=version.id,
            model_id=model.id,
            stage=payload.stage,
            notes=payload.notes,
        )
        session.add(group)
        session.flush()

    created: list[Run] = []
    for seed in seeds:
        run = Run(
            name=payload.name
            or f"{model.name} · {version.dataset.name if version.dataset else version.id} · seed {seed}",
            kind="train",
            group_id=group.id if group else None,
            dataset_version_id=version.id,
            split_id=split.id,
            model_id=model.id,
            owner_id=getattr(user, "id", None),
            seed=int(seed),
            device=payload.device,
            status="queued",
            stage=payload.stage,
            notes=payload.notes,
        )
        session.add(run)
        session.flush()
        training_keys = {item["key"] for item in native_training_schema()} if model.source_type == "native" else set()
        model_params = {key: value for key, value in params.items() if not key.startswith("_") and key not in training_keys}
        training_params = {key: value for key, value in params.items() if key in training_keys}
        set_run_params(session, run, "model", model_params)
        if training_params:
            set_run_params(session, run, "training", training_params)
        set_run_tags(session, run, payload.tags)
        created.append(run)
    session.commit()
    get_scheduler().wake()
    return {
        "runs": [run_summary(session, run) for run in created],
        "group": {"id": group.id, "name": group.name, "seeds": seeds} if group else None,
        "split": split_summary(split),
    }


@router.get("/runs/{run_id}")
def get_run(run_id: int, session: Session = Depends(get_db)):
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run_summary(session, run, detail=True)


@router.get("/runs/{run_id}/metrics")
def get_run_metrics(run_id: int, session: Session = Depends(get_db)):
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return {"run_id": run.id, "series": run_metrics_payload(session, run)}


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int, session: Session = Depends(get_db)):
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    if run.status in TERMINAL:
        return {"ok": True, "status": run.status}
    run.cancel_requested = True
    run.updated_at = utcnow()
    if run.status == "queued":
        run.status = "cancelled"
        run.finished_at = utcnow()
    session.commit()
    get_scheduler().wake()
    return {"ok": True, "status": run.status}


@router.post("/runs/{run_id}/retry")
def retry_run(
    run_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    parent = session.get(Run, run_id)
    if parent is None:
        raise HTTPException(404, "Run not found")
    owner_id = getattr(user, "id", None) or parent.owner_id
    ensure_run_concurrency(session, owner_id, additional_runs=1)
    run = Run(
        name=f"{parent.name} (retry)",
        kind=parent.kind,
        group_id=parent.group_id,
        parent_run_id=parent.id,
        dataset_version_id=parent.dataset_version_id,
        split_id=parent.split_id,
        model_id=parent.model_id,
        checkpoint_id=parent.checkpoint_id,
        owner_id=owner_id,
        seed=parent.seed,
        device=parent.device,
        status="queued",
        stage=parent.stage,
        notes=parent.notes,
    )
    session.add(run)
    session.flush()
    set_run_params(session, run, "model", parent.params)
    if parent.config:
        set_run_params(session, run, "training", parent.config)
    runtime = {
        row.key: decode_value(row.value_text, row.value_type)
        for row in parent.param_rows
        if row.section == "runtime"
    }
    if runtime:
        set_run_params(session, run, "runtime", runtime)
    set_run_tags(session, run, parent.tags)
    session.commit()
    get_scheduler().wake()
    return run_summary(session, run)


@router.delete("/runs/{run_id}")
def delete_run(run_id: int, session: Session = Depends(get_db), user=Depends(require_admin)):
    result = delete_run_records(session, [run_id])
    if result["deleted"]:
        return {"ok": True}
    if result["blocked_assets"]:
        asset = result["blocked_assets"][0]
        raise HTTPException(
            409,
            f"该实验已生成模型资产「{asset['asset_name']}」（#{asset['asset_id']}），请先删除模型资产再删除实验",
        )
    if result["blocked_active"]:
        raise HTTPException(409, "运行中或排队中的实验不能删除")
    raise HTTPException(404, "Run not found")


@router.post("/runs/batch-delete")
def batch_delete_runs(
    payload: RunBatchDelete,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    return delete_run_records(session, payload.ids)


@router.get("/runs/{run_id}/logs")
def get_logs(run_id: int, tail: int = Query(default=20000, ge=100, le=2000000), session: Session = Depends(get_db)):
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    artifact = session.scalar(
        select(Artifact).where(Artifact.run_id == run.id, Artifact.kind == "log").order_by(Artifact.id.desc())
    )
    text = ""
    if artifact is not None:
        try:
            data = get_object_store().read_bytes(artifact.file.object_key, max_size=5_000_000)
            text = data.decode("utf-8", errors="replace")
        except Exception:
            text = ""
    if not text:
        settings = get_settings()
        path = settings.work_dir / f"run_{run.id}" / "train.log"
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
    return {"run_id": run.id, "text": text[-tail:], "status": run.status}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int):
    async def event_generator():
        last_pos = 0
        last_status = None
        settings = get_settings()
        log_path = settings.work_dir / f"run_{run_id}" / "train.log"
        heartbeat = 0
        while True:
            session = get_session_factory()()
            try:
                run = session.get(Run, run_id)
                if run is None:
                    yield "event: error\ndata: {\"message\":\"run not found\"}\n\n"
                    return
                status = run.status
                summary = run.summary or {}
                if status != last_status:
                    yield f"event: status\ndata: {json.dumps({'status': status, 'summary': summary}, ensure_ascii=False)}\n\n"
                    last_status = status
                session.close()
            except Exception:
                session.close()
                status = None
            if log_path.is_file():
                try:
                    size = log_path.stat().st_size
                    if size > last_pos:
                        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
                            handle.seek(last_pos)
                            chunk = handle.read()
                            last_pos = handle.tell()
                        for line in chunk.splitlines():
                            yield f"event: log\ndata: {json.dumps({'line': line}, ensure_ascii=False)}\n\n"
                except Exception:
                    pass
            heartbeat += 1
            if heartbeat % 15 == 0:
                yield ": heartbeat\n\n"
            if status in TERMINAL:
                yield f"event: done\ndata: {json.dumps({'status': status})}\n\n"
                return
            await asyncio.sleep(1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/runs/{run_id}/inference")
def create_inference_run(
    run_id: int,
    payload: InferenceRequest,
    request: Request,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    parent = session.get(Run, run_id)
    if parent is None:
        raise HTTPException(404, "Run not found")
    if parent.status != "completed":
        raise HTTPException(400, "Only completed runs can be used for inference")
    model = session.get(ModelRegistry, parent.model_id)
    if model is None:
        raise HTTPException(400, "Parent run has no model")
    source_type = str(model.source_type or "").lower()
    if source_type == "native":
        if not capability_truthy(model.capabilities, "inference"):
            raise HTTPException(400, "该原生模型未声明推理能力；当前支持 PyTorch / SVM 原生模型")
    elif source_type == "external":
        if not capability_truthy(model.capabilities, "inference"):
            raise HTTPException(400, "该外部模型适配器未配置 inference 入口，不能创建推理实验")
        spec = _resolve_adapter_spec(model)
        if spec is None:
            raise HTTPException(
                400,
                f"该外部模型适配器配置不存在（可能已被删除），不能创建推理实验: {model.slug}",
            )
        if not str((spec.inference or {}).get("entry") or "").strip():
            raise HTTPException(400, "该外部模型适配器未配置 inference 入口，不能创建推理实验")
    else:
        raise HTTPException(400, "仅支持原生模型（PyTorch / SVM）或已配置 inference 入口的外部模型推理")
    checkpoint = None
    if payload.checkpoint_id:
        checkpoint = session.get(Checkpoint, payload.checkpoint_id)
        if checkpoint is None or checkpoint.run_id != parent.id:
            raise HTTPException(400, "Checkpoint does not belong to this run")
    else:
        checkpoint = session.scalar(
            select(Checkpoint).where(Checkpoint.run_id == parent.id, Checkpoint.is_best.is_(True)).limit(1)
        )
    if checkpoint is None:
        raise HTTPException(400, "No checkpoint available")
    version_id = payload.dataset_version_id or parent.dataset_version_id
    version = session.get(DatasetVersion, version_id)
    if version is None:
        raise HTTPException(404, "Dataset version not found")
    owner_id = getattr(user, "id", None) or parent.owner_id
    ensure_run_concurrency(session, owner_id, additional_runs=1)
    run = Run(
        name=f"{parent.name} · inference",
        kind="inference",
        parent_run_id=parent.id,
        dataset_version_id=version.id,
        split_id=parent.split_id,
        model_id=parent.model_id,
        checkpoint_id=checkpoint.id,
        owner_id=owner_id,
        seed=parent.seed,
        device=payload.device,
        status="queued",
        stage=parent.stage,
        notes=payload.notes,
    )
    session.add(run)
    session.flush()
    labeled_only = _labeled_only_from_request(request)
    set_run_params(session, run, "model", parent.params)
    if parent.config:
        set_run_params(session, run, "training", parent.config)
    set_run_params(
        session,
        run,
        "runtime",
        {"checkpoint_id": checkpoint.id, "labeled_only": labeled_only},
    )
    set_run_tags(session, run, list(parent.tags or []) + ["inference"])
    session.commit()
    get_scheduler().wake()
    return run_summary(session, run)
