import argparse
import json
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from scipy.io import loadmat
from sklearn.decomposition import PCA
from sklearn.metrics import accuracy_score, cohen_kappa_score, confusion_matrix
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from torch import nn
from torch.utils.data import DataLoader, Dataset

try:
    from torch.amp import GradScaler as TorchGradScaler
    from torch.amp import autocast as torch_autocast

    def make_grad_scaler(device: torch.device):
        return TorchGradScaler(device.type, enabled=device.type == "cuda")

    def autocast_context(device: torch.device):
        return torch_autocast(device_type=device.type, enabled=device.type == "cuda")

except ImportError:
    from torch.cuda.amp import GradScaler as TorchGradScaler
    from torch.cuda.amp import autocast as torch_autocast

    def make_grad_scaler(device: torch.device):
        return TorchGradScaler(enabled=device.type == "cuda")

    def autocast_context(device: torch.device):
        return torch_autocast(enabled=device.type == "cuda")

from DGFNet import Enhanced_DGFNet_Factory

PROJECT_ROOT = Path(__file__).resolve().parent
COMPARISON_ROOT = PROJECT_ROOT.parent
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import DEFAULT_PATCH_SIZE, REQUESTED_DATASETS, build_unified_split, save_prediction_outputs

DEFAULT_DATA_ROOT = Path("/data2/lzj/lab/Mamba_test/dataset")

DATASET_ALIASES = {
    "botswana": "Botswana",
    "ksc": "KSC",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "pavia-u": "PaviaU",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "whu_hi_longkou": "WHU-Hi-LongKou",
}


@dataclass(frozen=True)
class DatasetConfig:
    name: str
    dirname: str
    hsi_file: str
    gt_file: str
    num_classes: int


DATASET_CONFIGS: Dict[str, DatasetConfig] = {
    "Botswana": DatasetConfig(
        name="Botswana",
        dirname="Botswana",
        hsi_file="Botswana.mat",
        gt_file="Botswana_gt.mat",
        num_classes=14,
    ),
    "KSC": DatasetConfig(
        name="KSC",
        dirname="KSC",
        hsi_file="KSC.mat",
        gt_file="KSC_gt.mat",
        num_classes=13,
    ),
    "PaviaU": DatasetConfig(
        name="PaviaU",
        dirname="PaviaU",
        hsi_file="PaviaU.mat",
        gt_file="PaviaU_gt.mat",
        num_classes=9,
    ),
    "WHU-Hi-LongKou": DatasetConfig(
        name="WHU-Hi-LongKou",
        dirname="WHU-Hi-LongKou",
        hsi_file="WHU_Hi_LongKou.mat",
        gt_file="WHU_Hi_LongKou_gt.mat",
        num_classes=9,
    ),
}


def resolve_dataset_name(name: str) -> str:
    normalized = name.strip()
    return DATASET_ALIASES.get(normalized.lower(), normalized)


def set_global_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def load_mat_array(path: Path, preferred_key: Optional[str] = None) -> np.ndarray:
    data = loadmat(path)
    if preferred_key and preferred_key in data:
        return np.asarray(data[preferred_key])
    valid_keys = [key for key in data.keys() if not key.startswith("__")]
    if not valid_keys:
        raise KeyError(f"{path} 中未找到可用变量")
    if preferred_key is None:
        gt_key = next((key for key in valid_keys if "gt" in key.lower()), None)
        if gt_key is not None:
            return np.asarray(data[gt_key])
    return np.asarray(data[valid_keys[0]])


def dataset_paths(config: DatasetConfig, data_root: Path) -> Tuple[Path, Path]:
    dataset_dir = data_root / config.dirname
    return dataset_dir / config.hsi_file, dataset_dir / config.gt_file


def normalize_hsi_with_pca(hsi_cube: np.ndarray, n_components: int) -> np.ndarray:
    hsi_cube = np.asarray(hsi_cube, dtype=np.float32)
    h, w, bands = hsi_cube.shape
    flattened = hsi_cube.reshape(-1, bands)

    scaler_in = StandardScaler()
    flattened = scaler_in.fit_transform(flattened)

    pca = PCA(n_components=n_components, random_state=0)
    reduced = pca.fit_transform(flattened)

    scaler_out = StandardScaler()
    reduced = scaler_out.fit_transform(reduced)
    return reduced.reshape(h, w, n_components).astype(np.float32, copy=False)


