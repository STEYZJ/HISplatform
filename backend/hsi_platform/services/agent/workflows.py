"""内嵌智能体工作流：论文、数据集、模型与实验分析。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    AgentTask,
    Dataset,
    DatasetVersion,
    ModelRegistry,
    Paper,
    PaperContent,
    PaperTag,
    Run,
    RunResource,
    Split,
    utcnow,
)
from ..adapters import load_adapter, load_adapter_files
from .agent_models import adapter_analysis
from .llm_client import (
    LLMBudgetExceeded,
    LLMConfigError,
    LLMUpstreamError,
    chat_completion,
)


class WorkflowNotFound(LookupError):
    """工作流目标不存在（API 映射为 404）。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _parse_json_object(raw: str) -> dict[str, Any]:
    """提取文本中首个完整的 JSON 对象；失败时保留原文摘要并标记 parse_error。"""
    text = str(raw or "")
    start = text.find("{")
    if start >= 0:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : index + 1]
                    try:
                        parsed = json.loads(candidate)
                    except (json.JSONDecodeError, ValueError):
                        break
                    if isinstance(parsed, dict):
                        return parsed
                    break
    return {"summary": text[:2000], "parse_error": True}


def _create_task(
    session: Session,
    *,
    user_id: int | None,
    kind: str,
    title: str,
    target_type: str,
    target_id: int,
    input_payload: dict[str, Any],
) -> AgentTask:
    task = AgentTask(
        kind=kind,
        target_type=target_type,
        target_id=target_id,
        title=title[:256],
        status="running",
        input_json=json.dumps(input_payload or {}, ensure_ascii=False, default=str),
        created_by=user_id,
        started_at=utcnow(),
        attempts=0,
    )
    session.add(task)
    session.commit()
    return task


def _fail_task(session: Session, task: AgentTask, error: str) -> None:
    task.status = "failed"
    task.error = str(error or "工作流执行失败")[:2000]
    task.finished_at = utcnow()
    session.commit()


def _complete_task(
    session: Session,
    task: AgentTask,
    parsed: dict[str, Any],
    completion: dict[str, Any],
) -> None:
    task.status = "succeeded"
    task.result_json = json.dumps(
        {
            "result": parsed,
            "usage": completion.get("usage") or {},
            "provider": completion.get("provider", ""),
            "model": completion.get("model", ""),
            "usage_event_id": completion.get("usage_event_id"),
            "latency_ms": completion.get("latency_ms"),
        },
        ensure_ascii=False,
        default=str,
    )
    task.error = ""
    task.attempts = 1
    task.finished_at = utcnow()


