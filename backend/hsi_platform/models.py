from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def encode_value(value: Any) -> tuple[str, str]:
    if value is None:
        return "", "null"
    if isinstance(value, bool):
        return ("true" if value else "false"), "bool"
    if isinstance(value, int):
        return str(value), "int"
    if isinstance(value, float):
        return repr(value), "float"
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, ensure_ascii=False), "json"
    return str(value), "str"


def decode_value(text: str | None, value_type: str | None) -> Any:
    if text is None:
        return None
    if value_type == "null":
        return None
    if value_type == "bool":
        return str(text).lower() in {"1", "true", "yes"}
    if value_type == "int":
        try:
            return int(text)
        except (TypeError, ValueError):
            return text
    if value_type == "float":
        try:
            return float(text)
        except (TypeError, ValueError):
            return text
    if value_type == "json":
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return text
    return text


class FileRecord(Base):
    __tablename__ = "files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    object_key: Mapped[str] = mapped_column(String(512), unique=True)
    filename: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sha256": self.sha256,
            "object_key": self.object_key,
            "filename": self.filename,
            "content_type": self.content_type,
            "size": self.size,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256))
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(512), default="")
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    default_patch_size: Mapped[int] = mapped_column(Integer, default=13)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    versions: Mapped[list["DatasetVersion"]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", order_by="DatasetVersion.version.desc()"
    )

    @property
    def latest_version(self) -> "DatasetVersion | None":
        return self.versions[0] if self.versions else None

    @property
    def class_names(self) -> list[str]:
        latest = self.latest_version
        return latest.class_names if latest else []


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "version", name="uq_dataset_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    height: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=0)
    bands: Mapped[int] = mapped_column(Integer, default=0)
    dtype: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="ready", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    dataset: Mapped["Dataset"] = relationship(back_populates="versions")
    files: Mapped[list["DatasetFile"]] = relationship(
        back_populates="version", cascade="all, delete-orphan"
    )
    class_rows: Mapped[list["DatasetClass"]] = relationship(
        back_populates="version", cascade="all, delete-orphan", order_by="DatasetClass.class_id"
    )
    warnings: Mapped[list["DatasetVersionWarning"]] = relationship(
        back_populates="version", cascade="all, delete-orphan"
    )
    splits: Mapped[list["Split"]] = relationship(
        back_populates="dataset_version", cascade="all, delete-orphan"
    )

    @property
    def shape(self) -> list[int]:
        return [self.height, self.width, self.bands]

    @property
    def classes(self) -> int:
        return len(self.class_rows)

    @property
    def class_names(self) -> list[str]:
        return [row.name for row in self.class_rows]

    @property
    def class_counts(self) -> dict[str, int]:
        return {str(row.class_id): row.pixel_count for row in self.class_rows}

    @property
    def labeled_pixels(self) -> int:
        return sum(row.pixel_count for row in self.class_rows)

    @property
    def meta(self) -> dict[str, Any]:
        cube = next((item for item in self.files if item.role in {"cube", "cube_gt"}), None)
        gt = next((item for item in self.files if item.role in {"gt", "cube_gt"}), None)
        previews = {
            item.role: item.relative_path
            for item in self.files
            if item.role.startswith("preview_")
        }
        return {
            "source_dir": self.dataset.source if self.dataset else "",
            "cube_file": cube.relative_path if cube else "",
            "cube_key": cube.array_key if cube else "",
            "gt_file": gt.relative_path if gt else "",
            "gt_key": gt.array_key if gt else "",
            "warnings": [item.message for item in self.warnings],
            "preview_keys": previews,
        }


class DatasetClass(Base):
    __tablename__ = "dataset_classes"
    __table_args__ = (UniqueConstraint("version_id", "class_id", name="uq_dataset_class"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), index=True
    )
    class_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(256))
    pixel_count: Mapped[int] = mapped_column(Integer, default=0)

    version: Mapped["DatasetVersion"] = relationship(back_populates="class_rows")


