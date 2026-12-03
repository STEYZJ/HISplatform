# -*- coding: utf-8 -*-
"""
DEEP LEARNING FOR HYPERSPECTRAL DATA.

This script allows the user to run several deep models (and SVM baselines)
against various hyperspectral datasets. It is designed to quickly benchmark
state-of-the-art CNNs on various public hyperspectral datasets.

This code is released under the GPLv3 license for non-commercial and research
purposes only.
For commercial use, please contact the authors.
"""
# Python 2/3 compatiblity
from __future__ import print_function
from __future__ import division
import matplotlib.pyplot as plt
# Torch
import torch
import torch.utils.data as data
# from torchsummary import summary
try:
    from torchinfo import summary
except ImportError:
    def summary(*args, **kwargs):
        print("torchinfo is not installed; skip model summary.")
# Numpy, scipy, scikit-image, spectral
import numpy as np
import sklearn.svm
import sklearn.model_selection
from mpl_toolkits.mplot3d import Axes3D  # Import 3D plotting
from skimage import io

# Visualization
import seaborn as sns
try:
    import visdom
except ImportError:
    visdom = None
from sklearn.manifold import TSNE
import os
import sys
COMPARISON_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if COMPARISON_ROOT not in sys.path:
    sys.path.insert(0, COMPARISON_ROOT)

from common_hsi import build_unified_split, save_prediction_outputs, split_to_masks
from utils import (
    metrics,
    convert_to_color_,
    convert_from_color_,
    display_dataset,
    display_predictions,
    explore_spectrums,
    plot_spectrums,
    sample_gt,
    build_dataset,
    show_results,
    compute_imf_weights,
    get_device,
    tsne,
    NullVisualizer,
)
from datasets import get_dataset, HyperX, open_file, DATASETS_CONFIG
from models import get_model, train, test, val, save_model
from wd_sampling import build_wdssmamba_masks

import argparse
try:
    from ptflops import get_model_complexity_info
except ImportError:
    get_model_complexity_info = None
dataset_names = [
    v["name"] if "name" in v.keys() else k for k, v in DATASETS_CONFIG.items()
]

# Argument parser for CLI interaction
parser = argparse.ArgumentParser(
    description="Run deep learning experiments on" " various hyperspectral datasets"
)
parser.add_argument(
    "--dataset", type=str, default=None, choices=dataset_names, help="Dataset to use."
)
parser.add_argument(
    "--model",
    type=str,
    default=None,
    help="Model to train. Available:\n"
         "SVM (linear), "
         "SVM_grid (grid search on linear, poly and RBF kernels), "
         "baseline (fully connected NN), "
         "hu (1D CNN), "
         "hamida (3D CNN + 1D classifier), "
         "lee (3D FCN), "
         "chen (3D CNN), "
         "li (3D CNN), "
         "he (3D CNN), "
         "luo (3D CNN), "
         "sharma (2D CNN), "
         "boulch (1D semi-supervised CNN), "
         "liu (3D semi-supervised CNN), "
         "mou (1D RNN)",
)
parser.add_argument(
    "--folder",
    type=str,
    help="Folder where to store the "
         "datasets (defaults to the current working directory).",
    default="/data2/lzj/lab/Mamba_test/dataset",
)
parser.add_argument(
    "--cuda",
    type=int,
    default=-1,
    help="Specify CUDA device (defaults to -1, which learns on CPU)",
)
parser.add_argument("--runs", type=int, default=1, help="Number of runs (default: 1)")
parser.add_argument("--seed", type=int, default=0, help="Base random seed for split generation")
parser.add_argument(
    "--restore",
    type=str,
    default=None,
    help="Weights to use for initialization, e.g. a checkpoint",
)
parser.add_argument(
    "--output_root",
    type=str,
    default="./result",
    help="Root folder for checkpoints and command logs.",
)

