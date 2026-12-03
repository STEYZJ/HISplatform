import argparse
import json
import os
import sys
import time
from typing import Dict, List, Tuple

import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

COMPARISON_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if COMPARISON_ROOT not in sys.path:
    sys.path.insert(0, COMPARISON_ROOT)

from common_hsi import (
    DEFAULT_DATA_ROOT,
    DEFAULT_PATCH_SIZE,
    REQUESTED_DATASETS,
    FullImageDataset,
    PatchDataset,
    PatchExtractor,
    apply_pca,
    build_unified_split,
    dataset_class_names,
    limit_split,
    load_dataset,
    normalize_cube,
    set_seed,
)
from repro_hsic.metrics import compute_metrics
from repro_hsic.models import MetricStructuredLoss, build_patch_model, count_parameters, mie_loss
from repro_hsic.models.dbhgcn import DBHGCN, build_dbhgcn_inputs


MODEL_DEFAULT_PATCH = {
    "mscdm": DEFAULT_PATCH_SIZE,
    "bissformer": DEFAULT_PATCH_SIZE,
    "s2dbft": DEFAULT_PATCH_SIZE,
    "miefsl": DEFAULT_PATCH_SIZE,
    "plgcn": DEFAULT_PATCH_SIZE,
    "dbhgcn": 0,
}


def model_default_pca(model_name: str) -> int:
    return 30 if model_name == "s2dbft" else 0


def prepare_data(args):
    cube, gt = load_dataset(args.dataset, args.data_root)
    cube = normalize_cube(cube)
    pca_components = args.pca_components if args.pca_components >= 0 else model_default_pca(args.model)
    if pca_components > 0:
        cube = apply_pca(cube, pca_components, seed=args.seed)
    split = build_unified_split(
        gt,
        args.dataset,
        data_root=args.data_root,
        split_mode=args.split_mode,
        seed=args.seed,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        val_ratio=args.val_ratio,
        use_train_as_val=not args.no_train_as_val,
    )
    split = limit_split(split, args.max_train_samples, args.max_val_samples, args.max_test_samples, seed=args.seed)
    return cube, gt, split


def create_patch_loaders(args, cube, split):
    extractor = PatchExtractor(cube, args.patch_size)
    train_dataset = PatchDataset(extractor, split.train_coords, split.train_labels, augment=args.augment)
    val_coords = split.val_coords if split.val_labels.size else split.train_coords
    val_labels = split.val_labels if split.val_labels.size else split.train_labels
    val_dataset = PatchDataset(extractor, val_coords, val_labels, augment=False)
    test_dataset = PatchDataset(extractor, split.test_coords, split.test_labels, augment=False)
    loader_kwargs = {
        "num_workers": args.num_workers,
        "pin_memory": args.device == "cuda",
    }
    return (
        DataLoader(train_dataset, batch_size=args.batch_size, shuffle=True, drop_last=False, **loader_kwargs),
        DataLoader(val_dataset, batch_size=args.eval_batch_size, shuffle=False, drop_last=False, **loader_kwargs),
        DataLoader(test_dataset, batch_size=args.eval_batch_size, shuffle=False, drop_last=False, **loader_kwargs),
    )


def unpack_forward(model, inputs):
    output = model(inputs, return_features=True)
    if isinstance(output, tuple):
        return output
    return output, {}


def patch_loss(args, model, criterion, inputs, labels, logits, aux):
    loss = criterion(logits, labels)
    if args.model == "mscdm" and args.metric_loss_weight > 0:
        metric_loss = MetricStructuredLoss(
            margin=args.metric_margin,
            dpp_lambda=args.dpp_lambda,
            norm_mu=args.metric_norm_mu,
        ).to(inputs.device)
        loss = loss + args.metric_loss_weight * metric_loss(
            aux["metric_features"],
            labels,
            model.metric.weight,
        )
    if args.model == "miefsl" and args.mie_weight > 0:
        loss = loss + args.mie_weight * mie_loss(model, inputs, mask_ratio=args.mie_mask_ratio)
    return loss


def evaluate_patch(model, loader, criterion, device, num_classes) -> Dict[str, object]:
    model.eval()
    losses: List[float] = []
    predictions: List[np.ndarray] = []
    targets: List[np.ndarray] = []
    with torch.no_grad():
        for inputs, labels in loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            logits = model(inputs)
            loss = criterion(logits, labels)
            losses.append(float(loss.item()) * inputs.size(0))
            predictions.append(logits.argmax(dim=1).cpu().numpy())
            targets.append(labels.cpu().numpy())
    targets_np = np.concatenate(targets, axis=0)
    pred_np = np.concatenate(predictions, axis=0)
    metrics = compute_metrics(targets_np, pred_np, num_classes)
    metrics["loss"] = float(sum(losses) / max(len(targets_np), 1))
    return metrics


