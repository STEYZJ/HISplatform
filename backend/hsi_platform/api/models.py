from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ModelRegistry, utcnow
from ..services.adapters import doctor, load_adapter
from ..services.app_settings import get_app_settings
from ..services.auth import require_admin, require_user
from ..services.agent.task_queue import enqueue_task, get_agent_task_worker
from ..services.model_registry import sync_all_models
from ..services.quotas import ensure_storage_quota
from ..services.upload_limits import MAX_EXTRACTED_BYTES, MAX_UPLOAD_BYTES, limit_label
from .serializers import model_summary

router = APIRouter(prefix="/api", tags=["models"])


@router.get("/models")
def list_models(session: Session = Depends(get_db)):
    records = session.scalars(
        select(ModelRegistry)
        .where(ModelRegistry.deleted_at.is_(None))
        .order_by(ModelRegistry.family, ModelRegistry.name)
    ).all()
    return [model_summary(session, record) for record in records]


@router.post("/models/sync")
def sync_models(session: Session = Depends(get_db)):
    sync_all_models(session)
    records = session.scalars(
        select(ModelRegistry)
        .where(ModelRegistry.deleted_at.is_(None))
        .order_by(ModelRegistry.family, ModelRegistry.name)
    ).all()
    return {"models": [model_summary(session, record) for record in records]}


@router.get("/models/{model_id}")
def get_model(model_id: int, session: Session = Depends(get_db)):
    record = session.get(ModelRegistry, model_id)
    if record is None or record.deleted_at is not None:
        raise HTTPException(404, "Model not found")
    return model_summary(session, record)