# Dataset options
group_dataset = parser.add_argument_group("Dataset")
group_dataset.add_argument(
    "--training_sample",
    type=float,
    default=0.1,
    help="Percentage of samples to use for training (default: 10%%)",
)
group_dataset.add_argument(
    "--sampling_mode",
    type=str,
    help="Sampling mode" " (random sampling or disjoint, default: random)",
    default="random",
)
group_dataset.add_argument(
    "--sampling_protocol",
    type=str,
    default="mainline",
    choices=["original", "wdssmamba", "mainline"],
    help="Sampling protocol to use. 'mainline' follows the Mamba_test comparison split.",
)
group_dataset.add_argument(
    "--split_mode",
    type=str,
    default="auto",
    choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol"],
    help="Mainline split mode used when --sampling_protocol=mainline.",
)
group_dataset.add_argument(
    "--train_count_per_class",
    type=int,
    default=None,
    help="Per-class train count for mainline stratified_fixed_count; default follows Mamba_test core profile.",
)
group_dataset.add_argument(
    "--sample_size",
    type=int,
    default=None,
    help="TrainXX/TestXX sample size for mainline predefined splits.",
)
group_dataset.add_argument(
    "--val_ratio",
    type=float,
    default=0.0,
    help="Validation ratio used by mainline stratified_fixed_count splits.",
)
group_dataset.add_argument(
    "--wd_data_root",
    type=str,
    default=None,
    help="Optional root that contains WD-SSMamba split assets.",
)
group_dataset.add_argument(
    "--wd_houston_split_root",
    type=str,
    default=None,
    help="Optional Houston official split root for WD-SSMamba sampling.",
)
group_dataset.add_argument(
    "--train_set",
    type=str,
    default=None,
    help="Path to the train ground truth (optional, this "
         "supersedes the --sampling_mode option)",
)
group_dataset.add_argument(
    "--test_set",
    type=str,
    default=None,
    help="Path to the test set (optional, by default "
         "the test_set is the entire ground truth minus the training)",
)
# Training options
group_train = parser.add_argument_group("Training")
group_train.add_argument(
    "--epoch",
    type=int,
    help="Training epochs (optional, if" " absent will be set by the model)",
)
group_train.add_argument(
    "--patch_size",
    type=int,
    default=13,
    help="Size of the spatial neighbourhood (optional, if "
         "absent will be set by the model)",
)
group_train.add_argument(
    "--lr", type=float, help="Learning rate, set by the model if not specified."
)
group_train.add_argument(
    "--class_balancing",
    action="store_true",
    help="Inverse median frequency class balancing (default = False)",
)
group_train.add_argument(
    "--batch_size",
    type=int,
    help="Batch size (optional, if absent will be set by the model",
)
group_train.add_argument(
    "--test_stride",
    type=int,
    default=1,
    help="Sliding window step stride during inference (default = 1)",
)
group_train.add_argument(
    "--skip_full_inference",
    action="store_true",
    help="Skip dense full-image inference after training; useful for smoke/pilot runs.",
)
group_train.add_argument("--save-prediction-map", action="store_true")
# Data augmentation parameters
group_da = parser.add_argument_group("Data augmentation")
group_da.add_argument(
    "--flip_augmentation", action="store_true", help="Random flips (if patch_size > 1)"
)
group_da.add_argument(
    "--radiation_augmentation",
    action="store_true",
    help="Random radiation noise (illumination)",
)
group_da.add_argument(
    "--mixture_augmentation", action="store_true", help="Random mixes between spectra"
)

parser.add_argument(
    "--with_exploration", action="store_true", help="See data exploration visualization"
)
parser.add_argument(
    "--visdom",
    action="store_true",
    help="Enable Visdom logging and visualizations.",
)
parser.add_argument(
    "--visdom_env",
    type=str,
    default=None,
    help="Optional Visdom environment name.",
)
parser.add_argument(
    "--download",
    type=str,
    default=None,
    nargs="+",
    choices=dataset_names,
    help="Download the specified datasets and quits.",
)

args = parser.parse_args()
os.environ["MIM_OUTPUT_ROOT"] = args.output_root

CUDA_DEVICE = get_device(args.cuda)

