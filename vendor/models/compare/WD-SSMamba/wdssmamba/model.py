import math

import torch
import torch.nn as nn
import torch.nn.functional as F
from mamba_ssm import Mamba


def _haar_dwt_2d(x: torch.Tensor):
    original_height, original_width = x.size(2), x.size(3)
    pad_h = original_height % 2
    pad_w = original_width % 2
    if pad_h != 0 or pad_w != 0:
        x = F.pad(x, (0, pad_w, 0, pad_h), mode="reflect")
    x00 = x[:, :, 0::2, 0::2]
    x01 = x[:, :, 0::2, 1::2]
    x10 = x[:, :, 1::2, 0::2]
    x11 = x[:, :, 1::2, 1::2]
    ll = (x00 + x01 + x10 + x11) * 0.5
    lh = (x00 + x01 - x10 - x11) * 0.5
    hl = (x00 - x01 + x10 - x11) * 0.5
    hh = (x00 - x01 - x10 + x11) * 0.5
    return ll, lh, hl, hh, (original_height, original_width)


def _haar_iwt_2d(
    ll: torch.Tensor,
    lh: torch.Tensor,
    hl: torch.Tensor,
    hh: torch.Tensor,
    output_size=None,
):
    out = torch.zeros(
        ll.size(0),
        ll.size(1),
        ll.size(2) * 2,
        ll.size(3) * 2,
        device=ll.device,
        dtype=ll.dtype,
    )
    out[:, :, 0::2, 0::2] = (ll + lh + hl + hh) * 0.5
    out[:, :, 0::2, 1::2] = (ll + lh - hl - hh) * 0.5
    out[:, :, 1::2, 0::2] = (ll - lh + hl - hh) * 0.5
    out[:, :, 1::2, 1::2] = (ll - lh - hl + hh) * 0.5
    if output_size is not None:
        out = out[:, :, : output_size[0], : output_size[1]]
    return out


def _haar_dwt_1d_channels(x: torch.Tensor):
    even = x[:, 0::2, :, :]
    odd = x[:, 1::2, :, :]
    low = (even + odd) / math.sqrt(2.0)
    high = (even - odd) / math.sqrt(2.0)
    return low, high


def _haar_iwt_1d_channels(low: torch.Tensor, high: torch.Tensor):
    out = torch.zeros(
        low.size(0),
        low.size(1) * 2,
        low.size(2),
        low.size(3),
        device=low.device,
        dtype=low.dtype,
    )
    out[:, 0::2, :, :] = (low + high) / math.sqrt(2.0)
    out[:, 1::2, :, :] = (low - high) / math.sqrt(2.0)
    return out


