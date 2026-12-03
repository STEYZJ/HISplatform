from typing import Dict, Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F


class VGG7SpatialExtractor(nn.Module):
    """VGG16(1-7)-style front end with an adaptive HSI-to-RGB mapping layer."""

    def __init__(self, in_channels: int, out_dim: int = 128):
        super().__init__()
        self.mapper = nn.Conv2d(in_channels, 3, kernel_size=1)
        self.features = nn.Sequential(
            nn.Conv2d(3, 64, 3, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(64, 64, 3, padding=1),
            nn.ReLU(inplace=True),
            nn.MaxPool2d(2, ceil_mode=True),
            nn.Conv2d(64, 128, 3, padding=1),
            nn.ReLU(inplace=True),
            nn.Conv2d(128, 128, 3, padding=1),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
        )
        self.fc = nn.Linear(128, out_dim)

    def forward(self, x: torch.Tensor, return_intermediate: bool = False):
        x = self.mapper(x)
        conv = self.features[:-1](x)
        pooled = self.features[-1](conv).flatten(1)
        out = self.fc(pooled)
        if return_intermediate:
            return out, torch.flatten(F.adaptive_avg_pool2d(conv, 1), 1)
        return out


class SpectralResidualBlock(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv1d(channels, channels, 3, padding=1, bias=False),
            nn.BatchNorm1d(channels),
            nn.ReLU(inplace=True),
            nn.Conv1d(channels, channels, 3, padding=1, bias=False),
            nn.BatchNorm1d(channels),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.relu(self.block(x) + x, inplace=True)


class SpectralResNet1D(nn.Module):
    def __init__(self, out_dim: int = 128):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(1, 64, 7, padding=3, bias=False),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
            nn.Conv1d(64, 64, 3, padding=1, bias=False),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
            SpectralResidualBlock(64),
            nn.AdaptiveAvgPool1d(1),
        )
        self.fc = nn.Linear(64, out_dim)

    def forward(self, spectrum: torch.Tensor) -> torch.Tensor:
        return self.fc(self.net(spectrum.unsqueeze(1)).flatten(1))


class MIEFSL(nn.Module):
    """Mutual-information-enhanced few-shot model.

    The module is usable as a standard classifier and also exposes prototypical
    utilities for episodic fine-tuning.
    """

    def __init__(self, in_channels: int, num_classes: int, patch_size: int = 11, feature_dim: int = 128):
        super().__init__()
        self.spatial = VGG7SpatialExtractor(in_channels, out_dim=feature_dim)
        self.spectral = SpectralResNet1D(out_dim=feature_dim)
        self.classifier = nn.Sequential(
            nn.LayerNorm(feature_dim * 2),
            nn.Linear(feature_dim * 2, num_classes),
        )
        self.projection = nn.Linear(feature_dim, feature_dim)
        self.inter_projection = nn.Linear(128, feature_dim)

    def extract_features(self, x: torch.Tensor) -> Tuple[torch.Tensor, Dict[str, torch.Tensor]]:
        spatial, intermediate = self.spatial(x, return_intermediate=True)
        center = x[:, :, x.size(2) // 2, x.size(3) // 2]
        spectral = self.spectral(center)
        features = torch.cat([spatial, spectral], dim=1)
        return features, {"spatial": spatial, "spectral": spectral, "intermediate": intermediate}

    def forward(self, x: torch.Tensor, return_features: bool = False):
        features, aux = self.extract_features(x)
        logits = self.classifier(features)
        if return_features:
            aux["features"] = features
            return logits, aux
        return logits

    @staticmethod
    def prototypes(features: torch.Tensor, labels: torch.Tensor, num_classes: int) -> torch.Tensor:
        protos = []
        for class_id in range(num_classes):
            mask = labels == class_id
            if mask.any():
                protos.append(features[mask].mean(dim=0))
            else:
                protos.append(features.new_zeros(features.size(1)))
        return torch.stack(protos, dim=0)


def nce_loss(a: torch.Tensor, b: torch.Tensor, temperature: float = 0.2) -> torch.Tensor:
    a = F.normalize(a, dim=1)
    b = F.normalize(b, dim=1)
    logits = a @ b.t() / temperature
    labels = torch.arange(a.size(0), device=a.device)
    return F.cross_entropy(logits, labels)


def mie_loss(model: MIEFSL, x: torch.Tensor, mask_ratio: float = 0.4) -> torch.Tensor:
    mask = torch.rand_like(x[:, :1]) < mask_ratio
    x_masked = x.masked_fill(mask, 0.0)
    _, aux_a = model(x, return_features=True)
    _, aux_b = model(x_masked, return_features=True)
    spatial_a = model.projection(aux_a["spatial"])
    spatial_b = model.projection(aux_b["spatial"])
    inter_a = model.inter_projection(aux_a["intermediate"])
    inter_b = model.inter_projection(aux_b["intermediate"])
    return nce_loss(spatial_a, spatial_b) + nce_loss(spatial_a, inter_a) + nce_loss(spatial_b, inter_b)