# % of training samples
SAMPLE_PERCENTAGE = args.training_sample
# Data augmentation ?
FLIP_AUGMENTATION = args.flip_augmentation
RADIATION_AUGMENTATION = args.radiation_augmentation
MIXTURE_AUGMENTATION = args.mixture_augmentation
# Dataset name
DATASET = args.dataset
# Model name
MODEL = args.model
# Number of runs (for cross-validation)
N_RUNS = args.runs
# Spatial context size (number of neighbours in each spatial direction)
PATCH_SIZE = args.patch_size
# Add some visualization of the spectra ?
DATAVIZ = args.with_exploration
# Target folder to store/download/load the datasets
FOLDER = args.folder
# Number of epochs to run
EPOCH = args.epoch
# Sampling mode, e.g random sampling
SAMPLING_MODE = args.sampling_mode
SAMPLING_PROTOCOL = args.sampling_protocol
# Pre-computed weights to restore
CHECKPOINT = args.restore
# Learning rate for the SGD
LEARNING_RATE = args.lr
# Automated class balancing
CLASS_BALANCING = args.class_balancing
# Training ground truth file
TRAIN_GT = args.train_set
# Testing ground truth file
TEST_GT = args.test_set
TEST_STRIDE = args.test_stride

if args.download is not None and len(args.download) > 0:
    for dataset in args.download:
        get_dataset(dataset, target_folder=FOLDER)
    quit()

if args.visdom and visdom is not None:
    viz = visdom.Visdom(
        env=args.visdom_env or (DATASET + " " + MODEL),
        use_incoming_socket=False,
        raise_exceptions=False,
    )
    if not viz.check_connection():
        print("Visdom is not connected. Continuing with visualizations disabled.")
        viz = NullVisualizer()
else:
    if args.visdom and visdom is None:
        print("visdom is not installed. Continuing with visualizations disabled.")
    viz = NullVisualizer()

hyperparams = vars(args)
# Load the dataset
img, gt, LABEL_VALUES, IGNORED_LABELS, RGB_BANDS, palette = get_dataset(DATASET, FOLDER)
# Number of classes
N_CLASSES = len(LABEL_VALUES)
# Number of bands (last dimension of the image tensor)
N_BANDS = img.shape[-1]

# Parameters for the SVM grid search
SVM_GRID_PARAMS = [
    {"kernel": ["rbf"], "gamma": [1e-1, 1e-2, 1e-3], "C": [1, 10, 100, 1000]},
    {"kernel": ["linear"], "C": [0.1, 1, 10, 100, 1000]},
    {"kernel": ["poly"], "degree": [3], "gamma": [1e-1, 1e-2, 1e-3]},
]

if palette is None:
    # Generate color palette
    palette = {0: (0, 0, 0)}
    for k, color in enumerate(sns.color_palette("hls", len(LABEL_VALUES) - 1)):
        palette[k + 1] = tuple(np.asarray(255 * np.array(color), dtype="uint8"))
invert_palette = {v: k for k, v in palette.items()}


def convert_to_color(x):
    return convert_to_color_(x, palette=palette)


def convert_from_color(x):
    return convert_from_color_(x, palette=invert_palette)


