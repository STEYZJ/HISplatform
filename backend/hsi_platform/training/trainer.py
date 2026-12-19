from __future__ import annotations

import copy
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.svm import SVC
from sqlalchemy.orm import Session

from ..models import (
    Artifact,
    Checkpoint,
    DatasetVersion,
    FileRecord,
    ModelRegistry,
    Run,
    RunMetric,
    Split,
    utcnow,
)
from ..services.dataset_reader import map_original_to_internal, resolve_class_ids
from ..services.datasets import load_cube_gt
from ..services.files import put_path_as_file
from ..services.object_store import ObjectStore
from ..services.preview import classification_map_png, confusion_matrix_png
from ..services.splits import load_split_record
from ..services.records import save_final_metrics, set_run_summary
from ..services.repro import collect_environment_snapshot
from ..utils import append_jsonl, write_json
from .metrics import classification_metrics
from .native_models import NATIVE_MODELS, build_native_model
from .pipeline import (
    PREPROCESSING_VERSION,
    PatchDataset,
    apply_preprocessing,
    fit_preprocessing,
    make_loader,
    predict_full_scene,
    spectra_features,
    transform_metadata,
)


def resolve_device(requested: str) -> torch.device:
    requested = (requested or "auto").lower()
    if requested == "auto":
        return torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    if requested.startswith("cuda"):
        if not torch.cuda.is_available():
            print(f"CUDA requested ({requested}) but unavailable; using CPU")
            return torch.device("cpu")
        return torch.device(requested)
    return torch.device("cpu")


def _training_options(params: dict, model_slug: str) -> dict:
    defaults = {
        "epochs": 100,
        "batch_size": 64,
        "eval_batch_size": 512,
        "lr": 1e-3,
        "weight_decay": 1e-4,
        "scheduler": "cosine",
        "patience": 30,
        "label_smoothing": 0.0,
        "num_workers": 0,
        "amp": True,
        "patch_size": 13,
        "pca_components": 0,
        "test_every": 1,
        "map_after_train": True,
        "deterministic": False,
    }
    spec = NATIVE_MODELS.get(model_slug)
    if spec:
        defaults["pca_components"] = int(spec.defaults.get("_pca_components", 0))
    for key in list(defaults):
        if key in params and params[key] is not None:
            defaults[key] = params[key]
    defaults["epochs"] = max(1, int(defaults["epochs"]))
    defaults["batch_size"] = max(1, int(defaults["batch_size"]))
    defaults["eval_batch_size"] = max(1, int(defaults["eval_batch_size"]))
    defaults["test_every"] = max(1, int(defaults["test_every"]))
    return defaults