def train_patch_model(args, cube, gt, split):
    device = torch.device(args.device)
    num_classes = int(gt.max())
    train_loader, val_loader, test_loader = create_patch_loaders(args, cube, split)
    model = build_patch_model(args.model, cube.shape[-1], num_classes, args.patch_size, args).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    criterion = torch.nn.CrossEntropyLoss()
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda" and args.amp)

    best_state = None
    best_val_oa = -1.0
    best_epoch = 0
    print(
        f"model={args.model} dataset={args.dataset} split={split.metadata.get('split_mode')} "
        f"train={len(split.train_labels)} val={len(split.val_labels)} "
        f"test={len(split.test_labels)} patch={args.patch_size} params={count_parameters(model)}"
    )
    start = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        for inputs, labels in train_loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(device_type=device.type, enabled=args.amp):
                logits, aux = unpack_forward(model, inputs)
                loss = patch_loss(args, model, criterion, inputs, labels, logits, aux)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

        val_metrics = evaluate_patch(model, val_loader, criterion, device, num_classes)
        if val_metrics["oa"] >= best_val_oa:
            best_val_oa = float(val_metrics["oa"])
            best_epoch = epoch
            best_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
        if epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs:
            print(f"epoch={epoch:03d} val_oa={val_metrics['oa']:.2f} val_aa={val_metrics['aa']:.2f} loss={val_metrics['loss']:.4f}")

    if best_state is not None:
        model.load_state_dict(best_state)
    test_metrics = evaluate_patch(model, test_loader, criterion, device, num_classes)
    test_metrics["best_epoch"] = best_epoch
    test_metrics["train_seconds"] = time.time() - start
    return model, test_metrics


def load_semantic_features(path: str, expected_shape: Tuple[int, int], num_classes: int):
    if not path:
        return None
    arr = np.load(path).astype(np.float32)
    if arr.shape[:2] != expected_shape:
        raise ValueError(f"Semantic feature map spatial shape {arr.shape[:2]} does not match {expected_shape}")
    if arr.shape[-1] != num_classes:
        raise ValueError(f"Semantic feature map channel count {arr.shape[-1]} does not match num_classes={num_classes}")
    return arr


def train_dbhgcn(args, cube, gt, split):
    device = torch.device(args.device)
    full = FullImageDataset(cube, gt, split)
    labels = full.label_vector().to(device)
    train_mask = full.mask(split.train_coords).to(device)
    val_coords = split.val_coords if split.val_coords.size else split.train_coords
    val_mask = full.mask(val_coords).to(device)
    test_mask = full.mask(split.test_coords).to(device)
    semantic = load_semantic_features(args.semantic_npy, gt.shape, full.num_classes)

    sem_nodes, hsi_nodes, incidence_sem, incidence_hsi, q_sem, q_hsi = build_dbhgcn_inputs(
        cube,
        semantic,
        full.num_classes,
        pca_dim=args.dbhgcn_pca_dim,
        n_segments=args.superpixels,
        k_neighbors=args.k_neighbors,
        hops=args.hops,
    )
    sem_nodes = sem_nodes.to(device)
    hsi_nodes = hsi_nodes.to(device)
    incidence_sem = incidence_sem.to(device)
    incidence_hsi = incidence_hsi.to(device)
    q_sem = q_sem.to(device)
    q_hsi = q_hsi.to(device)

    model = DBHGCN(
        sem_dim=sem_nodes.size(1),
        hsi_dim=hsi_nodes.size(1),
        num_classes=full.num_classes,
        hidden_dim=args.hidden_dim,
        ssrfm_paths=args.ssrfm_paths,
    ).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    best_state = None
    best_val_oa = -1.0
    best_epoch = 0
    print(
        f"model=dbhgcn dataset={args.dataset} split={split.metadata.get('split_mode')} "
        f"train={int(train_mask.sum())} val={int(val_mask.sum())} "
        f"test={int(test_mask.sum())} nodes={sem_nodes.size(0)} params={count_parameters(model)}"
    )
    start = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        optimizer.zero_grad(set_to_none=True)
        logits, sem_logits, hsi_logits = model(sem_nodes, hsi_nodes, incidence_sem, incidence_hsi, q_sem, q_hsi)
        loss = (
            F.cross_entropy(logits[train_mask], labels[train_mask])
            + args.aux_loss_weight * F.cross_entropy(sem_logits[train_mask], labels[train_mask])
            + args.aux_loss_weight * F.cross_entropy(hsi_logits[train_mask], labels[train_mask])
        )
        loss.backward()
        optimizer.step()
        with torch.no_grad():
            val_pred = logits[val_mask].argmax(dim=1).detach().cpu().numpy()
            val_true = labels[val_mask].detach().cpu().numpy()
            val_metrics = compute_metrics(val_true, val_pred, full.num_classes)
        if val_metrics["oa"] >= best_val_oa:
            best_val_oa = float(val_metrics["oa"])
            best_epoch = epoch
            best_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
        if epoch == 1 or epoch % args.log_interval == 0 or epoch == args.epochs:
            print(f"epoch={epoch:03d} val_oa={val_metrics['oa']:.2f} loss={float(loss.item()):.4f}")

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        logits, _, _ = model(sem_nodes, hsi_nodes, incidence_sem, incidence_hsi, q_sem, q_hsi)
        pred = logits[test_mask].argmax(dim=1).detach().cpu().numpy()
        true = labels[test_mask].detach().cpu().numpy()
    metrics = compute_metrics(true, pred, full.num_classes)
    metrics["best_epoch"] = best_epoch
    metrics["train_seconds"] = time.time() - start
    return model, metrics


