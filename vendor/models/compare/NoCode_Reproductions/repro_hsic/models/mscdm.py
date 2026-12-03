from typing import Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F


class ConvBnRelu1d(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: int, padding: int = 0):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv1d(in_channels, out_channels, kernel_size=kernel_size, padding=padding, bias=False),
            nn.BatchNorm1d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class ConvBnRelu2d(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: int, padding: int = 0):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv2d(in_channels, out_channels, kernel_size=kernel_size, padding=padding, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class ConvBnRelu3d(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: int, padding: int = 0):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv3d(in_channels, out_channels, kernel_size=kernel_size, padding=padding, bias=False),
            nn.BatchNorm3d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class MetricStructuredLoss(nn.Module):
    """Structured metric loss with the DPP factor-diversity term from Gong et al."""

    def __init__(self, margin: float = 1.0, dpp_lambda: float = 1e-3, norm_mu: float = 1e-3):
        super().__init__()
        self.margin = margin
        self.dpp_lambda = dpp_lambda
        self.norm_mu = norm_mu

    def forward(self, metric_features: torch.Tensor, labels: torch.Tensor, metric_weight: torch.Tensor) -> torch.Tensor:
        if metric_features.size(0) < 2:
            return metric_features.new_tensor(0.0)
        diffs = metric_features[:, None, :] - metric_features[None, :, :]
        distances = (diffs * diffs).sum(dim=-1)
        same = labels[:, None].eq(labels[None, :])
        eye = torch.eye(labels.numel(), dtype=torch.bool, device=labels.device)
        positive = same & ~eye
        negative = ~same
        if not positive.any() or not negative.any():
            structured = metric_features.new_tensor(0.0)
        else:
            losses = []
            pos_indices = positive.nonzero(as_tuple=False)
            for i, j in pos_indices:
                neg_i = distances[i][negative[i]]
                neg_j = distances[j][negative[j]]
                neg_penalty = torch.logsumexp(self.margin - torch.cat([neg_i, neg_j]), dim=0)
                losses.append(F.relu(distances[i, j] + neg_penalty))
            structured = torch.stack(losses).mean() if losses else metric_features.new_tensor(0.0)

        rows = F.normalize(metric_weight, p=2, dim=1, eps=1e-6)
        gram = rows @ rows.t()
        gram = gram + 1e-4 * torch.eye(gram.size(0), device=gram.device, dtype=gram.dtype)
        _, logabsdet = torch.linalg.slogdet(gram)
        dpp = -self.dpp_lambda * logabsdet
        norms = torch.linalg.vector_norm(metric_weight, dim=1)
        norm_penalty = self.norm_mu * ((norms - 1.0) ** 2).mean()
        return structured + dpp + norm_penalty


class DPPDMLMSCNN(nn.Module):
    """CNN with multiscale convolution and diversified metric learning.

    The paper defines three views. This reproduction exposes them through
    mode={1d,2d,3d}; the 3-D spectral-spatial variant is the default.
    """

    def __init__(
        self,
        in_channels: int,
        num_classes: int,
        patch_size: int = 5,
        mode: str = "3d",
        feature_dim: int = 400,
        metric_dim: int = 128,
        dropout: float = 0.2,
    ):
        super().__init__()
        if mode not in {"1d", "2d", "3d"}:
            raise ValueError("mode must be one of: 1d, 2d, 3d")
        self.mode = mode
        self.in_channels = in_channels
        self.patch_size = patch_size
        self.feature_dim = feature_dim
        if mode == "1d":
            self.stem1d = nn.Sequential(
                ConvBnRelu1d(1, 16, kernel_size=7, padding=3),
                nn.MaxPool1d(kernel_size=3, stride=2, padding=1),
            )
            self.ms1d = nn.ModuleList(
                [
                    ConvBnRelu1d(16, 10, kernel_size=1),
                    ConvBnRelu1d(16, 10, kernel_size=3, padding=1),
                    ConvBnRelu1d(16, 10, kernel_size=5, padding=2),
                ]
            )
            pooled_channels = 30
        elif mode == "2d":
            self.ms2d = nn.ModuleList(
                [
                    ConvBnRelu2d(1, 20, kernel_size=1),
                    ConvBnRelu2d(1, 20, kernel_size=3, padding=1),
                    ConvBnRelu2d(1, 20, kernel_size=5, padding=2),
                ]
            )
            pooled_channels = 60
        else:
            self.ms3d = nn.ModuleList(
                [
                    ConvBnRelu3d(1, 12, kernel_size=1),
                    ConvBnRelu3d(1, 12, kernel_size=3, padding=1),
                ]
            )
            self.reduce3d = ConvBnRelu3d(24, 24, kernel_size=1)
            pooled_channels = 24

        self.project = nn.Sequential(
            nn.Flatten(),
            nn.Linear(pooled_channels * 4, feature_dim),
            nn.ReLU(inplace=True),
            nn.Dropout(dropout),
        )
        self.metric = nn.Linear(feature_dim, metric_dim, bias=False)
        self.classifier = nn.Linear(metric_dim, num_classes)

    def _center_spectrum(self, x: torch.Tensor) -> torch.Tensor:
        center = x.size(-1) // 2
        return x[:, :, center, center].unsqueeze(1)

    def extract_features(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        if self.mode == "1d":
            y = self.stem1d(self._center_spectrum(x))
            y = torch.cat([branch(y) for branch in self.ms1d], dim=1)
            y = F.adaptive_avg_pool1d(y, 4)
        elif self.mode == "2d":
            b, c, h, w = x.shape
            y = x.permute(0, 2, 3, 1).reshape(b, 1, h * w, c)
            y = torch.cat([branch(y) for branch in self.ms2d], dim=1)
            y = F.adaptive_avg_pool2d(y, (2, 2))
        else:
            y = x.unsqueeze(1)
            y = torch.cat([branch(y) for branch in self.ms3d], dim=1)
            y = self.reduce3d(y)
            y = F.adaptive_avg_pool3d(y, (1, 2, 2))
        features = self.project(y)
        metric_features = self.metric(features)
        return features, metric_features

    def forward(self, x: torch.Tensor, return_features: bool = False):
        features, metric_features = self.extract_features(x)
        logits = self.classifier(metric_features)
        if return_features:
            return logits, {"features": features, "metric_features": metric_features}
        return logits
