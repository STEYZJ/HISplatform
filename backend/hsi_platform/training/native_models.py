from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import torch
import torch.nn as nn


class MLPNet(nn.Module):
    def __init__(self, in_dim: int, num_classes: int, hidden_dim: int = 256, layers: int = 2, dropout: float = 0.3):
        super().__init__()
        modules: list[nn.Module] = []
        last = in_dim
        for _ in range(max(1, layers)):
            modules.extend(
                [
                    nn.Linear(last, hidden_dim),
                    nn.LayerNorm(hidden_dim),
                    nn.GELU(),
                    nn.Dropout(dropout),
                ]
            )
            last = hidden_dim
        modules.append(nn.Linear(last, num_classes))
        self.net = nn.Sequential(*modules)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class CNN1D(nn.Module):
    def __init__(self, in_dim: int, num_classes: int, hidden: int = 64, dropout: float = 0.3):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv1d(1, hidden, kernel_size=7, padding=3),
            nn.BatchNorm1d(hidden),
            nn.GELU(),
            nn.Conv1d(hidden, hidden * 2, kernel_size=5, padding=2),
            nn.BatchNorm1d(hidden * 2),
            nn.GELU(),
            nn.Conv1d(hidden * 2, hidden * 2, kernel_size=3, padding=1),
            nn.BatchNorm1d(hidden * 2),
            nn.GELU(),
        )
        self.head = nn.Sequential(
            nn.AdaptiveAvgPool1d(1),
            nn.Flatten(),
            nn.Dropout(dropout),
            nn.Linear(hidden * 2, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.ndim == 2:
            x = x.unsqueeze(1)
        return self.head(self.features(x))


class CNN2D(nn.Module):
    def __init__(self, in_channels: int, num_classes: int, hidden: int = 64, dropout: float = 0.3):
        super().__init__()
        self.stem = nn.Sequential(
            nn.Conv2d(in_channels, hidden, kernel_size=1),
            nn.BatchNorm2d(hidden),
            nn.GELU(),
        )
        self.features = nn.Sequential(
            nn.Conv2d(hidden, hidden, 3, padding=1),
            nn.BatchNorm2d(hidden),
            nn.GELU(),
            nn.Conv2d(hidden, hidden * 2, 3, padding=1, stride=2),
            nn.BatchNorm2d(hidden * 2),
            nn.GELU(),
            nn.Conv2d(hidden * 2, hidden * 2, 3, padding=1),
            nn.BatchNorm2d(hidden * 2),
            nn.GELU(),
        )
        self.head = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Dropout(dropout),
            nn.Linear(hidden * 2, num_classes),
        )
        self._init_weights()

    def _init_weights(self) -> None:
        for module in self.modules():
            if isinstance(module, (nn.Conv2d, nn.Linear)):
                nn.init.kaiming_normal_(module.weight, nonlinearity="relu")
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.features(self.stem(x)))


