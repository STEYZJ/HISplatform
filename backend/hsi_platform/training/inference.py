from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
from sqlalchemy.orm import Session

from ..models import (
    Artifact,
    Checkpoint,
    DatasetVersion,
    FileRecord,
    ModelRegistry,
    Run,
    Split,
    decode_value,
    utcnow,
)
from ..services.dataset_reader import map_original_to_internal, resolve_class_ids
from ..services.datasets import load_cube_gt
from ..services.files import put_path_as_file
from ..services.object_store import ObjectStore
from ..services.preview import classification_map_png
from ..services.records import save_final_metrics, set_run_summary
from ..services.splits import load_split_record
from ..utils import write_json
from .metrics import classification_metrics
from .native_models import build_native_model
from .pipeline import (
    apply_preprocessing,
    prepare_cube,
    predict_full_scene,
    spectra_features,
)
from .trainer import resolve_device


def _upload(session: Session, run: Run, store: ObjectStore, path: Path, kind: str) -> None:
    key = f"runs/{run.id}/{kind}/{path.name}"
    record = put_path_as_file(session, key, path, filename=path.name, store=store)
    session.add(Artifact(run_id=run.id, file_id=record.id, kind=kind, name=path.name))
    session.flush()


def _is_sklearn_checkpoint(
    model_record: ModelRegistry, filename: str
) -> bool:
    capabilities = model_record.capabilities or {}
    backend = str(capabilities.get("backend", "")).lower()
    suffix = Path(filename or "").suffix.lower()
    return (
        bool(capabilities.get("sklearn"))
        or backend == "sklearn"
        or str(model_record.slug).lower() == "svm"
        or suffix == ".joblib"
    )


def _walk_to_training_run(session: Session, start_run_id: int | None) -> Run | None:
    seen: set[int] = set()
    current = session.get(Run, start_run_id) if start_run_id else None
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if str(current.kind or "train").lower() != "inference":
            return current
        if not current.parent_run_id:
            return None
        current = session.get(Run, current.parent_run_id)
    return None


def _resolve_training_run(session: Session, run: Run, checkpoint: Checkpoint) -> Run | None:
    """Resolve the training run that produced this checkpoint.

    Prefer the run recorded on the checkpoint itself (walking through inference
    runs if needed) so retries of inference runs still find the original
    training config. Fall back to the inference run's parent chain.
    """
    if checkpoint is not None and checkpoint.run_id:
        found = _walk_to_training_run(session, checkpoint.run_id)
        if found is not None:
            return found
    return _walk_to_training_run(session, run.id)


def _run_runtime_config(run: Run) -> dict:
    return {
        row.key: decode_value(row.value_text, row.value_type)
        for row in getattr(run, "param_rows", []) or []
        if getattr(row, "section", None) == "runtime"
    }


def _inference_runtime(run: Run) -> dict:
    """Merge training config with runtime params (runtime wins)."""
    merged = dict(run.config or {})
    merged.update(_run_runtime_config(run))
    return merged


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on", "是"}:
            return True
        if normalized in {"0", "false", "no", "off", "否"}:
            return False
    return bool(value)