def _run_llm(
    session: Session,
    task: AgentTask,
    user_id: int | None,
    messages: list[dict[str, str]],
    *,
    operation: str,
    max_tokens: int,
) -> dict[str, Any]:
    try:
        return chat_completion(
            session,
            user_id,
            messages,
            operation=operation,
            task_id=task.id,
            temperature=0.2,
            max_tokens=max_tokens,
        )
    except (LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        _fail_task(session, task, str(exc))
        raise
    except Exception as exc:
        _fail_task(session, task, f"工作流执行失败: {exc}")
        raise


def _paper_field_empty(paper: Paper, field: str) -> bool:
    value = getattr(paper, field, None)
    if field == "year":
        return value is None
    return not str(value or "").strip()


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return ", ".join(parts)
    if isinstance(value, dict):
        return ""
    return str(value).strip()


def _apply_paper_suggestions(
    session: Session, paper: Paper, parsed: dict[str, Any]
) -> dict[str, list[str]]:
    applied_fields: list[str] = []
    applied_tags: list[str] = []
    suggestions = parsed.get("missing_fields")
    if not isinstance(suggestions, dict):
        suggestions = {
            field: parsed.get(field)
            for field in ("authors", "venue", "year", "doi", "abstract")
        }
    changed = False
    for field in ("authors", "venue", "year", "doi", "abstract"):
        if not _paper_field_empty(paper, field):
            continue
        if field not in suggestions:
            continue
        candidate = suggestions.get(field)
        if field == "year":
            if candidate is None or isinstance(candidate, bool):
                continue
            try:
                if isinstance(candidate, float):
                    if not candidate.is_integer():
                        continue
                    year_value = int(candidate)
                else:
                    year_value = int(str(candidate).strip())
            except (TypeError, ValueError):
                continue
            if not 1900 <= year_value <= 2100:
                continue
            setattr(paper, "year", year_value)
            applied_fields.append("year")
            changed = True
            continue
        text_value = _clean_text(candidate)
        if not text_value:
            continue
        if field == "authors":
            text_value = text_value[:1024]
        elif field == "venue":
            text_value = text_value[:256]
        elif field == "doi":
            text_value = text_value[:256]
        setattr(paper, field, text_value)
        applied_fields.append(field)
        changed = True

    raw_tags = parsed.get("suggested_tags")
    if isinstance(raw_tags, str):
        tags = [raw_tags]
    elif isinstance(raw_tags, (list, tuple)):
        tags = list(raw_tags)
    else:
        tags = []
    existing_names = {tag.name for tag in paper.tags}
    existing_folded = {name.casefold() for name in existing_names}
    existing_total = len(existing_names)
    for raw in tags:
        if raw is None or isinstance(raw, (dict, list, tuple)):
            continue
        name = " ".join(str(raw).split())
        name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
        if not name or len(name) > 32:
            continue
        if name.casefold() in existing_folded:
            continue
        if len(applied_tags) >= 5 or existing_total + len(applied_tags) >= 20:
            break
        try:
            with session.begin_nested():
                session.add(PaperTag(paper_id=paper.id, name=name))
                session.flush()
        except Exception:
            continue
        existing_folded.add(name.casefold())
        applied_tags.append(name)
        changed = True
    if changed:
        paper.updated_at = utcnow()
    return {"fields": applied_fields, "tags": applied_tags}


def paper_workflow(
    session: Session,
    user_id: int | None,
    paper_id: int,
    *,
    apply: bool = True,
) -> dict[str, Any]:
    paper = session.get(Paper, paper_id)
    if paper is None:
        raise WorkflowNotFound("论文不存在")
    content_record = session.get(PaperContent, paper.id)
    content_text = (content_record.content if content_record else "")[:8000]
    metadata = {
        "id": paper.id,
        "title": paper.title,
        "authors": paper.authors,
        "venue": paper.venue,
        "year": paper.year,
        "doi": paper.doi,
        "url": paper.url,
        "abstract": paper.abstract,
        "status": paper.status,
        "tags": [tag.name for tag in paper.tags],
        "missing_fields": {
            field: (
                getattr(paper, field) is None
                or (field != "year" and not str(getattr(paper, field) or "").strip())
            )
            for field in ("authors", "venue", "year", "doi", "abstract")
        },
    }
    system_prompt = (
        "你是一名高光谱遥感与学术文献管理助手。请根据提供的论文元数据和正文摘录，"
        "总结论文要点、推荐标签，并只补全缺失的元数据字段。"
        "只返回一个严格的 JSON 对象，不要输出 Markdown 代码块或任何额外说明。"
        "JSON 结构必须为："
        '{"summary":"","suggested_tags":[],'
        '"missing_fields":{"authors":"","venue":"","year":null,"doi":"","abstract":""},'
        '"suggested_notes":"","confidence":0.0,"warnings":[]}'
    )
    user_prompt = (
        "论文元数据：\n"
        + json.dumps(metadata, ensure_ascii=False, indent=2, default=str)
        + "\n\n论文正文摘录（最多 8000 字）：\n"
        + (content_text or "（无正文）")
        + "\n\n请只返回上述结构的 JSON。missing_fields 只填写当前为空的字段，"
        "无法确定的字段留空字符串或 null；suggested_tags 最多 5 个简短标签；"
        "confidence 为 0 到 1 之间的小数。"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    task = _create_task(
        session,
        user_id=user_id,
        kind="llm_paper",
        title=f"智能体分析论文: {(paper.title or f'paper#{paper.id}')[:80]}",
        target_type="paper",
        target_id=paper.id,
        input_payload={"paper_id": paper.id, "apply": bool(apply), "title": paper.title},
    )
    completion = _run_llm(
        session,
        task,
        user_id,
        messages,
        operation="workflow:paper",
        max_tokens=1600,
    )
    parsed = _parse_json_object(completion.get("content", ""))
    applied = {"fields": [], "tags": []}
    if apply:
        applied = _apply_paper_suggestions(session, paper, parsed)
    _complete_task(session, task, parsed, completion)
    session.commit()
    return {
        "task": task,
        "result": parsed,
        "applied": applied,
        "usage": completion.get("usage") or {},
    }


def dataset_workflow(
    session: Session, user_id: int | None, dataset_id: int
) -> dict[str, Any]:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None or dataset.deleted_at is not None:
        raise WorkflowNotFound("数据集不存在")
    version = session.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    ).first()
    version_payload = None
    if version is not None:
        splits = session.scalars(
            select(Split)
            .where(Split.dataset_version_id == version.id)
            .order_by(Split.id.desc())
        ).all()
        version_payload = {
            "id": version.id,
            "version": version.version,
            "shape": version.shape,
            "dtype": version.dtype,
            "status": version.status,
            "classes": version.classes,
            "class_names": version.class_names,
            "class_counts": version.class_counts,
            "labeled_pixels": version.labeled_pixels,
            "warnings": [item.message for item in version.warnings],
            "splits": [
                {
                    "id": split.id,
                    "name": split.name,
                    "method": split.method,
                    "seed": split.seed,
                    "train_count": split.train_count,
                    "val_count": split.val_count,
                    "test_count": split.test_count,
                    "fingerprint": split.fingerprint,
                }
                for split in splits
            ],
        }
    context = {
        "dataset": {
            "id": dataset.id,
            "slug": dataset.slug,
            "name": dataset.name,
            "description": dataset.description,
            "source": dataset.source,
            "builtin": bool(dataset.builtin),
            "default_patch_size": dataset.default_patch_size,
            "notes": dataset.notes,
            "class_names": dataset.class_names,
        },
        "latest_version": version_payload,
    }
    system_prompt = (
        "你是一名高光谱遥感数据集质量诊断助手。请根据数据集与最新版本信息，"
        "诊断数据质量、识别风险并提出处理步骤与推荐协议。"
        "只返回一个严格的 JSON 对象，不要输出 Markdown 代码块或任何额外说明。"
        "JSON 结构必须为："
        '{"summary":"","diagnosis":"","risks":[],"suggested_steps":[],'
        '"recommended_protocol":""}'
    )
    user_prompt = (
        "数据集信息：\n"
        + json.dumps(context, ensure_ascii=False, indent=2, default=str)
        + "\n\n请只返回上述结构的 JSON，所有文字使用中文。"
    )
    task = _create_task(
        session,
        user_id=user_id,
        kind="llm_dataset",
        title=f"智能体诊断数据集: {(dataset.name or dataset.slug)[:80]}",
        target_type="dataset",
        target_id=dataset.id,
        input_payload={"dataset_id": dataset.id},
    )
    completion = _run_llm(
        session,
        task,
        user_id,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        operation="workflow:dataset",
        max_tokens=1800,
    )
    parsed = _parse_json_object(completion.get("content", ""))
    _complete_task(session, task, parsed, completion)
    session.commit()
    return {
        "task": task,
        "result": parsed,
        "applied": {},
        "usage": completion.get("usage") or {},
    }


def _resolve_model_adapter_spec(model: ModelRegistry):
    spec = None
    if model.adapter_file:
        try:
            specs = load_adapter_files(Path(model.adapter_file).parent)
            spec = next((item for item in specs if item.slug == model.slug), None)
        except Exception:
            spec = None
    if spec is None:
        try:
            spec = load_adapter(model.slug)
        except Exception:
            spec = None
    return spec


def model_workflow(
    session: Session, user_id: int | None, model_id: int
) -> dict[str, Any]:
    model = session.get(ModelRegistry, model_id)
    if model is None or model.deleted_at is not None:
        raise WorkflowNotFound("模型不存在")
    spec = _resolve_model_adapter_spec(model)
    analysis = None
    if spec is not None:
        try:
            analysis = adapter_analysis(spec)
        except Exception:
            analysis = None
    runs = session.scalars(
        select(Run)
        .where(Run.model_id == model.id)
        .order_by(Run.created_at.desc(), Run.id.desc())
        .limit(5)
    ).all()
    recent_runs = []
    for run in runs:
        metrics = run.metrics or {}
        recent_runs.append(
            {
                "id": run.id,
                "name": run.name,
                "status": run.status,
                "seed": run.seed,
                "best_epoch": run.best_epoch,
                "duration_sec": run.duration_sec,
                "oa": metrics.get("oa"),
                "aa": metrics.get("aa"),
                "kappa": metrics.get("kappa"),
                "created_at": run.created_at.isoformat() if run.created_at else None,
            }
        )
    context = {
        "model": {
            "id": model.id,
            "slug": model.slug,
            "name": model.name,
            "family": model.family,
            "base_model": model.base_model,
            "variant_label": model.variant_label,
            "description": model.description,
            "source_type": model.source_type,
            "code_availability": model.code_availability,
            "source_path": model.source_path,
            "entry": model.entry,
            "adapter_file": model.adapter_file,
            "status": model.status,
            "status_detail": model.status_detail,
            "supported_datasets": model.supported_datasets,
            "param_schema": model.param_schema,
            "capabilities": model.capabilities,
            "defaults": model.defaults,
            "meta": model.meta,
        },
        "adapter_analysis": analysis,
        "recent_runs": recent_runs,
    }
    system_prompt = (
        "你是一名高光谱遥感模型适配与评估助手。请根据模型登记信息、适配器分析、"
        "能力/默认参数与最近实验 OA 摘要，评估模型就绪度、问题、适配器改进项和测试计划。"
        "只返回一个严格的 JSON 对象，不要输出 Markdown 代码块或任何额外说明。"
        "JSON 结构必须为："
        '{"summary":"","readiness":"","issues":[],"adapter_improvements":[],'
        '"test_plan":[]}'
    )
    user_prompt = (
        "模型信息：\n"
        + json.dumps(context, ensure_ascii=False, indent=2, default=str)
        + "\n\n请只返回上述结构的 JSON，所有文字使用中文。"
    )
    task = _create_task(
        session,
        user_id=user_id,
        kind="llm_model",
        title=f"智能体评估模型: {(model.name or model.slug)[:80]}",
        target_type="model",
        target_id=model.id,
        input_payload={"model_id": model.id},
    )
    completion = _run_llm(
        session,
        task,
        user_id,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        operation="workflow:model",
        max_tokens=1800,
    )
    parsed = _parse_json_object(completion.get("content", ""))
    _complete_task(session, task, parsed, completion)
    session.commit()
    return {
        "task": task,
        "result": parsed,
        "applied": {},
        "usage": completion.get("usage") or {},
    }


def run_workflow(
    session: Session, user_id: int | None, run_id: int
) -> dict[str, Any]:
    run = session.get(Run, run_id)
    if run is None:
        raise WorkflowNotFound("实验不存在")
    metrics = run.metrics or {}
    accuracy = metrics.get("per_class_accuracy") or {}
    f1 = metrics.get("per_class_f1") or {}
    support = metrics.get("support") or {}
    class_ids = sorted(
        {str(key) for key in accuracy} | {str(key) for key in f1} | {str(key) for key in support},
        key=lambda value: (int(value) if value.isdigit() else 10**9, value),
    )
    per_class = [
        {
            "class_id": class_id,
            "accuracy": accuracy.get(class_id),
            "f1": f1.get(class_id),
            "support": support.get(class_id),
        }
        for class_id in class_ids
    ]
    resource = session.get(RunResource, run.id)
    resources_summary = None
    if resource is not None:
        resources_summary = {
            "gpu_index": resource.gpu_index,
            "gpu_memory_peak_mb": resource.gpu_memory_peak_mb,
            "gpu_memory_avg_mb": resource.gpu_memory_avg_mb,
            "gpu_util_avg": resource.gpu_util_avg,
            "gpu_util_max": resource.gpu_util_max,
            "cpu_peak_percent": resource.cpu_peak_percent,
            "ram_peak_mb": resource.ram_peak_mb,
            "samples": resource.samples,
            "scope": resource.scope,
        }
    context = {
        "run": {
            "id": run.id,
            "name": run.name,
            "kind": run.kind,
            "status": run.status,
            "stage": run.stage,
            "seed": run.seed,
            "device": run.device,
            "duration_sec": run.duration_sec,
            "best_epoch": run.best_epoch,
            "notes": run.notes,
            "error": run.error,
            "params": run.params,
            "config": run.config,
        },
        "metrics": {
            "oa": metrics.get("oa"),
            "aa": metrics.get("aa"),
            "kappa": metrics.get("kappa"),
            "num_samples": metrics.get("num_samples"),
            "per_class_accuracy": accuracy,
            "per_class_f1": f1,
            "support": support,
        },
        "per_class": per_class,
        "resources": resources_summary,
    }
    system_prompt = (
        "你是一名高光谱遥感实验分析助手。请根据实验指标、逐类结果、参数、配置、设备、"
        "耗时、最佳轮次与资源使用摘要，分析实验优点、隐患并给出下一步实验与参数建议。"
        "只返回一个严格的 JSON 对象，不要输出 Markdown 代码块或任何额外说明。"
        "JSON 结构必须为："
        '{"summary":"","strengths":[],"concerns":[],"next_experiments":[],'
        '"parameter_suggestions":[]}'
    )
    user_prompt = (
        "实验信息：\n"
        + json.dumps(context, ensure_ascii=False, indent=2, default=str)
        + "\n\n请只返回上述结构的 JSON，所有文字使用中文。"
    )
    task = _create_task(
        session,
        user_id=user_id,
        kind="llm_run",
        title=f"智能体分析实验: {(run.name or f'run#{run.id}')[:80]}",
        target_type="run",
        target_id=run.id,
        input_payload={"run_id": run.id},
    )
    completion = _run_llm(
        session,
        task,
        user_id,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        operation="workflow:run",
        max_tokens=2048,
    )
    parsed = _parse_json_object(completion.get("content", ""))
    _complete_task(session, task, parsed, completion)
    session.commit()
    return {
        "task": task,
        "result": parsed,
        "applied": {},
        "usage": completion.get("usage") or {},
    }
