import argparse
import colorsys
import glob
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np
import torch
from PIL import Image
from scipy import ndimage
from torch.utils.data import DataLoader, Dataset

from wdssmamba.data import DEFAULT_DATA_ROOT, PatchExtractor, load_dataset, normalize_cube
from wdssmamba.model import WDSSMamba


MASTER_PALETTE: List[Tuple[int, int, int]] = [
    (0, 0, 0),
    (230, 25, 75),
    (60, 180, 75),
    (0, 130, 200),
    (245, 130, 48),
    (145, 30, 180),
    (70, 240, 240),
    (240, 50, 230),
    (210, 245, 60),
    (250, 190, 190),
    (0, 128, 128),
    (230, 190, 255),
    (170, 110, 40),
    (255, 250, 200),
    (128, 0, 0),
    (170, 255, 195),
    (128, 128, 0),
    (255, 215, 180),
    (0, 0, 128),
    (128, 128, 128),
    (255, 255, 255),
    (0, 255, 128),
    (128, 0, 255),
]


CLASS_NAMES: Dict[str, List[str]] = {
    "PaviaU": [
        "Asphalt",
        "Meadows",
        "Gravel",
        "Trees",
        "Painted metal sheets",
        "Bare soil",
        "Bitumen",
        "Self-blocking bricks",
        "Shadows",
    ],
    "WHU-Hi-LongKou": [
        "Corn",
        "Cotton",
        "Sesame",
        "Broad-leaf soybean",
        "Narrow-leaf soybean",
        "Rice",
        "Water",
        "Roads and houses",
        "Mixed weed",
    ],
    "WHU-Hi-HongHu": [
        "Red roof",
        "Road",
        "Bare soil",
        "Cotton",
        "Cotton firewood",
        "Rape",
        "Chinese cabbage",
        "Pakchoi",
        "Cabbage",
        "Tuber mustard",
        "Brassica parachinensis",
        "Brassica chinensis",
        "Small Brassica parachinensis",
        "Lactuca sativa",
        "Celtuce",
        "Film covered lettuce",
        "Romaine lettuce",
        "Carrot",
        "White radish",
        "Garlic sprout",
        "Broad bean",
        "Tree",
    ],
    "Houston": [
        "Healthy grass",
        "Stressed grass",
        "Synthetic grass",
        "Trees",
        "Soil",
        "Water",
        "Residential",
        "Commercial",
        "Road",
        "Highway",
        "Railway",
        "Parking lot 1",
        "Parking lot 2",
        "Tennis court",
        "Running track",
    ],
}


PAPER_LEGEND_SPECS: Dict[str, Dict[str, object]] = {
    "PaviaU": {
        "page": 7,
        "figure_box": (580, 500, 1130, 980),
        "legend_box": (400, 0, 545, 330),
        "legend_order": "top_to_bottom",
        "filter_x_min": 0,
    },
    "WHU-Hi-LongKou": {
        "page": 8,
        "figure_box": (70, 60, 560, 470),
        "legend_box": (365, 40, 490, 320),
        "legend_order": "top_to_bottom",
        "filter_x_min": 20,
    },
    "WHU-Hi-HongHu": {
        "page": 8,
        "figure_box": (70, 690, 620, 1150),
        "legend_box": (300, 70, 548, 335),
        "legend_order": "left_column_then_right_column",
        "filter_x_min": 0,
    },
    "Houston": {
        "page": 9,
        "figure_box": (70, 90, 620, 1200),
        "legend_box": (300, 60, 548, 840),
        "legend_order": "top_to_bottom",
        "filter_x_min": 0,
    },
}


@dataclass(frozen=True)
class ExperimentSpec:
    experiment_dir: str
    dataset_name: str
    split_mode: str
    best_seed: int
    best_oa: float
    best_run_dir: str
    patch_size: int


class CoordinateDataset(Dataset):
    def __init__(self, extractor: PatchExtractor, coords: np.ndarray):
        self.extractor = extractor
        self.coords = coords.astype(np.int64)

    def __len__(self) -> int:
        return int(self.coords.shape[0])

    def __getitem__(self, index: int):
        row, col = self.coords[index]
        patch = self.extractor.extract(int(row), int(col))
        return torch.from_numpy(patch), torch.tensor([row, col], dtype=torch.long)


