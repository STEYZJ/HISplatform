"""Training / evaluation protocol for the CSPT2 reproduction.

Protocol (aligned with the Mamba_test main model and the paper's CSPT row):

* split: ``reference_protocol`` (Mamba_test mainline quota table), one fresh
  random split seed per repetition, model init seed fixed (49);
* 13 x 13 patches, 500 epochs, Adam(lr=1e-4, weight_decay=1e-6),
  dropout 0.3, batch size 200, dihedral-8 augmentation of training patches;
* evaluation batch size == training batch size (200): the paper's SSFA
  computes attention across the batch dimension (Eq. (8), "b denotes the
  batch number"), so predictions depend on the batch and this dependency is
  a property of the reproduced method, not a bug.  Numbers obtained with a
  different evaluation batch are not comparable.
* checkpoint selection: best validation OA when the reference protocol has a
  validation split (Botswana / KSC / WHU-Hi-LongKou); final epoch when it has
  none (PaviaU reference protocol, ``val = 0`` -- the mainline
  ``training_protocol='final'`` convention).  No train-as-val fallback.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from . import data as data_module
from .metrics import evaluate_predictions, summarize_runs
from .model import CPTransformer, count_parameters

REPRODUCTION_VERSION = "cspt2-independent-20261026"


def set_global_seed(seed: int) -> None:
    import random

    seed = int(seed)
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = False


@dataclass
class TrainConfig:
    dataset: str
    data_root: str = data_module.DEFAULT_DATA_ROOT
    patch_size: int = data_module.DEFAULT_PATCH_SIZE
    epochs: int = 500
    batch_size: int = 200
    eval_batch_size: int = 200
    lr: float = 1e-4
    weight_decay: float = 1e-6
    dropout: float = 0.3
    augment: bool = True
    num_workers: int = 8
    model_seed: int = 49
    split_seed: Optional[int] = None
    split_seed_mode: str = "random"
    num_runs: int = 10
    selection_mode: str = "auto"
    num_stages: int = 4
    num_hibs: int = 3
    device: str = "auto"
    log_interval: int = 10
    normalize: str = "minmax"
    eval_shuffle: bool = True


def resolve_device(device: str) -> torch.device:
    device = str(device).lower()
    if device in ("auto", ""):
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(device)


@dataclass
class PreparedDataset:
    config: TrainConfig
    cube: np.ndarray
    gt: np.ndarray
    split: data_module.SplitData
    num_classes: int
    in_bands: int
    extractor: data_module.PatchExtractor
    train_loader: Optional[DataLoader]
    val_loader: Optional[DataLoader]
    test_loader: DataLoader
    split_fingerprint: Dict[str, object]
    selection: str  # "val" or "final"


def prepare_dataset(config: TrainConfig, dataset_name: str) -> PreparedDataset:
    dataset_name = data_module.normalize_dataset_name(dataset_name)
    cube, gt = data_module.load_dataset(dataset_name, config.data_root)
    if config.normalize == "minmax":
        cube = data_module.normalize_cube_minmax(cube)
    elif config.normalize == "none":
        cube = cube.astype(np.float32)
    else:
        raise ValueError(f"unknown normalize mode: {config.normalize}")

    split = data_module.build_reference_protocol_split(
        gt, dataset_name, split_seed=config.split_seed
    )
    # Fingerprint the split before any evaluation-order permutation: the
    # fingerprint identifies the pixel partition, not the loader ordering.
    split_fingerprint = data_module.split_fingerprint(split)
    num_classes = data_module.validate_class_labels(gt, dataset_name)
    extractor = data_module.PatchExtractor(cube, config.patch_size)

    # SSFA couples samples inside a batch (paper Eq. (8)), so the batching of
    # the evaluation set must be chosen explicitly.  Sorting test pixels by
    # class (the order produced by the reference-protocol split) makes every
    # evaluation batch class-homogeneous, which is a data-ordering artefact not
    # specified anywhere in the paper.  We instead use a fixed deterministic
    # permutation (seeded by the model seed) so evaluation batches are random
    # mixtures, i.e. the same composition the model saw during training.
    if config.eval_shuffle:
        val_rng = np.random.default_rng(int(config.model_seed) + 7919)
        val_perm = val_rng.permutation(split.val_coords.shape[0])
        split.val_coords = split.val_coords[val_perm]
        split.val_labels = split.val_labels[val_perm]
        test_rng = np.random.default_rng(int(config.model_seed) + 104729)
        test_perm = test_rng.permutation(split.test_coords.shape[0])
        split.test_coords = split.test_coords[test_perm]
        split.test_labels = split.test_labels[test_perm]

    train_dataset = data_module.PatchDataset(
        extractor, split.train_coords, split.train_labels, augment=config.augment
    )
    train_loader = data_module.make_loader(
        train_dataset,
        batch_size=config.batch_size,
        shuffle=True,
        num_workers=config.num_workers,
        seed=config.model_seed,
    )

    val_loader = None
    if split.val_count > 0:
        val_dataset = data_module.PatchDataset(
            extractor, split.val_coords, split.val_labels, augment=False
        )
        val_loader = data_module.make_loader(
            val_dataset,
            batch_size=config.eval_batch_size,
            shuffle=False,
            num_workers=config.num_workers,
            seed=config.model_seed,
        )

    test_dataset = data_module.PatchDataset(
        extractor, split.test_coords, split.test_labels, augment=False
    )
    test_loader = data_module.make_loader(
        test_dataset,
        batch_size=config.eval_batch_size,
        shuffle=False,
        num_workers=config.num_workers,
        seed=config.model_seed,
    )

    selection_mode = config.selection_mode.lower()
    if selection_mode == "auto":
        selection = "val" if val_loader is not None else "final"
    elif selection_mode in ("val", "final"):
        if selection_mode == "val" and val_loader is None:
            raise ValueError(
                f"{dataset_name}: reference protocol has no validation split; "
                "use --selection-mode final or auto"
            )
        selection = selection_mode
    else:
        raise ValueError(f"unknown selection mode: {config.selection_mode}")

    return PreparedDataset(
        config=config,
        cube=cube,
        gt=gt,
        split=split,
        num_classes=num_classes,
        in_bands=int(cube.shape[-1]),
        extractor=extractor,
        train_loader=train_loader,
        val_loader=val_loader,
        test_loader=test_loader,
        split_fingerprint=split_fingerprint,
        selection=selection,
    )


def build_model(prepared: PreparedDataset, device: torch.device) -> CPTransformer:
    model = CPTransformer(
        in_bands=prepared.in_bands,
        num_classes=prepared.num_classes,
        patch_size=prepared.config.patch_size,
        dropout=prepared.config.dropout,
        num_stages=prepared.config.num_stages,
        num_hibs=prepared.config.num_hibs,
    )
    return model.to(device)


def evaluate(model: nn.Module, loader: DataLoader, device: torch.device) -> Tuple[np.ndarray, np.ndarray]:
    model.eval()
    predictions: List[np.ndarray] = []
    targets: List[np.ndarray] = []
    with torch.no_grad():
        for inputs, labels in loader:
            inputs = inputs.to(device, non_blocking=True)
            logits = model(inputs)
            predictions.append(logits.argmax(dim=1).detach().cpu().numpy())
            targets.append(labels.numpy())
    return np.concatenate(predictions), np.concatenate(targets)


def train_one_run(
    config: TrainConfig,
    dataset_name: str,
    run_index: int,
    artifact_dir: str,
) -> Dict[str, object]:
    """Train and evaluate one repetition; write ``summary.json``."""
    prepared = prepare_dataset(config, dataset_name)
    device = resolve_device(config.device)

    set_global_seed(config.model_seed)
    model = build_model(prepared, device)
    num_params = count_parameters(model)

    optimizer = torch.optim.Adam(
        model.parameters(), lr=config.lr, weight_decay=config.weight_decay
    )
    criterion = nn.CrossEntropyLoss()

    best_epoch = -1
    best_val_oa = float("-inf")
    best_state = None
    train_start = time.time()
    linspace = max(1, config.epochs // max(1, config.log_interval))

    print(
        f"[{dataset_name}] run {run_index + 1}: split_seed={prepared.split.split_seed} "
        f"({prepared.split.split_seed_mode}) model_seed={config.model_seed} "
        f"selection={prepared.selection} train/val/test="
        f"{prepared.split.train_count}/{prepared.split.val_count}/{prepared.split.test_count} "
        f"params={num_params} in_bands={prepared.in_bands} classes={prepared.num_classes} "
        f"device={device}",
        flush=True,
    )

    for epoch in range(1, config.epochs + 1):
        model.train()
        running_loss = 0.0
        seen = 0
        for inputs, labels in prepared.train_loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            logits = model(inputs)
            loss = criterion(logits, labels)
            loss.backward()
            optimizer.step()
            running_loss += float(loss.detach()) * int(labels.shape[0])
            seen += int(labels.shape[0])
        epoch_loss = running_loss / max(1, seen)

        val_oa = None
        if prepared.selection == "val" and prepared.val_loader is not None:
            val_predictions, val_targets = evaluate(model, prepared.val_loader, device)
            val_metrics = evaluate_predictions(
                val_predictions, val_targets, prepared.num_classes
            )
            val_oa = float(val_metrics["OA"])
            if val_oa > best_val_oa:
                best_val_oa = val_oa
                best_epoch = epoch
                if prepared.selection == "val":
                    best_state = {
                        key: value.detach().cpu().clone()
                        for key, value in model.state_dict().items()
                    }

        if epoch == 1 or epoch % config.log_interval == 0 or epoch == config.epochs:
            message = f"  epoch {epoch:4d}/{config.epochs} loss={epoch_loss:.4f}"
            if val_oa is not None:
                message += f" val_OA={val_oa:.4f} best={best_val_oa:.4f}@{best_epoch}"
            if (epoch - 1) % linspace == 0 or epoch == config.epochs:
                message += f" elapsed={time.time() - train_start:.0f}s"
            print(message, flush=True)

    train_seconds = time.time() - train_start
    if prepared.selection == "val":
        if best_state is not None:
            model.load_state_dict(best_state)
        selected_epoch = best_epoch
    else:
        selected_epoch = int(config.epochs)

    eval_start = time.time()
    test_predictions, test_targets = evaluate(model, prepared.test_loader, device)
    test_seconds = time.time() - eval_start
    test_metrics = evaluate_predictions(
        test_predictions, test_targets, prepared.num_classes
    )

    summary: Dict[str, object] = {
        "status": "ok",
        "reproduction_version": REPRODUCTION_VERSION,
        "dataset": prepared.split.dataset,
        "run_index": int(run_index),
        "protocol": "reference_protocol",
        "split_mode": "reference_protocol",
        "split_seed": int(prepared.split.split_seed),
        "split_seed_mode": str(prepared.split.split_seed_mode),
        "model_seed": int(config.model_seed),
        "selection_mode": str(prepared.selection),
        "selected_epoch": int(selected_epoch),
        "best_val_oa": float(best_val_oa) if best_val_oa != float("-inf") else None,
        "epochs": int(config.epochs),
        "batch_size": int(config.batch_size),
        "eval_batch_size": int(config.eval_batch_size),
        "lr": float(config.lr),
        "weight_decay": float(config.weight_decay),
        "dropout": float(config.dropout),
        "augment": bool(config.augment),
        "patch_size": int(config.patch_size),
        "normalize": str(config.normalize),
        "num_stages": int(config.num_stages),
        "num_hibs": int(config.num_hibs),
        "in_bands": int(prepared.in_bands),
        "num_classes": int(prepared.num_classes),
        "num_params": int(num_params),
        "train_count": int(prepared.split.train_count),
        "val_count": int(prepared.split.val_count),
        "test_count": int(prepared.split.test_count),
        "OA": float(test_metrics["OA"]),
        "AA": float(test_metrics["AA"]),
        "Kappa": float(test_metrics["Kappa"]),
        "num_test_samples": int(test_metrics["num_samples"]),
        "num_classes_evaluated": int(test_metrics["num_classes_evaluated"]),
        "split_fingerprint": prepared.split_fingerprint,
        "train_seconds": float(train_seconds),
        "test_seconds": float(test_seconds),
        "device": str(device),
        "torch_version": str(torch.__version__),
        "python_version": platform.python_version(),
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
    }

    os.makedirs(artifact_dir, exist_ok=True)
    with open(os.path.join(artifact_dir, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
    np.savez_compressed(
        os.path.join(artifact_dir, "confusion_matrix.npz"),
        confusion_matrix=np.asarray(test_metrics["confusion_matrix"], dtype=np.int64),
        per_class_accuracy=np.asarray(test_metrics["per_class_accuracy"], dtype=np.float64),
        support=np.asarray(test_metrics["support"], dtype=np.int64),
    )
    print(
        f"[{dataset_name}] run {run_index + 1} done: "
        f"OA={test_metrics['OA']:.4f} AA={test_metrics['AA']:.4f} "
        f"Kappa={test_metrics['Kappa']:.4f} "
        f"(selected_epoch={selected_epoch}, {train_seconds + test_seconds:.0f}s)",
        flush=True,
    )
    return summary


def write_config(config: TrainConfig, dataset_name: str, artifact_dir: str) -> None:
    payload = {
        "dataset": data_module.normalize_dataset_name(dataset_name),
        "reproduction_version": REPRODUCTION_VERSION,
        "protocol": "reference_protocol",
        "note": (
            "CSPT2: independent reproduction of the CP-Transformer (TGRS 2025); "
            "data split follows the Mamba_test mainline reference protocol"
        ),
    }
    payload.update(config.__dict__)
    os.makedirs(artifact_dir, exist_ok=True)
    path = os.path.join(artifact_dir, "config.json")
    if os.path.exists(path):
        index = 1
        while os.path.exists(os.path.join(artifact_dir, f"config.json.prev{index:02d}")):
            index += 1
        os.replace(path, os.path.join(artifact_dir, f"config.json.prev{index:02d}"))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def aggregate_runs(
    summaries: List[Dict[str, object]], dataset_name: str, artifact_dir: str
) -> Dict[str, object]:
    dataset_name = data_module.normalize_dataset_name(dataset_name)
    aggregate: Dict[str, object] = {
        "dataset": dataset_name,
        "protocol": "reference_protocol",
        "split_mode": "reference_protocol",
        "reproduction_version": REPRODUCTION_VERSION,
        "epochs": int(summaries[0]["epochs"]) if summaries else None,
        "patch_size": int(summaries[0]["patch_size"]) if summaries else None,
        "batch_size": int(summaries[0]["batch_size"]) if summaries else None,
        "eval_batch_size": int(summaries[0]["eval_batch_size"]) if summaries else None,
        "augment": bool(summaries[0]["augment"]) if summaries else None,
        "selection_mode": str(summaries[0]["selection_mode"]) if summaries else None,
        "model_seed": int(summaries[0]["model_seed"]) if summaries else None,
        "num_params": int(summaries[0]["num_params"]) if summaries else None,
        "n_runs": len(summaries),
        "test_count": int(summaries[0]["test_count"]) if summaries else None,
        "val_count": int(summaries[0]["val_count"]) if summaries else None,
        "train_count": int(summaries[0]["train_count"]) if summaries else None,
        "split_seeds": [int(item["split_seed"]) for item in summaries],
        "runs": [
            {
                "run_index": int(item["run_index"]),
                "split_seed": int(item["split_seed"]),
                "selected_epoch": int(item["selected_epoch"]),
                "OA": float(item["OA"]),
                "AA": float(item["AA"]),
                "Kappa": float(item["Kappa"]),
                "split_fingerprint": item["split_fingerprint"],
            }
            for item in summaries
        ],
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    for metric in ("OA", "AA", "Kappa"):
        aggregate[metric] = summarize_runs([float(item[metric]) for item in summaries])
    os.makedirs(artifact_dir, exist_ok=True)
    with open(os.path.join(artifact_dir, "aggregate.json"), "w", encoding="utf-8") as handle:
        json.dump(aggregate, handle, ensure_ascii=False, indent=2)
    return aggregate


def run_dataset(
    config: TrainConfig,
    dataset_name: str,
    output_root: str,
    run_id: str,
    start_run: int = 0,
    overwrite: bool = False,
    save_split: bool = False,
) -> Dict[str, object]:
    dataset_name = data_module.normalize_dataset_name(dataset_name)
    artifact_dir = os.path.join(output_root, run_id, dataset_name)
    os.makedirs(artifact_dir, exist_ok=True)
    write_config(config, dataset_name, artifact_dir)

    summaries: List[Dict[str, object]] = []
    for run_index in range(start_run, config.num_runs):
        run_dir = os.path.join(artifact_dir, f"run_{run_index + 1:02d}")
        summary_path = os.path.join(run_dir, "summary.json")
        if os.path.isfile(summary_path) and not overwrite:
            with open(summary_path, "r", encoding="utf-8") as handle:
                existing = json.load(handle)
            if existing.get("status") == "ok" and int(existing.get("epochs", -1)) == int(config.epochs):
                print(
                    f"[{dataset_name}] run {run_index + 1}: reuse existing summary",
                    flush=True,
                )
                summaries.append(existing)
                continue

        run_config = TrainConfig(**config.__dict__)
        # One fresh split seed per repetition unless the caller fixed it.
        if config.split_seed_mode == "random":
            run_config.split_seed = None
        else:
            run_config.split_seed = (
                None if config.split_seed is None else int(config.split_seed) + run_index
            )
        summary = train_one_run(run_config, dataset_name, run_index, run_dir)
        if save_split:
            # the split is rebuilt with the recorded seed to persist it
            _, gt = data_module.load_dataset(dataset_name, config.data_root)
            split = data_module.build_reference_protocol_split(
                gt, dataset_name, split_seed=int(summary["split_seed"])
            )
            data_module.save_split_npz(split, os.path.join(run_dir, "split.npz"))
        summaries.append(summary)

    aggregate = aggregate_runs(summaries, dataset_name, artifact_dir)
    print(
        f"[{dataset_name}] aggregate ({aggregate['n_runs']} runs): "
        f"OA={aggregate['OA']['mean']:.2f}±{aggregate['OA']['std']:.2f} "
        f"AA={aggregate['AA']['mean']:.2f}±{aggregate['AA']['std']:.2f} "
        f"Kappa={aggregate['Kappa']['mean']:.2f}±{aggregate['Kappa']['std']:.2f}",
        flush=True,
    )
    return aggregate