def save_outputs(args, model, metrics):
    os.makedirs(args.output_root, exist_ok=True)
    run_dir = os.path.join(args.output_root, f"{args.model}_{args.dataset}_seed{args.seed}")
    os.makedirs(run_dir, exist_ok=True)
    torch.save(model.state_dict(), os.path.join(run_dir, "model.pt"))
    with open(os.path.join(run_dir, "metrics.json"), "w", encoding="utf-8") as handle:
        json.dump(metrics, handle, indent=2)
    with open(os.path.join(run_dir, "config.json"), "w", encoding="utf-8") as handle:
        json.dump(vars(args), handle, indent=2)
    print(f"saved={run_dir}")


def parse_args():
    parser = argparse.ArgumentParser(description="Train hand reproductions for no-code HSI papers.")
    parser.add_argument("--model", choices=["mscdm", "bissformer", "s2dbft", "miefsl", "plgcn", "dbhgcn"], required=True)
    parser.add_argument("--dataset", default="PaviaU", choices=list(REQUESTED_DATASETS))
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--output-root", default="outputs")
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--eval-batch-size", type=int, default=256)
    parser.add_argument("--num-workers", type=int, default=2)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--split-mode", choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol"], default="auto")
    parser.add_argument(
        "--train-count-per-class",
        type=int,
        default=None,
        help="Default follows the Mamba_test core profile for each dataset.",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=None,
        help="TrainXX/TestXX sample size for predefined splits; defaults to train-count-per-class.",
    )
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--no-train-as-val", action="store_true")
    parser.add_argument("--max-train-samples", type=int, default=0)
    parser.add_argument("--max-val-samples", type=int, default=0)
    parser.add_argument("--max-test-samples", type=int, default=0)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE)
    parser.add_argument("--pca-components", type=int, default=-1, help="-1 uses model default; 0 disables PCA.")
    parser.add_argument("--augment", action="store_true")
    parser.add_argument("--amp", action="store_true")
    parser.add_argument("--log-interval", type=int, default=10)

    parser.add_argument("--feature-dim", type=int, default=128)
    parser.add_argument("--metric-dim", type=int, default=128)
    parser.add_argument("--hidden-dim", type=int, default=64)
    parser.add_argument("--embed-dim", type=int, default=256)
    parser.add_argument("--dropout", type=float, default=0.2)
    parser.add_argument("--heads", type=int, default=4)
    parser.add_argument("--groups", type=int, default=8)
    parser.add_argument("--partition-size", type=int, default=2)
    parser.add_argument("--full-precision", action="store_true")

    parser.add_argument("--mscdm-mode", choices=["1d", "2d", "3d"], default="3d")
    parser.add_argument("--metric-loss-weight", type=float, default=0.1)
    parser.add_argument("--metric-margin", type=float, default=1.0)
    parser.add_argument("--dpp-lambda", type=float, default=1e-3)
    parser.add_argument("--metric-norm-mu", type=float, default=1e-3)
    parser.add_argument("--mie-weight", type=float, default=0.05)
    parser.add_argument("--mie-mask-ratio", type=float, default=0.4)

    parser.add_argument("--semantic-npy", default="", help="Optional HxWxC CLIP semantic map for DB-HGCN.")
    parser.add_argument("--superpixels", type=int, default=300)
    parser.add_argument("--k-neighbors", type=int, default=8)
    parser.add_argument("--hops", type=int, default=2)
    parser.add_argument("--dbhgcn-pca-dim", type=int, default=3)
    parser.add_argument("--ssrfm-paths", type=int, default=4)
    parser.add_argument("--aux-loss-weight", type=float, default=1.0)
    args = parser.parse_args()
    if args.patch_size <= 0:
        args.patch_size = MODEL_DEFAULT_PATCH[args.model]
    return args


def main():
    args = parse_args()
    set_seed(args.seed)
    cube, gt, split = prepare_data(args)
    if args.model == "dbhgcn":
        model, metrics = train_dbhgcn(args, cube, gt, split)
    else:
        model, metrics = train_patch_model(args, cube, gt, split)
    print(json.dumps({k: v for k, v in metrics.items() if k != "confusion_matrix"}, indent=2))
    save_outputs(args, model, metrics)


if __name__ == "__main__":
    main()