def _arrays_equal(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and np.array_equal(a, b)


def _add_metric(
    session: Session,
    run: Run,
    epoch: int,
    phase: str,
    loss: float | None,
    metrics: dict | None,
    lr: float | None,
) -> None:
    metrics = metrics or {}
    row = RunMetric(
        run_id=run.id,
        epoch=int(epoch),
        phase=phase,
        loss=float(loss) if loss is not None and math.isfinite(float(loss)) else None,
        oa=float(metrics["oa"]) if "oa" in metrics else None,
        aa=float(metrics["aa"]) if "aa" in metrics else None,
        kappa=float(metrics["kappa"]) if "kappa" in metrics else None,
        lr=float(lr) if lr is not None else None,
    )
    session.add(row)


def _commit(session: Session, retries: int = 5) -> None:
    for attempt in range(retries):
        try:
            session.commit()
            return
        except Exception as exc:  # SQLite can be briefly busy while the API writes.
            session.rollback()
            if attempt == retries - 1:
                raise
            time.sleep(0.2 * (attempt + 1))


def _upload_artifact(
    session: Session,
    run: Run,
    store: ObjectStore,
    path: Path,
    kind: str,
    name: str | None = None,
    meta: dict | None = None,
) -> FileRecord:
    key = f"runs/{run.id}/{kind}/{path.name}"
    record = put_path_as_file(session, key, path, filename=name or path.name, store=store)
    session.add(
        Artifact(
            run_id=run.id,
            file_id=record.id,
            kind=kind,
            name=name or path.name,
        )
    )
    session.flush()
    return record


def _class_context(version: DatasetVersion, gt: np.ndarray | None) -> tuple[list[int], int]:
    class_ids = resolve_class_ids(version, gt)
    num_classes = len(class_ids)
    if num_classes <= 0:
        try:
            num_classes = int(version.classes or 0)
        except (TypeError, ValueError):
            num_classes = 0
    if num_classes <= 0:
        raise ValueError("无法确定数据集类别数（缺少 class_counts 或 GT）")
    return class_ids, num_classes


def _validate_split_labels(split_data, num_classes: int) -> None:
    for name, labels in (
        ("train", split_data.train_labels),
        ("val", split_data.val_labels),
        ("test", split_data.test_labels),
    ):
        array = np.asarray(labels)
        if array.size == 0:
            continue
        minimum = int(array.min())
        maximum = int(array.max())
        if minimum < 0 or maximum >= num_classes:
            raise ValueError(
                f"{name} split contains labels outside [0, {num_classes - 1}]: "
                f"[{minimum}, {maximum}]"
            )


def _validate_gt_class_ids(gt: np.ndarray | None, class_ids: list[int]) -> None:
    if gt is None:
        return
    mapped = map_original_to_internal(gt, class_ids)
    array = np.asarray(gt)
    if array.dtype.kind == "f":
        unknown = np.isfinite(array) & (array != 0) & (mapped < 0)
    else:
        unknown = (array != 0) & (mapped < 0)
    if bool(np.any(unknown)):
        values = sorted(int(v) for v in np.unique(array[unknown]))[:10]
        raise ValueError(
            f"数据集 GT 包含未映射的类别 ID: {values}；数据集类别 ID 为 {class_ids}"
        )


def _train_torch(
    session: Session,
    run: Run,
    store: ObjectStore,
    model_record: ModelRegistry,
    version: DatasetVersion,
    split_data,
    cube: np.ndarray,
    gt: np.ndarray,
    params: dict,
    options: dict,
    work_dir: Path,
    spec,
) -> dict:
    import random

    random.seed(run.seed)
    np.random.seed(run.seed)
    torch.manual_seed(run.seed)
    torch.cuda.manual_seed_all(run.seed)
    if bool(options.get("deterministic", False)):
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
    patch_size = int(options["patch_size"])
    requested_pca = int(options["pca_components"])
    class_ids, num_classes = _class_context(version, gt)
    _validate_gt_class_ids(gt, class_ids)
    _validate_split_labels(split_data, num_classes)
    preprocessing = fit_preprocessing(
        cube, split_data.train_coords, requested_pca, seed=run.seed
    )
    prepared = apply_preprocessing(cube, preprocessing)
    pca_components = int(
        (preprocessing.get("pca") or {}).get("n_components", 0) or 0
    )
    bands = int(prepared.shape[2])

    train_ds = PatchDataset(
        prepared,
        split_data.train_coords,
        split_data.train_labels,
        patch_size=patch_size,
        input_type=spec.input_type,
        augment=True,
        seed=run.seed,
    )
    val_ds = PatchDataset(
        prepared,
        split_data.val_coords,
        split_data.val_labels,
        patch_size=patch_size,
        input_type=spec.input_type,
        augment=False,
    )
    test_ds = PatchDataset(
        prepared,
        split_data.test_coords,
        split_data.test_labels,
        patch_size=patch_size,
        input_type=spec.input_type,
        augment=False,
    )
    train_loader = make_loader(train_ds, options["batch_size"], True, options["num_workers"])
    val_loader = make_loader(val_ds, options["eval_batch_size"], False, options["num_workers"])
    test_loader = make_loader(test_ds, options["eval_batch_size"], False, options["num_workers"])

    device = resolve_device(run.device)
    model = build_native_model(model_record.slug, bands, num_classes, params).to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=float(options["lr"]), weight_decay=float(options["weight_decay"])
    )
    scheduler_name = str(options["scheduler"]).lower()
    scheduler = None
    epochs = int(options["epochs"])
    if scheduler_name == "cosine":
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)
    elif scheduler_name == "step":
        scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=max(1, epochs // 3), gamma=0.1)
    criterion = nn.CrossEntropyLoss(label_smoothing=float(options["label_smoothing"]))
    use_amp = bool(options["amp"]) and device.type == "cuda"
    scaler = torch.cuda.amp.GradScaler(enabled=use_amp)

    val_is_train = _arrays_equal(split_data.val_coords, split_data.train_coords) and _arrays_equal(
        split_data.val_labels, split_data.train_labels
    )
    has_val = len(split_data.val_labels) > 0 and not val_is_train
    selection_mode = "val" if has_val else "final"
    patience = int(options["patience"])
    best_value = -1.0
    best_epoch = -1
    best_state = None
    best_metrics: dict = {}
    stale = 0
    last_state = None
    history: list[dict] = []

    print(
        f"model={model_record.slug} bands={bands} classes={num_classes} "
        f"patch={patch_size} pca={pca_components} train={len(train_ds)} "
        f"val={len(val_ds)} test={len(test_ds)} device={device} selection={selection_mode} "
        f"preprocessing_fit=train bands_in={cube.shape[2]} bands_out={bands}",
        flush=True,
    )

    for epoch in range(1, epochs + 1):
        model.train()
        train_loss = 0.0
        train_true: list[np.ndarray] = []
        train_pred: list[np.ndarray] = []
        for features, labels in train_loader:
            features = features.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.cuda.amp.autocast(enabled=use_amp):
                logits = model(features)
                loss = criterion(logits, labels)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()
            train_loss += float(loss.detach().cpu()) * labels.shape[0]
            train_true.append(labels.detach().cpu().numpy())
            train_pred.append(logits.argmax(dim=1).detach().cpu().numpy())
        train_loss /= max(1, len(train_ds))
        train_metrics = classification_metrics(
            np.concatenate(train_true) if train_true else np.array([], dtype=np.int64),
            np.concatenate(train_pred) if train_pred else np.array([], dtype=np.int64),
            list(range(num_classes)),
        )

        def evaluate(loader):
            model.eval()
            total_loss = 0.0
            true_chunks, pred_chunks = [], []
            with torch.no_grad():
                for features, labels in loader:
                    features = features.to(device, non_blocking=True)
                    labels = labels.to(device, non_blocking=True)
                    with torch.cuda.amp.autocast(enabled=use_amp):
                        logits = model(features)
                        loss = criterion(logits, labels)
                    total_loss += float(loss.detach().cpu()) * labels.shape[0]
                    true_chunks.append(labels.detach().cpu().numpy())
                    pred_chunks.append(logits.argmax(dim=1).detach().cpu().numpy())
            count = max(1, len(loader.dataset))
            metrics = classification_metrics(
                np.concatenate(true_chunks) if true_chunks else np.array([], dtype=np.int64),
                np.concatenate(pred_chunks) if pred_chunks else np.array([], dtype=np.int64),
                list(range(num_classes)),
            )
            return total_loss / count, metrics

        val_loss, val_metrics = evaluate(val_loader) if len(val_ds) else (None, {})
        test_loss, test_metrics = (None, {})

        lr = float(optimizer.param_groups[0]["lr"])
        _add_metric(session, run, epoch, "train", train_loss, train_metrics, lr)
        if val_metrics:
            _add_metric(session, run, epoch, "val", val_loss, val_metrics, lr)

        row = {
            "epoch": epoch,
            "train_loss": train_loss,
            "train_oa": train_metrics.get("oa"),
            "val_loss": val_loss,
            "val_oa": val_metrics.get("oa"),
            "val_aa": val_metrics.get("aa"),
            "val_kappa": val_metrics.get("kappa"),
            "test_loss": test_loss,
            "test_oa": test_metrics.get("oa"),
            "test_aa": test_metrics.get("aa"),
            "test_kappa": test_metrics.get("kappa"),
            "lr": lr,
        }
        history.append(row)
        append_jsonl(work_dir / "history.jsonl", row)
        _commit(session)

        print(
            f"epoch {epoch:04d}/{epochs} train_loss={train_loss:.4f} "
            f"val_oa={row['val_oa'] if row['val_oa'] is not None else float('nan'):.2f} "
            f"test_oa={row['test_oa'] if row['test_oa'] is not None else float('nan'):.2f} "
            f"lr={lr:.2e}",
            flush=True,
        )

        if has_val:
            monitor = float(val_metrics.get("oa", 0.0))
            if monitor > best_value:
                best_value = monitor
                best_epoch = epoch
                best_state = copy.deepcopy(model.state_dict())
                best_metrics = copy.deepcopy(val_metrics)
                stale = 0
            else:
                stale += 1
        elif epoch == epochs:
            # Without an independent validation split, do not select on test OA.
            best_epoch = epoch
            best_state = copy.deepcopy(model.state_dict())
            best_metrics = copy.deepcopy(train_metrics)
        last_state = copy.deepcopy(model.state_dict())

        if scheduler is not None:
            scheduler.step()

        if has_val and patience > 0 and stale >= patience:
            print(f"early stopping at epoch {epoch} (best epoch {best_epoch})", flush=True)
            break

    if best_state is None:
        best_state = copy.deepcopy(model.state_dict())
        best_epoch = len(history)
        best_metrics = {}

    # Save checkpoints before loading best for inference.
    last_path = work_dir / "last.pt"
    best_path = work_dir / "best.pt"
    common_ckpt = {
        "model_slug": model_record.slug,
        "bands": bands,
        "bands_in": int(cube.shape[2]),
        "num_classes": num_classes,
        "class_ids": class_ids,
        "params": params,
        "patch_size": patch_size,
        "pca_components": pca_components,
        "preprocessing": preprocessing,
        "preprocessing_version": PREPROCESSING_VERSION,
        "preprocessing_fit": "train_split_labeled_pixels",
        "run_id": run.id,
        "source": "platform-native",
    }
    torch.save({**common_ckpt, "epoch": len(history), "model_state": last_state}, last_path)
    torch.save({**common_ckpt, "epoch": best_epoch, "model_state": best_state, "metrics": best_metrics}, best_path)

    model.load_state_dict(best_state)
    model.eval()
    epochs_ran = len(history)
    best_test_loss = None
    if len(test_ds):
        # Evaluate the held-out test split exactly once, after model selection.
        best_test_loss, best_test_metrics = evaluate(test_loader)
        if best_test_metrics:
            best_metrics = best_test_metrics
            final_row = {
                "epoch": int(best_epoch),
                "train_loss": None,
                "train_oa": None,
                "val_loss": None,
                "val_oa": None,
                "val_aa": None,
                "val_kappa": None,
                "test_loss": best_test_loss,
                "test_oa": best_test_metrics.get("oa"),
                "test_aa": best_test_metrics.get("aa"),
                "test_kappa": best_test_metrics.get("kappa"),
                "lr": float(optimizer.param_groups[0]["lr"]),
                "final_test": True,
            }
            history.append(final_row)
            append_jsonl(work_dir / "history.jsonl", final_row)
    if best_metrics:
        save_final_metrics(
            session,
            run,
            int(best_epoch),
            "test" if len(test_ds) else "val",
            best_metrics,
        )
    map_labels = None
    if options["map_after_train"] and gt is not None:
        print("generating full-scene classification map ...", flush=True)
        map_labels, _ = predict_full_scene(
            model,
            prepared,
            gt=gt,
            patch_size=patch_size,
            input_type=spec.input_type,
            batch_size=int(options["eval_batch_size"]),
            device=device,
            labeled_only=True,
        )
        np.save(work_dir / "classification_labels.npy", map_labels)
        (work_dir / "classification_map.png").write_bytes(classification_map_png(map_labels))

    cm = np.asarray(best_metrics.get("confusion_matrix", []), dtype=np.int64)
    if cm.size:
        write_json(work_dir / "confusion_matrix.json", best_metrics)
        (work_dir / "confusion_matrix.png").write_bytes(confusion_matrix_png(cm))
    write_json(work_dir / "summary.json", best_metrics)
    write_json(
        work_dir / "config.json",
        {
            "run_id": run.id,
            "model": model_record.slug,
            "params": params,
            "training": options,
            "seed": run.seed,
            "split_fingerprint": run.split_fingerprint,
            "dataset_version_id": version.id,
            "selection_mode": selection_mode,
            "val_is_train": bool(val_is_train),
            "preprocessing": transform_metadata(preprocessing),
            "class_ids": class_ids,
        },
    )

    return {
        "metrics": best_metrics,
        "best_epoch": best_epoch,
        "epochs_ran": epochs_ran,
        "selection_mode": selection_mode,
        "val_is_train": bool(val_is_train),
        "checkpoints": {"best": best_path, "last": last_path},
        "map_labels": map_labels,
        "history": history,
        "model_path": best_path,
        "model_kind": "torch",
        "preprocessing": preprocessing,
        "class_ids": class_ids,
    }


def _train_sklearn(
    session: Session,
    run: Run,
    store: ObjectStore,
    model_record: ModelRegistry,
    version: DatasetVersion,
    split_data,
    cube: np.ndarray,
    gt: np.ndarray,
    params: dict,
    options: dict,
    work_dir: Path,
) -> dict:
    import joblib

    requested_pca = int(options["pca_components"])
    class_ids, num_classes = _class_context(version, gt)
    _validate_gt_class_ids(gt, class_ids)
    _validate_split_labels(split_data, num_classes)
    preprocessing = fit_preprocessing(
        cube, split_data.train_coords, requested_pca, seed=run.seed
    )
    prepared = apply_preprocessing(cube, preprocessing)
    pca_components = int((preprocessing.get("pca") or {}).get("n_components", 0) or 0)
    train_x = spectra_features(prepared, split_data.train_coords)
    train_y = split_data.train_labels
    test_x = spectra_features(prepared, split_data.test_coords)
    test_y = split_data.test_labels
    if len(test_y) == 0:
        raise ValueError("Test split is empty")

    svc_params = {
        "C": float(params.get("C", 100.0)),
        "kernel": str(params.get("kernel", "rbf")),
        "gamma": params.get("gamma", "scale"),
    }
    gamma = svc_params["gamma"]
    try:
        svc_params["gamma"] = float(gamma)
    except (TypeError, ValueError):
        svc_params["gamma"] = str(gamma)
    class_weight = params.get("class_weight", "balanced")
    if class_weight in (None, "", "none", "None"):
        class_weight = None
    model = SVC(class_weight=class_weight, random_state=run.seed, **svc_params)
    print(f"fitting SVM on {len(train_y)} samples ...", flush=True)
    model.fit(train_x, train_y)
    train_pred = model.predict(train_x)
    train_metrics = classification_metrics(train_y, train_pred, list(range(num_classes)))
    test_pred = model.predict(test_x)
    metrics = classification_metrics(test_y, test_pred, list(range(num_classes)))
    print(f"SVM test OA={metrics['oa']:.2f} AA={metrics['aa']:.2f} Kappa={metrics['kappa']:.2f}", flush=True)
    _add_metric(session, run, 1, "train", 0.0, train_metrics, 0.0)
    _add_metric(session, run, 1, "test", 0.0, metrics, 0.0)
    # Sessions disable autoflush, so flush the pending test row before
    # save_final_metrics looks it up to enrich per-class/confusion details.
    session.flush()
    save_final_metrics(session, run, 1, "test", metrics)
    _commit(session)

    model_path = work_dir / "best.joblib"
    # Store the estimator together with the fitted preprocessing transform so
    # inference reproduces train-only min-max/PCA instead of refitting.
    joblib.dump(
        {
            "model": model,
            "model_kind": "sklearn",
            "model_slug": model_record.slug,
            "bands": int(prepared.shape[2]),
            "bands_in": int(cube.shape[2]),
            "num_classes": num_classes,
            "class_ids": class_ids,
            "pca_components": pca_components,
            "preprocessing": preprocessing,
            "preprocessing_version": PREPROCESSING_VERSION,
            "preprocessing_fit": "train_split_labeled_pixels",
            "run_id": run.id,
            "source": "platform-native",
            "created_by": "hsi_platform",
            "seed": run.seed,
            "params": params,
        },
        model_path,
    )
    map_labels = None
    if options["map_after_train"] and gt is not None:
        positions = np.column_stack(np.where(gt > 0))
        features = spectra_features(prepared, positions)
        predictions = model.predict(features)
        map_labels = np.zeros(gt.shape, dtype=np.int32)
        map_labels[positions[:, 0], positions[:, 1]] = predictions.astype(np.int32) + 1
        np.save(work_dir / "classification_labels.npy", map_labels)
        (work_dir / "classification_map.png").write_bytes(classification_map_png(map_labels))

    cm = np.asarray(metrics.get("confusion_matrix", []), dtype=np.int64)
    if cm.size:
        write_json(work_dir / "confusion_matrix.json", metrics)
        (work_dir / "confusion_matrix.png").write_bytes(confusion_matrix_png(cm))
    write_json(work_dir / "summary.json", metrics)
    write_json(
        work_dir / "config.json",
        {
            "run_id": run.id,
            "model": model_record.slug,
            "params": params,
            "training": options,
            "seed": run.seed,
            "split_fingerprint": run.split_fingerprint,
            "dataset_version_id": version.id,
            "selection_mode": "final",
            "preprocessing": transform_metadata(preprocessing),
            "class_ids": class_ids,
        },
    )
    history = [
        {
            "epoch": 1,
            "train_oa": train_metrics.get("oa"),
            "test_oa": metrics.get("oa"),
            "test_aa": metrics.get("aa"),
            "test_kappa": metrics.get("kappa"),
        }
    ]
    append_jsonl(work_dir / "history.jsonl", history[0])
    return {
        "metrics": metrics,
        "best_epoch": 1,
        "epochs_ran": 1,
        "selection_mode": "final",
        "val_is_train": False,
        "checkpoints": {"best": model_path},
        "map_labels": map_labels,
        "history": history,
        "model_path": model_path,
        "model_kind": "sklearn",
        "preprocessing": preprocessing,
        "class_ids": class_ids,
    }


def run_training(
    session: Session,
    run: Run,
    store: ObjectStore,
    work_dir: Path,
) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    version = session.get(DatasetVersion, run.dataset_version_id)
    split_record = session.get(Split, run.split_id)
    model_record = session.get(ModelRegistry, run.model_id)
    if version is None or split_record is None or model_record is None:
        raise ValueError("Run is missing dataset version, split or model")
    if model_record.source_type != "native":
        raise ValueError("run_training only handles native models")
    spec = NATIVE_MODELS.get(model_record.slug)
    if spec is None:
        raise ValueError(f"Unknown native model: {model_record.slug}")

    params = {**(model_record.defaults or {}), **(run.params or {}), **(run.config or {})}
    options = _training_options(params, model_record.slug)
    if spec.input_type != "spectra":
        options["patch_size"] = int(params.get("patch_size", options["patch_size"]))
    cube, gt, meta = load_cube_gt(session, version, store)
    if gt is None:
        raise ValueError("Dataset version has no ground truth")
    split_data = load_split_record(session, split_record, store)
    if len(split_data.train_labels) == 0:
        raise ValueError("Train split is empty")

    if spec.sklearn:
        result = _train_sklearn(
            session, run, store, model_record, version, split_data, cube, gt, params, options, work_dir
        )
    else:
        result = _train_torch(
            session, run, store, model_record, version, split_data, cube, gt, params, options, work_dir, spec
        )

    # Upload primary artifacts and checkpoints.
    preprocessing = result.get("preprocessing")
    summary = {
        "metrics": result["metrics"],
        "best_epoch": result["best_epoch"],
        "epochs_ran": result["epochs_ran"],
        "selection_mode": result["selection_mode"],
        "val_is_train": result["val_is_train"],
        "model_kind": result["model_kind"],
        "params": params,
        "training": options,
        "preprocessing": transform_metadata(preprocessing),
        "class_ids": result.get("class_ids", []),
    }
    write_json(work_dir / "summary.json", summary)
    environment = collect_environment_snapshot()
    if preprocessing:
        environment["preprocessing"] = preprocessing
    write_json(work_dir / "environment.json", environment)
    for filename, kind in [
        ("history.jsonl", "history"),
        ("config.json", "config"),
        ("summary.json", "summary"),
        ("environment.json", "environment"),
    ]:
        path = work_dir / filename
        if path.is_file():
            _upload_artifact(session, run, store, path, kind)
    for filename, kind in [
        ("classification_map.png", "classification_map"),
        ("classification_labels.npy", "classification_labels"),
        ("confusion_matrix.png", "confusion_matrix_image"),
        ("confusion_matrix.json", "confusion_matrix"),
    ]:
        path = work_dir / filename
        if path.is_file():
            _upload_artifact(session, run, store, path, kind)

    for name, path in result["checkpoints"].items():
        if not Path(path).is_file():
            continue
        file_record = put_path_as_file(
            session, f"runs/{run.id}/checkpoints/{Path(path).name}", Path(path), store=store
        )
        epoch = result["best_epoch"] if name == "best" else result["epochs_ran"]
        cp = Checkpoint(
            run_id=run.id,
            file_id=file_record.id,
            epoch=int(epoch),
            is_best=(name == "best"),
        )
        session.add(cp)
        session.flush()
        if name == "best":
            run.checkpoint_id = cp.id

    set_run_summary(
        session,
        run,
        epochs_ran=result["epochs_ran"],
        selection_mode=result["selection_mode"],
        val_is_train=result["val_is_train"],
        model_kind=result["model_kind"],
        metrics_source="native_trainer",
        result_file=f"runs/{run.id}/summary/summary.json",
    )
    run.best_epoch = result["best_epoch"]
    run.updated_at = utcnow()
    session.flush()
    _commit(session)
    return summary