class ConvBnAct(nn.Module):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        padding: int = 0,
        groups: int = 1,
    ):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv2d(
                in_channels,
                out_channels,
                kernel_size=kernel_size,
                padding=padding,
                groups=groups,
                bias=False,
            ),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class SpectralKernelConv(nn.Module):
    def __init__(self, kernel_size: int = 3):
        super().__init__()
        self.conv = nn.Conv1d(1, 1, kernel_size=kernel_size, padding=kernel_size // 2, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        batch_size, channels, height, width = x.shape
        spectra = x.permute(0, 2, 3, 1).reshape(-1, 1, channels)
        spectra = self.conv(spectra)
        return spectra.reshape(batch_size, height, width, channels).permute(0, 3, 1, 2)


class WaveletSeparableConvolution(nn.Module):
    def __init__(self, in_channels: int, hidden_channels: int):
        super().__init__()
        self.reduce = ConvBnAct(in_channels, hidden_channels, kernel_size=1)
        self.subband_conv = ConvBnAct(
            hidden_channels,
            hidden_channels,
            kernel_size=3,
            padding=1,
            groups=hidden_channels,
        )
        self.residual_conv = ConvBnAct(
            hidden_channels,
            hidden_channels,
            kernel_size=3,
            padding=1,
            groups=hidden_channels,
        )
        self.out_bn = nn.BatchNorm2d(hidden_channels)
        self.out_act = nn.ReLU(inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_reduced = self.reduce(x)
        ll, lh, hl, hh, output_size = _haar_dwt_2d(x_reduced)
        ll = self.subband_conv(ll)
        lh = self.subband_conv(lh)
        hl = self.subband_conv(hl)
        hh = self.subband_conv(hh)
        wavelet = _haar_iwt_2d(ll, lh, hl, hh, output_size=output_size)
        residual = self.residual_conv(x_reduced)
        return self.out_act(self.out_bn(wavelet + residual))


class SpectralWaveletConvolution(nn.Module):
    def __init__(self, in_channels: int, hidden_channels: int):
        super().__init__()
        self.reduce = ConvBnAct(in_channels, hidden_channels, kernel_size=1)
        self.wave_conv = SpectralKernelConv(kernel_size=3)
        self.residual_conv = SpectralKernelConv(kernel_size=3)
        self.out_bn = nn.BatchNorm2d(hidden_channels)
        self.out_act = nn.ReLU(inplace=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_reduced = self.reduce(x)
        low, high = _haar_dwt_1d_channels(x_reduced)
        low = self.wave_conv(low)
        high = self.wave_conv(high)
        wavelet = _haar_iwt_1d_channels(low, high)
        residual = self.residual_conv(x_reduced)
        return self.out_act(self.out_bn(wavelet + residual))


class FeatureExtractionBlock(nn.Module):
    def __init__(self, in_channels: int, hidden_channels: int):
        super().__init__()
        self.wsc = WaveletSeparableConvolution(in_channels, hidden_channels)
        self.swc = SpectralWaveletConvolution(in_channels, hidden_channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return torch.cat([self.wsc(x), self.swc(x)], dim=1)


class HyperMambaBlock(nn.Module):
    def __init__(
        self,
        embed_dim: int,
        num_tokens: int,
        d_state: int = 8,
        d_conv: int = 4,
        expand: int = 1,
    ):
        super().__init__()
        self.norm = nn.LayerNorm(embed_dim)
        self.spatial_linear = nn.Linear(embed_dim, embed_dim, bias=False)
        self.spectral_linear = nn.Linear(embed_dim, embed_dim, bias=False)
        self.gate_linear = nn.Linear(embed_dim, embed_dim, bias=False)
        self.out_linear = nn.Linear(embed_dim, embed_dim, bias=False)
        self.spatial_conv = nn.Conv1d(embed_dim, embed_dim, kernel_size=1, bias=False)
        self.spectral_conv = nn.Conv1d(embed_dim, embed_dim, kernel_size=1, bias=False)
        self.spatial_mamba = Mamba(
            d_model=num_tokens,
            d_state=d_state,
            d_conv=d_conv,
            expand=expand,
            use_fast_path=torch.cuda.is_available(),
        )
        self.spectral_mamba = Mamba(
            d_model=embed_dim,
            d_state=d_state,
            d_conv=d_conv,
            expand=expand,
            use_fast_path=torch.cuda.is_available(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_norm = self.norm(x)
        gate = F.silu(self.gate_linear(x_norm))

        spectral = self.spectral_linear(x_norm)
        spectral = self.spectral_conv(spectral.transpose(1, 2)).transpose(1, 2)
        spectral = self.spectral_mamba(spectral)
        spectral = spectral * gate

        spatial = self.spatial_linear(x_norm).transpose(1, 2)
        spatial = self.spatial_conv(spatial)
        spatial = self.spatial_mamba(spatial).transpose(1, 2)
        spatial = spatial * gate

        fused = self.out_linear(spatial + spectral)
        return x + fused


class WDSSMamba(nn.Module):
    def __init__(
        self,
        in_channels: int,
        num_classes: int,
        patch_size: int = 8,
        hidden_channels: int = 32,
        embed_dim: int = 64,
        num_blocks: int = 1,
        d_state: int = 8,
        d_conv: int = 4,
        expand: int = 1,
        dropout: float = 0.1,
    ):
        super().__init__()
        if embed_dim != hidden_channels * 2:
            raise ValueError("embed_dim must equal hidden_channels * 2 for the FE block output.")
        self.feature_extractor = FeatureExtractionBlock(in_channels, hidden_channels)
        self.pre_hypermamba = nn.Sequential(
            nn.BatchNorm2d(embed_dim),
            nn.ReLU(inplace=True),
        )
        num_tokens = patch_size * patch_size
        self.blocks = nn.ModuleList(
            [
                HyperMambaBlock(
                    embed_dim=embed_dim,
                    num_tokens=num_tokens,
                    d_state=d_state,
                    d_conv=d_conv,
                    expand=expand,
                )
                for _ in range(num_blocks)
            ]
        )
        self.classifier = nn.Sequential(
            nn.LayerNorm(embed_dim),
            nn.Linear(embed_dim, embed_dim),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(embed_dim, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.feature_extractor(x)
        x = self.pre_hypermamba(x)
        x = x.flatten(2).transpose(1, 2)
        for block in self.blocks:
            x = block(x)
        x = x.mean(dim=1)
        return self.classifier(x)


def count_parameters(model: nn.Module) -> int:
    return sum(parameter.numel() for parameter in model.parameters() if parameter.requires_grad)