class DatasetVersionWarning(Base):
    __tablename__ = "dataset_version_warnings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), index=True
    )
    message: Mapped[str] = mapped_column(Text)

    version: Mapped["DatasetVersion"] = relationship(back_populates="warnings")


class DatasetFile(Base):
    __tablename__ = "dataset_files"
    __table_args__ = (
        UniqueConstraint("version_id", "relative_path", name="uq_dataset_file_path"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), index=True
    )
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32), default="other")
    relative_path: Mapped[str] = mapped_column(String(512))
    array_key: Mapped[str] = mapped_column(String(256), default="")

    version: Mapped["DatasetVersion"] = relationship(back_populates="files")
    file: Mapped["FileRecord"] = relationship()


class Split(Base):
    __tablename__ = "splits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_version_id: Mapped[int] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(256))
    method: Mapped[str] = mapped_column(String(64))
    seed: Mapped[int] = mapped_column(Integer, default=42)
    train_count: Mapped[int] = mapped_column(Integer, default=0)
    val_count: Mapped[int] = mapped_column(Integer, default=0)
    test_count: Mapped[int] = mapped_column(Integer, default=0)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    file_id: Mapped[int | None] = mapped_column(ForeignKey("files.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    dataset_version: Mapped["DatasetVersion"] = relationship(back_populates="splits")
    file: Mapped["FileRecord | None"] = relationship()
    param_rows: Mapped[list["SplitParam"]] = relationship(
        back_populates="split", cascade="all, delete-orphan", order_by="SplitParam.key"
    )
    class_stats: Mapped[list["SplitClassStat"]] = relationship(
        back_populates="split", cascade="all, delete-orphan", order_by="SplitClassStat.class_id"
    )

    @property
    def config(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type) for row in self.param_rows
        }

    @property
    def meta(self) -> dict[str, Any]:
        config = self.config
        return {
            "class_stats": [
                {
                    "class_id": row.class_id,
                    "total_count": row.total_count,
                    "train_count": row.train_count,
                    "val_count": row.val_count,
                    "test_count": row.test_count,
                }
                for row in self.class_stats
            ],
            "val_source": config.get("val_source", ""),
            "split_mode": config.get("split_mode", self.method),
            "reference": config.get("reference", ""),
            "sample_size": config.get("sample_size"),
            "train_count_per_class": config.get("train_count_per_class"),
            "train_ratio": config.get("train_ratio"),
            "val_ratio": config.get("val_ratio"),
        }


class SplitParam(Base):
    __tablename__ = "split_params"
    __table_args__ = (UniqueConstraint("split_id", "key", name="uq_split_param"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    split_id: Mapped[int] = mapped_column(ForeignKey("splits.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    split: Mapped["Split"] = relationship(back_populates="param_rows")


class SplitClassStat(Base):
    __tablename__ = "split_class_stats"
    __table_args__ = (UniqueConstraint("split_id", "class_id", name="uq_split_class"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    split_id: Mapped[int] = mapped_column(ForeignKey("splits.id", ondelete="CASCADE"), index=True)
    class_id: Mapped[int] = mapped_column(Integer)
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    train_count: Mapped[int] = mapped_column(Integer, default=0)
    val_count: Mapped[int] = mapped_column(Integer, default=0)
    test_count: Mapped[int] = mapped_column(Integer, default=0)

    split: Mapped["Split"] = relationship(back_populates="class_stats")


class ModelRegistry(Base):
    __tablename__ = "models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256))
    family: Mapped[str] = mapped_column(String(64), default="other")
    base_model: Mapped[str] = mapped_column(String(256), default="")
    variant_label: Mapped[str] = mapped_column(String(128), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    source_type: Mapped[str] = mapped_column(String(32), default="native")
    code_availability: Mapped[str] = mapped_column(String(32), default="reproduction")
    source_path: Mapped[str] = mapped_column(String(512), default="")
    entry: Mapped[str] = mapped_column(String(512), default="")
    python_path: Mapped[str] = mapped_column(String(512), default="")
    adapter_file: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[str] = mapped_column(String(32), default="ready", index=True)
    status_detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dataset_rows: Mapped[list["ModelDataset"]] = relationship(
        back_populates="model", cascade="all, delete-orphan"
    )
    param_rows: Mapped[list["ModelParam"]] = relationship(
        back_populates="model", cascade="all, delete-orphan", order_by="ModelParam.sort_order"
    )
    default_rows: Mapped[list["ModelDefault"]] = relationship(
        back_populates="model", cascade="all, delete-orphan"
    )
    capability_rows: Mapped[list["ModelCapability"]] = relationship(
        back_populates="model", cascade="all, delete-orphan"
    )
    attribute_rows: Mapped[list["ModelAttribute"]] = relationship(
        back_populates="model", cascade="all, delete-orphan"
    )

    @property
    def supported_datasets(self) -> list[str]:
        return [row.dataset_pattern for row in self.dataset_rows]

    @staticmethod
    def _row_default(row: "ModelParam"):
        if row.default_number is not None:
            return int(row.default_number) if row.type == "int" else row.default_number
        if row.default_text is not None:
            return decode_value(row.default_text, row.default_type)
        return None

    @property
    def param_schema(self) -> list[dict[str, Any]]:
        result = []
        for row in self.param_rows:
            item = {
                "key": row.key,
                "label": row.label,
                "type": row.type,
                "help": row.help_text,
                "cli": row.cli_flag,
                "applies_to": row.applies_to,
            }
            default = self._row_default(row)
            if default is not None:
                item["default"] = default
            if row.min_value is not None:
                item["min"] = row.min_value
            if row.max_value is not None:
                item["max"] = row.max_value
            if row.step_value is not None:
                item["step"] = row.step_value
            choices = [choice.value for choice in row.choices]
            if choices:
                item["choices"] = choices
            result.append(item)
        return result

    @property
    def defaults(self) -> dict[str, Any]:
        values = {
            row.key: decode_value(row.value_text, row.value_type)
            for row in self.default_rows
        }
        for row in self.param_rows:
            default = self._row_default(row)
            if default is not None:
                values.setdefault(row.key, default)
        return values

    @property
    def capabilities(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type)
            for row in self.capability_rows
        }

    @property
    def meta(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type)
            for row in self.attribute_rows
        }


class ModelDataset(Base):
    __tablename__ = "model_datasets"
    __table_args__ = (UniqueConstraint("model_id", "dataset_pattern", name="uq_model_dataset"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    dataset_pattern: Mapped[str] = mapped_column(String(128))

    model: Mapped["ModelRegistry"] = relationship(back_populates="dataset_rows")


class ModelParam(Base):
    __tablename__ = "model_params"
    __table_args__ = (UniqueConstraint("model_id", "key", name="uq_model_param"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(256), default="")
    type: Mapped[str] = mapped_column(String(32), default="str")
    default_text: Mapped[str | None] = mapped_column(Text)
    default_type: Mapped[str] = mapped_column(String(16), default="str")
    default_number: Mapped[float | None] = mapped_column(Float)
    min_value: Mapped[float | None] = mapped_column(Float)
    max_value: Mapped[float | None] = mapped_column(Float)
    step_value: Mapped[float | None] = mapped_column(Float)
    help_text: Mapped[str] = mapped_column(Text, default="")
    cli_flag: Mapped[str] = mapped_column(String(128), default="")
    applies_to: Mapped[str] = mapped_column(String(64), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    model: Mapped["ModelRegistry"] = relationship(back_populates="param_rows")
    choices: Mapped[list["ModelParamChoice"]] = relationship(
        back_populates="param", cascade="all, delete-orphan", order_by="ModelParamChoice.value"
    )


class ModelParamChoice(Base):
    __tablename__ = "model_param_choices"
    __table_args__ = (UniqueConstraint("param_id", "value", name="uq_model_param_choice"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    param_id: Mapped[int] = mapped_column(
        ForeignKey("model_params.id", ondelete="CASCADE"), index=True
    )
    value: Mapped[str] = mapped_column(String(256))

    param: Mapped["ModelParam"] = relationship(back_populates="choices")


class ModelDefault(Base):
    __tablename__ = "model_defaults"
    __table_args__ = (UniqueConstraint("model_id", "key", name="uq_model_default"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    model: Mapped["ModelRegistry"] = relationship(back_populates="default_rows")


class ModelCapability(Base):
    __tablename__ = "model_capabilities"
    __table_args__ = (UniqueConstraint("model_id", "key", name="uq_model_capability"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    model: Mapped["ModelRegistry"] = relationship(back_populates="capability_rows")


class ModelAttribute(Base):
    __tablename__ = "model_attributes"
    __table_args__ = (UniqueConstraint("model_id", "key", name="uq_model_attribute"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    model: Mapped["ModelRegistry"] = relationship(back_populates="attribute_rows")


class RunGroup(Base):
    __tablename__ = "run_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    dataset_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL"), index=True
    )
    model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"))
    stage: Mapped[str] = mapped_column(String(64), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    runs: Mapped[list["Run"]] = relationship(back_populates="group", order_by="Run.seed")

    @property
    def seeds(self) -> list[int]:
        return [run.seed for run in self.runs]

    @property
    def base_params(self) -> dict[str, Any]:
        return self.runs[0].params if self.runs else {}


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(32), default="researcher", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    email: Mapped[str] = mapped_column(
        String(255), default="", server_default="", index=True
    )
    oidc_subject: Mapped[str] = mapped_column(
        String(255), default="", server_default="", index=True
    )
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    mfa_secret_encrypted: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )
    mfa_recovery_codes: Mapped[str] = mapped_column(
        Text, default="[]", server_default="[]"
    )
    notify_webhook_url: Mapped[str] = mapped_column(
        String(512), default="", server_default=""
    )
    notify_email: Mapped[str] = mapped_column(
        String(255), default="", server_default=""
    )
    notify_on_success: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    notify_on_failure: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_status_created", "status", "created_at"),
        Index("ix_runs_dataset_model", "dataset_version_id", "model_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256), default="")
    kind: Mapped[str] = mapped_column(String(16), default="train", index=True)
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("run_groups.id", ondelete="SET NULL"), index=True
    )
    parent_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("runs.id", ondelete="SET NULL"), index=True
    )
    dataset_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL"), index=True
    )
    split_id: Mapped[int | None] = mapped_column(
        ForeignKey("splits.id", ondelete="SET NULL"), index=True
    )
    model_id: Mapped[int | None] = mapped_column(
        ForeignKey("models.id", ondelete="SET NULL"), index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    checkpoint_id: Mapped[int | None] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(Integer, default=42)
    device: Mapped[str] = mapped_column(String(32), default="auto")
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(64), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    pid: Mapped[int | None] = mapped_column(Integer)
    tmux_session: Mapped[str | None] = mapped_column(String(128))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_sec: Mapped[float | None] = mapped_column(Float)
    best_epoch: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    group: Mapped["RunGroup | None"] = relationship(back_populates="runs")
    split: Mapped["Split | None"] = relationship()
    dataset_version: Mapped["DatasetVersion | None"] = relationship()
    model_record: Mapped["ModelRegistry | None"] = relationship()
    param_rows: Mapped[list["RunParam"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    tag_rows: Mapped[list["RunTag"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    metric_rows: Mapped[list["RunMetric"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="RunMetric.epoch"
    )
    confusion_rows: Mapped[list["RunConfusion"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    summary_record: Mapped["RunSummary | None"] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )
    artifacts: Mapped[list["Artifact"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    checkpoints: Mapped[list["Checkpoint"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )

    @property
    def params(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type)
            for row in self.param_rows
            if row.section == "model"
        }

    @property
    def config(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type)
            for row in self.param_rows
            if row.section == "training"
        }

    @property
    def tags(self) -> list[str]:
        return [row.tag for row in self.tag_rows]

    @property
    def split_fingerprint(self) -> str:
        return self.split.fingerprint if self.split else ""

    @property
    def metrics(self) -> dict[str, Any]:
        rows = [row for row in self.metric_rows if row.phase == "test" and row.oa is not None]
        if not rows:
            rows = [row for row in self.metric_rows if row.phase == "val" and row.oa is not None]
        if not rows:
            return {}
        target_epoch = self.best_epoch if self.best_epoch is not None else rows[-1].epoch
        row = next((item for item in rows if item.epoch == target_epoch), rows[-1])
        per_class = {str(item.class_id): item.accuracy for item in row.class_rows if item.accuracy is not None}
        per_class_f1 = {str(item.class_id): item.f1 for item in row.class_rows if item.f1 is not None}
        support = {str(item.class_id): item.support for item in row.class_rows}
        confusion = []
        if self.dataset_version:
            n = max(1, self.dataset_version.classes)
            confusion = [[0 for _ in range(n)] for _ in range(n)]
            for item in self.confusion_rows:
                if item.epoch == row.epoch and item.phase == row.phase:
                    if 0 <= item.true_class < n and 0 <= item.pred_class < n:
                        confusion[item.true_class][item.pred_class] = item.count
        return {
            "oa": row.oa,
            "aa": row.aa,
            "kappa": row.kappa,
            "per_class_accuracy": per_class,
            "per_class_f1": per_class_f1,
            "support": support,
            "confusion_matrix": confusion,
            "num_samples": sum(support.values()) if support else None,
            "class_ids": sorted(int(key) for key in per_class),
        }

    @property
    def summary(self) -> dict[str, Any]:
        record = self.summary_record
        return {
            "metrics": self.metrics,
            "best_epoch": self.best_epoch,
            "duration_sec": self.duration_sec,
            "epochs_ran": record.epochs_ran if record else None,
            "selection_mode": record.selection_mode if record else None,
            "val_is_train": record.val_is_train if record else None,
            "model_kind": record.model_kind if record else None,
            "metrics_source": record.metrics_source if record else None,
            "result_file": record.result_file if record else None,
        }


class RunParam(Base):
    __tablename__ = "run_params"
    __table_args__ = (UniqueConstraint("run_id", "section", "key", name="uq_run_param"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(32), default="model")
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    run: Mapped["Run"] = relationship(back_populates="param_rows")


class RunTag(Base):
    __tablename__ = "run_tags"
    __table_args__ = (UniqueConstraint("run_id", "tag", name="uq_run_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    tag: Mapped[str] = mapped_column(String(128))

    run: Mapped["Run"] = relationship(back_populates="tag_rows")


class RunSummary(Base):
    __tablename__ = "run_summaries"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    epochs_ran: Mapped[int | None] = mapped_column(Integer)
    selection_mode: Mapped[str] = mapped_column(String(32), default="")
    val_is_train: Mapped[bool] = mapped_column(Boolean, default=False)
    model_kind: Mapped[str] = mapped_column(String(32), default="")
    metrics_source: Mapped[str] = mapped_column(String(64), default="")
    result_file: Mapped[str] = mapped_column(String(1024), default="")

    run: Mapped["Run"] = relationship(back_populates="summary_record")


class RunMetric(Base):
    __tablename__ = "run_metrics"
    __table_args__ = (UniqueConstraint("run_id", "epoch", "phase", name="uq_run_metric"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    epoch: Mapped[int] = mapped_column(Integer)
    phase: Mapped[str] = mapped_column(String(16), default="test")
    loss: Mapped[float | None] = mapped_column(Float)
    oa: Mapped[float | None] = mapped_column(Float)
    aa: Mapped[float | None] = mapped_column(Float)
    kappa: Mapped[float | None] = mapped_column(Float)
    lr: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped["Run"] = relationship(back_populates="metric_rows")
    class_rows: Mapped[list["RunMetricClass"]] = relationship(
        back_populates="metric", cascade="all, delete-orphan", order_by="RunMetricClass.class_id"
    )


class RunMetricClass(Base):
    __tablename__ = "run_metric_classes"
    __table_args__ = (UniqueConstraint("metric_id", "class_id", name="uq_run_metric_class"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metric_id: Mapped[int] = mapped_column(
        ForeignKey("run_metrics.id", ondelete="CASCADE"), index=True
    )
    class_id: Mapped[int] = mapped_column(Integer)
    accuracy: Mapped[float | None] = mapped_column(Float)
    f1: Mapped[float | None] = mapped_column(Float)
    support: Mapped[int] = mapped_column(Integer, default=0)

    metric: Mapped["RunMetric"] = relationship(back_populates="class_rows")


class RunConfusion(Base):
    __tablename__ = "run_confusion"
    __table_args__ = (
        UniqueConstraint("run_id", "epoch", "phase", "true_class", "pred_class", name="uq_run_confusion"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    epoch: Mapped[int] = mapped_column(Integer)
    phase: Mapped[str] = mapped_column(String(16), default="test")
    true_class: Mapped[int] = mapped_column(Integer)
    pred_class: Mapped[int] = mapped_column(Integer)
    count: Mapped[int] = mapped_column(Integer, default=0)

    run: Mapped["Run"] = relationship(back_populates="confusion_rows")


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(64), default="other")
    name: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped["Run"] = relationship(back_populates="artifacts")
    file: Mapped["FileRecord"] = relationship()

    @property
    def meta(self) -> dict[str, Any]:
        return {"size": self.file.size, "sha256": self.file.sha256}


class Checkpoint(Base):
    __tablename__ = "checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    epoch: Mapped[int] = mapped_column(Integer, default=0)
    is_best: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped["Run"] = relationship(back_populates="checkpoints")
    file: Mapped["FileRecord"] = relationship()

    @property
    def metrics(self) -> dict[str, Any]:
        row = next(
            (
                item
                for item in self.run.metric_rows
                if item.epoch == self.epoch and item.phase == "test"
            ),
            None,
        )
        if row is None:
            return {}
        return {"oa": row.oa, "aa": row.aa, "kappa": row.kappa, "loss": row.loss}


class Comparison(Base):
    __tablename__ = "comparisons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run_links: Mapped[list["ComparisonRun"]] = relationship(
        back_populates="comparison", cascade="all, delete-orphan", order_by="ComparisonRun.position"
    )
    group_links: Mapped[list["ComparisonGroup"]] = relationship(
        back_populates="comparison", cascade="all, delete-orphan", order_by="ComparisonGroup.position"
    )
    option_rows: Mapped[list["ComparisonOption"]] = relationship(
        back_populates="comparison", cascade="all, delete-orphan"
    )

    @property
    def run_ids(self) -> list[int]:
        return [row.run_id for row in self.run_links]

    @property
    def group_ids(self) -> list[int]:
        return [row.group_id for row in self.group_links]

    @property
    def options(self) -> dict[str, Any]:
        return {
            row.key: decode_value(row.value_text, row.value_type) for row in self.option_rows
        }


class ComparisonRun(Base):
    __tablename__ = "comparison_runs"
    __table_args__ = (UniqueConstraint("comparison_id", "run_id", name="uq_comparison_run"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comparison_id: Mapped[int] = mapped_column(
        ForeignKey("comparisons.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    comparison: Mapped["Comparison"] = relationship(back_populates="run_links")


class ComparisonGroup(Base):
    __tablename__ = "comparison_groups"
    __table_args__ = (UniqueConstraint("comparison_id", "group_id", name="uq_comparison_group"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comparison_id: Mapped[int] = mapped_column(
        ForeignKey("comparisons.id", ondelete="CASCADE"), index=True
    )
    group_id: Mapped[int] = mapped_column(
        ForeignKey("run_groups.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)

    comparison: Mapped["Comparison"] = relationship(back_populates="group_links")


class ComparisonOption(Base):
    __tablename__ = "comparison_options"
    __table_args__ = (UniqueConstraint("comparison_id", "key", name="uq_comparison_option"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comparison_id: Mapped[int] = mapped_column(
        ForeignKey("comparisons.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")

    comparison: Mapped["Comparison"] = relationship(back_populates="option_rows")


class RunResource(Base):
    __tablename__ = "run_resources"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    gpu_index: Mapped[int | None] = mapped_column(Integer)
    gpu_memory_peak_mb: Mapped[int | None] = mapped_column(Integer)
    gpu_memory_avg_mb: Mapped[float | None] = mapped_column(Float)
    gpu_util_avg: Mapped[float | None] = mapped_column(Float)
    gpu_util_max: Mapped[float | None] = mapped_column(Float)
    cpu_peak_percent: Mapped[float | None] = mapped_column(Float)
    ram_peak_mb: Mapped[int | None] = mapped_column(Integer)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    scope: Mapped[str] = mapped_column(String(32), default="process")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SplitPreset(Base):
    __tablename__ = "split_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256), unique=True)
    scope: Mapped[str] = mapped_column(String(32), default="custom")
    method: Mapped[str] = mapped_column(String(64), default="ratio")
    dataset_slug: Mapped[str | None] = mapped_column(String(128), index=True)
    model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"), index=True)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    seed: Mapped[int] = mapped_column(Integer, default=42)
    train_ratio: Mapped[float | None] = mapped_column(Float)
    val_ratio: Mapped[float | None] = mapped_column(Float)
    test_ratio: Mapped[float | None] = mapped_column(Float)
    train_count_per_class: Mapped[int | None] = mapped_column(Integer)
    val_count_per_class: Mapped[int | None] = mapped_column(Integer)
    test_count_per_class: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    class_counts: Mapped[list["SplitPresetClass"]] = relationship(
        back_populates="preset", cascade="all, delete-orphan", order_by="SplitPresetClass.id"
    )


class SplitPresetClass(Base):
    __tablename__ = "split_preset_classes"
    __table_args__ = (UniqueConstraint("preset_id", "class_id", "split", name="uq_split_preset_class"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    preset_id: Mapped[int] = mapped_column(
        ForeignKey("split_presets.id", ondelete="CASCADE"), index=True
    )
    class_id: Mapped[int] = mapped_column(Integer)
    split: Mapped[str] = mapped_column(String(16))
    count: Mapped[int] = mapped_column(Integer, default=0)

    preset: Mapped["SplitPreset"] = relationship(back_populates="class_counts")


class ModelAsset(Base):
    __tablename__ = "model_assets"
    __table_args__ = (UniqueConstraint("run_id", name="uq_model_asset_run"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    notes: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[int] = mapped_column(
        ForeignKey("runs.id", ondelete="RESTRICT"), index=True
    )
    checkpoint_id: Mapped[int | None] = mapped_column(
        ForeignKey("checkpoints.id", ondelete="RESTRICT")
    )
    model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"))
    dataset_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    run: Mapped["Run"] = relationship()
    checkpoint: Mapped["Checkpoint | None"] = relationship()
    model: Mapped["ModelRegistry | None"] = relationship()
    dataset_version: Mapped["DatasetVersion | None"] = relationship()


class Paper(Base):
    """A paper in the shared literature library."""

    __tablename__ = "papers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(512))
    authors: Mapped[str] = mapped_column(String(1024), default="")
    venue: Mapped[str] = mapped_column(String(256), default="")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doi: Mapped[str] = mapped_column(String(256), default="")
    url: Mapped[str] = mapped_column(String(1024), default="")
    abstract: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="unread", index=True)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    partition: Mapped[str] = mapped_column(String(16), default="", index=True)
    file_id: Mapped[int | None] = mapped_column(
        ForeignKey("files.id", ondelete="SET NULL"), index=True
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    file: Mapped["FileRecord | None"] = relationship()
    owner: Mapped["User | None"] = relationship()
    tags: Mapped[list["PaperTag"]] = relationship(
        back_populates="paper", cascade="all, delete-orphan", order_by="PaperTag.name"
    )
    content_record: Mapped["PaperContent | None"] = relationship(
        back_populates="paper", cascade="all, delete-orphan", uselist=False
    )


class PaperContent(Base):
    """Extracted PDF text, kept separate so list queries stay small."""

    __tablename__ = "paper_contents"

    paper_id: Mapped[int] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[str] = mapped_column(Text, default="")
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    text_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    paper: Mapped["Paper"] = relationship(back_populates="content_record")


class PaperTag(Base):
    __tablename__ = "paper_tags"
    __table_args__ = (UniqueConstraint("paper_id", "name", name="uq_paper_tag"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    paper_id: Mapped[int] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(64), index=True)

    paper: Mapped["Paper"] = relationship(back_populates="tags")


class AgentTask(Base):
    """A platform adaptation run (literature, dataset, model or health scan).

    Chat sessions, provider routing and tool calls belong to Orca; the platform
    only records the adaptation work it performs on request.
    """

    __tablename__ = "agent_tasks"
    __table_args__ = (Index("ix_agent_tasks_kind_created", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), default="analysis", index=True)
    target_type: Mapped[str] = mapped_column(String(32), default="")
    target_id: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    plan_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    dedupe_key: Mapped[str] = mapped_column(String(256), default="", index=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AppSetting(Base):
    """Platform-wide typed key/value settings (admin managed)."""

    __tablename__ = "app_settings"
    __table_args__ = (UniqueConstraint("key", name="uq_app_setting_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(128), index=True)
    value_text: Mapped[str] = mapped_column(Text, default="")
    value_type: Mapped[str] = mapped_column(String(16), default="str")
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(64), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    actor_username: Mapped[str] = mapped_column(String(128), default="", index=True)
    actor_role: Mapped[str] = mapped_column(String(32), default="")
    method: Mapped[str] = mapped_column(String(12), default="", index=True)
    path: Mapped[str] = mapped_column(String(512), default="")
    status_code: Mapped[int | None] = mapped_column(Integer)
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(512), default="")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class UserLLMConfig(Base):
    """每个用户独立的智能体 LLM 提供商配置（API Key 仅密文保存）。"""

    __tablename__ = "user_llm_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), default="deepseek")
    base_url: Mapped[str] = mapped_column(String(512), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    api_key_last4: Mapped[str] = mapped_column(String(8), default="")
    api_key_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_price_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    output_price_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    monthly_budget: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AgentUsageEvent(Base):
    """智能体 LLM 调用账本：每次成功或失败的调用都单独记账。"""

    __tablename__ = "agent_usage_events"
    __table_args__ = (
        Index("ix_agent_usage_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_tasks.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    operation: Mapped[str] = mapped_column(String(64), default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    input_cost: Mapped[float] = mapped_column(Float, default=0.0)
    output_cost: Mapped[float] = mapped_column(Float, default=0.0)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    price_input_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    price_output_per_million: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    error: Mapped[str] = mapped_column(Text, default="")
    request_id: Mapped[str] = mapped_column(String(64), default="")
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AgentChatSession(Base):
    """平台内嵌智能体的个人聊天会话（按用户隔离）。"""

    __tablename__ = "agent_chat_sessions"
    __table_args__ = (
        Index("ix_agent_chat_sessions_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(256), default="")
    provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AgentChatMessage(Base):
    """内嵌智能体聊天消息：保存内容、工具操作摘要与用量快照。"""

    __tablename__ = "agent_chat_messages"
    __table_args__ = (
        Index("ix_agent_chat_messages_session_id", "session_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("agent_chat_sessions.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16), default="user")
    content: Mapped[str] = mapped_column(Text, default="")
    operations_json: Mapped[str] = mapped_column(Text, default="[]")
    usage_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiToken(Base):
    """个人 API Token（仅保存 SHA-256 摘要与前缀，明文只在创建时返回一次）。"""

    __tablename__ = "api_tokens"
    __table_args__ = (
        Index("ix_api_tokens_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(128), default="", server_default="")
    token_prefix: Mapped[str] = mapped_column(
        String(24), default="", server_default="", index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    scopes: Mapped[str] = mapped_column(
        String(128), default="read,write", server_default="read,write"
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