def build_fixed_count_split(ground_truth: np.ndarray, train_count: int, seed: int) -> Tuple[np.ndarray, np.ndarray, List[Dict[str, int]]]:
    rng = np.random.default_rng(seed)
    train_mask = np.zeros_like(ground_truth, dtype=np.int32)
    test_mask = np.zeros_like(ground_truth, dtype=np.int32)
    class_stats: List[Dict[str, int]] = []

    class_ids = sorted(int(class_id) for class_id in np.unique(ground_truth) if int(class_id) > 0)
    for class_id in class_ids:
        positions = np.column_stack(np.where(ground_truth == class_id))
        if positions.shape[0] < train_count:
            raise ValueError(
                f"类别 {class_id} 仅有 {positions.shape[0]} 个标注样本，无法固定抽取 {train_count} 个训练样本"
            )
        shuffled = positions[rng.permutation(positions.shape[0])]
        train_positions = shuffled[:train_count]
        test_positions = shuffled[train_count:]
        train_mask[train_positions[:, 0], train_positions[:, 1]] = class_id
        test_mask[test_positions[:, 0], test_positions[:, 1]] = class_id
        class_stats.append(
            {
                "class_id": class_id,
                "total_count": int(positions.shape[0]),
                "train_count": int(train_positions.shape[0]),
                "test_count": int(test_positions.shape[0]),
            }
        )

    return train_mask, test_mask, class_stats


