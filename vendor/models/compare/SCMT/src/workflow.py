import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

from PCA import HSIDataLoader
from utils import recorder
from trainer import get_trainer1
from utils import config_path_prefix
from utils import RESULTS_DIR
import datetime

COMPARISON_ROOT = Path(__file__).resolve().parents[1]
if str(COMPARISON_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT.parent))

from common_hsi import save_prediction_outputs

DEFAULT_RES_SAVE_PATH_PREFIX = str(RESULTS_DIR)
DEFAULT_CONFIGS = [
    'indian_pines_10_patch13.json',
    'paviau_10_patch13.json',
    'whu_hi_honghu_10_patch13.json',
]
UNIFIED_DEFAULT_CONFIG = 'whu_hi_honghu_10_patch13.json'

UNIFIED_DATASET_MODEL_CONFIGS = {
    "Botswana": {"num_classes": 14, "pca": 30, "spectral_size": 30},
    "PaviaU": {"num_classes": 9, "pca": 30, "spectral_size": 30},
    "KSC": {"num_classes": 13, "pca": 30, "spectral_size": 30},
    "WHU-Hi-LongKou": {"num_classes": 9, "pca": 30, "spectral_size": 30},
}

def train_by_param(param, prediction_output_dir=None):
    recorder.reset()
    dataloader = HSIDataLoader(param)
    train_loader, unlabel_loader, test_loader, all_loader = dataloader.generate_torch_dataset()
    trainer = get_trainer1(param)
    trainer.train(train_loader, unlabel_loader, test_loader)
    eval_res = trainer.final_eval(test_loader)
    if prediction_output_dir is not None:
        labels = dataloader.labels
        if labels is None:
            raise RuntimeError("SCMT dataloader did not retain labels for prediction export.")
        all_predictions = trainer.predict(all_loader)
        all_coords = np.argwhere(np.ones(labels.shape, dtype=bool)).astype(np.int64)
        paths = save_prediction_outputs(
            output_dir=prediction_output_dir,
            dataset=param["data"].get("dataset", param["data"].get("data_sign", "")),
            model="SCMT",
            gt=labels,
            predictions=all_predictions,
            coords=all_coords,
            num_classes=int(np.max(labels)),
            metadata={
                "seed": int(param["data"].get("seed", param["data"].get("random_seed", 0))),
                "split_mode": param["data"].get("split_mode"),
                "source": "SCMT deterministic all_loader inference",
            },
        )
        print(f"prediction labels saved to {paths['labels']}")
    recorder.record_param(param)
    recorder.record_eval(eval_res)
    return recorder

def load_param_from_name(name):
    param_path = Path(name)
    if not param_path.is_absolute():
        param_path = Path(config_path_prefix) / name
    with open(param_path, 'r', encoding='utf-8') as fin:
        return json.loads(fin.read()), param_path


def apply_overrides(
    param,
    patch_size=None,
    dataset=None,
    data_root=None,
    split_mode=None,
    train_count_per_class=None,
    sample_size=None,
    seed=None,
    val_ratio=None,
    epochs=None,
    save_prediction_map=False,
):
    if patch_size is not None:
        param['data']['patch_size'] = patch_size
        uniq_name = param.get('uniq_name')
        if uniq_name and "patch" not in uniq_name.lower():
            param['uniq_name'] = f"{uniq_name}_patch{patch_size}"
    if dataset is not None:
        param['data']['unified_split'] = True
        param['data']['dataset'] = dataset
        param['data']['data_sign'] = dataset
        param['data']['data_file'] = dataset
        if train_count_per_class is None:
            param['data'].pop('train_count_per_class', None)
        if sample_size is None:
            param['data'].pop('sample_size', None)
        param['data'].update(UNIFIED_DATASET_MODEL_CONFIGS.get(dataset, {}))
        param['uniq_name'] = f"{dataset}_{param['data'].get('patch_size', patch_size or 13)}_unified"
    if data_root is not None:
        param['data']['data_root'] = data_root
    if split_mode is not None:
        param['data']['split_mode'] = split_mode
    if train_count_per_class is not None:
        param['data']['train_count_per_class'] = train_count_per_class
    if sample_size is not None:
        param['data']['sample_size'] = sample_size
    if seed is not None:
        param['data']['seed'] = seed
    if val_ratio is not None:
        param['data']['val_ratio'] = val_ratio
    if epochs is not None:
        param.setdefault('train', {})['epochs'] = epochs
    return param


