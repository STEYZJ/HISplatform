from typing import List

import torch
import torch.nn as nn
import torch.nn.functional as F


def count_parameters(model: nn.Module) -> int:
    return sum(parameter.numel() for parameter in model.parameters() if parameter.requires_grad)


def build_channel_schedule(in_channels: int) -> List[int]:
    if in_channels <= 0:
        raise ValueError("in_channels must be positive")
    return [
        max(1, in_channels // 2),
        max(1, in_channels // 4),
        max(1, in_channels // 6),
        max(1, in_channels // 8),
        16,
    ]


def _safe_groups(channels: int, requested: int = 8) -> int:
    requested = max(1, min(int(requested), int(channels)))
    for groups in range(requested, 0, -1):
        if channels % groups == 0:
            return groups
    return 1


class ChannelLayerNorm(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.norm = nn.LayerNorm(channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x.permute(0, 2, 3, 1)
        x = self.norm(x)
        return x.permute(0, 3, 1, 2).contiguous()


class InitialPixelEmbedding(nn.Module):
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.block = nn.Sequential(
            nn.ConvTranspose2d(in_channels, out_channels, kernel_size=1, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
            nn.MaxPool2d(kernel_size=3, stride=1, padding=1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class CentralPixelFocusAttention(nn.Module):
    def __init__(self, channels: int, dropout: float):
        super().__init__()
        self.norm = ChannelLayerNorm(channels)
        self.key = nn.ConvTranspose2d(channels, channels, kernel_size=1, bias=False)
        self.value = nn.ConvTranspose2d(channels, channels, kernel_size=1, bias=False)
        self.local = nn.Sequential(
            nn.ConvTranspose2d(channels, channels, kernel_size=3, padding=1, bias=False),
            nn.BatchNorm2d(channels),
        )
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        normalized = self.norm(x)
        key = self.key(normalized)
        value = self.value(normalized)
        key = F.normalize(key, p=2, dim=1, eps=1e-6)
        center_h = key.size(2) // 2
        center_w = key.size(3) // 2
        query = key[:, :, center_h, center_w].unsqueeze(-1).unsqueeze(-1)
        similarity = (key * query).sum(dim=1, keepdim=True)
        attention = F.softsign(similarity)
        attended = attention * value
        local = self.local(normalized)
        return self.dropout(attended + local)


class SpectralSaliencyFocusAttention(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.query_norm = nn.LayerNorm(channels)
        self.key_norm = nn.LayerNorm(channels)
        self.value = nn.ConvTranspose1d(1, 1, kernel_size=3, padding=1, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        pooled = x.mean(dim=(2, 3))
        query = self.query_norm(pooled)
        key = self.key_norm(pooled)
        value = self.value(pooled.unsqueeze(1)).squeeze(1)
        denom = (key * key).sum(dim=1).clamp_min(1e-6)
        relation = torch.matmul(query, key.transpose(0, 1)) / denom.unsqueeze(0)
        weights = torch.matmul(torch.softmax(relation, dim=-1), value)
        return x + x * weights.unsqueeze(-1).unsqueeze(-1)


class HierarchicalInteractionBlock(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        groups = _safe_groups(channels)
        self.conv = nn.ConvTranspose2d(
            channels,
            channels,
            kernel_size=3,
            padding=1,
            groups=groups,
            bias=False,
        )
        self.norm = ChannelLayerNorm(channels)
        self.activation = nn.GELU()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.norm(self.activation(self.conv(x)))


class HierarchicalIntegrationNetwork(nn.Module):
    def __init__(self, channels: int, dropout: float):
        super().__init__()
        self.input_norm = ChannelLayerNorm(channels)
        self.blocks = nn.Sequential(
            HierarchicalInteractionBlock(channels),
            HierarchicalInteractionBlock(channels),
            HierarchicalInteractionBlock(channels),
        )
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        normalized = self.input_norm(x)
        return self.dropout(self.blocks(normalized) + normalized)


class AddNorm(nn.Module):
    """Residual addition followed by channel LayerNorm, as in the Fig. 2 "Add&Norm" blocks."""

    def __init__(self, channels: int):
        super().__init__()
        self.norm = ChannelLayerNorm(channels)

    def forward(self, residual: torch.Tensor, delta: torch.Tensor) -> torch.Tensor:
        return self.norm(residual + delta)


class CPTransformerStage(nn.Module):
    def __init__(self, channels: int, dropout: float):
        super().__init__()
        self.cfa = CentralPixelFocusAttention(channels, dropout)
        self.post_cfa_norm = ChannelLayerNorm(channels)
        self.ssfa = SpectralSaliencyFocusAttention(channels)
        self.add_norm_ssfa = AddNorm(channels)
        self.hin = HierarchicalIntegrationNetwork(channels, dropout)
        self.add_norm_hin = AddNorm(channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # Fig. 2 stage order: CFA -> LayerNorm -> SSFA -> Add&Norm -> HIN -> Add&Norm
        x = self.post_cfa_norm(self.cfa(x))
        x = self.add_norm_ssfa(x, self.ssfa(x))
        x = self.add_norm_hin(x, self.hin(x))
        return x


class ChannelProjection(nn.Module):
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.block = nn.Sequential(
            nn.ConvTranspose2d(in_channels, out_channels, kernel_size=1, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.GELU(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class CPTransformer(nn.Module):
    def __init__(
        self,
        in_channels: int,
        num_classes: int,
        dropout: float = 0.3,
    ):
        super().__init__()
        schedule = build_channel_schedule(in_channels)
        self.in_channels = int(in_channels)
        self.num_classes = int(num_classes)
        self.channel_schedule = schedule
        self.ipe = InitialPixelEmbedding(in_channels, schedule[0])
        self.stages = nn.ModuleList(
            [
                CPTransformerStage(schedule[0], dropout),
                CPTransformerStage(schedule[1], dropout),
                CPTransformerStage(schedule[2], dropout),
                CPTransformerStage(schedule[3], dropout),
            ]
        )
        self.projections = nn.ModuleList(
            [
                ChannelProjection(schedule[0], schedule[1]),
                ChannelProjection(schedule[1], schedule[2]),
                ChannelProjection(schedule[2], schedule[3]),
                ChannelProjection(schedule[3], schedule[4]),
            ]
        )
        self.pool = nn.AdaptiveAvgPool2d(1)
        self.classifier = nn.Linear(schedule[-1], num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.ipe(x)
        for stage, projection in zip(self.stages, self.projections):
            x = projection(stage(x))
        x = self.pool(x).flatten(1)
        return self.classifier(x)
