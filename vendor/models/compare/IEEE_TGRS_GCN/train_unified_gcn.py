from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("TF_FORCE_GPU_ALLOW_GROWTH", "true")

try:
    import tensorflow as _tensorflow
except ImportError as exc:
    raise SystemExit(
        "TensorFlow is required for IEEE_TGRS_GCN. Install it with pip, "
        "for example: python -m pip install tensorflow==2.15.1"
    ) from exc

tf = _tensorflow.compat.v1
tf.disable_eager_execution()

COMPARISON_ROOT = Path(__file__).resolve().parents[1]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import (  # noqa: E402
    DEFAULT_DATA_ROOT,
    DEFAULT_PATCH_SIZE,
    REQUESTED_DATASETS,
    build_unified_split,
    extract_center_spectra,
    limit_split,
    load_dataset,
    normalize_cube,
    save_prediction_outputs,
    set_seed,
)


def convert_to_one_hot(labels: np.ndarray, class_count: int) -> np.ndarray:
    labels = labels.astype(np.int64)
    return np.eye(class_count, dtype=np.float32)[labels]


def compute_metrics(targets: np.ndarray, predictions: np.ndarray, num_classes: int) -> Dict[str, object]:
    matrix = np.zeros((num_classes, num_classes), dtype=np.int64)
    for target, prediction in zip(targets, predictions):
        if 0 <= int(target) < num_classes and 0 <= int(prediction) < num_classes:
            matrix[int(target), int(prediction)] += 1
    total = int(matrix.sum())
    correct = int(np.trace(matrix))
    with np.errstate(divide="ignore", invalid="ignore"):
        per_class = np.divide(
            np.diag(matrix),
            matrix.sum(axis=1),
            out=np.zeros(num_classes, dtype=np.float64),
            where=matrix.sum(axis=1) > 0,
        )
    per_class = np.nan_to_num(per_class, nan=0.0)
    row_marginals = matrix.sum(axis=1)
    col_marginals = matrix.sum(axis=0)
    pe = float((row_marginals * col_marginals).sum()) / float(max(total * total, 1))
    po = float(correct) / float(max(total, 1))
    return {
        "oa": float(100.0 * correct / max(total, 1)),
        "aa": float(100.0 * per_class.mean()),
        "kappa": float(100.0 * (po - pe) / max(1.0 - pe, 1e-12)),
        "confusion_matrix": matrix.tolist(),
        "per_class_accuracy": (100.0 * per_class).tolist(),
        "sample_count": total,
    }


def knn_laplacian(features: np.ndarray, k: int, sigma: float = 1.0) -> np.ndarray:
    n_samples = int(features.shape[0])
    if n_samples <= 1:
        return np.eye(n_samples, dtype=np.float32)
    k = max(1, min(int(k), n_samples - 1))
    features = features.astype(np.float32, copy=False)
    squared_norm = np.sum(features * features, axis=1, keepdims=True)
    distances = squared_norm + squared_norm.T - 2.0 * np.matmul(features, features.T)
    np.maximum(distances, 0.0, out=distances)
    neighbor_count = min(k + 1, n_samples)
    neighbor_idx = np.argpartition(distances, kth=neighbor_count - 1, axis=1)[:, :neighbor_count]
    neighbor_dist = np.take_along_axis(distances, neighbor_idx, axis=1)
    sigma = max(sigma, 1e-6)
    weights = np.exp(-neighbor_dist / (2.0 * sigma))
    adjacency = np.zeros((n_samples, n_samples), dtype=np.float32)
    row_idx = np.arange(n_samples)[:, None]
    adjacency[row_idx, neighbor_idx] = weights.astype(np.float32)
    adjacency = np.maximum(adjacency, adjacency.T)
    np.fill_diagonal(adjacency, 0.0)
    degree = np.sum(adjacency, axis=1)
    degree_inv_sqrt = np.divide(
        1.0,
        np.sqrt(degree),
        out=np.zeros_like(degree, dtype=np.float32),
        where=degree > 0,
    )
    normalized = degree_inv_sqrt[:, None] * adjacency * degree_inv_sqrt[None, :]
    normalized += np.eye(n_samples, dtype=np.float32)
    return normalized.astype(np.float32)