def _parse_nonnegative_int(value, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是非负整数，实际为 {value!r}") from exc
    if parsed < 0:
        raise ValueError(f"{label} 必须是非负整数，实际为 {parsed}")
    return parsed


def _resolve_pca_components(
    session: Session,
    run: Run,
    checkpoint: Checkpoint,
    metadata: dict,
    *,
    strict_missing: bool = True,
) -> tuple[int, str]:
    if metadata.get("pca_components") is not None:
        return (
            _parse_nonnegative_int(metadata["pca_components"], "checkpoint pca_components"),
            "payload",
        )
    training_run = _resolve_training_run(session, run, checkpoint)
    training_config = dict(training_run.config or {}) if training_run is not None else {}
    training_params = dict(training_run.params or {}) if training_run is not None else {}
    if training_config.get("pca_components") is not None:
        return (
            _parse_nonnegative_int(training_config["pca_components"], "训练配置 pca_components"),
            "training_config",
        )
    if training_params.get("pca_components") is not None:
        return (
            _parse_nonnegative_int(training_params["pca_components"], "训练参数 pca_components"),
            "training_params",
        )
    if strict_missing:
        raise ValueError(
            "旧格式 checkpoint 缺少 pca_components 元数据，且无法从训练 run 配置中确定 PCA 维度"
            f"（checkpoint_id={checkpoint.id}, run_id={run.id}, training_run_id="
            f"{training_run.id if training_run is not None else None}）；"
            "拒绝默认按 pca_components=0 静默推理"
        )
    return 0, "default"


def _class_context(version: DatasetVersion, gt: np.ndarray | None) -> tuple[list[int], int]:
    class_ids = resolve_class_ids(version, gt)
    if not class_ids:
        raise ValueError(
            f"无法确定数据集版本 #{version.id} 的类别集合（version.class_counts 为空且 GT 无有效类别），"
            "无法校验 checkpoint 类别数"
        )
    return class_ids, len(class_ids)


def _validate_gt_classes(gt: np.ndarray | None, class_ids: list[int]) -> None:
    if gt is None:
        return
    array = np.asarray(gt)
    if not array.size:
        return
    mapped = map_original_to_internal(array, class_ids)
    if array.dtype.kind == "f":
        unknown = np.isfinite(array) & (array != 0) & (mapped < 0)
    else:
        unknown = (array != 0) & (mapped < 0)
    if bool(np.any(unknown)):
        values = sorted(int(v) for v in np.unique(array[unknown]))[:10]
        raise ValueError(
            f"数据集 GT 类别值 {values} 未出现在当前数据集版本类别 ID {class_ids} 中"
        )


def _resolve_dataset_num_classes(version: DatasetVersion, gt: np.ndarray | None) -> int:
    _class_ids, num_classes = _class_context(version, gt)
    return num_classes


def _resolve_sklearn_num_classes(
    metadata: dict,
    model,
    version: DatasetVersion,
    gt: np.ndarray | None,
) -> int:
    class_ids, expected = _class_context(version, gt)
    _validate_gt_classes(gt, class_ids)
    raw = metadata.get("num_classes")
    if raw is None and hasattr(model, "classes_"):
        classes = np.asarray(model.classes_)
        if classes.size:
            try:
                raw = int(np.max(classes.astype(np.int64))) + 1
            except (TypeError, ValueError):
                raw = None
    if raw is None:
        raise ValueError("Checkpoint 缺少 num_classes 元数据，且无法从 sklearn 模型 classes_ 推断类别数")
    try:
        checkpoint_num_classes = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Checkpoint num_classes 无效: {raw!r}") from exc
    if checkpoint_num_classes != expected:
        raise ValueError(
            f"Checkpoint num_classes={checkpoint_num_classes} 与当前数据集版本类别数 {expected} 不一致，"
            "拒绝推理以避免指标静默丢弃越界类别"
        )
    if hasattr(model, "classes_"):
        classes = np.asarray(model.classes_)
        if classes.size:
            class_min = int(classes.min())
            class_max = int(classes.max())
            if class_min < 0 or class_max >= expected:
                raise ValueError(
                    f"sklearn 模型 classes_ 范围 [{class_min}, {class_max}] 与当前类别数 {expected} 不一致"
                )
    return expected


def _resolve_torch_num_classes(
    payload: dict,
    version: DatasetVersion,
    gt: np.ndarray | None,
) -> int:
    class_ids, expected = _class_context(version, gt)
    _validate_gt_classes(gt, class_ids)
    raw = payload.get("num_classes")
    if raw is None:
        raise ValueError("Checkpoint 缺少 num_classes 元数据，无法校验类别数")
    try:
        checkpoint_num_classes = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Checkpoint num_classes 无效: {raw!r}") from exc
    if checkpoint_num_classes != expected:
        raise ValueError(
            f"Checkpoint num_classes={checkpoint_num_classes} 与当前数据集版本类别数 {expected} 不一致，"
            "拒绝推理以避免指标静默丢弃越界类别"
        )
    return expected


def _run_is_imported(run: Run | None) -> bool:
    if run is None:
        return False
    tags = {str(tag).strip().lower() for tag in (run.tags or [])}
    if tags & {"imported-bundle", "imported_bundle"}:
        return True
    summary = run.summary or {}
    if "imported" in str(summary.get("metrics_source") or "").lower():
        return True
    if str(summary.get("selection_mode") or "").lower() == "imported":
        return True
    runtime = _run_runtime_config(run)
    return bool(runtime.get("source_bundle"))


def _assert_trusted_sklearn_checkpoint(
    session: Session,
    run: Run,
    checkpoint: Checkpoint,
    training_run: Run | None,
) -> None:
    """Reject joblib checkpoints from imported/untrusted runs before unpickling.

    joblib uses pickle and can execute arbitrary code during load. Only
    platform-produced native training runs are considered trusted; imported
    bundles (tag ``imported-bundle`` / runtime source_bundle / imported
    metrics source) are rejected before ``joblib.load`` is called.
    """
    sources: list[Run | None] = []
    if checkpoint is not None and checkpoint.run_id:
        sources.append(session.get(Run, checkpoint.run_id))
    sources.append(training_run)
    sources.append(run)
    seen: set[int] = set()
    for source in sources:
        if source is None or source.id in seen:
            continue
        seen.add(source.id)
        if _run_is_imported(source):
            raise ValueError(
                "拒绝加载来自导入实验包/不可信 run 的 joblib checkpoint："
                f"run_id={source.id}（存在 imported-bundle 标记或导入来源），"
                "joblib/pickle 反序列化可能执行任意代码"
            )
        model = session.get(ModelRegistry, source.model_id) if source.model_id else None
        if model is not None and model.source_type != "native":
            raise ValueError(
                f"拒绝加载非原生模型来源的 joblib checkpoint（model={model.slug}）"
            )


def _load_torch_checkpoint(local_ckpt: Path) -> dict:
    """Load torch checkpoints without allowing arbitrary pickle execution."""
    try:
        payload = torch.load(local_ckpt, map_location="cpu", weights_only=True)
    except Exception as exc:
        raise ValueError(
            "PyTorch checkpoint 无法以 weights_only=True 安全加载（可能包含不受支持的"
            f"自定义对象/旧格式元数据）：{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ValueError("PyTorch checkpoint 格式无效，应为包含元数据的字典")
    return payload


def _resolve_evaluation_split(
    session: Session,
    run: Run,
    version: DatasetVersion,
    store: ObjectStore,
):
    inference_config = _inference_runtime(run)
    raw = inference_config.get("split_id", inference_config.get("evaluation_split_id"))
    if raw is None or raw == "":
        return None, None
    try:
        split_id = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"推理 run 的 split_id 无效：{raw!r}") from exc
    split = session.get(Split, split_id)
    if split is None:
        raise ValueError(f"推理评估 split #{split_id} 不存在")
    if split.dataset_version_id != version.id:
        raise ValueError(
            f"推理评估 split #{split_id} 不属于数据集版本 #{version.id}"
        )
    split_data = load_split_record(session, split, store)
    return split, split_data


def _evaluate_inference_outputs(
    session: Session,
    run: Run,
    store: ObjectStore,
    work_dir: Path,
    version: DatasetVersion,
    gt: np.ndarray | None,
    class_ids: list[int],
    num_classes: int,
    labels: np.ndarray,
    positions: np.ndarray,
) -> tuple[dict, dict, dict]:
    """Compute inference metrics with explicit scope semantics.

    - With ``split_id``: comparable metrics on the split test indices only and
      persisted as the standard test metric row/artifact.
    - Without ``split_id``: full-scene reference metrics are returned in a
      separate ``full_scene_metrics`` field; standard test metrics are omitted.
    """
    split, split_data = _resolve_evaluation_split(session, run, version, store)
    if split is not None and split_data is not None:
        coords = np.asarray(split_data.test_coords, dtype=np.int64)
        truth = np.asarray(split_data.test_labels, dtype=np.int64)
        if truth.size == 0:
            raise ValueError(f"推理评估 split #{split.id} 的 test 集为空，无法计算指标")
        h, w = labels.shape[:2]
        if (
            coords[:, 0].min() < 0
            or coords[:, 0].max() >= h
            or coords[:, 1].min() < 0
            or coords[:, 1].max() >= w
        ):
            raise ValueError(f"split #{split.id} 的 test 像元坐标超出数据集空间范围")
        pred = labels[coords[:, 0], coords[:, 1]].astype(np.int64) - 1
        if int(pred.min()) < 0:
            raise ValueError(
                f"split #{split.id} 的部分 test 像元未被当前推理标签图覆盖"
            )
        if int(truth.min()) < 0 or int(truth.max()) >= num_classes:
            raise ValueError(f"split #{split.id} 的 test 标签超出类别数范围")
        metrics = classification_metrics(truth, pred, list(range(num_classes)))
        save_final_metrics(session, run, 1, "test", metrics)
        write_json(work_dir / "summary_metrics.json", metrics)
        info = {
            "evaluation_scope": "test_split",
            "split_id": split.id,
            "split_fingerprint": split.fingerprint,
            "test_samples": int(truth.size),
        }
        return metrics, {}, info
    full_metrics: dict = {}
    if gt is not None and labels.size:
        truth_all = map_original_to_internal(gt, class_ids)
        pred_all = labels.astype(np.int64) - 1
        valid = (truth_all >= 0) & (pred_all >= 0)
        if bool(valid.any()):
            full_metrics = classification_metrics(
                truth_all[valid], pred_all[valid], list(range(num_classes))
            )
    info = {
        "evaluation_scope": "full_scene",
        "test_samples": 0,
        "metrics_note": (
            "未指定 split_id：全图指标仅作为 full_scene_metrics 参考保存，"
            "不写入标准 test 指标、对比或排行榜"
        ),
    }
    return {}, full_metrics, info


def _resolve_seed(metadata: dict, run: Run, training_run: Run | None) -> int:
    if metadata.get("seed") is not None:
        return int(metadata["seed"])
    if training_run is not None and training_run.seed is not None:
        return int(training_run.seed)
    return int(run.seed if run.seed is not None else 42)


def _run_sklearn_inference(
    session: Session,
    run: Run,
    store: ObjectStore,
    model_record: ModelRegistry,
    version: DatasetVersion,
    checkpoint: Checkpoint,
    local_ckpt: Path,
    work_dir: Path,
) -> dict:
    import joblib

    training_run = _resolve_training_run(session, run, checkpoint)
    _assert_trusted_sklearn_checkpoint(session, run, checkpoint, training_run)
    payload = joblib.load(local_ckpt)
    metadata: dict = {}
    if isinstance(payload, dict) and "model" in payload:
        model = payload["model"]
        metadata = dict(payload)
        checkpoint_format = "sklearn_payload"
    else:
        # Backwards compatibility with checkpoints that stored a bare SVC object.
        model = payload
        checkpoint_format = "legacy_svc"
    if not hasattr(model, "predict"):
        raise ValueError("sklearn checkpoint 中没有可用的 predict 模型")
    source_marker = str(metadata.get("source") or "").strip().lower()
    if source_marker and source_marker != "platform-native":
        raise ValueError(f"拒绝加载来源标记不可信的 sklearn checkpoint: source={source_marker!r}")

    cube, gt, _ = load_cube_gt(session, version, store)
    transform = metadata.get("preprocessing") if isinstance(metadata.get("preprocessing"), dict) else None
    legacy_warning = None
    if transform:
        prepared = apply_preprocessing(cube, transform)
        pca_block = transform.get("pca") if isinstance(transform.get("pca"), dict) else None
        pca_components = int(pca_block.get("n_components", 0) or 0) if pca_block else 0
        pca_source = "payload" if metadata.get("pca_components") is not None else "checkpoint_transform"
        if metadata.get("pca_components") is not None and int(metadata["pca_components"]) != pca_components:
            raise ValueError(
                f"Checkpoint pca_components={metadata['pca_components']} 与内嵌预处理 PCA 维度 "
                f"{pca_components} 不一致"
            )
        preprocessing_info = {
            "source": "checkpoint",
            "fit_on": str(transform.get("fit_on", "")),
            "legacy_warning": None,
        }
    else:
        pca_components, pca_source = _resolve_pca_components(
            session, run, checkpoint, metadata, strict_missing=True
        )
        seed = _resolve_seed(metadata, run, training_run)
        if pca_source != "payload":
            print(
                f"legacy sklearn checkpoint has no pca_components metadata; "
                f"using pca_components={pca_components} ({pca_source})",
                flush=True,
            )
        legacy_warning = (
            "legacy checkpoint 缺少训练集拟合的预处理参数，已按旧行为在整幅 cube 上重新拟合 "
            "min-max/PCA；推理结果无法与训练指标严格比较"
        )
        print(legacy_warning, flush=True)
        prepared = prepare_cube(cube, pca_components, seed=seed)
        preprocessing_info = {
            "source": "legacy_refit",
            "fit_on": "full_cube_refit",
            "legacy_warning": legacy_warning,
        }
    seed = _resolve_seed(metadata, run, training_run)
    if metadata.get("bands") is not None:
        expected_bands = int(metadata["bands"])
        if expected_bands != int(prepared.shape[2]):
            raise ValueError(
                f"Checkpoint expects {expected_bands} bands but prepared cube has {prepared.shape[2]}"
            )
    if metadata.get("bands_in") is not None and int(metadata["bands_in"]) != int(cube.shape[2]):
        raise ValueError(
            f"Checkpoint expects {int(metadata['bands_in'])} input bands but cube has {int(cube.shape[2])}"
        )
    n_features = getattr(model, "n_features_in_", None)
    if n_features is not None and int(n_features) != int(prepared.shape[2]):
        raise ValueError(
            f"Checkpoint 模型期望 {int(n_features)} 个波段/特征，但预处理后数据为 {prepared.shape[2]}"
        )
    num_classes = _resolve_sklearn_num_classes(metadata, model, version, gt)
    class_ids, _ = _class_context(version, gt)

    inference_config = _inference_runtime(run)
    labeled_only = _as_bool(inference_config.get("labeled_only"), default=True)
    if labeled_only and gt is not None:
        positions = np.column_stack(np.where(gt > 0))
    else:
        rows, cols = np.meshgrid(
            np.arange(cube.shape[0]), np.arange(cube.shape[1]), indexing="ij"
        )
        positions = np.column_stack([rows.ravel(), cols.ravel()])
    labels = np.zeros(
        gt.shape if gt is not None else (cube.shape[0], cube.shape[1]), dtype=np.int32
    )
    if len(positions):
        batch_size = int(
            inference_config.get(
                "inference_batch_size", (run.params or {}).get("inference_batch_size", 65536)
            )
            or 65536
        )
        batch_size = max(1, batch_size)
        for start in range(0, len(positions), batch_size):
            coords = positions[start : start + batch_size]
            features = spectra_features(prepared, coords)
            predictions = np.asarray(model.predict(features))
            if predictions.size:
                pred_min = int(predictions.min())
                pred_max = int(predictions.max())
                if pred_min < 0 or pred_max >= num_classes:
                    raise ValueError(
                        f"sklearn 预测类别超出范围 [0, {num_classes - 1}]：实际 [{pred_min}, {pred_max}]"
                    )
            # 1-based labels for display, 0=background; matches training map and torch inference.
            labels[coords[:, 0], coords[:, 1]] = predictions.astype(np.int32) + 1
    if labels.size:
        label_max = int(labels.max())
        if int(labels.min()) < 0 or label_max > num_classes:
            raise ValueError(
                f"生成的标签图类别值超出范围 [0, {num_classes}]：实际最大值为 {label_max}"
            )

    np.save(work_dir / "classification_labels.npy", labels)
    (work_dir / "classification_map.png").write_bytes(classification_map_png(labels))

    metrics, full_scene_metrics, eval_info = _evaluate_inference_outputs(
        session,
        run,
        store,
        work_dir,
        version,
        gt,
        class_ids,
        num_classes,
        labels,
        positions,
    )

    summary = {
        "metrics": metrics,
        "inference": True,
        "checkpoint_id": checkpoint.id,
        "dataset_version_id": version.id,
        "pixels": int(len(positions)),
        "pca_components": pca_components,
        "pca_components_source": pca_source,
        "checkpoint_format": checkpoint_format,
        "model_kind": "sklearn",
        "model_slug": metadata.get("model_slug") or model_record.slug,
        "bands": int(prepared.shape[2]),
        "num_classes": num_classes,
        "class_ids": class_ids,
        "labeled_only": labeled_only,
        "seed": seed,
        "preprocessing": preprocessing_info,
        **eval_info,
    }
    if full_scene_metrics:
        summary["full_scene_metrics"] = full_scene_metrics
    if legacy_warning:
        summary["legacy_warning"] = legacy_warning
    write_json(work_dir / "summary.json", summary)
    _upload(session, run, store, work_dir / "classification_map.png", "classification_map")
    _upload(session, run, store, work_dir / "classification_labels.npy", "classification_labels")
    _upload(session, run, store, work_dir / "summary.json", "summary")
    if (work_dir / "summary_metrics.json").is_file():
        _upload(session, run, store, work_dir / "summary_metrics.json", "metrics_json")
    set_run_summary(
        session,
        run,
        epochs_ran=1,
        selection_mode="inference",
        val_is_train=False,
        model_kind="inference",
        metrics_source="inference",
        result_file=f"runs/{run.id}/summary/summary.json",
    )
    run.best_epoch = 1
    run.updated_at = utcnow()
    session.flush()
    print(
        f"sklearn inference complete: {len(positions)} pixels, pca={pca_components}",
        flush=True,
    )
    return summary


def run_inference(session: Session, run: Run, store: ObjectStore, work_dir: Path) -> dict:
    model_record = session.get(ModelRegistry, run.model_id)
    version = session.get(DatasetVersion, run.dataset_version_id)
    checkpoint = session.get(Checkpoint, run.checkpoint_id) if run.checkpoint_id else None
    if model_record is None or version is None:
        raise ValueError("Inference run is missing model or dataset version")
    if model_record.source_type != "native":
        raise ValueError("Inference is only implemented for native models")
    if checkpoint is None:
        raise ValueError("Inference run is missing a checkpoint")
    record = session.get(FileRecord, checkpoint.file_id)
    if record is None:
        raise ValueError("Checkpoint file record is missing")
    filename = Path(record.filename or "").name
    is_sklearn = _is_sklearn_checkpoint(model_record, filename)
    if is_sklearn:
        local_ckpt = work_dir / (filename or "checkpoint.joblib")
        store.download_to(record.object_key, local_ckpt)
        return _run_sklearn_inference(
            session, run, store, model_record, version, checkpoint, local_ckpt, work_dir
        )

    local_ckpt = work_dir / "checkpoint.pt"
    store.download_to(record.object_key, local_ckpt)
    # Load with weights_only=True so pickle payloads cannot execute code.
    payload = _load_torch_checkpoint(local_ckpt)
    cube, gt, _ = load_cube_gt(session, version, store)
    training_run = _resolve_training_run(session, run, checkpoint)
    transform = payload.get("preprocessing") if isinstance(payload.get("preprocessing"), dict) else None
    legacy_warning = None
    if transform:
        prepared = apply_preprocessing(cube, transform)
        pca_block = transform.get("pca") if isinstance(transform.get("pca"), dict) else None
        pca_components = int(pca_block.get("n_components", 0) or 0) if pca_block else 0
        pca_source = "payload" if payload.get("pca_components") is not None else "checkpoint_transform"
        if payload.get("pca_components") is not None and int(payload["pca_components"]) != pca_components:
            raise ValueError(
                f"Checkpoint pca_components={payload['pca_components']} 与内嵌预处理 PCA 维度 "
                f"{pca_components} 不一致"
            )
        preprocessing_info = {
            "source": "checkpoint",
            "fit_on": str(transform.get("fit_on", "")),
            "legacy_warning": None,
        }
    else:
        pca_components, pca_source = _resolve_pca_components(
            session, run, checkpoint, payload, strict_missing=False
        )
        seed = _resolve_seed(payload, run, training_run)
        legacy_warning = (
            "legacy checkpoint 缺少训练集拟合的预处理参数，已按旧行为在整幅 cube 上重新拟合 "
            "min-max/PCA；推理结果无法与训练指标严格比较"
        )
        print(legacy_warning, flush=True)
        prepared = prepare_cube(cube, pca_components, seed=seed)
        preprocessing_info = {
            "source": "legacy_refit",
            "fit_on": "full_cube_refit",
            "legacy_warning": legacy_warning,
        }
    seed = _resolve_seed(payload, run, training_run)
    if payload.get("bands") is None:
        raise ValueError("Checkpoint 缺少 bands 元数据，无法校验波段数")
    bands = int(payload["bands"])
    if bands != int(prepared.shape[2]):
        raise ValueError(f"Checkpoint expects {bands} bands but prepared cube has {prepared.shape[2]}")
    if payload.get("bands_in") is not None and int(payload["bands_in"]) != int(cube.shape[2]):
        raise ValueError(
            f"Checkpoint expects {int(payload['bands_in'])} input bands but cube has {int(cube.shape[2])}"
        )
    num_classes = _resolve_torch_num_classes(payload, version, gt)
    class_ids, _ = _class_context(version, gt)
    params = payload.get("params") or {}
    patch_size = int(payload.get("patch_size", 13))
    model = build_native_model(str(payload.get("model_slug", model_record.slug)), bands, num_classes, params)
    state = payload.get("model_state")
    if state is None:
        raise ValueError("Checkpoint does not contain model_state")
    model.load_state_dict(state)
    device = resolve_device(run.device)
    model.to(device)
    model.eval()
    inference_config = _inference_runtime(run)
    labeled_only = _as_bool(inference_config.get("labeled_only"), default=True)
    labels, positions = predict_full_scene(
        model,
        prepared,
        gt=gt,
        patch_size=patch_size,
        input_type=(model_record.capabilities or {}).get("input_type", "patch2d"),
        batch_size=int(
            inference_config.get(
                "inference_batch_size", (run.params or {}).get("inference_batch_size", 2048)
            )
            or 2048
        ),
        device=device,
        labeled_only=labeled_only,
    )
    np.save(work_dir / "classification_labels.npy", labels)
    (work_dir / "classification_map.png").write_bytes(classification_map_png(labels))
    metrics, full_scene_metrics, eval_info = _evaluate_inference_outputs(
        session,
        run,
        store,
        work_dir,
        version,
        gt,
        class_ids,
        num_classes,
        labels,
        positions,
    )
    summary = {
        "metrics": metrics,
        "inference": True,
        "checkpoint_id": checkpoint.id,
        "dataset_version_id": version.id,
        "pixels": int(len(positions)),
        "patch_size": patch_size,
        "pca_components": pca_components,
        "pca_components_source": pca_source,
        "labeled_only": labeled_only,
        "num_classes": num_classes,
        "class_ids": class_ids,
        "bands": bands,
        "seed": seed,
        "preprocessing": preprocessing_info,
        **eval_info,
    }
    if full_scene_metrics:
        summary["full_scene_metrics"] = full_scene_metrics
    if legacy_warning:
        summary["legacy_warning"] = legacy_warning
    write_json(work_dir / "summary.json", summary)
    _upload(session, run, store, work_dir / "classification_map.png", "classification_map")
    _upload(session, run, store, work_dir / "classification_labels.npy", "classification_labels")
    _upload(session, run, store, work_dir / "summary.json", "summary")
    if (work_dir / "summary_metrics.json").is_file():
        _upload(session, run, store, work_dir / "summary_metrics.json", "metrics_json")
    set_run_summary(
        session,
        run,
        epochs_ran=1,
        selection_mode="inference",
        val_is_train=False,
        model_kind="inference",
        metrics_source="inference",
        result_file=f"runs/{run.id}/summary/summary.json",
    )
    run.best_epoch = 1
    run.updated_at = utcnow()
    session.flush()
    print(f"inference complete: {len(positions)} pixels", flush=True)
    return summary