def positions_and_labels_from_mask(mask: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    positions = np.column_stack(np.where(mask > 0)).astype(np.int32, copy=False)
    labels = mask[positions[:, 0], positions[:, 1]].astype(np.int64, copy=False) - 1
    return positions, labels


def split_train_val(
    positions: np.ndarray,
    labels: np.ndarray,
    val_ratio: float,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if val_ratio <= 0.0:
        empty_positions = np.empty((0, 2), dtype=np.int32)
        empty_labels = np.empty((0,), dtype=np.int64)
        return positions, labels, empty_positions, empty_labels

    unique_labels, counts = np.unique(labels, return_counts=True)
    min_count = int(counts.min()) if counts.size > 0 else 0
    if min_count < 2:
        empty_positions = np.empty((0, 2), dtype=np.int32)
        empty_labels = np.empty((0,), dtype=np.int64)
        return positions, labels, empty_positions, empty_labels

    indices = np.arange(labels.shape[0])
    train_idx, val_idx = train_test_split(
        indices,
        test_size=val_ratio,
        random_state=seed,
        shuffle=True,
        stratify=labels,
    )
    return positions[train_idx], labels[train_idx], positions[val_idx], labels[val_idx]


class HSIPatchDataset(Dataset):
    def __init__(
        self,
        padded_cube: np.ndarray,
        positions: np.ndarray,
        labels: np.ndarray,
        patch_size: int,
        max_samples: Optional[int] = None,
    ) -> None:
        if patch_size % 2 == 0:
            raise ValueError(f"patch_size 必须为奇数，当前值: {patch_size}")
        self.padded_cube = padded_cube
        self.positions = positions if max_samples is None else positions[:max_samples]
        self.labels = labels if max_samples is None else labels[:max_samples]
        self.patch_size = patch_size
        self.pad = patch_size // 2

    def __len__(self) -> int:
        return int(self.labels.shape[0])

    def __getitem__(self, index: int) -> Tuple[torch.Tensor, torch.Tensor]:
        row, col = self.positions[index]
        row += self.pad
        col += self.pad
        patch = self.padded_cube[row - self.pad:row + self.pad + 1, col - self.pad:col + self.pad + 1]
        patch = np.transpose(patch, (2, 0, 1))
        patch_tensor = torch.from_numpy(patch).unsqueeze(0).contiguous()
        label_tensor = torch.tensor(self.labels[index], dtype=torch.long)
        return patch_tensor, label_tensor


def make_loader(
    padded_cube: np.ndarray,
    positions: np.ndarray,
    labels: np.ndarray,
    patch_size: int,
    batch_size: int,
    shuffle: bool,
    num_workers: int,
    max_samples: Optional[int] = None,
) -> DataLoader:
    dataset = HSIPatchDataset(
        padded_cube=padded_cube,
        positions=positions,
        labels=labels,
        patch_size=patch_size,
        max_samples=max_samples,
    )
    return DataLoader(
        dataset,
        batch_size=batch_size,
        shuffle=shuffle,
        num_workers=num_workers,
        pin_memory=torch.cuda.is_available(),
        drop_last=False,
    )


def run_epoch(
    model: nn.Module,
    loader: DataLoader,
    criterion: nn.Module,
    optimizer: Optional[torch.optim.Optimizer],
    scaler,
    device: torch.device,
) -> Dict[str, float]:
    is_train = optimizer is not None
    model.train(is_train)
    total_loss = 0.0
    total_correct = 0
    total_samples = 0

    for patches, labels in loader:
        patches = patches.to(device, non_blocking=True)
        labels = labels.to(device, non_blocking=True)

        if is_train:
            optimizer.zero_grad(set_to_none=True)

        with autocast_context(device):
            logits = model(patches)
            loss = criterion(logits, labels)

        if is_train:
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

        predictions = logits.argmax(dim=1)
        batch_size = int(labels.size(0))
        total_loss += float(loss.item()) * batch_size
        total_correct += int((predictions == labels).sum().item())
        total_samples += batch_size

    if total_samples == 0:
        return {"loss": 0.0, "oa": 0.0}

    return {
        "loss": total_loss / total_samples,
        "oa": total_correct / total_samples,
    }


@torch.inference_mode()
def evaluate(
    model: nn.Module,
    loader: DataLoader,
    criterion: nn.Module,
    device: torch.device,
    num_classes: int,
) -> Dict[str, object]:
    model.eval()
    all_predictions: List[np.ndarray] = []
    all_targets: List[np.ndarray] = []
    total_loss = 0.0
    total_samples = 0

    for patches, labels in loader:
        patches = patches.to(device, non_blocking=True)
        labels = labels.to(device, non_blocking=True)
        with autocast_context(device):
            logits = model(patches)
            loss = criterion(logits, labels)
        predictions = logits.argmax(dim=1)
        batch_size = int(labels.size(0))
        total_loss += float(loss.item()) * batch_size
        total_samples += batch_size
        all_predictions.append(predictions.cpu().numpy())
        all_targets.append(labels.cpu().numpy())

    if total_samples == 0:
        return {
            "loss": 0.0,
            "oa": 0.0,
            "aa": 0.0,
            "kappa": 0.0,
            "per_class_accuracy": [],
            "confusion_matrix": [],
            "sample_count": 0,
        }

    y_true = np.concatenate(all_targets, axis=0)
    y_pred = np.concatenate(all_predictions, axis=0)
    cm = confusion_matrix(y_true, y_pred, labels=np.arange(num_classes))
    row_sums = cm.sum(axis=1)
    per_class = np.divide(
        np.diag(cm),
        row_sums,
        out=np.zeros_like(row_sums, dtype=np.float64),
        where=row_sums > 0,
    )
    return {
        "loss": total_loss / total_samples,
        "oa": float(accuracy_score(y_true, y_pred)),
        "aa": float(per_class.mean()),
        "kappa": float(cohen_kappa_score(y_true, y_pred)),
        "per_class_accuracy": per_class.tolist(),
        "confusion_matrix": cm.tolist(),
        "sample_count": int(total_samples),
    }


@torch.inference_mode()
def predict_loader(model: nn.Module, loader: DataLoader, device: torch.device) -> np.ndarray:
    model.eval()
    all_predictions: List[np.ndarray] = []
    for patches, _labels in loader:
        patches = patches.to(device, non_blocking=True)
        logits = model(patches)
        all_predictions.append(logits.argmax(dim=1).cpu().numpy())
    if not all_predictions:
        return np.empty((0,), dtype=np.int64)
    return np.concatenate(all_predictions, axis=0).astype(np.int64, copy=False)


def build_result_dir(dataset_name: str, split_tag: str, output_root: Path) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_dir = output_root / dataset_name / split_tag / timestamp
    result_dir.mkdir(parents=True, exist_ok=True)
    return result_dir


def train(args: argparse.Namespace) -> Path:
    set_global_seed(args.seed)

    dataset_name = resolve_dataset_name(args.dataset)
    if dataset_name not in DATASET_CONFIGS:
        raise ValueError(f"暂不支持数据集: {args.dataset}")
    if int(args.patch_size) != DEFAULT_PATCH_SIZE:
        raise ValueError("DGFNet 当前统一对比协议限定 --patch-size=13")
    config = DATASET_CONFIGS[dataset_name]

    hsi_path, gt_path = dataset_paths(config, Path(args.data_root))
    if not hsi_path.exists() or not gt_path.exists():
        raise FileNotFoundError(f"未找到数据文件: {hsi_path} / {gt_path}")

    hsi_cube = load_mat_array(hsi_path).astype(np.float32)
    ground_truth = load_mat_array(gt_path).astype(np.int32)
    pca_cube = normalize_hsi_with_pca(hsi_cube, n_components=args.pca_components)
    pad = args.patch_size // 2
    padded_cube = np.pad(pca_cube, ((pad, pad), (pad, pad), (0, 0)), mode="edge")

    split = build_unified_split(
        ground_truth,
        dataset_name,
        data_root=str(args.data_root),
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=args.seed,
        val_ratio=args.val_ratio,
        use_train_as_val=not args.no_train_as_val,
    )
    split_mode = str(split.metadata.get("split_mode", args.split_mode))
    split_count = split.metadata.get("sample_size") or split.metadata.get("train_count_per_class")
    split_tag = f"patch_{args.patch_size}_{split_mode}_train_{split_count}"
    result_dir = build_result_dir(dataset_name, split_tag, Path(args.output_root))

    train_positions, train_labels = split.train_coords, split.train_labels
    val_positions, val_labels = split.val_coords, split.val_labels
    test_positions, test_labels = split.test_coords, split.test_labels
    class_stats = list(split.metadata.get("class_stats", []))

    print(f"数据集: {dataset_name}")
    print(f"HSI 文件: {hsi_path}")
    print(f"GT 文件: {gt_path}")
    print(f"划分方式: {split_mode}")
    print(f"Patch 大小: {args.patch_size}x{args.patch_size}")
    print(f"训练结果目录: {result_dir}")

    print(
        f"样本统计 | train={len(train_labels)} | val={len(val_labels)} | "
        f"test={len(test_labels)} | classes={config.num_classes}"
    )
    if class_stats:
        for item in class_stats:
            class_id = item.get("class_id", item.get("label", item.get("class_label", "?")))
            total_count = item.get("total_count", item.get("labeled_count"))
            train_count = item.get("train_count", item.get("train"))
            test_count = item.get("test_count", item.get("test"))
            val_count = item.get("val_count", item.get("val"))
            detail = f"train={train_count}, test={test_count}"
            if val_count is not None:
                detail += f", val={val_count}"
            print(
                f"  class {class_id:>2}: total={total_count}, "
                f"{detail}"
            )

    train_loader = make_loader(
        padded_cube=padded_cube,
        positions=train_positions,
        labels=train_labels,
        patch_size=args.patch_size,
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        max_samples=args.max_train_samples,
    )
    val_loader = make_loader(
        padded_cube=padded_cube,
        positions=val_positions,
        labels=val_labels,
        patch_size=args.patch_size,
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        max_samples=args.max_val_samples,
    ) if len(val_labels) > 0 else None
    test_loader = make_loader(
        padded_cube=padded_cube,
        positions=test_positions,
        labels=test_labels,
        patch_size=args.patch_size,
        batch_size=args.eval_batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        max_samples=args.max_test_samples,
    )

    if args.gpu is not None and torch.cuda.is_available():
        device = torch.device(f"cuda:{args.gpu}")
        torch.cuda.set_device(device)
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    model = Enhanced_DGFNet_Factory(dataset_name, emb_dim=args.embed_dim, ps=args.token_patch_size).to(device)
    criterion = nn.CrossEntropyLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer,
        mode="max",
        factor=args.scheduler_factor,
        patience=args.scheduler_patience,
    )
    scaler = make_grad_scaler(device)

    best_metric = -1.0
    best_epoch = 0
    best_state: Optional[Dict[str, torch.Tensor]] = None
    epochs_without_improve = 0
    history: List[Dict[str, float]] = []

    for epoch in range(1, args.epochs + 1):
        train_metrics = run_epoch(model, train_loader, criterion, optimizer, scaler, device)
        if val_loader is not None:
            val_metrics = evaluate(model, val_loader, criterion, device, config.num_classes)
            monitor_metric = float(val_metrics["oa"])
            scheduler.step(monitor_metric)
        else:
            val_metrics = {"loss": 0.0, "oa": train_metrics["oa"]}
            monitor_metric = float(train_metrics["oa"])
            scheduler.step(monitor_metric)

        current_lr = float(optimizer.param_groups[0]["lr"])
        history.append(
            {
                "epoch": epoch,
                "train_loss": float(train_metrics["loss"]),
                "train_oa": float(train_metrics["oa"]),
                "val_loss": float(val_metrics["loss"]),
                "val_oa": float(val_metrics["oa"]),
                "lr": current_lr,
            }
        )

        print(
            f"Epoch {epoch:03d} | train_loss={train_metrics['loss']:.4f} | "
            f"train_oa={train_metrics['oa']:.4f} | val_oa={val_metrics['oa']:.4f} | lr={current_lr:.2e}"
        )

        if monitor_metric > best_metric:
            best_metric = monitor_metric
            best_epoch = epoch
            best_state = {key: value.detach().cpu() for key, value in model.state_dict().items()}
            epochs_without_improve = 0
        else:
            epochs_without_improve += 1
            if epochs_without_improve >= args.early_stop_patience:
                print(f"Early stop at epoch {epoch}, best epoch {best_epoch}")
                break

    if best_state is None:
        raise RuntimeError("训练过程中未得到有效模型参数")

    best_model_path = result_dir / "best_model.pt"
    torch.save(best_state, best_model_path)
    model.load_state_dict(best_state)
    model.to(device)

    test_metrics = evaluate(model, test_loader, criterion, device, config.num_classes)
    prediction_paths = {}
    if args.save_prediction_map:
        all_positions = np.column_stack(np.where(ground_truth > 0)).astype(np.int32, copy=False)
        all_labels = ground_truth[all_positions[:, 0], all_positions[:, 1]].astype(np.int64, copy=False) - 1
        all_loader = make_loader(
            padded_cube=padded_cube,
            positions=all_positions,
            labels=all_labels,
            patch_size=args.patch_size,
            batch_size=args.eval_batch_size,
            shuffle=False,
            num_workers=args.num_workers,
            max_samples=None,
        )
        all_predictions = predict_loader(model, all_loader, device)
        prediction_paths = save_prediction_outputs(
            output_dir=result_dir,
            dataset=dataset_name,
            model="DGFNet",
            gt=ground_truth,
            predictions=all_predictions,
            coords=all_positions,
            num_classes=config.num_classes,
            metadata={
                "seed": int(args.seed),
                "split_mode": split_mode,
                "source": "DGFNet best_model.pt full labeled-pixel inference",
            },
        )

    summary = {
        "dataset": dataset_name,
        "split_mode": split_mode,
        "split_metadata": split.metadata,
        "train_count_per_class": split.metadata.get("train_count_per_class"),
        "patch_size": int(args.patch_size),
        "token_patch_size": int(args.token_patch_size),
        "pca_components": int(args.pca_components),
        "seed": int(args.seed),
        "device": str(device),
        "epochs_requested": int(args.epochs),
        "best_epoch": int(best_epoch),
        "best_val_oa": float(best_metric),
        "train_samples": int(len(train_labels)),
        "val_samples": int(len(val_labels)),
        "test_samples": int(test_metrics["sample_count"]),
        "test_metrics": test_metrics,
        "class_stats": class_stats,
        "history": history,
        "paths": {
            "hsi_path": str(hsi_path),
            "gt_path": str(gt_path),
            "best_model_path": str(best_model_path),
            "prediction_labels": str(prediction_paths["labels"]) if prediction_paths else "",
            "prediction_metadata": str(prediction_paths["metadata"]) if prediction_paths else "",
            "prediction_color": str(prediction_paths["color"]) if prediction_paths else "",
        },
    }

    summary_path = result_dir / "summary.json"
    with open(summary_path, "w", encoding="utf-8") as file:
        json.dump(summary, file, ensure_ascii=False, indent=2)

    print(
        f"测试完成 | OA={test_metrics['oa']:.4f} | "
        f"AA={test_metrics['aa']:.4f} | Kappa={test_metrics['kappa']:.4f}"
    )
    print(f"结果已保存到: {summary_path}")
    return summary_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train DGFNet on HSI patch classification datasets")
    parser.add_argument("--dataset", type=str, required=True, choices=list(REQUESTED_DATASETS))
    parser.add_argument("--data-root", type=str, default=str(DEFAULT_DATA_ROOT))
    parser.add_argument("--output-root", type=str, default=str(PROJECT_ROOT / "result"))
    parser.add_argument("--split-mode", type=str, default="auto", choices=("auto", "predefined", "stratified_fixed_count", "reference_protocol"))
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE)
    parser.add_argument("--token-patch-size", type=int, default=2)
    parser.add_argument("--pca-components", type=int, default=30)
    parser.add_argument("--embed-dim", type=int, default=128)
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--eval-batch-size", type=int, default=512)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--no-train-as-val", action="store_true")
    parser.add_argument("--early-stop-patience", type=int, default=12)
    parser.add_argument("--scheduler-patience", type=int, default=4)
    parser.add_argument("--scheduler-factor", type=float, default=0.5)
    parser.add_argument("--gpu", type=int, default=None)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-train-samples", type=int, default=None)
    parser.add_argument("--max-val-samples", type=int, default=None)
    parser.add_argument("--max-test-samples", type=int, default=None)
    parser.add_argument("--save-prediction-map", action="store_true")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    train(args)


if __name__ == "__main__":
    main()
