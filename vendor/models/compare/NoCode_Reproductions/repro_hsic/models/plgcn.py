from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


class SmallHybridSN(nn.Module):
    """Compact 3-D/2-D CNN backbone used as the PLGCN classifier in this repo."""

    def __init__(self, in_channels: int, num_classes: int, patch_size: int = 11, feature_dim: int = 128):
        super().__init__()
        self.conv3d = nn.Sequential(
            nn.Conv3d(1, 8, kernel_size=(7, 3, 3), padding=(3, 1, 1), bias=False),
            nn.BatchNorm3d(8),
            nn.ReLU(inplace=True),
            nn.Conv3d(8, 16, kernel_size=(5, 3, 3), padding=(2, 1, 1), bias=False),
            nn.BatchNorm3d(16),
            nn.ReLU(inplace=True),
            nn.Conv3d(16, 16, kernel_size=(3, 3, 3), padding=1, bias=False),
            nn.BatchNorm3d(16),
            nn.ReLU(inplace=True),
        )
        self.conv2d = nn.Sequential(
            nn.Conv2d(16 * in_channels, 64, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(64),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
        )
        self.embedding = nn.Linear(64, feature_dim)
        self.classifier = nn.Linear(feature_dim, num_classes)

    def extract_features(self, x: torch.Tensor) -> torch.Tensor:
        y = self.conv3d(x.unsqueeze(1))
        b, c, d, h, w = y.shape
        y = y.reshape(b, c * d, h, w)
        y = self.conv2d(y).flatten(1)
        return F.relu(self.embedding(y), inplace=True)

    def forward(self, x: torch.Tensor, return_features: bool = False):
        features = self.extract_features(x)
        logits = self.classifier(features)
        if return_features:
            return logits, {"features": features}
        return logits


class TwoLayerGCN(nn.Module):
    def __init__(self, in_dim: int, hidden_dim: int):
        super().__init__()
        self.fc1 = nn.Linear(in_dim, hidden_dim, bias=False)
        self.fc2 = nn.Linear(hidden_dim, 1, bias=False)

    def forward(self, features: torch.Tensor, adjacency: torch.Tensor) -> torch.Tensor:
        x = adjacency @ features
        x = F.relu(self.fc1(x), inplace=True)
        x = adjacency @ x
        return torch.sigmoid(self.fc2(x)).squeeze(-1)


@dataclass
class PLGCNSelection:
    selected_indices: np.ndarray
    scores: np.ndarray
    pseudo_classes: np.ndarray


def class_distance_prototypes(features: torch.Tensor, labels: torch.Tensor, num_classes: int) -> Tuple[torch.Tensor, torch.Tensor]:
    prototypes = []
    proto_labels = []
    for class_id in range(num_classes):
        idx = torch.nonzero(labels == class_id, as_tuple=False).flatten()
        if idx.numel() == 0:
            continue
        class_features = features[idx]
        dist = torch.cdist(class_features, class_features)
        center_idx = idx[dist.mean(dim=1).argmin()]
        prototypes.append(features[center_idx])
        proto_labels.append(class_id)
    return torch.stack(prototypes, dim=0), torch.tensor(proto_labels, device=features.device, dtype=torch.long)


def cosine_adjacency(features: torch.Tensor) -> torch.Tensor:
    normalized = F.normalize(features, dim=1)
    sim = normalized @ normalized.t()
    sim = sim - torch.eye(sim.size(0), device=sim.device, dtype=sim.dtype)
    degree = sim.sum(dim=1).clamp_min(1e-6)
    return sim / degree.unsqueeze(1) + torch.eye(sim.size(0), device=sim.device, dtype=sim.dtype)


def train_plgcn_selector(
    train_features: torch.Tensor,
    train_labels: torch.Tensor,
    candidate_features: torch.Tensor,
    num_classes: int,
    hidden_dim: int = 128,
    epochs: int = 50,
    lr: float = 1e-3,
) -> Tuple[TwoLayerGCN, torch.Tensor, torch.Tensor]:
    prototypes, proto_labels = class_distance_prototypes(train_features, train_labels, num_classes)
    all_features = torch.cat([prototypes, candidate_features], dim=0)
    adjacency = cosine_adjacency(all_features)
    gcn = TwoLayerGCN(all_features.size(1), hidden_dim).to(all_features.device)
    opt = torch.optim.Adam(gcn.parameters(), lr=lr)
    pseudo = torch.cat(
        [
            torch.ones(prototypes.size(0), device=all_features.device),
            torch.zeros(candidate_features.size(0), device=all_features.device),
        ],
        dim=0,
    )
    for _ in range(epochs):
        opt.zero_grad(set_to_none=True)
        scores = gcn(all_features, adjacency)
        loss = F.binary_cross_entropy(scores, pseudo)
        loss.backward()
        opt.step()
    return gcn, prototypes, proto_labels


def select_core_samples(
    prototypes: torch.Tensor,
    proto_labels: torch.Tensor,
    candidate_features: torch.Tensor,
    samples_per_class: int = 2,
) -> PLGCNSelection:
    distances = torch.cdist(candidate_features, prototypes)
    nearest = distances.argmin(dim=1)
    pseudo_classes = proto_labels[nearest]
    selected = []
    scores = torch.zeros(candidate_features.size(0), device=candidate_features.device)
    for class_id in proto_labels.tolist():
        idx = torch.nonzero(pseudo_classes == class_id, as_tuple=False).flatten()
        if idx.numel() == 0:
            continue
        class_dist = distances[idx, proto_labels.tolist().index(class_id)]
        order = torch.argsort(class_dist)
        quota = max(1, samples_per_class // 2)
        pick = torch.cat([idx[order[:quota]], idx[order[-quota:]]]).unique()
        selected.append(pick[:samples_per_class])
        scores[idx] = class_dist
    if not selected:
        selected_indices = torch.empty(0, dtype=torch.long, device=candidate_features.device)
    else:
        selected_indices = torch.cat(selected).unique()
    return PLGCNSelection(
        selected_indices=selected_indices.detach().cpu().numpy(),
        scores=scores.detach().cpu().numpy(),
        pseudo_classes=pseudo_classes.detach().cpu().numpy(),
    )


class PLGCNClassifier(SmallHybridSN):
    """Classifier backbone plus PLGCN utilities used during active-learning rounds."""

    pass