def run_all(
    config_names=None,
    patch_size=None,
    output_root=None,
    dataset=None,
    data_root=None,
    split_mode=None,
    train_count_per_class=None,
    sample_size=None,
    seed=None,
    val_ratio=None,
    epochs=None,
    save_prediction_map=False,
):
    if config_names is None:
        config_names = [UNIFIED_DEFAULT_CONFIG] if dataset is not None else DEFAULT_CONFIGS
    save_path_prefix = output_root or DEFAULT_RES_SAVE_PATH_PREFIX
    if not os.path.exists(save_path_prefix):
        os.makedirs(save_path_prefix)

    missing_datasets = []
    for name in config_names:
        param, path_param = load_param_from_name(name)
        param = apply_overrides(
            param,
            patch_size=patch_size,
            dataset=dataset,
            data_root=data_root,
            split_mode=split_mode,
            train_count_per_class=train_count_per_class,
            sample_size=sample_size,
            seed=seed,
            val_ratio=val_ratio,
            epochs=epochs,
        )
        uniq_name = param.get('uniq_name', name)
        print(datetime.datetime.now())
        print('start to train %s using %s...' % (uniq_name, path_param))
        prediction_output_dir = Path(save_path_prefix) / uniq_name if save_prediction_map else None
        try:
            train_by_param(param, prediction_output_dir=prediction_output_dir)
        except FileNotFoundError as exc:
            missing_datasets.append((uniq_name, str(exc)))
            print(f'skip {uniq_name}: {exc}')
            continue
        print('model eval done of %s...' % uniq_name)
        path = '%s/%s' % (save_path_prefix, uniq_name)
        recorder.to_file(path)

    if missing_datasets:
        print("\nmissing dataset files:")
        for uniq_name, exc in missing_datasets:
            print(f"[{uniq_name}] {exc}")


def build_argparser():
    parser = argparse.ArgumentParser(description="Run SCMT experiments.")
    parser.add_argument(
        "--config",
        action="append",
        default=None,
        help="Single config filename under src/params_use or absolute config path. Repeatable.",
    )
    parser.add_argument(
        "--configs",
        nargs="+",
        default=None,
        help="One or more config filenames under src/params_use or absolute config paths.",
    )
    parser.add_argument(
        "--patch-size",
        type=int,
        default=13,
        help="Override patch size for every selected config.",
    )
    parser.add_argument("--output-root", default=str(Path(__file__).resolve().parents[1] / "result"))
    parser.add_argument("--dataset", default=None, choices=["Botswana", "PaviaU", "KSC", "WHU-Hi-LongKou"])
    parser.add_argument("--data-root", default="/data2/lzj/lab/Mamba_test/dataset")
    parser.add_argument("--split-mode", default="auto", choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"])
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--save-prediction-map", action="store_true")
    return parser


def resolve_cli_config_names(args):
    config_names = []
    if args.config:
        config_names.extend(args.config)
    if args.configs:
        config_names.extend(args.configs)
    if not config_names:
        return DEFAULT_CONFIGS
    return config_names

if __name__ == "__main__":
    args = build_argparser().parse_args()
    run_all(
        config_names=resolve_cli_config_names(args),
        patch_size=args.patch_size,
        output_root=args.output_root,
        dataset=args.dataset,
        data_root=args.data_root,
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=args.seed,
        val_ratio=args.val_ratio,
        epochs=args.epochs,
        save_prediction_map=args.save_prediction_map,
    )
