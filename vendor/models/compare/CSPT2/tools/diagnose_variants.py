#!/usr/bin/env python
"""Architecture-interpretation diagnostics (research tool, not used by runs).

Trains short variants of the reproduction on one dataset with the *same fixed
split seed* so that the effect of a single ambiguous design choice can be
compared.  Variants:

  base          as implemented in cspt2/model.py
  hin_k3        HIB transposed convolution kernel 3x3 instead of 1x1
  ln_global     2-D LayerNorm over (C, H, W) per sample instead of per-token
  ssfa_qk_proj  SSFA uses separate ConvTranspose1d projections for q and k
  no_ssfa       SSFA replaced by the identity (paper ablation "without SSFA")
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
from cspt2 import model as M  # noqa: E402
from cspt2.metrics import evaluate_predictions  # noqa: E402
from cspt2.train import TrainConfig, evaluate, prepare_dataset, set_global_seed  # noqa: E402


class LayerNormGlobal(nn.Module):
    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.norm = nn.LayerNorm([int(channels), 13, 13], eps=eps)

    def forward(self, x):
        return self.norm(x)


class HIBK3(nn.Module):
    def __init__(self, channels: int) -> None:
        super().__init__()
        channels = int(channels)
        groups = M._largest_divisor_at_most(channels, 8)
        self.conv = nn.ConvTranspose2d(channels, channels, kernel_size=3, padding=1, groups=groups)
        self.act = nn.GELU()
        self.norm = M.LayerNorm2d(channels)

    def forward(self, x):
        return self.norm(self.act(self.conv(x)))


class SSFAProjected(M.SpectralSaliencyFocusAttention):
    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__(channels, eps=eps)
        channels = int(channels)
        self.query_proj = nn.ConvTranspose1d(channels, channels, kernel_size=1)
        self.key_proj = nn.ConvTranspose1d(channels, channels, kernel_size=1)

    def forward(self, x):
        features = self.gap(x).flatten(1)
        z = self.norm(features)
        q = self.query_proj(z.unsqueeze(-1)).squeeze(-1)
        k = self.key_proj(z.unsqueeze(-1)).squeeze(-1)
        qk = torch.matmul(q, k.t())
        kk = (k * k).sum(dim=1)
        r = qk / (kk.unsqueeze(0) + self.eps)
        v = self.value_proj(features.unsqueeze(-1)).squeeze(-1)
        w = torch.softmax(r, dim=-1) @ v
        return x + x * w.unsqueeze(-1).unsqueeze(-1)


class SSFADoubleLN(M.SpectralSaliencyFocusAttention):
    """Fig. 5 interpretation: two separate 1-D LayerNorms, one for q and one for k."""

    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__(channels, eps=eps)
        self.query_norm = nn.LayerNorm(int(channels), eps=float(eps))
        self.key_norm = nn.LayerNorm(int(channels), eps=float(eps))

    def forward(self, x):
        features = self.gap(x).flatten(1)
        q = self.query_norm(features)
        k = self.key_norm(features)
        qk = torch.matmul(q, k.t())
        kk = (k * k).sum(dim=1)
        r = qk / (kk.unsqueeze(0) + self.eps)
        v = self.value_proj(features.unsqueeze(-1)).squeeze(-1)
        w = torch.softmax(r, dim=-1) @ v
        return x + x * w.unsqueeze(-1).unsqueeze(-1)


class SSFATemperature(M.SpectralSaliencyFocusAttention):
    """Diagnostic: sharpen the softmax with a <1 temperature."""

    def __init__(self, channels: int, eps: float = 1e-6, temperature: float = 0.1) -> None:
        super().__init__(channels, eps=eps)
        self.temperature = float(temperature)

    def forward(self, x):
        features = self.gap(x).flatten(1)
        z = self.norm(features)
        qk = torch.matmul(z, z.t())
        kk = (z * z).sum(dim=1)
        r = qk / (kk.unsqueeze(0) + self.eps)
        v = self.value_proj(features.unsqueeze(-1)).squeeze(-1)
        w = torch.softmax(r / self.temperature, dim=-1) @ v
        return x + x * w.unsqueeze(-1).unsqueeze(-1)


class SSFAIdentity(nn.Module):
    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__()

    def forward(self, x):
        return x


def build_variant(name: str, bands: int, classes: int):
    if name == "hin_k3":
        original = M.HierarchicalIntegrationBlock
        M.HierarchicalIntegrationBlock = HIBK3
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.HierarchicalIntegrationBlock = original
    if name == "ln_global":
        original = M.LayerNorm2d
        M.LayerNorm2d = LayerNormGlobal
        # AddNorm / stage modules hold references at construction time, so
        # patching before construction is enough.
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.LayerNorm2d = original
    if name == "ssfa_qk_proj":
        original = M.SpectralSaliencyFocusAttention
        M.SpectralSaliencyFocusAttention = SSFAProjected
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.SpectralSaliencyFocusAttention = original
    if name == "ssfa_double_ln":
        original = M.SpectralSaliencyFocusAttention
        M.SpectralSaliencyFocusAttention = SSFADoubleLN
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.SpectralSaliencyFocusAttention = original
    if name == "ssfa_temp":
        original = M.SpectralSaliencyFocusAttention
        M.SpectralSaliencyFocusAttention = SSFATemperature
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.SpectralSaliencyFocusAttention = original
    if name == "no_ssfa":
        original = M.SpectralSaliencyFocusAttention
        M.SpectralSaliencyFocusAttention = SSFAIdentity
        try:
            return M.CPTransformer(in_bands=bands, num_classes=classes)
        finally:
            M.SpectralSaliencyFocusAttention = original
    if name == "base":
        return M.CPTransformer(in_bands=bands, num_classes=classes)
    raise ValueError(f"unknown variant {name}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default="Botswana")
    parser.add_argument("--variant", required=True)
    parser.add_argument("--epochs", type=int, default=150)
    parser.add_argument("--split-seed", type=int, default=123456789)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--num-workers", type=int, default=6)
    parser.add_argument("--gpu", default="0")
    args = parser.parse_args(argv)

    os.environ.setdefault("CUDA_VISIBLE_DEVICES", args.gpu)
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
    model = build_variant(args.variant, prepared.in_bands, prepared.num_classes).to(device)
    if not isinstance(model, M.CPTransformer):
        raise RuntimeError("variant builder returned a non-CPTransformer model")

    optimizer = torch.optim.Adam(model.parameters(), lr=config.lr, weight_decay=config.weight_decay)
    criterion = nn.CrossEntropyLoss()
    best_val = -1.0
    best_state = None
    best_epoch = 0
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
            pred, tgt = evaluate(model, prepared.val_loader, device)
            val_oa = evaluate_predictions(pred, tgt, prepared.num_classes)["OA"]
            if val_oa > best_val:
                best_val = val_oa
                best_epoch = epoch
                best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        if epoch % 25 == 0:
            print(f"  epoch {epoch}: best_val={best_val:.2f}@{best_epoch}", flush=True)
    if best_state is not None:
        model.load_state_dict(best_state)
    pred, tgt = evaluate(model, prepared.test_loader, device)
    metrics = evaluate_predictions(pred, tgt, prepared.num_classes)
    print(
        f"VARIANT {args.variant} dataset={args.dataset} epochs={args.epochs} "
        f"seed={args.split_seed} best_val={best_val:.2f}@{best_epoch} "
        f"OA={metrics['OA']:.2f} AA={metrics['AA']:.2f} Kappa={metrics['Kappa']:.2f} "
        f"params={M.count_parameters(model)}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
