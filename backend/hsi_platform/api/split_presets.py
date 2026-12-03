from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import SplitPreset, SplitPresetClass
from ..services.auth import require_admin, require_user

router = APIRouter(prefix="/api", tags=["split-presets"])


class PresetClassCount(BaseModel):
    class_id: int
    split: str
    count: int = Field(ge=0)


class SplitPresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    method: str = "ratio"
    scope: str = "custom"
    dataset_slug: str | None = None
    model_id: int | None = None
    seed: int = 42
    train_ratio: float | None = None
    val_ratio: float | None = None
    test_ratio: float | None = None
    train_count_per_class: int | None = None
    val_count_per_class: int | None = None
    test_count_per_class: int | None = None
    class_counts: list[PresetClassCount] = Field(default_factory=list)


def preset_payload(preset: SplitPreset) -> dict:
    return {
        "id": preset.id,
        "name": preset.name,
        "scope": preset.scope,
        "method": preset.method,
        "dataset_slug": preset.dataset_slug,
        "model_id": preset.model_id,
        "builtin": preset.builtin,
        "seed": preset.seed,
        "train_ratio": preset.train_ratio,
        "val_ratio": preset.val_ratio,
        "test_ratio": preset.test_ratio,
        "train_count_per_class": preset.train_count_per_class,
        "val_count_per_class": preset.val_count_per_class,
        "test_count_per_class": preset.test_count_per_class,
        "class_counts": [
            {"class_id": item.class_id, "split": item.split, "count": item.count}
            for item in preset.class_counts
        ],
    }


@router.get("/split-presets")
def list_split_presets(
    dataset_slug: str | None = None,
    model_id: int | None = None,
    session: Session = Depends(get_db),
):
    stmt = select(SplitPreset)
    conditions = []
    if dataset_slug:
        conditions.append(or_(SplitPreset.dataset_slug.is_(None), SplitPreset.dataset_slug == dataset_slug))
    if model_id:
        conditions.append(or_(SplitPreset.model_id.is_(None), SplitPreset.model_id == model_id))
    for condition in conditions:
        stmt = stmt.where(condition)
    presets = session.scalars(stmt.order_by(SplitPreset.builtin.desc(), SplitPreset.name)).all()
    return {"items": [preset_payload(item) for item in presets]}


@router.post("/split-presets")
def create_split_preset(payload: SplitPresetCreate, user=Depends(require_user), session: Session = Depends(get_db)):
    if session.scalar(select(SplitPreset).where(SplitPreset.name == payload.name)):
        raise HTTPException(409, "预设名称已存在")
    preset = SplitPreset(
        name=payload.name.strip(),
        scope="model" if payload.model_id and payload.scope == "model" else "custom",
        method=payload.method,
        dataset_slug=payload.dataset_slug,
        model_id=payload.model_id,
        builtin=False,
        seed=payload.seed,
        train_ratio=payload.train_ratio,
        val_ratio=payload.val_ratio,
        test_ratio=payload.test_ratio,
        train_count_per_class=payload.train_count_per_class,
        val_count_per_class=payload.val_count_per_class,
        test_count_per_class=payload.test_count_per_class,
        created_by=getattr(user, "id", None),
    )
    session.add(preset)
    session.flush()
    for item in payload.class_counts:
        session.add(SplitPresetClass(
            preset_id=preset.id,
            class_id=item.class_id,
            split=item.split,
            count=item.count,
        ))
    session.commit()
    session.refresh(preset)
    return preset_payload(preset)


@router.delete("/split-presets/{preset_id}")
def delete_split_preset(preset_id: int, user=Depends(require_admin), session: Session = Depends(get_db)):
    preset = session.get(SplitPreset, preset_id)
    if preset is None:
        raise HTTPException(404, "预设不存在")
    if preset.builtin:
        raise HTTPException(400, "内置预设不能删除")
    session.delete(preset)
    session.commit()
    return {"ok": True}