def _load_json(file_path: str) -> Dict:
    with open(file_path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _resolve_best_run(experiment_dir: str) -> ExperimentSpec:
    aggregate = _load_json(os.path.join(experiment_dir, "aggregate.json"))
    best_run = max(aggregate["runs"], key=lambda item: item["oa"])
    seed = int(best_run["seed"])
    run_candidates = sorted(glob.glob(os.path.join(experiment_dir, f"run_*_seed_{seed}")))
    if len(run_candidates) != 1:
        raise FileNotFoundError(
            f"Expected exactly one run directory for seed {seed} under {experiment_dir}, "
            f"found {run_candidates}"
        )
    run_dir = run_candidates[0]
    summary = _load_json(os.path.join(run_dir, "summary.json"))
    return ExperimentSpec(
        experiment_dir=experiment_dir,
        dataset_name=aggregate["dataset"],
        split_mode=aggregate.get("split_mode", "paper"),
        best_seed=seed,
        best_oa=float(best_run["oa"]),
        best_run_dir=run_dir,
        patch_size=int(summary["patch_size"]),
    )


def _build_palette(num_classes: int) -> List[Tuple[int, int, int]]:
    if num_classes + 1 > len(MASTER_PALETTE):
        raise ValueError(
            f"Palette has {len(MASTER_PALETTE) - 1} foreground colors, "
            f"but {num_classes} classes are required."
        )
    return MASTER_PALETTE[: num_classes + 1]


def _boost_palette(palette: Sequence[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
    boosted: List[Tuple[int, int, int]] = [palette[0]]
    for rgb in palette[1:]:
        hue, saturation, value = colorsys.rgb_to_hsv(*(channel / 255.0 for channel in rgb))
        saturation = min(1.0, saturation * 1.15 + 0.03)
        value = min(1.0, max(value, 0.65) * 1.05)
        boosted_rgb = colorsys.hsv_to_rgb(hue, saturation, value)
        boosted.append(tuple(int(round(channel * 255.0)) for channel in boosted_rgb))
    return boosted


def _colorize(label_map: np.ndarray, palette: Sequence[Tuple[int, int, int]]) -> np.ndarray:
    color_map = np.zeros((*label_map.shape, 3), dtype=np.uint8)
    for class_id, rgb in enumerate(palette):
        color_map[label_map == class_id] = rgb
    return color_map


def _save_png(file_path: str, image: np.ndarray):
    Image.fromarray(image).save(file_path)


def _write_palette(file_path: str, dataset_name: str, palette: Sequence[Tuple[int, int, int]]):
    class_names = CLASS_NAMES[dataset_name]
    payload = {
        "0": {
            "class_name": "Background",
            "rgb": list(palette[0]),
            "hex": "#{:02x}{:02x}{:02x}".format(*palette[0]),
        }
    }
    for class_id, rgb in enumerate(palette[1:], start=1):
        payload[str(class_id)] = {
            "class_name": class_names[class_id - 1],
            "rgb": list(rgb),
            "hex": "#{:02x}{:02x}{:02x}".format(*rgb),
        }
    with open(file_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def _render_pdf_page(pdf_path: str, page_number: int) -> str:
    cache_dir = os.path.join(tempfile.gettempdir(), "wdssmamba_paper_cache")
    os.makedirs(cache_dir, exist_ok=True)
    prefix = os.path.join(cache_dir, f"page")
    expected = os.path.join(cache_dir, f"page-{page_number:02d}.png")
    if os.path.exists(expected):
        return expected

    subprocess.run(
        [
            "pdftoppm",
            "-png",
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            pdf_path,
            prefix,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not os.path.exists(expected):
        raise FileNotFoundError(f"Failed to render page {page_number} from {pdf_path}")
    return expected


def _extract_legend_boxes(
    legend_image: np.ndarray,
    filter_x_min: int,
    ordering: str,
    expected_count: int,
) -> List[Tuple[int, int, int, int]]:
    min_channel = legend_image.min(axis=2)
    max_channel = legend_image.max(axis=2)
    saturation = max_channel - min_channel
    brightness = legend_image.mean(axis=2)
    mask = (saturation > 25) & (brightness > 40) & (brightness < 250)
    labeled, _ = ndimage.label(mask)

    boxes: List[Tuple[int, int, int, int]] = []
    for slices in ndimage.find_objects(labeled):
        if slices is None:
            continue
        y_slice, x_slice = slices
        height = y_slice.stop - y_slice.start
        width = x_slice.stop - x_slice.start
        area = height * width
        if height >= 6 and width >= 10 and area >= 120 and x_slice.start >= filter_x_min:
            boxes.append((x_slice.start, y_slice.start, x_slice.stop, y_slice.stop))

    if ordering == "top_to_bottom":
        boxes = sorted(boxes, key=lambda box: (box[1], box[0]))
    elif ordering == "left_column_then_right_column":
        x_centers = sorted((box[0] + box[2]) / 2.0 for box in boxes)
        split_x = (min(x_centers) + max(x_centers)) / 2.0
        left = sorted([box for box in boxes if (box[0] + box[2]) / 2.0 < split_x], key=lambda box: box[1])
        right = sorted([box for box in boxes if (box[0] + box[2]) / 2.0 >= split_x], key=lambda box: box[1])
        boxes = left + right
    else:
        raise ValueError(f"Unsupported legend ordering: {ordering}")

    if len(boxes) != expected_count:
        raise ValueError(
            f"Expected {expected_count} legend color boxes, but detected {len(boxes)}. "
            "Adjust the paper legend crop settings."
        )
    return boxes


def _sample_paper_palette(dataset_name: str, pdf_path: str, num_classes: int) -> List[Tuple[int, int, int]]:
    spec = PAPER_LEGEND_SPECS[dataset_name]
    page_path = _render_pdf_page(pdf_path, int(spec["page"]))
    page_image = Image.open(page_path).convert("RGB")
    figure_image = page_image.crop(tuple(spec["figure_box"]))
    legend_image = np.asarray(figure_image.crop(tuple(spec["legend_box"])))

    boxes = _extract_legend_boxes(
        legend_image=legend_image,
        filter_x_min=int(spec["filter_x_min"]),
        ordering=str(spec["legend_order"]),
        expected_count=num_classes,
    )

    palette = [(0, 0, 0)]
    for x_start, y_start, x_stop, y_stop in boxes:
        pad_x = max((x_stop - x_start) // 4, 1)
        pad_y = max((y_stop - y_start) // 4, 1)
        patch = legend_image[y_start + pad_y : y_stop - pad_y, x_start + pad_x : x_stop - pad_x]
        rgb = np.median(patch.reshape(-1, 3), axis=0).astype(np.uint8)
        palette.append(tuple(int(channel) for channel in rgb))
    return palette


def _resolve_palettes(
    dataset_name: str,
    num_classes: int,
    palette_modes: Sequence[str],
    paper_pdf_path: str,
) -> Dict[str, List[Tuple[int, int, int]]]:
    palettes: Dict[str, List[Tuple[int, int, int]]] = {}
    paper_palette: List[Tuple[int, int, int]] | None = None

    for mode in palette_modes:
        if mode == "contrast":
            palettes[mode] = _build_palette(num_classes)
        elif mode == "paper":
            if paper_palette is None:
                paper_palette = _sample_paper_palette(dataset_name, paper_pdf_path, num_classes)
            palettes[mode] = paper_palette
        elif mode == "paper_boosted":
            if paper_palette is None:
                paper_palette = _sample_paper_palette(dataset_name, paper_pdf_path, num_classes)
            palettes[mode] = _boost_palette(paper_palette)
        else:
            raise ValueError(f"Unsupported palette mode: {mode}")
    return palettes


def _infer_model_from_checkpoint(
    checkpoint_path: str,
    in_channels: int,
    num_classes: int,
    patch_size: int,
) -> WDSSMamba:
    state_dict = torch.load(checkpoint_path, map_location="cpu")
    hidden_channels = int(state_dict["feature_extractor.wsc.reduce.block.0.weight"].shape[0])
    embed_dim = int(state_dict["classifier.1.weight"].shape[1])
    num_blocks = 0
    while f"blocks.{num_blocks}.norm.weight" in state_dict:
        num_blocks += 1
    model = WDSSMamba(
        in_channels=in_channels,
        num_classes=num_classes,
        patch_size=patch_size,
        hidden_channels=hidden_channels,
        embed_dim=embed_dim,
        num_blocks=num_blocks,
        d_state=4,
        d_conv=4,
        expand=1,
        dropout=0.1,
    )
    model.load_state_dict(state_dict)
    return model


def _predict_label_map(
    model: WDSSMamba,
    cube: np.ndarray,
    gt: np.ndarray,
    patch_size: int,
    device: torch.device,
    batch_size: int,
    num_workers: int,
) -> np.ndarray:
    coords = np.argwhere(gt > 0)
    extractor = PatchExtractor(cube, patch_size)
    dataset = CoordinateDataset(extractor, coords)
    loader = DataLoader(
        dataset,
        batch_size=batch_size,
        shuffle=False,
        drop_last=False,
        num_workers=num_workers,
        pin_memory=device.type == "cuda",
    )

    prediction_map = np.zeros_like(gt, dtype=np.int64)
    model.eval()
    with torch.no_grad():
        for patches, coord_batch in loader:
            patches = patches.to(device, non_blocking=True)
            with torch.cuda.amp.autocast(enabled=device.type == "cuda"):
                logits = model(patches)
            predictions = torch.argmax(logits, dim=1).cpu().numpy() + 1
            coord_np = coord_batch.numpy()
            prediction_map[coord_np[:, 0], coord_np[:, 1]] = predictions
    return prediction_map


def _render_experiment(spec: ExperimentSpec, args):
    cube, gt = load_dataset(spec.dataset_name, args.data_root)
    cube = normalize_cube(cube)
    num_classes = int(gt.max())
    palettes = _resolve_palettes(
        dataset_name=spec.dataset_name,
        num_classes=num_classes,
        palette_modes=args.palette_modes,
        paper_pdf_path=args.paper_pdf,
    )

    checkpoint_path = os.path.join(spec.best_run_dir, "best.pt")
    model = _infer_model_from_checkpoint(
        checkpoint_path=checkpoint_path,
        in_channels=int(cube.shape[-1]),
        num_classes=num_classes,
        patch_size=spec.patch_size,
    )
    device = torch.device(args.device)
    model = model.to(device)

    prediction_map = _predict_label_map(
        model=model,
        cube=cube,
        gt=gt,
        patch_size=spec.patch_size,
        device=device,
        batch_size=args.batch_size,
        num_workers=args.num_workers,
    )

    vis_root = os.path.join(spec.experiment_dir, args.output_subdir)
    os.makedirs(vis_root, exist_ok=True)

    for palette_mode, palette in palettes.items():
        gt_color = _colorize(gt, palette)
        pred_color = _colorize(prediction_map, palette)
        separator = np.full((gt.shape[0], 12, 3), 255, dtype=np.uint8)
        comparison = np.concatenate([gt_color, separator, pred_color], axis=1)

        vis_dir = os.path.join(vis_root, palette_mode)
        os.makedirs(vis_dir, exist_ok=True)

        _save_png(os.path.join(vis_dir, "ground_truth_color.png"), gt_color)
        _save_png(os.path.join(vis_dir, "best_prediction_color.png"), pred_color)
        _save_png(os.path.join(vis_dir, "best_prediction_vs_gt.png"), comparison)
        _write_palette(os.path.join(vis_dir, "palette.json"), spec.dataset_name, palette)

        metadata = {
            "dataset": spec.dataset_name,
            "split_mode": spec.split_mode,
            "palette_mode": palette_mode,
            "best_seed": spec.best_seed,
            "best_oa": spec.best_oa,
            "best_run_dir": spec.best_run_dir,
            "checkpoint": checkpoint_path,
            "patch_size": spec.patch_size,
            "label_mask": "gt > 0",
            "output_files": {
                "ground_truth_color": "ground_truth_color.png",
                "best_prediction_color": "best_prediction_color.png",
                "comparison": "best_prediction_vs_gt.png",
                "palette": "palette.json",
            },
        }
        with open(os.path.join(vis_dir, "metadata.json"), "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2)

        print(
            f"{spec.dataset_name} ({spec.split_mode}, {palette_mode}) -> {vis_dir} | "
            f"best seed={spec.best_seed} OA={spec.best_oa:.2f}"
        )


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--experiments", nargs="+", required=True)
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument(
        "--paper-pdf",
        default=os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "Wavelet_Decomposition-Based_SpectralSpatial_Mamba_Network_for_Hyperspectral_Image_Classification.pdf",
        ),
    )
    parser.add_argument(
        "--palette-modes",
        nargs="+",
        default=["contrast"],
        choices=["contrast", "paper", "paper_boosted"],
    )
    parser.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    parser.add_argument("--batch-size", type=int, default=512)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--output-subdir", default="visualizations")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.device != "cuda":
        parser.error("The local SS_Mamba environment requires CUDA-backed inference.")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available in this process.")

    for experiment_dir in args.experiments:
        spec = _resolve_best_run(os.path.abspath(experiment_dir))
        _render_experiment(spec, args)


if __name__ == "__main__":
    main()
