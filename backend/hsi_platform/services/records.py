from __future__ import annotations

from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..models import (
    ComparisonGroup,
    ComparisonOption,
    ComparisonRun,
    DatasetClass,
    DatasetVersion,
    DatasetVersionWarning,
    ModelCapability,
    ModelDataset,
    ModelDefault,
    ModelParam,
    ModelParamChoice,
    ModelRegistry,
    ModelAttribute,
    Run,
    RunConfusion,
    RunMetric,
    RunMetricClass,
    RunParam,
    RunSummary,
    RunTag,
    Split,
    SplitClassStat,
    SplitParam,
    encode_value,
)


def set_run_params(session: Session, run: Run, section: str, values: dict[str, Any]) -> None:
    session.execute(delete(RunParam).where(RunParam.run_id == run.id, RunParam.section == section))
    for key, value in values.items():
        text, value_type = encode_value(value)
        session.add(
            RunParam(run_id=run.id, section=section, key=str(key), value_text=text, value_type=value_type)
        )
    session.flush()


def set_run_tags(session: Session, run: Run, tags: list[str]) -> None:
    session.execute(delete(RunTag).where(RunTag.run_id == run.id))
    seen: set[str] = set()
    for tag in tags:
        tag = str(tag).strip()
        if tag and tag not in seen:
            seen.add(tag)
            session.add(RunTag(run_id=run.id, tag=tag))
    session.flush()


def set_run_summary(
    session: Session,
    run: Run,
    *,
    epochs_ran: int | None = None,
    selection_mode: str = "",
    val_is_train: bool = False,
    model_kind: str = "",
    metrics_source: str = "",
    result_file: str = "",
) -> None:
    record = session.get(RunSummary, run.id)
    if record is None:
        record = RunSummary(run_id=run.id)
        session.add(record)
    record.epochs_ran = epochs_ran
    record.selection_mode = selection_mode
    record.val_is_train = val_is_train
    record.model_kind = model_kind
    record.metrics_source = metrics_source
    record.result_file = result_file
    session.flush()


def save_metric_details(session: Session, metric: RunMetric, metrics: dict) -> None:
    session.execute(delete(RunMetricClass).where(RunMetricClass.metric_id == metric.id))
    per_class = metrics.get("per_class_accuracy") or {}
    f1 = metrics.get("per_class_f1") or {}
    support = metrics.get("support") or {}
    for key, accuracy in per_class.items():
        try:
            class_id = int(key)
        except (TypeError, ValueError):
            continue
        session.add(
            RunMetricClass(
                metric_id=metric.id,
                class_id=class_id,
                accuracy=float(accuracy) if accuracy is not None else None,
                f1=float(f1[key]) if key in f1 and f1[key] is not None else None,
                support=int(support.get(key, 0) or 0),
            )
        )
    session.execute(
        delete(RunConfusion).where(
            RunConfusion.run_id == metric.run_id,
            RunConfusion.epoch == metric.epoch,
            RunConfusion.phase == metric.phase,
        )
    )
    matrix = metrics.get("confusion_matrix") or []
    for true_class, row in enumerate(matrix):
        for pred_class, count in enumerate(row):
            if int(count or 0) == 0:
                continue
            session.add(
                RunConfusion(
                    run_id=metric.run_id,
                    epoch=metric.epoch,
                    phase=metric.phase,
                    true_class=true_class,
                    pred_class=pred_class,
                    count=int(count),
                )
            )
    session.flush()


def save_final_metrics(
    session: Session,
    run: Run,
    epoch: int,
    phase: str,
    metrics: dict,
    loss: float | None = None,
    lr: float | None = None,
) -> RunMetric:
    row = session.query(RunMetric).filter(
        RunMetric.run_id == run.id, RunMetric.epoch == epoch, RunMetric.phase == phase
    ).one_or_none()
    if row is None:
        row = RunMetric(
            run_id=run.id,
            epoch=int(epoch),
            phase=phase,
            loss=float(loss) if loss is not None else None,
            oa=float(metrics["oa"]) if metrics.get("oa") is not None else None,
            aa=float(metrics["aa"]) if metrics.get("aa") is not None else None,
            kappa=float(metrics["kappa"]) if metrics.get("kappa") is not None else None,
            lr=float(lr) if lr is not None else None,
        )
        session.add(row)
        session.flush()
    else:
        row.loss = float(loss) if loss is not None else row.loss
        row.oa = float(metrics["oa"]) if metrics.get("oa") is not None else row.oa
        row.aa = float(metrics["aa"]) if metrics.get("aa") is not None else row.aa
        row.kappa = float(metrics["kappa"]) if metrics.get("kappa") is not None else row.kappa
        row.lr = float(lr) if lr is not None else row.lr
    save_metric_details(session, row, metrics)
    return row


def fill_dataset_classes(session: Session, version: DatasetVersion, class_names: list[str], class_counts: dict) -> None:
    session.execute(delete(DatasetClass).where(DatasetClass.version_id == version.id))
    for key, count in class_counts.items():
        try:
            class_id = int(key)
        except (TypeError, ValueError):
            continue
        name = class_names[class_id - 1] if 0 <= class_id - 1 < len(class_names) else f"Class {class_id}"
        session.add(
            DatasetClass(
                version_id=version.id,
                class_id=class_id,
                name=name,
                pixel_count=int(count or 0),
            )
        )
    session.flush()


