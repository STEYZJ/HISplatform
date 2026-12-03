#!/usr/bin/env python
"""Check how the SSFA cross-batch attention reacts to evaluation batch order.

Trains one model on a recorded split seed, then evaluates the same weights on
the same test pixels with different *batch compositions/orders* (the SSFA of
paper Eq. (8) couples samples inside a batch).  This is a diagnostic tool for
understanding the reproduced method; the deliverable always uses class-major
order with batch = 200 to match the paper's training batch.
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import torch
import torch.nn as nn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cspt2 import data as D  # noqa: E402
from cspt2.metrics import evaluate_predictions  # noqa: E402
from cspt2.model import CPTransformer, count_parameters  # noqa: E402
from cspt2.train import TrainConfig, prepare_dataset, set_global_seed  # noqa: E402


def evaluate_order(model, extractor, coords, labels, batch_size, device, num_classes, order=None):
    indices = np.arange(coords.shape[0])
    if order is not None:
        indices = indices[order]
    model.eval()
    predictions = []
    with torch.no_grad():
        for start in range(0, indices.shape[0], batch_size):
            chunk = indices[start:start + batch_size]
            patches = extractor.extract_batch(coords[chunk])
            inputs = torch.from_numpy(patches).to(device)
            logits = model(inputs)
            predictions.append(logits.argmax(dim=1).cpu().numpy())
    predictions = np.concatenate(predictions)
    return evaluate_predictions(predictions, labels[indices] if order is not None else labels, num_classes)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="WHU-Hi-LongKou")
    parser.add_argument("--split-seed", type=int, required=True)
    parser.add_argument("--epochs", type=int, default=300)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--num-workers", type=int, default=6)
    args = parser.parse_args(argv)

    config = TrainConfig(
        dataset=args.dataset,
        epochs=args.epochs,
        batch_size=args.batch_size,
        eval_batch_size=args.batch_size,
        split_seed=args.split_seed,
        split_seed_mode="fixed",
        num_workers=args.num_workers,
    )
    prepared = prepare_dataset(config, args.dataset)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    set_global_seed(config.model_seed)
    model = CPTransformer(
        in_bands=prepared.in_bands,
        num_classes=prepared.num_classes,
        patch_size=config.patch_size,
        dropout=config.dropout,
    ).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=config.lr, weight_decay=config.weight_decay)
    criterion = nn.CrossEntropyLoss()

    best_val, best_state, best_epoch = -1.0, None, 0
    for epoch in range(1, config.epochs + 1):
        model.train()
        for inputs, labels in prepared.train_loader:
            inputs = inputs.to(device, non_blocking=True)
            labels = labels.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(model(inputs), labels)
            loss.backward()
            optimizer.step()
        if prepared.val_loader is not None:
            model.eval()
            preds, tgts = [], []
            with torch.no_grad():
                for inputs, labels in prepared.val_loader:
                    preds.append(model(inputs.to(device)).argmax(1).cpu().numpy())
                    tgts.append(labels.numpy())
            val_oa = evaluate_predictions(np.concatenate(preds), np.concatenate(tgts), prepared.num_classes)["OA"]
            if val_oa > best_val:
                best_val, best_epoch = val_oa, epoch
                best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        if epoch % 100 == 0:
            print(f"  epoch {epoch}: best_val={best_val:.2f}@{best_epoch}", flush=True)

    if best_state is not None:
        model.load_state_dict(best_state)
    coords, labels = prepared.split.test_coords, prepared.split.test_labels
    print(f"model params={count_parameters(model)} best_val={best_val:.2f}@{best_epoch} "
          f"test={coords.shape[0]} classes={prepared.num_classes}", flush=True)

    rng = np.random.default_rng(0)
    for name, batch_size, order in [
        ("class-major bs=200 (protocol)", 200, None),
        ("shuffled bs=200", 200, rng.permutation(coords.shape[0])),
        ("shuffled bs=512", 512, rng.permutation(coords.shape[0])),
        ("shuffled bs=1024", 1024, rng.permutation(coords.shape[0])),
        ("class-major bs=1024", 1024, None),
    ]:
        metrics = evaluate_order(model, prepared.extractor, coords, labels, batch_size, device,
                                 prepared.num_classes, order=order)
        print(f"{name:34s} OA={metrics['OA']:.2f} AA={metrics['AA']:.2f} "
              f"Kappa={metrics['Kappa']:.2f} per-class="
              f"{[round(v,1) for v in metrics['per_class_accuracy']]}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
