from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class DatasetIngestRequest(BaseModel):
    source_root: str | None = None
    skip_existing: bool = True


class DatasetPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    class_names: list[str] | None = None
    notes: str | None = None
    default_patch_size: int | None = Field(default=None, ge=1, le=127)


class SplitCreate(BaseModel):
    method: Literal[
        "reference", "reference_protocol", "paper_protocol", "predefined", "official",
        "ratio", "stratified_ratio", "fixed_count", "stratified_fixed_count",
        "manual", "manual_counts",
    ] = "stratified_fixed_count"
    seed: int = 42
    train_count_per_class: int | None = Field(default=None, ge=1)
    val_count_per_class: int | None = Field(default=None, ge=0)
    test_count_per_class: int | None = Field(default=None, ge=0)
    train_counts: dict[int, int] | None = None
    val_counts: dict[int, int] | None = None
    test_counts: dict[int, int] | None = None
    train_ratio: float | None = Field(default=0.1, gt=0, lt=1)
    val_ratio: float = Field(default=0.0, ge=0, le=0.9)
    test_ratio: float | None = Field(default=None, ge=0, le=0.99)
    use_train_as_val: bool = True
    sample_size: int | None = Field(default=None, ge=1)
    name: str | None = None


class RunCreate(BaseModel):
    dataset_version_id: int
    split_id: int | None = None
    split_config: SplitCreate | None = None
    model_id: int
    params: dict[str, Any] = Field(default_factory=dict)
    seed: int = 42
    device: str = "auto"
    stage: str = ""
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    name: str | None = None
    repeats: int = Field(default=1, ge=1, le=32)
    seeds: list[int] | None = None

    @field_validator("device")
    @classmethod
    def check_device(cls, value: str) -> str:
        value = (value or "auto").strip()
        allowed = {"auto", "cpu"}
        if value in allowed or value.startswith("cuda:") or value.isdigit():
            return value
        raise ValueError("device must be auto, cpu, an integer GPU index or cuda:N")


def validate_native_training_params(
    params: dict[str, Any],
    schema: list[dict[str, Any]] | None = None,
) -> None:
    """Validate training params against ``native_training_schema()`` constraints.

    Raises ``ValueError`` with an explicit Chinese message on the first invalid
    parameter. Keys not present in the shared native training schema (model
    specific params) are left for the model builder/adapters.
    """
    if schema is None:
        from .services.model_registry import native_training_schema

        schema = native_training_schema()
    for spec in schema or []:
        key = str(spec.get("key") or "")
        if not key or key not in (params or {}):
            continue
        value = params.get(key)
        if value is None:
            continue
        type_ = str(spec.get("type") or "str").lower()
        if type_ == "int":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"参数 {key} 必须为整数，实际为 {value!r}")
            if isinstance(value, float) and not value.is_integer():
                raise ValueError(f"参数 {key} 必须为整数，实际为 {value!r}")
            number: int | float = int(value)
        elif type_ == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"参数 {key} 必须为数值，实际为 {value!r}")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"参数 {key} 必须为有限数值，实际为 {value!r}")
        elif type_ in {"bool", "boolean"}:
            if not isinstance(value, bool):
                raise ValueError(f"参数 {key} 必须为布尔值，实际为 {value!r}")
            continue
        else:
            choices = spec.get("choices")
            if choices:
                if value not in choices:
                    raise ValueError(
                        f"参数 {key} 必须是 {', '.join(map(str, choices))} 之一，实际为 {value!r}"
                    )
            elif type_ in {"str", "select"} and not isinstance(value, str):
                raise ValueError(f"参数 {key} 必须为字符串，实际为 {value!r}")
            continue
        minimum = spec.get("min")
        maximum = spec.get("max")
        if minimum is not None and number < float(minimum):
            raise ValueError(f"参数 {key} 不能小于 {minimum}，实际为 {value!r}")
        if maximum is not None and number > float(maximum):
            raise ValueError(f"参数 {key} 不能大于 {maximum}，实际为 {value!r}")


class RunBatchCreate(BaseModel):
    runs: list[RunCreate]


class RunBatchDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class InferenceRequest(BaseModel):
    dataset_version_id: int | None = None
    checkpoint_id: int | None = None
    split_id: int | None = None
    device: str = "auto"
    notes: str = ""


class ComparisonCreate(BaseModel):
    name: str
    run_ids: list[int] = Field(default_factory=list)
    group_ids: list[int] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


class ModelSyncResponse(BaseModel):
    models: list[dict]


class ModelAssetPatch(BaseModel):
    name: str | None = None
    notes: str | None = None


class RunCancelResponse(BaseModel):
    ok: bool
    status: str


PaperStatus = Literal["unread", "reading", "read"]
PaperPartition = Literal["", "1区", "2区", "3区", "4区", "会议", "预印本"]


class AgentAdaptRequest(BaseModel):
    target_id: int | None = None
    model_id: int | None = None
    alias: str = Field(default="", max_length=128)
    online: bool = True


class AgentPaperEnrichRequest(BaseModel):
    all_missing: bool = False
    limit: int = Field(default=20, ge=1, le=200)
    online: bool = True


class PaperUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    authors: str | None = Field(default=None, max_length=1024)
    venue: str | None = Field(default=None, max_length=256)
    year: int | None = Field(default=None, ge=1900, le=2100)
    doi: str | None = Field(default=None, max_length=256)
    url: str | None = Field(default=None, max_length=1024)
    abstract: str | None = None
    notes: str | None = None
    status: PaperStatus | None = None
    favorite: bool | None = None
    partition: PaperPartition | None = None
    tags: list[str] | None = None