def set_version_warnings(session: Session, version: DatasetVersion, warnings: list[str]) -> None:
    session.execute(delete(DatasetVersionWarning).where(DatasetVersionWarning.version_id == version.id))
    for warning in warnings:
        if warning:
            session.add(DatasetVersionWarning(version_id=version.id, message=str(warning)))
    session.flush()


def set_split_metadata(
    session: Session,
    split: Split,
    config: dict[str, Any],
    class_stats: list[dict[str, Any]] | None = None,
) -> None:
    session.execute(delete(SplitParam).where(SplitParam.split_id == split.id))
    for key, value in config.items():
        text, value_type = encode_value(value)
        session.add(
            SplitParam(split_id=split.id, key=str(key), value_text=text, value_type=value_type)
        )
    session.execute(delete(SplitClassStat).where(SplitClassStat.split_id == split.id))
    for item in class_stats or []:
        session.add(
            SplitClassStat(
                split_id=split.id,
                class_id=int(item.get("class_id", 0)),
                total_count=int(item.get("total_count", 0) or 0),
                train_count=int(item.get("train_count", 0) or 0),
                val_count=int(item.get("val_count", 0) or 0),
                test_count=int(item.get("test_count", 0) or 0),
            )
        )
    session.flush()


def set_model_metadata(
    session: Session,
    model: ModelRegistry,
    *,
    supported_datasets: list[str],
    param_schema: list[dict],
    defaults: dict[str, Any],
    capabilities: dict[str, Any],
    meta: dict[str, Any],
) -> None:
    session.execute(delete(ModelDataset).where(ModelDataset.model_id == model.id))
    session.execute(delete(ModelParam).where(ModelParam.model_id == model.id))
    session.execute(delete(ModelDefault).where(ModelDefault.model_id == model.id))
    session.execute(delete(ModelCapability).where(ModelCapability.model_id == model.id))
    session.execute(delete(ModelAttribute).where(ModelAttribute.model_id == model.id))

    for pattern in supported_datasets or ["*"]:
        session.add(ModelDataset(model_id=model.id, dataset_pattern=str(pattern)))

    schema_keys = set()
    for order, item in enumerate(param_schema or []):
        key = str(item.get("key", "")).strip()
        if not key:
            continue
        schema_keys.add(key)
        type_ = str(item.get("type", "str"))
        default = defaults.get(key, item.get("default"))
        param = ModelParam(
            model_id=model.id,
            key=key,
            label=str(item.get("label", key)),
            type=type_,
            help_text=str(item.get("help", "")),
            cli_flag=str(item.get("cli", "")),
            applies_to=str(item.get("applies_to", "")),
            sort_order=order,
        )
        if default is not None:
            if type_ in {"int", "float"}:
                try:
                    param.default_number = float(default)
                except (TypeError, ValueError):
                    text, value_type = encode_value(default)
                    param.default_text, param.default_type = text, value_type
            else:
                text, value_type = encode_value(default)
                param.default_text, param.default_type = text, value_type
        for bound_key, attr in (("min", "min_value"), ("max", "max_value"), ("step", "step_value")):
            value = item.get(bound_key)
            if value is not None:
                try:
                    setattr(param, attr, float(value))
                except (TypeError, ValueError):
                    pass
        session.add(param)
        session.flush()
        for choice in item.get("choices") or []:
            session.add(ModelParamChoice(param_id=param.id, value=str(choice)))

    for key, value in (defaults or {}).items():
        if key in schema_keys:
            continue
        text, value_type = encode_value(value)
        session.add(ModelDefault(model_id=model.id, key=str(key), value_text=text, value_type=value_type))

    for key, value in (capabilities or {}).items():
        text, value_type = encode_value(value)
        session.add(
            ModelCapability(model_id=model.id, key=str(key), value_text=text, value_type=value_type)
        )
    for key, value in (meta or {}).items():
        text, value_type = encode_value(value)
        session.add(
            ModelAttribute(model_id=model.id, key=str(key), value_text=text, value_type=value_type)
        )
    session.flush()


def set_comparison_links(
    session: Session,
    comparison,
    run_ids: list[int],
    group_ids: list[int],
    options: dict[str, Any],
) -> None:
    session.execute(delete(ComparisonRun).where(ComparisonRun.comparison_id == comparison.id))
    session.execute(delete(ComparisonGroup).where(ComparisonGroup.comparison_id == comparison.id))
    session.execute(delete(ComparisonOption).where(ComparisonOption.comparison_id == comparison.id))
    for position, run_id in enumerate(run_ids or []):
        session.add(ComparisonRun(comparison_id=comparison.id, run_id=int(run_id), position=position))
    for position, group_id in enumerate(group_ids or []):
        session.add(
            ComparisonGroup(comparison_id=comparison.id, group_id=int(group_id), position=position)
        )
    for key, value in (options or {}).items():
        text, value_type = encode_value(value)
        session.add(
            ComparisonOption(
                comparison_id=comparison.id,
                key=str(key),
                value_text=text,
                value_type=value_type,
            )
        )
    session.flush()
