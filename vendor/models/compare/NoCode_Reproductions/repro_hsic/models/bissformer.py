from typing import Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F


def _binary_weight(weight: torch.Tensor) -> torch.Tensor:
    centered = weight - weight.mean()
    standardized = centered / (centered.std(unbiased=False) + 1e-5)
    binary = standardized.sign()
    binary = torch.where(binary == 0, torch.ones_like(binary), binary)
    return weight + (binary - weight).detach()


class BinaryConv2d(nn.Conv2d):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.conv2d(x, _binary_weight(self.weight), self.bias, self.stride, self.padding, self.dilation, self.groups)


class BinaryLinear(nn.Linear):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.linear(x, _binary_weight(self.weight), self.bias)


class BinarySelfAttention(nn.Module):
    def __init__(self, channels: int, heads: int = 4, binary: bool = True):
        super().__init__()
        if channels % heads != 0:
            raise ValueError("channels must be divisible by heads")
        Linear = BinaryLinear if binary else nn.Linear
        self.heads = heads
        self.head_dim = channels // heads
        self.scale = self.head_dim ** -0.5
        self.qkv = Linear(channels, channels * 3)
        self.proj = Linear(channels, channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, n, c = x.shape
        qkv = self.qkv(x).reshape(b, n, 3, self.heads, self.head_dim).permute(2, 0, 3, 1, 4)
        q, k, v = qkv.unbind(dim=0)
        attn = (q @ k.transpose(-2, -1)) * self.scale
        attn = attn.softmax(dim=-1)
        out = (attn @ v).transpose(1, 2).reshape(b, n, c)
        return self.proj(out)


class ChannelAverageProjection(nn.Module):
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.proj = nn.Conv2d(in_channels, out_channels, kernel_size=1, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.proj(x)


class SpeIM(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, groups: int = 8, binary: bool = True):
        super().__init__()
        groups = max(1, min(groups, in_channels, out_channels))
        while in_channels % groups != 0 or out_channels % groups != 0:
            groups -= 1
        Conv = BinaryConv2d if binary else nn.Conv2d
        self.groups = groups
        self.intra = nn.Sequential(
            Conv(in_channels, out_channels, kernel_size=1, groups=groups, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
        )
        self.shared_cross = Conv(out_channels // groups, out_channels // groups, kernel_size=3, padding=1, bias=False)
        self.cross_bn = nn.BatchNorm2d(out_channels)
        self.align = ChannelAverageProjection(in_channels, out_channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = self.intra(x) + self.align(x)
        chunks = y.chunk(self.groups, dim=1)
        crossed = torch.cat([self.shared_cross(chunk) for chunk in chunks], dim=1)
        return F.relu(self.cross_bn(crossed) + y, inplace=True)


class WindowGridAttention(nn.Module):
    def __init__(self, channels: int, partition_size: int = 2, heads: int = 4, binary: bool = True):
        super().__init__()
        self.partition_size = partition_size
        self.norm_w = nn.LayerNorm(channels)
        self.norm_g = nn.LayerNorm(channels)
        self.window_attn = BinarySelfAttention(channels, heads, binary=binary)
        self.grid_attn = BinarySelfAttention(channels, heads, binary=binary)
        self.alpha = nn.Parameter(torch.ones(channels))
        Conv = BinaryConv2d if binary else nn.Conv2d
        self.enhance = nn.Sequential(
            Conv(channels, channels, kernel_size=1, bias=False),
            nn.BatchNorm2d(channels),
            nn.ReLU(inplace=True),
        )

    def _pad(self, x: torch.Tensor) -> Tuple[torch.Tensor, Tuple[int, int]]:
        p = self.partition_size
        pad_h = (p - x.size(2) % p) % p
        pad_w = (p - x.size(3) % p) % p
        if pad_h or pad_w:
            x = F.pad(x, (0, pad_w, 0, pad_h), mode="reflect")
        return x, (pad_h, pad_w)

    def _unpad(self, x: torch.Tensor, pad_hw: Tuple[int, int]) -> torch.Tensor:
        pad_h, pad_w = pad_hw
        if pad_h:
            x = x[:, :, :-pad_h, :]
        if pad_w:
            x = x[:, :, :, :-pad_w]
        return x

    def _window_attention(self, x: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x.shape
        p = self.partition_size
        windows = x.reshape(b, c, h // p, p, w // p, p).permute(0, 2, 4, 3, 5, 1).reshape(-1, p * p, c)
        windows = self.norm_w(windows)
        out = self.window_attn(windows)
        return out.reshape(b, h // p, w // p, p, p, c).permute(0, 5, 1, 3, 2, 4).reshape(b, c, h, w)

    def _grid_attention(self, x: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x.shape
        p = self.partition_size
        grids = x.reshape(b, c, p, h // p, p, w // p).permute(0, 2, 4, 3, 5, 1).reshape(-1, (h // p) * (w // p), c)
        grids = self.norm_g(grids)
        out = self.grid_attn(grids)
        return out.reshape(b, p, p, h // p, w // p, c).permute(0, 5, 1, 3, 2, 4).reshape(b, c, h, w)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_pad, pad_hw = self._pad(x)
        local = self._window_attention(x_pad)
        global_ = self._grid_attention(x_pad)
        fused = local * self.alpha.view(1, -1, 1, 1) + global_
        fused = self.enhance(fused) + fused
        return self._unpad(fused, pad_hw)


class SSBlock(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, groups: int, partition_size: int, heads: int, binary: bool):
        super().__init__()
        self.speim = SpeIM(in_channels, out_channels, groups=groups, binary=binary)
        self.spaim = WindowGridAttention(out_channels, partition_size=partition_size, heads=heads, binary=binary)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.spaim(self.speim(x))


class BiSSFormer(nn.Module):
    def __init__(
        self,
        in_channels: int,
        num_classes: int,
        patch_size: int = 8,
        embed_dim: int = 256,
        groups: int = 8,
        partition_size: int = 2,
        heads: int = 4,
        binary: bool = True,
    ):
        super().__init__()
        Conv = BinaryConv2d if binary else nn.Conv2d
        Linear = BinaryLinear if binary else nn.Linear
        self.patch_size = patch_size
        self.projection = nn.Sequential(
            Conv(in_channels, embed_dim, kernel_size=1, bias=False),
            nn.BatchNorm2d(embed_dim),
            nn.ReLU(inplace=True),
        )
        self.blocks = nn.Sequential(
            SSBlock(embed_dim, embed_dim // 2, groups, partition_size, heads, binary),
            SSBlock(embed_dim // 2, embed_dim // 4, groups, partition_size, heads, binary),
        )
        self.classifier = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.LayerNorm(embed_dim // 4),
            Linear(embed_dim // 4, num_classes),
        )

    def forward(self, x: torch.Tensor, return_features: bool = False):
        y = self.projection(x)
        y = self.blocks(y)
        logits = self.classifier(y)
        if return_features:
            return logits, {"features": torch.flatten(F.adaptive_avg_pool2d(y, 1), 1)}
        return logits