@router.delete("/models/{model_id}")
def delete_model(
    model_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    record = session.get(ModelRegistry, model_id)
    if record is None or record.deleted_at is not None:
        raise HTTPException(404, "Model not found")
    record.deleted_at = utcnow()
    record.updated_at = utcnow()
    session.commit()
    return {"ok": True, "mode": "hidden"}


@router.post("/models/{model_id}/doctor")
def run_doctor(
    model_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    record = session.get(ModelRegistry, model_id)
    if record is None or record.deleted_at is not None:
        raise HTTPException(404, "Model not found")
    if record.source_type == "native":
        return {"ok": True, "status": "ready", "checks": [{"name": "native", "ok": True, "detail": "built-in"}]}
    spec = None
    if record.adapter_file:
        for item in _load_siblings(Path(record.adapter_file).parent):
            if item.slug == record.slug:
                spec = item
                break
    if spec is None:
        spec = load_adapter(record.slug)
    if spec is None:
        record.status = "unavailable"
        record.status_detail = "Adapter configuration not found"
        session.commit()
        return {"ok": False, "status": "unavailable", "checks": []}
    result = doctor(spec)
    record.status = result["status"]
    record.status_detail = "\n".join(
        f"{check['name']}: {'ok' if check['ok'] else 'failed'} {check.get('detail', '')}"
        for check in result["checks"]
    )
    session.commit()
    return result


def _load_siblings(directory: Path):
    from ..services.adapters import load_adapter_files

    return load_adapter_files(directory)


@router.post("/models/import-package")
def import_model_package(
    file: UploadFile = File(...),
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """Import a local model package into the registry.

    A package with adapter.yaml is imported verbatim. A package without one is
    inspected by the built-in OCRA adapter synthesiser: entry point, CLI flags,
    datasets and result patterns are inferred, and the draft adapter is marked
    as needing review in its metadata.
    """
    import shutil
    import tempfile
    import uuid
    import zipfile
    from pathlib import Path

    import yaml

    from ..config import get_settings
    from ..utils import slugify

    settings = get_settings()
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(400, "模型包必须是 .zip")
    temp_dir = Path(tempfile.mkdtemp(prefix="model_package_"))
    archive = temp_dir / "package.zip"
    try:
        if file.size is not None and file.size > MAX_UPLOAD_BYTES:
            raise HTTPException(
                400, f"模型包超过 {limit_label(MAX_UPLOAD_BYTES)} 上限"
            )
        if file.size is not None:
            ensure_storage_quota(session, user, int(file.size))
        written = 0
        with open(archive, "wb") as handle:
            while chunk := file.file.read(1024 * 1024):
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        400, f"模型包超过 {limit_label(MAX_UPLOAD_BYTES)} 上限"
                    )
                handle.write(chunk)
        extracted_bytes_during = 0
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            if len(members) > 20000:
                raise HTTPException(400, "模型包文件数过多")
            declared_bytes = sum(
                max(0, int(member.file_size or 0))
                for member in members
                if not member.is_dir()
            )
            if declared_bytes > MAX_EXTRACTED_BYTES:
                raise HTTPException(
                    400,
                    f"模型包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限",
                )
            ensure_storage_quota(
                session, user, max(int(written or 0), declared_bytes)
            )
            for member in members:
                name = member.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise HTTPException(400, f"非法路径: {member.filename}")
                if member.is_dir():
                    continue
                target = (temp_dir / "extracted" / name).resolve()
                root = (temp_dir / "extracted").resolve()
                if root not in target.parents and target != root:
                    raise HTTPException(400, f"非法路径: {member.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as src, open(target, "wb") as dst:
                    while chunk := src.read(1024 * 1024):
                        extracted_bytes_during += len(chunk)
                        if extracted_bytes_during > MAX_EXTRACTED_BYTES:
                            raise HTTPException(
                                400,
                                f"模型包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限",
                            )
                        dst.write(chunk)

        extracted = temp_dir / "extracted"
        extracted_bytes = sum(
            path.stat().st_size
            for path in extracted.rglob("*")
            if path.is_file()
        )
        ensure_storage_quota(session, user, max(int(written or 0), extracted_bytes))
        manifests = sorted(extracted.rglob("adapter.y*ml")) + sorted(extracted.rglob("model.y*ml"))
        settings_values = get_app_settings(session)
        autopilot_on = bool(settings_values.get("autopilot.enabled", True))
        model_mode = str(settings_values.get("autopilot.model_import") or "off")
        if not autopilot_on and model_mode == "agent":
            model_mode = "off"
        if not manifests and model_mode == "off":
            raise HTTPException(422, "模型包缺少 adapter.yaml，且自动适配已关闭")
        adaptation = None
        if manifests:
            manifest_path = manifests[0]
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict) or not data.get("slug"):
                raise HTTPException(422, "adapter.yaml 缺少 slug")
            package_root = manifest_path.parent
        else:
            # No manifest: OCRA drafts one from the repository's entry point,
            # CLI flags and README. The draft is explicitly marked as needing
            # review instead of pretending the package is runnable.
            from ..services.agent.agent_models import synthesize_adapter

            adaptation = synthesize_adapter(extracted, Path(file.filename or "model").stem)
            data = adaptation["manifest"]
            package_root = extracted
        entry = str(data.get("entry", ""))
        if entry and not (package_root / entry).is_file():
            raise HTTPException(422, f"adapter entry 不存在: {entry}")
        slug = slugify(str(data["slug"]))
        target_dir = settings.var_dir / "model_packages" / slug
        adapter_path = settings.adapters_dir / f"imported_{slug}.yaml"
        if target_dir.exists():
            raise HTTPException(
                409,
                f"模型包已存在，拒绝覆盖: var/model_packages/{slug}；请先删除旧模型包或使用新的 slug",
            )
        if adapter_path.exists():
            raise HTTPException(
                409,
                f"已存在同名导入适配器，拒绝覆盖: adapters/{adapter_path.name}",
            )
        shutil.copytree(package_root, target_dir)
        rel_source = target_dir.relative_to(settings.root_dir).as_posix()
        data["slug"] = slug
        data["source_path"] = rel_source
        data.setdefault("python_env", "")
        if adaptation is not None:
            data.setdefault("meta", {})
            data["meta"].update({
                "adapted_by": "ocra",
                "confidence": adaptation["confidence"],
                "needs_review": adaptation["needs_review"],
                "warnings": adaptation["warnings"],
            })
        adapter_path.parent.mkdir(parents=True, exist_ok=True)
        adapter_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        sync_all_models(session)
        record = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == slug))
        if record is None:
            raise HTTPException(500, "模型导入后未出现在注册表中")
        payload = model_summary(session, record)
        if adaptation is not None:
            payload["adaptation"] = {
                "confidence": adaptation["confidence"],
                "needs_review": adaptation["needs_review"],
                "warnings": adaptation["warnings"],
                "detected_flags": adaptation["flags"][:40],
            }
        if model_mode == "agent" and adaptation is not None:
            task = enqueue_task(
                session,
                kind="model_import",
                title=f"模型包自动适配: {record.name}",
                target_type="model",
                target_id=record.id,
                input_payload={
                    "slug": slug,
                    "package_path": str(target_dir),
                    "adapter_path": str(adapter_path),
                },
                created_by=getattr(user, "id", None),
                dedupe_key=f"model_import:{slug}",
            )
            session.commit()
            get_agent_task_worker().wake()
            payload["autopilot"] = "agent"
            payload["task_id"] = task.id
        elif adaptation is not None:
            payload["autopilot"] = model_mode
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"模型包导入失败: {exc}") from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
