import torch
import torch.nn as nn
import torch.nn.functional as F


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


class SPAEM(nn.Module):
    def __init__(self, in_channels: int, hidden_dim: int):
        super().__init__()
        self.f3 = ConvBnRelu2d(in_channels, hidden_dim, 3, padding=1)
        self.f5 = ConvBnRelu2d(hidden_dim, hidden_dim, 5, padding=2)
        self.f7 = ConvBnRelu2d(hidden_dim, hidden_dim, 7, padding=3)
        self.fuse = ConvBnRelu2d(hidden_dim * 3, hidden_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x3 = self.f3(x)
        x5 = self.f5(x3)
        x7 = self.f7(x5)
        return self.fuse(torch.cat([x3, x5, x7], dim=1))


class SpectralConvBlock(nn.Module):
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(in_channels, out_channels, kernel_size=1, bias=False),
            nn.BatchNorm1d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv(x)


class SPEEM(nn.Module):
    def __init__(self, in_channels: int, hidden_dim: int):
        super().__init__()
        self.g1 = SpectralConvBlock(1, hidden_dim)
        self.g2 = SpectralConvBlock(hidden_dim, hidden_dim)
        self.g3 = SpectralConvBlock(hidden_dim, hidden_dim)
        self.g4 = SpectralConvBlock(hidden_dim * 3, hidden_dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x.shape
        seq = x.permute(0, 2, 3, 1).reshape(b * h * w, 1, c)
        g1 = self.g1(seq)
        g2 = self.g2(g1)
        g3 = self.g3(g2)
        out = self.g4(torch.cat([g1, g2, g3], dim=1))
        out = out.mean(dim=-1).reshape(b, h, w, -1).permute(0, 3, 1, 2)
        return out


class SpectralAttentionModule(nn.Module):
    def __init__(self, channels: int, reduction: int = 4):
        super().__init__()
        hidden = max(1, channels // reduction)
        self.avg_mlp = nn.Sequential(nn.Conv2d(channels, hidden, 1), nn.ReLU(inplace=True), nn.Conv2d(hidden, channels, 1))
        self.max_mlp = nn.Sequential(nn.Conv2d(channels, hidden, 1), nn.ReLU(inplace=True), nn.Conv2d(hidden, channels, 1))

    def forward(self, x: torch.Tensor):
        avg = F.adaptive_avg_pool2d(x, 1)
        max_ = F.adaptive_max_pool2d(x, 1)
        weights = torch.sigmoid(self.avg_mlp(avg)) + torch.sigmoid(self.max_mlp(max_))
        return x * weights + x, weights


class MHS3A(nn.Module):
    def __init__(self, dim: int, heads: int = 4, mlp_ratio: float = 2.0):
        super().__init__()
        self.norm1 = nn.LayerNorm(dim)
        self.attn = nn.MultiheadAttention(dim, heads, batch_first=True)
        self.norm2 = nn.LayerNorm(dim)
        hidden = int(dim * mlp_ratio)
        self.mlp = nn.Sequential(nn.Linear(dim, hidden), nn.GELU(), nn.Linear(hidden, dim))

    def forward(self, spatial_tokens: torch.Tensor, spectral_weight: torch.Tensor) -> torch.Tensor:
        x = self.norm1(spatial_tokens)
        q = x * spectral_weight
        k = x * spectral_weight
        attn, _ = self.attn(q, k, x, need_weights=False)
        y = spatial_tokens + attn
        return y + self.mlp(self.norm2(y))


class FSSM(nn.Module):
    def __init__(self, channels: int, heads: int = 4):
        super().__init__()
        self.block = MHS3A(channels, heads=heads)

    def forward(self, x_spa: torch.Tensor, channel_weight: torch.Tensor) -> torch.Tensor:
        b, c, h, w = x_spa.shape
        tokens = x_spa.flatten(2).transpose(1, 2)
        weights = channel_weight.flatten(1).unsqueeze(1)
        out = self.block(tokens, weights)
        return out.transpose(1, 2).reshape(b, c, h, w)


class S2DBFT(nn.Module):
    def __init__(self, in_channels: int, num_classes: int, patch_size: int = 11, hidden_dim: int = 64, heads: int = 4):
        super().__init__()
        self.spaem = SPAEM(in_channels, hidden_dim)
        self.speem = SPEEM(in_channels, hidden_dim)
        self.sam = SpectralAttentionModule(hidden_dim)
        self.fssm = FSSM(hidden_dim, heads=heads)
        self.spa_align = nn.Conv2d(hidden_dim, hidden_dim, 1)
        self.alpha_logit = nn.Parameter(torch.zeros(1))
        self.classifier = nn.Sequential(
            nn.BatchNorm2d(hidden_dim),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Linear(hidden_dim, num_classes),
        )

    def forward(self, x: torch.Tensor, return_features: bool = False):
        x_spa = self.spaem(x)
        x_spe = self.speem(x)
        x_sam, weights = self.sam(x_spe)
        x_fssm = self.fssm(x_spa, weights)
        x1 = x_fssm + self.spa_align(x_spa)
        x2 = x_sam + x_spe
        alpha = torch.sigmoid(self.alpha_logit)
        fused = alpha * x1 + (1.0 - alpha) * x2
        logits = self.classifier(fused)
        if return_features:
            return logits, {"features": torch.flatten(F.adaptive_avg_pool2d(fused, 1), 1)}
        return logits