def preprocess_features(
    train_x: np.ndarray,
    val_x: np.ndarray,
    test_x: np.ndarray,
    pca_components: int,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    train_x, val_x, test_x, _extra_x, input_dim = preprocess_feature_sets(
        train_x,
        val_x,
        test_x,
        None,
        pca_components,
        seed,
    )
    return train_x, val_x, test_x, input_dim


def preprocess_feature_sets(
    train_x: np.ndarray,
    val_x: np.ndarray,
    test_x: np.ndarray,
    extra_x: Optional[np.ndarray],
    pca_components: int,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Optional[np.ndarray], int]:
    scaler = StandardScaler()
    train_x = scaler.fit_transform(train_x)
    val_x = scaler.transform(val_x) if val_x.size else val_x
    test_x = scaler.transform(test_x)
    extra_x = scaler.transform(extra_x) if extra_x is not None and extra_x.size else extra_x

    input_dim = int(train_x.shape[1])
    max_components = min(input_dim, max(1, train_x.shape[0] - 1))
    if pca_components > 0 and pca_components < input_dim and max_components >= 1:
        component_count = min(int(pca_components), max_components)
        pca = PCA(n_components=component_count, whiten=True, random_state=seed)
        train_x = pca.fit_transform(train_x)
        val_x = pca.transform(val_x) if val_x.size else val_x
        test_x = pca.transform(test_x)
        extra_x = pca.transform(extra_x) if extra_x is not None and extra_x.size else extra_x
        input_dim = int(component_count)

    return (
        np.ascontiguousarray(train_x, dtype=np.float32),
        np.ascontiguousarray(val_x, dtype=np.float32),
        np.ascontiguousarray(test_x, dtype=np.float32),
        None if extra_x is None else np.ascontiguousarray(extra_x, dtype=np.float32),
        input_dim,
    )


def create_placeholders(input_dim: int, class_count: int):
    is_training = tf.placeholder_with_default(True, shape=(), name="is_training")
    x_in = tf.placeholder(tf.float32, [None, input_dim], name="x_in")
    y_in = tf.placeholder(tf.float32, [None, class_count], name="y_in")
    lap = tf.placeholder(tf.float32, [None, None], name="lap")
    return x_in, y_in, lap, is_training


def initialize_parameters(input_dim: int, hidden_dim: int, class_count: int):
    initializer = tf.glorot_uniform_initializer(seed=1)
    return {
        "x_w1": tf.get_variable("x_w1", [input_dim, hidden_dim], initializer=initializer),
        "x_b1": tf.get_variable("x_b1", [hidden_dim], initializer=tf.zeros_initializer()),
        "x_w2": tf.get_variable("x_w2", [hidden_dim, class_count], initializer=initializer),
        "x_b2": tf.get_variable("x_b2", [class_count], initializer=tf.zeros_initializer()),
    }


def gcn_layer(x_in, lap, weights):
    return tf.matmul(lap, tf.matmul(x_in, weights))


def batch_norm(inputs, is_training, momentum: float):
    return tf.layers.batch_normalization(inputs, momentum=momentum, training=is_training)


def build_network(x_in, lap, is_training, parameters, momentum: float, dropout: float):
    with tf.name_scope("x_layer_1"):
        x_z1_bn = batch_norm(x_in, is_training, momentum)
        x_z1 = gcn_layer(x_z1_bn, lap, parameters["x_w1"]) + parameters["x_b1"]
        x_z1_bn = batch_norm(x_z1, is_training, momentum)
        x_a1 = tf.nn.relu(x_z1_bn)
        x_a1 = tf.layers.dropout(x_a1, rate=dropout, training=is_training)

    with tf.name_scope("x_layer_2"):
        x_z2_bn = batch_norm(x_a1, is_training, momentum)
        logits = gcn_layer(x_z2_bn, lap, parameters["x_w2"]) + parameters["x_b2"]

    l2_loss = tf.nn.l2_loss(parameters["x_w1"]) + tf.nn.l2_loss(parameters["x_w2"])
    return logits, l2_loss


def make_minibatches(sample_count: int, batch_size: int, shuffle: bool, rng: np.random.Generator) -> List[np.ndarray]:
    indices = np.arange(sample_count)
    if shuffle:
        rng.shuffle(indices)
    return [indices[start : start + batch_size] for start in range(0, sample_count, batch_size)]


def random_mini_batches_gcn(
    features: np.ndarray,
    labels: np.ndarray,
    laplacian: np.ndarray,
    batch_size: int,
    seed: int,
) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    sample_count = features.shape[0]
    np.random.seed(seed)
    permutation = list(np.random.permutation(sample_count))
    shuffled_x = features[permutation, :]
    shuffled_y = labels[permutation, :].reshape((sample_count, labels.shape[1]))
    shuffled_l = laplacian[permutation, :][:, permutation]

    minibatches: List[Tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    complete_minibatches = int(np.floor(sample_count / batch_size))
    for batch_id in range(complete_minibatches):
        start = batch_id * batch_size
        end = start + batch_size
        minibatches.append((shuffled_x[start:end, :], shuffled_y[start:end, :], shuffled_l[start:end, start:end]))
    minibatches.append((features, labels, laplacian))
    return minibatches


def evaluate_session(
    sess,
    tensors,
    features: np.ndarray,
    labels: np.ndarray,
    batch_size: int,
    knn_k: int,
    sigma: float,
    class_count: int,
) -> Dict[str, object]:
    logits_t, loss_t, x_in, y_in, lap_t, is_training = tensors
    y_onehot = convert_to_one_hot(labels, class_count)
    predictions: List[np.ndarray] = []
    losses: List[float] = []
    rng = np.random.default_rng(0)
    if batch_size <= 0:
        batch_size = labels.shape[0]
    for batch_idx in make_minibatches(labels.shape[0], batch_size, shuffle=False, rng=rng):
        batch_x = features[batch_idx]
        batch_y = y_onehot[batch_idx]
        batch_l = knn_laplacian(batch_x, knn_k, sigma)
        logits_np, loss_np = sess.run(
            [logits_t, loss_t],
            feed_dict={x_in: batch_x, y_in: batch_y, lap_t: batch_l, is_training: False},
        )
        predictions.append(np.argmax(logits_np, axis=1))
        losses.append(float(loss_np) * int(batch_idx.shape[0]))
    pred = np.concatenate(predictions, axis=0) if predictions else np.empty((0,), dtype=np.int64)
    metrics = compute_metrics(labels, pred, class_count)
    metrics["loss"] = float(sum(losses) / max(labels.shape[0], 1))
    return metrics


def predict_session(
    sess,
    tensors,
    features: np.ndarray,
    batch_size: int,
    knn_k: int,
    sigma: float,
    class_count: int,
) -> np.ndarray:
    logits_t, _loss_t, x_in, y_in, lap_t, is_training = tensors
    dummy_labels = np.zeros((features.shape[0],), dtype=np.int64)
    dummy_onehot = convert_to_one_hot(dummy_labels, class_count)
    predictions: List[np.ndarray] = []
    rng = np.random.default_rng(0)
    if batch_size <= 0:
        batch_size = features.shape[0]
    for batch_idx in make_minibatches(features.shape[0], batch_size, shuffle=False, rng=rng):
        batch_x = features[batch_idx]
        batch_l = knn_laplacian(batch_x, knn_k, sigma)
        logits_np = sess.run(
            logits_t,
            feed_dict={x_in: batch_x, y_in: dummy_onehot[batch_idx], lap_t: batch_l, is_training: False},
        )
        predictions.append(np.argmax(logits_np, axis=1))
    if not predictions:
        return np.empty((0,), dtype=np.int64)
    return np.concatenate(predictions, axis=0).astype(np.int64, copy=False)


def train_one_run(args, run_seed: int, run_dir: Path) -> Dict[str, object]:
    set_seed(run_seed)
    cube, gt = load_dataset(args.dataset, args.data_root)
    cube = normalize_cube(cube)
    split = build_unified_split(
        gt,
        args.dataset,
        data_root=args.data_root,
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=run_seed,
        val_ratio=args.val_ratio,
        use_train_as_val=not args.no_train_as_val,
    )
    split = limit_split(split, args.max_train_samples, args.max_val_samples, args.max_test_samples, seed=run_seed)
    val_coords = split.val_coords if split.val_coords.size else split.train_coords
    val_labels = split.val_labels if split.val_labels.size else split.train_labels

    train_x = extract_center_spectra(cube, split.train_coords)
    val_x = extract_center_spectra(cube, val_coords)
    test_x = extract_center_spectra(cube, split.test_coords)
    all_coords = np.argwhere(gt > 0).astype(np.int64)
    all_labels = gt[all_coords[:, 0], all_coords[:, 1]].astype(np.int64) - 1
    all_x = extract_center_spectra(cube, all_coords)
    train_x, val_x, test_x, all_x, input_dim = preprocess_feature_sets(train_x, val_x, test_x, all_x, args.pca_components, run_seed)

    class_count = int(gt.max())
    y_train = convert_to_one_hot(split.train_labels, class_count)
    train_l = knn_laplacian(train_x, args.knn_k, args.heat_kernel_sigma)
    run_dir.mkdir(parents=True, exist_ok=True)
    tf.reset_default_graph()
    tf.set_random_seed(1)

    x_in, y_in, lap_t, is_training = create_placeholders(input_dim, class_count)
    parameters = initialize_parameters(input_dim, args.hidden_dim, class_count)
    logits_t, l2_loss = build_network(x_in, lap_t, is_training, parameters, args.batch_norm_momentum, args.dropout)
    cost_t = tf.reduce_mean(tf.nn.softmax_cross_entropy_with_logits_v2(logits=logits_t, labels=y_in))
    cost_t = cost_t + args.weight_decay * l2_loss
    global_step = tf.Variable(0, trainable=False, name="global_step")
    lr_decay_steps = args.lr_decay_steps
    if lr_decay_steps <= 0:
        lr_decay_steps = max(1, int(50 * train_x.shape[0] / max(args.batch_size, 1)))
    learning_rate = tf.train.exponential_decay(
        args.learning_rate,
        global_step,
        lr_decay_steps,
        args.lr_gamma,
        staircase=True,
    )
    update_ops = tf.get_collection(tf.GraphKeys.UPDATE_OPS)
    with tf.control_dependencies(update_ops):
        optimizer = tf.train.AdamOptimizer(learning_rate=learning_rate).minimize(cost_t, global_step=global_step)
    saver = tf.train.Saver(max_to_keep=1)
    tensors = (logits_t, cost_t, x_in, y_in, lap_t, is_training)

    config = tf.ConfigProto()
    config.gpu_options.allow_growth = True
    config.intra_op_parallelism_threads = int(args.intra_op_threads)
    config.inter_op_parallelism_threads = int(args.inter_op_threads)
    if args.device == "cpu":
        config.device_count["GPU"] = 0

    best_val_oa = -1.0
    best_epoch = args.epochs
    history: List[Dict[str, float]] = []
    start_time = time.time()
    minibatch_seed = 1
    tf_gpus = _tensorflow.config.list_physical_devices("GPU")
    print(
        f"model=IEEE_TGRS_GCN_TF dataset={args.dataset} split={split.metadata.get('split_mode')} "
        f"seed={run_seed} train={len(split.train_labels)} val={len(val_labels)} "
        f"test={len(split.test_labels)} input_dim={input_dim} classes={class_count} "
        f"batch={args.batch_size} eval_batch={args.eval_batch_size} k={args.knn_k} "
        f"tf_gpus={tf_gpus}"
    )

    with tf.Session(config=config) as sess:
        sess.run(tf.global_variables_initializer())
        for epoch in range(args.epochs + 1):
            epoch_loss = 0.0
            epoch_acc = 0.0
            minibatch_seed += 1
            minibatches = random_mini_batches_gcn(train_x, y_train, train_l, args.batch_size, minibatch_seed)
            for batch_x, batch_y, batch_l in minibatches:
                _, loss_np, logits_np = sess.run(
                    [optimizer, cost_t, logits_t],
                    feed_dict={x_in: batch_x, y_in: batch_y, lap_t: batch_l, is_training: True},
                )
                batch_labels = np.argmax(batch_y, axis=1)
                epoch_loss += float(loss_np)
                epoch_acc += float(np.mean(np.argmax(logits_np, axis=1) == batch_labels))

            if epoch % args.eval_interval == 0 or epoch == args.epochs:
                val_metrics = evaluate_session(
                    sess,
                    tensors,
                    val_x,
                    val_labels,
                    args.eval_batch_size,
                    args.knn_k,
                    args.heat_kernel_sigma,
                    class_count,
                )
                train_oa = 100.0 * epoch_acc / max(len(minibatches), 1)
                history.append(
                    {
                        "epoch": int(epoch),
                        "train_loss": float(epoch_loss / max(len(minibatches), 1)),
                        "train_oa": float(train_oa),
                        "val_loss": float(val_metrics["loss"]),
                        "val_oa": float(val_metrics["oa"]),
                        "learning_rate": float(sess.run(learning_rate)),
                    }
                )
                print(
                    f"epoch={epoch:03d} train_oa={train_oa:.2f} "
                    f"val_oa={val_metrics['oa']:.2f} val_loss={val_metrics['loss']:.4f}"
                )
                if float(val_metrics["oa"]) >= best_val_oa:
                    best_val_oa = float(val_metrics["oa"])
                    best_epoch = int(epoch)

        saver.save(sess, str(run_dir / "model.ckpt"))
        test_metrics = evaluate_session(
            sess,
            tensors,
            test_x,
            split.test_labels,
            args.eval_batch_size,
            args.knn_k,
            args.heat_kernel_sigma,
            class_count,
        )
        prediction_paths = {}
        if args.save_prediction_map:
            all_predictions = predict_session(
                sess,
                tensors,
                all_x,
                args.eval_batch_size,
                args.knn_k,
                args.heat_kernel_sigma,
                class_count,
            )
            prediction_paths = save_prediction_outputs(
                output_dir=run_dir,
                dataset=args.dataset,
                model="IEEE_TGRS_GCN",
                gt=gt,
                predictions=all_predictions,
                coords=all_coords,
                num_classes=class_count,
                metadata={
                    "seed": int(run_seed),
                    "split_mode": split.metadata.get("split_mode"),
                    "source": "IEEE_TGRS_GCN TensorFlow all labeled-pixel inference",
                },
            )

    elapsed = time.time() - start_time
    run_summary = {
        "seed": int(run_seed),
        "best_epoch": int(best_epoch),
        "best_val_oa": float(best_val_oa),
        "train_seconds": float(elapsed),
        "test_metrics": test_metrics,
        "split_metadata": split.metadata,
        "train_samples": int(len(split.train_labels)),
        "val_samples": int(len(val_labels)),
        "test_samples": int(len(split.test_labels)),
        "all_labeled_samples": int(len(all_labels)),
        "input_dim": int(input_dim),
        "history": history,
        "paths": {
            "checkpoint": str(run_dir / "model.ckpt"),
            "prediction_labels": str(prediction_paths["labels"]) if prediction_paths else "",
            "prediction_metadata": str(prediction_paths["metadata"]) if prediction_paths else "",
            "prediction_color": str(prediction_paths["color"]) if prediction_paths else "",
        },
    }
    with open(run_dir / "metrics.json", "w", encoding="utf-8") as handle:
        json.dump(test_metrics, handle, indent=2, ensure_ascii=False)
    with open(run_dir / "run_summary.json", "w", encoding="utf-8") as handle:
        json.dump(run_summary, handle, indent=2, ensure_ascii=False)
    print(
        f"test OA={test_metrics['oa']:.2f} AA={test_metrics['aa']:.2f} "
        f"Kappa={test_metrics['kappa']:.2f} saved={run_dir}"
    )
    return run_summary


def aggregate_runs(run_summaries: List[Dict[str, object]]) -> Dict[str, object]:
    aggregate: Dict[str, object] = {}
    for key in ("oa", "aa", "kappa"):
        values = np.asarray([float(run["test_metrics"][key]) for run in run_summaries], dtype=np.float64)
        aggregate[key] = float(values.mean())
        aggregate[f"{key}_std"] = float(values.std())
    if run_summaries:
        best_index = int(np.argmax([float(run["test_metrics"]["oa"]) for run in run_summaries]))
        aggregate["best_epoch"] = int(run_summaries[best_index]["best_epoch"])
        aggregate["sample_count"] = int(run_summaries[0]["test_metrics"]["sample_count"])
    return aggregate


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train TensorFlow IEEE_TGRS_GCN with the unified HSI split protocol.")
    parser.add_argument("--dataset", default="PaviaU", choices=REQUESTED_DATASETS)
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--split-mode", default="auto", choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"])
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--no-train-as-val", action="store_true")
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--patch-size", type=int, default=DEFAULT_PATCH_SIZE, help="accepted for protocol consistency; GCN uses center spectra")
    parser.add_argument("--pca-components", type=int, default=0)
    parser.add_argument("--hidden-dim", type=int, default=128)
    parser.add_argument("--dropout", type=float, default=0.0)
    parser.add_argument("--batch-norm-momentum", type=float, default=0.9)
    parser.add_argument("--knn-k", type=int, default=10)
    parser.add_argument("--heat-kernel-sigma", type=float, default=1.0)
    parser.add_argument("--epochs", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--eval-batch-size", type=int, default=0, help="0 uses the full eval graph, matching the original miniGCN script")
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-3)
    parser.add_argument("--lr-decay-steps", type=int, default=0, help="0 uses original 50 * train_size / minibatch_size")
    parser.add_argument("--lr-gamma", type=float, default=0.5)
    parser.add_argument("--eval-interval", type=int, default=50)
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    parser.add_argument("--intra-op-threads", type=int, default=max(1, int(os.environ.get("OMP_NUM_THREADS", "8"))))
    parser.add_argument("--inter-op-threads", type=int, default=2)
    parser.add_argument("--output-root", default="result")
    parser.add_argument("--max-train-samples", type=int, default=0)
    parser.add_argument("--max-val-samples", type=int, default=0)
    parser.add_argument("--max-test-samples", type=int, default=0)
    parser.add_argument("--save-prediction-map", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    output_root = Path(args.output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    with open(output_root / "config.json", "w", encoding="utf-8") as handle:
        json.dump(vars(args), handle, indent=2, ensure_ascii=False)

    run_summaries: List[Dict[str, object]] = []
    for run_index in range(args.runs):
        run_seed = int(args.seed + run_index)
        run_dir = output_root / f"run_{run_index:02d}_seed_{run_seed}"
        run_summaries.append(train_one_run(args, run_seed, run_dir))

    summary = {
        "model": "IEEE_TGRS_GCN",
        "framework": "TensorFlow compat.v1 graph mode",
        "dataset": args.dataset,
        "data_root": args.data_root,
        "patch_size": int(args.patch_size),
        "runs": run_summaries,
        "test_metrics": aggregate_runs(run_summaries),
    }
    with open(output_root / "summary.json", "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=False)
    with open(output_root / "metrics.json", "w", encoding="utf-8") as handle:
        json.dump(summary["test_metrics"], handle, indent=2, ensure_ascii=False)
    metrics = summary["test_metrics"]
    print(
        f"aggregate OA={metrics['oa']:.2f} AA={metrics['aa']:.2f} "
        f"Kappa={metrics['kappa']:.2f} output={output_root}"
    )


if __name__ == "__main__":
    main()
