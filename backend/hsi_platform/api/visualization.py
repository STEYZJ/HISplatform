from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import DatasetVersion, Run, Split
from ..services import visualization as visualization_service
from ..services.auth import require_user
from ..services.datasets import load_cube_gt
from ..services.object_store import get_object_store
from ..services.splits import load_split_record

router = APIRouter(
    prefix="/api",
    tags=["visualization"],
    dependencies=[Depends(require_user)],
)


@router.get("/runs/{run_id}/classification-map.tif")
def get_classification_map_tif(run_id: int, session: Session = Depends(get_db)):
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    artifact = visualization_service.find_classification_labels_artifact(
        session, run.id
    )
    if artifact is None:
        raise HTTPException(404, "该实验没有分类标签数据（classification_labels.npy）")
    store = get_object_store()
    try:
        labels = visualization_service.read_classification_labels(artifact, store)
    except FileNotFoundError as exc:
        raise HTTPException(404, "分类标签文件不存在") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 对象存储读取失败
        raise HTTPException(400, f"无法读取分类标签文件: {exc}") from exc
    class_names: list[str] = []
    try:
        version = run.dataset_version
        if version is not None:
            class_names = list(version.class_names)
    except Exception:  # noqa: BLE001
        class_names = []
    try:
        content = visualization_service.labels_to_geotiff(labels, class_names)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(
        content=content,
        media_type="image/tiff",
        headers={
            "Content-Disposition": (
                f'attachment; filename="run_{run_id}_classification_map.tif"'
            )
        },
    )


@router.get("/dataset-versions/{version_id}/pixel-spectrum")
def get_pixel_spectrum(
    version_id: int,
    x: int = Query(...),
    y: int = Query(...),
    session: Session = Depends(get_db),
):
    version = session.get(DatasetVersion, version_id)
    if version is None:
        raise HTTPException(404, "Dataset version not found")
    store = get_object_store()
    try:
        cube, gt, _meta = load_cube_gt(session, version, store)
    except FileNotFoundError as exc:
        raise HTTPException(404, "数据集文件不存在") from exc
    except (ValueError, IOError) as exc:
        raise HTTPException(400, f"无法读取高光谱数据: {exc}") from exc
    try:
        return visualization_service.pixel_spectrum(cube, gt, x, y)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/dataset-versions/{version_id}/split-map.png")
def get_split_map(
    version_id: int,
    split_id: int | None = Query(default=None),
    session: Session = Depends(get_db),
):
    if split_id is None:
        raise HTTPException(400, "缺少 split_id 参数")
    version = session.get(DatasetVersion, version_id)
    if version is None:
        raise HTTPException(404, "Dataset version not found")
    split = session.get(Split, split_id)
    if split is None or split.dataset_version_id != version.id:
        raise HTTPException(404, "Split not found")
    store = get_object_store()
    try:
        split_data = load_split_record(session, split, store)
    except ValueError as exc:
        raise HTTPException(400, f"无法读取划分记录: {exc}") from exc
    try:
        content = visualization_service.render_split_map(version, split_data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(
        content=content,
        media_type="image/png",
        headers={
            "Content-Disposition": (
                f'inline; filename="version_{version_id}_split_{split_id}.png"'
            )
        },
    )