def predict_coordinate_labels(net, image, coords, run_hyperparams, num_classes):
    """Predict one-based class labels for selected image coordinates only."""
    coord_arr = np.asarray(coords, dtype=np.int64)
    if coord_arr.size == 0:
        return np.asarray([], dtype=np.int64)

    net.eval()
    patch_size = int(run_hyperparams["patch_size"])
    batch_size = int(run_hyperparams["batch_size"])
    device = run_hyperparams["device"]
    pad = patch_size // 2
    if patch_size > 1:
        padded = np.pad(image, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")
    else:
        padded = image

    predictions = []
    with torch.no_grad():
        for start in range(0, len(coord_arr), batch_size):
            chunk = coord_arr[start:start + batch_size]
            actual = len(chunk)
            if actual < batch_size:
                pad_rows = np.repeat(chunk[-1][None, :], batch_size - actual, axis=0)
                chunk_for_model = np.concatenate([chunk, pad_rows], axis=0)
            else:
                chunk_for_model = chunk

            if patch_size == 1:
                batch_np = np.asarray([image[x, y] for x, y in chunk_for_model], dtype=np.float32)
                batch_tensor = torch.from_numpy(batch_np)
            else:
                patches = [
                    padded[x:x + patch_size, y:y + patch_size]
                    for x, y in chunk_for_model
                ]
                batch_np = np.asarray(patches, dtype=np.float32).transpose(0, 3, 1, 2)
                batch_tensor = torch.from_numpy(batch_np).unsqueeze(1)

            output = net(batch_tensor.to(device))
            if isinstance(output, tuple):
                output = output[0]
            logits = output.detach().cpu().numpy()
            if logits.shape[1] >= num_classes + 1:
                pred = np.argmax(logits[:, 1:num_classes + 1], axis=1) + 1
            else:
                pred = np.argmax(logits[:, :num_classes], axis=1) + 1
            predictions.extend(pred[:actual].astype(np.int64))

    return np.asarray(predictions, dtype=np.int64)


# Instantiate the experiment based on predefined networks
hyperparams.update(
    {
        "n_classes": N_CLASSES,
        "n_bands": N_BANDS,
        "ignored_labels": IGNORED_LABELS,
        "device": CUDA_DEVICE,
    }
)
hyperparams = dict((k, v) for k, v in hyperparams.items() if v is not None)

# Show the image and the ground truth
display_dataset(img, gt, RGB_BANDS, LABEL_VALUES, palette, viz)
color_gt = convert_to_color(gt)

if DATAVIZ:
    # Data exploration : compute and show the mean spectrums
    mean_spectrums = explore_spectrums(
        img, gt, LABEL_VALUES, viz, ignored_labels=IGNORED_LABELS
    )
    plot_spectrums(mean_spectrums, viz, title="Mean spectrum/class")

results = []
# run the experiment several times
for run in range(N_RUNS):
    run_seed = int(args.seed) + int(run)
    np.random.seed(run_seed)
    torch.manual_seed(run_seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(run_seed)
    val_gt = None
    if TRAIN_GT is not None and TEST_GT is not None:
        train_gt = open_file(TRAIN_GT)['TR']
        test_gt = open_file(TEST_GT)['TE']
    elif TRAIN_GT is not None:
        train_gt = open_file(TRAIN_GT)
        test_gt = np.copy(gt)
        w, h = test_gt.shape
        test_gt[(train_gt > 0)[:w, :h]] = 0
    elif TEST_GT is not None:
        test_gt = open_file(TEST_GT)
    else:
        if SAMPLING_PROTOCOL == "mainline":
            split = build_unified_split(
                gt,
                DATASET,
                data_root=FOLDER,
                split_mode=args.split_mode,
                train_count_per_class=args.train_count_per_class,
                sample_size=args.sample_size,
                seed=run_seed,
                val_ratio=float(args.val_ratio),
                use_train_as_val=True,
            )
            train_gt, val_gt, test_gt = split_to_masks(split, gt.shape, one_based_labels=True)
            print("mainline split:", split.metadata)
        elif SAMPLING_PROTOCOL == "wdssmamba":
            train_gt, val_gt, test_gt = build_wdssmamba_masks(
                gt,
                DATASET,
                seed=run_seed,
                data_root=args.wd_data_root or FOLDER,
                houston_split_root=args.wd_houston_split_root,
            )
        else:
            # Sample random training spectra
            train_gt, test_gt = sample_gt(gt, train_size=SAMPLE_PERCENTAGE, mode=SAMPLING_MODE)
    print(
        "{} samples selected (over {})".format(
            np.count_nonzero(train_gt), np.count_nonzero(gt)
        )
    )
    print(
        "Running an experiment with the {} model".format(MODEL),
        "run {}/{}".format(run + 1, N_RUNS),
    )

    display_predictions(convert_to_color(train_gt), viz, caption="Train ground truth")
    if val_gt is not None:
        display_predictions(convert_to_color(val_gt), viz, caption="Validation ground truth")
    display_predictions(convert_to_color(test_gt), viz, caption="Test ground truth")

    if MODEL == "SVM_grid":
        print("Running a grid search SVM")
        # Grid search SVM (linear and RBF)
        X_train, y_train = build_dataset(img, train_gt, ignored_labels=IGNORED_LABELS)
        class_weight = "balanced" if CLASS_BALANCING else None
        clf = sklearn.svm.SVC(class_weight=class_weight)
        clf = sklearn.model_selection.GridSearchCV(
            clf, SVM_GRID_PARAMS, verbose=5, n_jobs=4
        )
        clf.fit(X_train, y_train)
        print("SVM best parameters : {}".format(clf.best_params_))
        prediction = clf.predict(img.reshape(-1, N_BANDS))
        save_model(clf, MODEL, DATASET)
        prediction = prediction.reshape(img.shape[:2])
    elif MODEL == "SVM":
        X_train, y_train = build_dataset(img, train_gt, ignored_labels=IGNORED_LABELS)
        class_weight = "balanced" if CLASS_BALANCING else None
        clf = sklearn.svm.SVC(class_weight=class_weight)
        clf.fit(X_train, y_train)
        save_model(clf, MODEL, DATASET)
        prediction = clf.predict(img.reshape(-1, N_BANDS))
        prediction = prediction.reshape(img.shape[:2])
    elif MODEL == "SGD":
        X_train, y_train = build_dataset(img, train_gt, ignored_labels=IGNORED_LABELS)
        X_train, y_train = sklearn.utils.shuffle(X_train, y_train)
        scaler = sklearn.preprocessing.StandardScaler()
        X_train = scaler.fit_transform(X_train)
        class_weight = "balanced" if CLASS_BALANCING else None
        clf = sklearn.linear_model.SGDClassifier(
            class_weight=class_weight, learning_rate="optimal", tol=1e-3, average=10
        )
        clf.fit(X_train, y_train)
        save_model(clf, MODEL, DATASET)
        prediction = clf.predict(scaler.transform(img.reshape(-1, N_BANDS)))
        prediction = prediction.reshape(img.shape[:2])
    elif MODEL == "nearest":
        X_train, y_train = build_dataset(img, train_gt, ignored_labels=IGNORED_LABELS)
        X_train, y_train = sklearn.utils.shuffle(X_train, y_train)
        class_weight = "balanced" if CLASS_BALANCING else None
        clf = sklearn.neighbors.KNeighborsClassifier(weights="distance")
        clf = sklearn.model_selection.GridSearchCV(
            clf, {"n_neighbors": [1, 3, 5, 10, 20]}, verbose=5, n_jobs=4
        )
        clf.fit(X_train, y_train)
        clf.fit(X_train, y_train)
        save_model(clf, MODEL, DATASET)
        prediction = clf.predict(img.reshape(-1, N_BANDS))
        prediction = prediction.reshape(img.shape[:2])
    else:
        if CLASS_BALANCING:
            weights = compute_imf_weights(train_gt, N_CLASSES, IGNORED_LABELS)
            hyperparams["weights"] = torch.from_numpy(weights)
        # Neural network
        model, optimizer, loss, hyperparams = get_model(MODEL, **hyperparams)
        # Split train set in train/val
        if val_gt is None:
            train_gt, val_gt = sample_gt(train_gt, 0.95, mode="random")
        elif np.count_nonzero(val_gt) == 0:
            val_gt = np.copy(train_gt)
        # Generate the dataset
        train_dataset = HyperX(img, train_gt, **hyperparams)
        train_loader = data.DataLoader(
            train_dataset,
            batch_size=hyperparams["batch_size"],
            # pin_memory=hyperparams['device'],
            shuffle=True,
            drop_last=len(train_dataset) > hyperparams["batch_size"],
        )
        val_dataset = HyperX(img, val_gt, **hyperparams)
        val_loader = data.DataLoader(
            val_dataset,
            # pin_memory=hyperparams['device'],
            batch_size=hyperparams["batch_size"],
        )

        print(hyperparams)
        print("Network :")
        with torch.no_grad():
            for input, _ in train_loader:
                break
            # summary(model.to(hyperparams["device"]), input.size()[1:])
            summary(model.to(hyperparams["device"]), input.size())
            # We would like to use device=hyperparams['device'] altough we have
            # to wait for torchsummary to be fixed first.

        if CHECKPOINT is not None:
            model.load_state_dict(torch.load(CHECKPOINT))

        try:
            train(
                model,
                optimizer,
                loss,
                train_loader,
                hyperparams["epoch"],
                scheduler=hyperparams["scheduler"],
                device=hyperparams["device"],
                supervision=hyperparams["supervision"],
                val_loader=val_loader,
                display=viz,
            )
        except KeyboardInterrupt:
            # Allow the user to stop the training
            pass

        if args.skip_full_inference and not args.save_prediction_map:
            pilot_acc = val(
                model,
                val_loader,
                device=hyperparams["device"],
                supervision=hyperparams["supervision"],
            )
            os.makedirs(args.output_root, exist_ok=True)
            summary_path = os.path.join(args.output_root, "pilot_summary.txt")
            with open(summary_path, "w", encoding="utf-8") as handle:
                handle.write(f"pilot_val_accuracy={pilot_acc:.6f}\n")
                handle.write("full_image_inference=skipped\n")
            print(f"Pilot validation accuracy: {pilot_acc:.4f}")
            print(f"Pilot summary saved to {summary_path}")
            results.append({"pilot_val_accuracy": pilot_acc})
            continue

        if args.save_prediction_map:
            num_real_classes = int(np.max(gt))
            export_coords = np.argwhere(gt > 0).astype(np.int64)
            export_predictions = predict_coordinate_labels(
                model,
                img,
                export_coords,
                hyperparams,
                num_real_classes,
            )
            prediction1 = np.zeros(gt.shape, dtype=np.int64)
            if export_coords.size:
                test_mask = test_gt[export_coords[:, 0], export_coords[:, 1]] > 0
                test_coords = export_coords[test_mask]
                test_predictions = export_predictions[test_mask]
                prediction1[test_coords[:, 0], test_coords[:, 1]] = test_predictions
            prediction2 = np.copy(prediction1)
        else:
            probabilities = test(model, img, hyperparams)  # (H, W, classes)
            num_cls = int(probabilities.shape[2])

            prediction1 = np.argmax(probabilities, axis=-1)  # (H, W)
            prediction2 = np.argmax(probabilities, axis=-1)

            # plt_test = tsne(probabilities, num_cls)
            # viz.matplot(plt_test)

    run_results1 = metrics(prediction1, test_gt, ignored_labels=hyperparams['ignored_labels'], n_classes=N_CLASSES)
    run_results2 = metrics(prediction2, test_gt, ignored_labels=hyperparams['ignored_labels'], n_classes=N_CLASSES)

    mask1 = np.zeros(gt.shape, dtype='bool')
    mask2 = np.zeros(gt.shape, dtype='bool')
    for l in IGNORED_LABELS:
        mask1[gt == l] = True  # 改这里可以调整结果图 原来是Ture
        mask2[gt == l] = False
    prediction1[mask1] = 0  # 改这里可以调整结果图
    prediction2[mask2] = 0

    color_prediction1 = convert_to_color(prediction1)
    color_prediction2 = convert_to_color(prediction2)
    display_predictions(color_prediction1, viz, gt=color_prediction2, caption="Prediction vs. all test ground")
    # display_predictions(color_prediction, viz, gt=convert_to_color(test_gt), caption="Prediction vs. test ground truth")
    # plt.show()

    results.append(run_results1)
    if args.save_prediction_map:
        paths = save_prediction_outputs(
            output_dir=args.output_root,
            dataset=DATASET,
            model=f"Mamba-in-Mamba_{MODEL}",
            gt=gt,
            predictions=export_predictions,
            coords=export_coords,
            num_classes=int(np.max(gt)),
            metadata={
                "seed": int(run_seed),
                "run_index": int(run),
                "split_mode": args.split_mode,
                "sampling_protocol": SAMPLING_PROTOCOL,
                "oa": float(run_results1.get("Accuracy", 0.0)),
                "kappa": float(run_results1.get("Kappa", 0.0)),
                "source": "Mamba-in-Mamba coordinate inference on GT-labeled pixels",
            },
            predictions_zero_based=False,
        )
        print(f"prediction labels saved to {paths['labels']}")
    show_results(run_results1, viz, label_values=LABEL_VALUES)
    # explore_spectrums(img,gt,LABEL_VALUES,viz,IGNORED_LABELS)

if N_RUNS > 1:
    show_results(results, viz, label_values=LABEL_VALUES, agregated=True)
