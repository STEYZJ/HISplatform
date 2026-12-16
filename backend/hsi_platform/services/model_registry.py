from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ModelRegistry
from ..training.native_models import native_specs
from .records import set_model_metadata

logger = logging.getLogger(__name__)


def _p(
    key: str,
    label: str,
    type_: str,
    default,
    minimum=None,
    maximum=None,
    step=None,
    help_: str = "",
    applies_to: str | None = None,
    choices: list[str] | None = None,
) -> dict:
    item = {"key": key, "label": label, "type": type_, "default": default, "help": help_}
    if choices:
        item["choices"] = choices
    if minimum is not None:
        item["min"] = minimum
    if maximum is not None:
        item["max"] = maximum
    if step is not None:
        item["step"] = step
    if applies_to:
        item["applies_to"] = applies_to
    return item


def native_training_schema() -> list[dict]:
    return [
        _p("epochs", "训练轮数", "int", 100, 1, 5000, 1),
        _p("batch_size", "Batch size", "int", 64, 1, 4096, 1),
        _p("eval_batch_size", "评估 batch", "int", 512, 1, 8192, 1),
        _p("lr", "学习率", "float", 1e-3, 1e-6, 1.0, 1e-5),
        _p("weight_decay", "Weight decay", "float", 1e-4, 0.0, 1.0, 1e-5),
        _p("scheduler", "学习率调度", "select", "cosine", help_="cosine / step / none", choices=["cosine", "step", "none"]),
        _p("patience", "早停 patience", "int", 30, 0, 1000, 1),
        _p("label_smoothing", "Label smoothing", "float", 0.0, 0.0, 0.5, 0.01),
        _p("patch_size", "Patch size", "int", 13, 1, 63, 2, applies_to="patch"),
        _p("pca_components", "PCA 波段数", "int", 0, 0, 512, 1, help_="0 表示不降维"),
        _p("num_workers", "DataLoader workers", "int", 0, 0, 16, 1),
        _p("amp", "混合精度 AMP", "bool", True),
        _p("test_every", "测试评估间隔", "int", 1, 1, 50, 1, help_="每隔多少 epoch 评估 test"),
        _p("map_after_train", "训练后生成分类图", "bool", True),
        _p("deterministic", "确定性训练", "bool", False),
    ]


def _upsert_model(
    session: Session,
    slug: str,
    name: str,
    family: str,
    base_model: str,
    variant_label: str,
    description: str,
    source_type: str,
    code_availability: str,
    source_path: str,
    entry: str,
    python_path: str,
    adapter_file: str,
    supported_datasets: list[str],
    param_schema: list[dict],
    defaults: dict,
    capabilities: dict,
    meta: dict,
    status: str = "unknown",
) -> ModelRegistry:
    record = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == slug))
    if record is None:
        record = ModelRegistry(slug=slug, name=name, family=family, status=status)
        session.add(record)
        session.flush()
    elif record.deleted_at is not None:
        return record
    record.name = name
    record.family = family
    record.base_model = base_model or name
    record.variant_label = variant_label
    record.description = description
    record.source_type = source_type
    record.code_availability = code_availability
    record.source_path = source_path
    record.entry = entry
    record.python_path = python_path
    record.adapter_file = adapter_file
    set_model_metadata(
        session,
        record,
        supported_datasets=supported_datasets,
        param_schema=param_schema,
        defaults=defaults,
        capabilities=capabilities,
        meta=meta,
    )
    return record


def sync_native_models(session: Session) -> list[ModelRegistry]:
    from .adapters import normalize_capabilities

    records: list[ModelRegistry] = []
    for spec in native_specs():
        record = _upsert_model(
            session,
            slug=spec.slug,
            name=spec.name,
            family=spec.family,
            base_model=spec.name,
            variant_label="平台原生",
            description=spec.description,
            source_type="native",
            code_availability=spec.code_availability,
            source_path="backend/hsi_platform/training/native_models.py",
            entry="",
            python_path="",
            adapter_file="",
            supported_datasets=["*"],
            param_schema=spec.param_schema,
            defaults=spec.defaults,
            capabilities=normalize_capabilities(
                {
                    "per_epoch_metrics": True,
                    "classification_map": True,
                    "checkpoints": True,
                    "inference": True,
                    "sklearn": spec.sklearn,
                    "input_type": spec.input_type,
                    "requires_patch": spec.requires_patch,
                    "backend": "sklearn" if spec.sklearn else "torch",
                }
            ),
            meta={},
            status="ready",
        )
        if record.deleted_at is None:
            record.status = "ready"
            record.status_detail = ""
        records.append(record)
    session.flush()
    return records


def sync_adapters(session: Session) -> list[ModelRegistry]:
    from .adapters import load_adapter_files, normalize_capabilities

    settings = get_settings()
    records: list[ModelRegistry] = []
    for spec in load_adapter_files(settings.adapters_dir):
        record = _upsert_model(
            session,
            slug=spec.slug,
            name=spec.name,
            family=spec.family,
            base_model=spec.base_model or spec.name,
            variant_label=spec.variant_label,
            description=spec.description,
            source_type="external",
            code_availability=spec.code_availability,
            source_path=str(spec.source_path),
            entry=str(spec.entry),
            python_path=(f"conda:{spec.python_env}" if spec.python_env else str(spec.python)),
            adapter_file=str(spec.adapter_file),
            supported_datasets=spec.supported_datasets,
            param_schema=spec.param_schema,
            defaults=spec.defaults,
            capabilities=normalize_capabilities(spec.capabilities),
            meta=spec.meta,
            status="unknown",
        )
        records.append(record)
    session.flush()
    return records


def sync_all_models(session: Session) -> None:
    sync_native_models(session)
    sync_adapters(session)
    session.commit()