class CNN3D(nn.Module):
    def __init__(self, in_channels: int, num_classes: int, hidden: int = 16, dropout: float = 0.3):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv3d(1, hidden, kernel_size=(3, 3, 3), padding=1),
            nn.BatchNorm3d(hidden),
            nn.GELU(),
            nn.Conv3d(hidden, hidden * 2, kernel_size=(3, 3, 3), padding=1, stride=(2, 1, 1)),
            nn.BatchNorm3d(hidden * 2),
            nn.GELU(),
            nn.Conv3d(hidden * 2, hidden * 4, kernel_size=(3, 3, 3), padding=1, stride=(2, 1, 1)),
            nn.BatchNorm3d(hidden * 4),
            nn.GELU(),
        )
        self.head = nn.Sequential(
            nn.AdaptiveAvgPool3d(1),
            nn.Flatten(),
            nn.Dropout(dropout),
            nn.Linear(hidden * 4, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.ndim == 4:
            x = x.unsqueeze(1)
        return self.head(self.features(x))


class HybridSN(nn.Module):
    """A compact HybridSN-style 3D-2D spectral-spatial network."""

    def __init__(self, in_channels: int, num_classes: int, hidden: int = 8, dropout: float = 0.4):
        super().__init__()
        self.conv3d_1 = nn.Sequential(
            nn.Conv3d(1, hidden, (7, 3, 3), padding=(3, 1, 1)),
            nn.BatchNorm3d(hidden),
            nn.ReLU(inplace=True),
        )
        self.conv3d_2 = nn.Sequential(
            nn.Conv3d(hidden, hidden * 2, (5, 3, 3), padding=(2, 1, 1)),
            nn.BatchNorm3d(hidden * 2),
            nn.ReLU(inplace=True),
        )
        self.conv3d_3 = nn.Sequential(
            nn.Conv3d(hidden * 2, hidden * 4, (3, 3, 3), padding=1),
            nn.BatchNorm3d(hidden * 4),
            nn.ReLU(inplace=True),
        )
        self.conv2d = nn.Sequential(
            nn.Conv2d(hidden * 4 * in_channels, 128, 3, padding=1),
            nn.BatchNorm2d(128),
            nn.ReLU(inplace=True),
            nn.Conv2d(128, 128, 3, padding=1),
            nn.BatchNorm2d(128),
            nn.ReLU(inplace=True),
        )
        self.head = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Dropout(dropout),
            nn.Linear(128, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.ndim == 4:
            x = x.unsqueeze(1)
        x = self.conv3d_1(x)
        x = self.conv3d_2(x)
        x = self.conv3d_3(x)
        # Merge spectral and channel dimensions for the 2-D branch.
        batch, channels, spectral, height, width = x.shape
        x = x.reshape(batch, channels * spectral, height, width)
        # Adapt to the channel count expected by conv2d in case the input spectral
        # length differs from the default assumption.
        expected = self.conv2d[0].in_channels
        if x.shape[1] != expected:
            if x.shape[1] < expected:
                pad = expected - x.shape[1]
                x = torch.nn.functional.pad(x, (0, 0, 0, 0, 0, pad))
            else:
                x = x[:, :expected]
        x = self.conv2d(x)
        return self.head(x)


@dataclass
class NativeModelSpec:
    slug: str
    name: str
    family: str
    description: str
    input_type: str  # spectra|patch2d|patch3d
    requires_patch: bool
    builder: Callable | None
    param_schema: list[dict] = field(default_factory=list)
    defaults: dict = field(default_factory=dict)
    sklearn: bool = False
    code_availability: str = "reproduction"


def _p(key: str, label: str, type_: str, default, minimum=None, maximum=None, step=None, help_: str = "") -> dict:
    item = {"key": key, "label": label, "type": type_, "default": default, "help": help_}
    if minimum is not None:
        item["min"] = minimum
    if maximum is not None:
        item["max"] = maximum
    if step is not None:
        item["step"] = step
    return item


NATIVE_MODELS: dict[str, NativeModelSpec] = {
    "svm": NativeModelSpec(
        slug="svm",
        name="SVM (RBF)",
        family="Classical",
        description="Pixel-wise support vector machine baseline with RBF kernel.",
        input_type="spectra",
        requires_patch=False,
        builder=None,
        sklearn=True,
        param_schema=[
            _p("C", "C 正则强度", "float", 100.0, 0.001, 1e5, 0.1),
            _p("gamma", "gamma", "str", "scale", help_="scale/auto 或数值"),
            _p("kernel", "核函数", "select", "rbf", help_="rbf/linear/poly/sigmoid"),
            _p("class_weight", "类别权重", "select", "balanced", help_="balanced 或留空"),
        ],
        defaults={"C": 100.0, "gamma": "scale", "kernel": "rbf", "class_weight": "balanced"},
    ),
    "mlp": NativeModelSpec(
        slug="mlp",
        name="MLP",
        family="Classical",
        description="Pixel-wise multi-layer perceptron baseline.",
        input_type="spectra",
        requires_patch=False,
        builder=lambda bands, classes, p: MLPNet(
            bands, classes, hidden_dim=int(p.get("hidden_dim", 256)), layers=int(p.get("layers", 2)),
            dropout=float(p.get("dropout", 0.3)),
        ),
        param_schema=[
            _p("hidden_dim", "隐藏维度", "int", 256, 16, 2048, 16),
            _p("layers", "层数", "int", 2, 1, 6, 1),
            _p("dropout", "Dropout", "float", 0.3, 0.0, 0.9, 0.05),
        ],
        defaults={"hidden_dim": 256, "layers": 2, "dropout": 0.3},
    ),
    "cnn1d": NativeModelSpec(
        slug="cnn1d",
        name="1D-CNN",
        family="CNN",
        description="Spectral-only 1D convolutional network.",
        input_type="spectra",
        requires_patch=False,
        builder=lambda bands, classes, p: CNN1D(
            bands, classes, hidden=int(p.get("hidden", 64)), dropout=float(p.get("dropout", 0.3))
        ),
        param_schema=[
            _p("hidden", "通道数", "int", 64, 8, 512, 8),
            _p("dropout", "Dropout", "float", 0.3, 0.0, 0.9, 0.05),
        ],
        defaults={"hidden": 64, "dropout": 0.3},
    ),
    "cnn2d": NativeModelSpec(
        slug="cnn2d",
        name="2D-CNN",
        family="CNN",
        description="Spectral-spatial 2D CNN over PCA-reduced patches.",
        input_type="patch2d",
        requires_patch=True,
        builder=lambda bands, classes, p: CNN2D(
            bands, classes, hidden=int(p.get("hidden", 64)), dropout=float(p.get("dropout", 0.3))
        ),
        param_schema=[
            _p("hidden", "通道数", "int", 64, 8, 512, 8),
            _p("dropout", "Dropout", "float", 0.3, 0.0, 0.9, 0.05),
        ],
        defaults={"hidden": 64, "dropout": 0.3, "_pca_components": 30},
    ),
    "cnn3d": NativeModelSpec(
        slug="cnn3d",
        name="3D-CNN",
        family="CNN",
        description="3D convolutional spectral-spatial baseline.",
        input_type="patch3d",
        requires_patch=True,
        builder=lambda bands, classes, p: CNN3D(
            bands, classes, hidden=int(p.get("hidden", 16)), dropout=float(p.get("dropout", 0.3))
        ),
        param_schema=[
            _p("hidden", "通道数", "int", 16, 4, 128, 4),
            _p("dropout", "Dropout", "float", 0.3, 0.0, 0.9, 0.05),
        ],
        defaults={"hidden": 16, "dropout": 0.3, "_pca_components": 30},
        code_availability="source",
    ),
    "hybridsn": NativeModelSpec(
        slug="hybridsn",
        name="HybridSN",
        family="CNN",
        description="Hybrid 3D-2D spectral-spatial network for HSI classification.",
        input_type="patch3d",
        requires_patch=True,
        builder=lambda bands, classes, p: HybridSN(
            bands, classes, hidden=int(p.get("hidden", 8)), dropout=float(p.get("dropout", 0.4))
        ),
        param_schema=[
            _p("hidden", "3D 通道基数", "int", 8, 4, 64, 4),
            _p("dropout", "Dropout", "float", 0.4, 0.0, 0.9, 0.05),
        ],
        defaults={"hidden": 8, "dropout": 0.4, "_pca_components": 30},
        code_availability="source",
    ),
}


def native_specs() -> list[NativeModelSpec]:
    return list(NATIVE_MODELS.values())


def build_native_model(slug: str, bands: int, num_classes: int, params: dict) -> nn.Module:
    spec = NATIVE_MODELS[slug]
    if spec.builder is None:
        raise ValueError(f"{slug} is not a torch model")
    return spec.builder(bands, num_classes, params or {})
