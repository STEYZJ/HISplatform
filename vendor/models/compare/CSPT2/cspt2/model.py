"""CP-Transformer (CSPT) - independent reproduction from the paper.

Source: C. Yu, Y. Zhu, Y. Wang, E. Zhao, Q. Zhang, X. Lu,
"Concern With Center-Pixel Labeling: Center-Specific Perception Transformer
Network for Hyperspectral Image Classification", IEEE TGRS, vol. 63, 2025,
Art. no. 5514614, doi: 10.1109/TGRS.2025.3573233.

This file is written *only* from the paper text and figures; it deliberately
does not reuse the pre-existing ``对比模型/CSPT`` implementation.  Every
structural element is annotated with the place in the paper that motivates it:

  * Fig. 2   overall architecture (IPE -> 4 stages -> channel projections ->
             GAP -> classifier; stage stacking order)
  * Fig. 3 + Eqs. (1)-(7)   central-pixel focus attention (CFA)
  * Fig. 5 + Eqs. (8)-(10)  spectral saliency focus attention (SSFA)
  * Sec. II-C + Eqs. (11)-(12) hierarchical integration network (HIN)

Details that the paper does not pin down (channel rounding, group count of
the group-transposed convolution, between-stage projection, layer-norm
reduction axes, dropout placement) are marked ``REPRODUCTION ASSUMPTION`` and
listed in README.md.  They are engineering choices, not claims about the
original code (which is not public).
"""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


def _largest_divisor_at_most(value: int, cap: int) -> int:
    """Largest divisor of ``value`` that is <= ``cap`` (used for group convs).

    REPRODUCTION ASSUMPTION: the paper says the HIB uses a "group-transposed
    convolution" but never gives the group count.  We use the largest divisor
    of the channel width not exceeding 8, so that the transposed convolution
    is always valid and reasonably diverse.
    """
    value = int(value)
    cap = int(cap)
    if value <= 0:
        raise ValueError("channel count must be positive")
    for groups in range(min(cap, value), 0, -1):
        if value % groups == 0:
            return groups
    return 1


class LayerNorm2d(nn.Module):
    """Layer normalisation over the channel axis of a B x C x H x W map.

    The paper calls this a "2-D LayerNorm" (Sec. II-B for the CFA input and
    Sec. II-C for the HIN input) but does not define the reduction axes.

    REPRODUCTION ASSUMPTION: normalise the C-dim feature vector of every
    spatial position independently, which is the standard token-wise
    LayerNorm of transformer blocks applied to 2-D feature maps.
    """

    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.norm = nn.LayerNorm(int(channels), eps=float(eps))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x.permute(0, 2, 3, 1)
        x = self.norm(x)
        return x.permute(0, 3, 1, 2).contiguous()


class InitialPixelEmbedding(nn.Module):
    """IPE (Fig. 2, Sec. II-A).

    "one transposed convolution layer (ConvTrans2d) with a kernel size of
    1 x 1, a BatchNorm layer (BN), a Relu layer (Relu), and a maximum pooling
    layer (Maxpool)".  The output map feeds the first stage with C = B/2
    channels (Fig. 2 annotation "C=1/2B").

    REPRODUCTION ASSUMPTION: the 1x1 transposed convolution performs the
    B -> B/2 channel reduction of Fig. 2; the max-pool keeps the spatial size
    (kernel 3, stride 1, padding 1, as in the paper's "maintain the spatial
    size" design).
    """

    def __init__(self, in_bands: int, out_channels: int) -> None:
        super().__init__()
        self.embed = nn.ConvTranspose2d(int(in_bands), int(out_channels), kernel_size=1)
        self.norm = nn.BatchNorm2d(int(out_channels))
        self.act = nn.ReLU(inplace=True)
        self.pool = nn.MaxPool2d(kernel_size=3, stride=1, padding=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.embed(x)
        x = self.norm(x)
        x = self.act(x)
        return self.pool(x)


class CentralPixelFocusAttention(nn.Module):
    """CFA module (Fig. 3, Eqs. (1)-(7)).

    Forward flow:
        z      = LayerNorm2d(x)                       # Fig. 3 top block
        local  = BN(ConvTrans2d_{3x3}(z))             # Eq. (6), left branch
        k      = L2Normalize(ConvTrans2d_{1x1}(z))    # Eq. (2), middle branch
        q      = center vector of k                   # Eq. (1)
        d      = <k, q>  (spatial similarity map)     # Eq. (3)
        x_f1   = Softsign(d) * v,  v = ConvTrans2d_{1x1}(z)   # Eqs. (4)-(5)
        x_cfa  = drop(x_f1 + local)                   # Eq. (7)

    The paper's Fig. 3 draws a single LayerNorm at the module input, from
    which all three branches (local / key / value) start; that is what this
    implementation does.
    """

    def __init__(self, channels: int, dropout: float = 0.3) -> None:
        super().__init__()
        channels = int(channels)
        self.norm = LayerNorm2d(channels)
        # Local projection: 3x3 transposed convolution + BatchNorm (Eq. (6)).
        self.local = nn.Sequential(
            nn.ConvTranspose2d(channels, channels, kernel_size=3, stride=1, padding=1),
            nn.BatchNorm2d(channels),
        )
        # k_cfa and v_cfa: 1x1 transposed convolutions (Sec. II-A text).
        self.key_proj = nn.ConvTranspose2d(channels, channels, kernel_size=1)
        self.value_proj = nn.ConvTranspose2d(channels, channels, kernel_size=1)
        self.drop = nn.Dropout(float(dropout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        z = self.norm(x)

        local = self.local(z)  # Eq. (6)

        k = self.key_proj(z)
        k = F.normalize(k, p=2, dim=1, eps=1e-12)  # Eq. (2)

        h, w = int(k.shape[-2]), int(k.shape[-1])
        q = k[:, :, h // 2, w // 2].unsqueeze(-1).unsqueeze(-1)  # Eq. (1)

        similarity = (k * q).sum(dim=1, keepdim=True)  # Eq. (3)
        weights = F.softsign(similarity)  # Eq. (4)

        v = self.value_proj(z)
        attention = weights * v  # Eq. (5)

        return self.drop(attention + local)  # Eq. (7)


class SpectralSaliencyFocusAttention(nn.Module):
    """SSFA module (Fig. 5, Eqs. (8)-(10)).

    Forward flow:
        x'  = GlobalAveragePool(x)                  # average spectral vectors
        z   = LayerNorm1d(x')                       # 1-D LayerNorm
        q   = z, k = z                              # Fig. 5: one LN feeds q and k
        v   = ConvTranspose1d(x')                   # channel interaction
        r   = q k^T / Diag(k k^T)                   # Eq. (8)
        w   = Softmax(r) v                          # Eq. (9)
        x_J = x + x * w                             # Eq. (10)

    The attention matrix r is b x b where b is the *batch* size: Eq. (8) and
    the surrounding text say "b denotes the batch number", and Fig. 5 labels
    q as b x c, k as c x b and the saliency matrix as b x b.  This is a
    paper-faithful design (the CSPT baseline is therefore only comparable
    when the evaluation batch size is fixed; this harness always evaluates
    with the training batch size).
    """

    def __init__(self, channels: int, eps: float = 1e-6) -> None:
        super().__init__()
        channels = int(channels)
        self.eps = float(eps)
        self.gap = nn.AdaptiveAvgPool2d(1)
        self.norm = nn.LayerNorm(channels, eps=float(eps))  # 1-D LayerNorm
        self.value_proj = nn.ConvTranspose1d(channels, channels, kernel_size=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        features = self.gap(x).flatten(1)  # b x c, average spectral vector x'
        z = self.norm(features)

        # Fig. 5: a single LayerNorm produces both q^ssfa and k^ssfa.
        q = z
        k = z

        qk = torch.matmul(q, k.t())  # (b, b): q_i . k_j
        kk = (k * k).sum(dim=1)  # (b,): Diag(k k^T)
        r = qk / (kk.unsqueeze(0) + self.eps)  # Eq. (8), column scaling

        v = self.value_proj(features.unsqueeze(-1)).squeeze(-1)  # b x c
        w = torch.softmax(r, dim=-1) @ v  # Eq. (9)

        return x + x * w.unsqueeze(-1).unsqueeze(-1)  # Eq. (10)


class HierarchicalIntegrationBlock(nn.Module):
    """One HIB: ``LayerNorm(Gelu(ConvTrans(x)))`` (Eq. (11)).

    The paper only says "transposed convolution" (Sec. II-C, Fig. 2 legend)
    and does not give a kernel size; a 3x3 kernel with stride 1 / padding 1
    keeps the spatial size (the design goal of every module in Fig. 2) and is
    the standard default for ``ConvTranspose2d``.  A 1x1 kernel would make the
    HIN a purely channel-wise block, which contradicts "integrate spatial-
    spectral features" and the paper's comparison with 3x3 residual blocks.
    """

    def __init__(self, channels: int) -> None:
        super().__init__()
        channels = int(channels)
        groups = _largest_divisor_at_most(channels, 8)
        self.conv = nn.ConvTranspose2d(
            channels, channels, kernel_size=3, stride=1, padding=1, groups=groups
        )
        self.act = nn.GELU()
        self.norm = LayerNorm2d(channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.norm(self.act(self.conv(x)))


class HierarchicalIntegrationNetwork(nn.Module):
    """HIN module (Sec. II-C, Eqs. (11)-(12)).

    x_in  = LayerNorm2d(x)
    x_p   = HIB_p(x_{p-1}), p = 1..3
    x_til = drop(x_3 + x_in)
    """

    def __init__(self, channels: int, dropout: float = 0.3, num_blocks: int = 3) -> None:
        super().__init__()
        channels = int(channels)
        self.norm_in = LayerNorm2d(channels)
        self.blocks = nn.ModuleList(
            [HierarchicalIntegrationBlock(channels) for _ in range(int(num_blocks))]
        )
        self.drop = nn.Dropout(float(dropout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x_in = self.norm_in(x)  # initial feature map x_in^g
        h = x_in
        for block in self.blocks:
            h = block(h)
        return self.drop(h + x_in)  # Eq. (12)


class AddNorm(nn.Module):
    """The "Add&Norm" block drawn in Fig. 2 (residual add, then LayerNorm).

    REPRODUCTION ASSUMPTION: the figure labels the block "Add&Norm", so the
    addition happens first and the normalisation second:
    ``out = LayerNorm(residual + update)``.
    """

    def __init__(self, channels: int) -> None:
        super().__init__()
        self.norm = LayerNorm2d(int(channels))

    def forward(self, residual: torch.Tensor, update: torch.Tensor) -> torch.Tensor:
        return self.norm(residual + update)


class ChannelProjection(nn.Module):
    """Thin block drawn between stages in Fig. 2 ("C=1/4B", "C=1/6B", ...).

    The paper only says "gradually decrease the channel number for the
    compression mapping of spectral information"; no layer is specified.

    REPRODUCTION ASSUMPTION: 1x1 transposed convolution + BatchNorm + GELU,
    mirroring the module style used elsewhere in the paper (ConvTrans + BN/GN
    + non-linearity).  The same block produces the final C=16 feature map.
    """

    def __init__(self, in_channels: int, out_channels: int) -> None:
        super().__init__()
        self.proj = nn.ConvTranspose2d(int(in_channels), int(out_channels), kernel_size=1)
        self.norm = nn.BatchNorm2d(int(out_channels))
        self.act = nn.GELU()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.act(self.norm(self.proj(x)))


class CPTransformerStage(nn.Module):
    """One stage of Fig. 2, bottom to top:

        CFA -> LayerNorm -> SSFA -> Add&Norm -> HIN -> Add&Norm

    The first Add&Norm adds the stage input to the SSFA output (the residual
    line in Fig. 2 starts at the stage input, below the CFA); the second adds
    the first Add&Norm output to the HIN output.
    """

    def __init__(self, channels: int, dropout: float = 0.3, num_hibs: int = 3) -> None:
        super().__init__()
        channels = int(channels)
        self.cfa = CentralPixelFocusAttention(channels, dropout=dropout)
        self.post_cfa_norm = LayerNorm2d(channels)
        self.ssfa = SpectralSaliencyFocusAttention(channels)
        self.add_norm_ssfa = AddNorm(channels)
        self.hin = HierarchicalIntegrationNetwork(
            channels, dropout=dropout, num_blocks=num_hibs
        )
        self.add_norm_hin = AddNorm(channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        cfa = self.cfa(x)
        ssfa = self.ssfa(self.post_cfa_norm(cfa))
        x1 = self.add_norm_ssfa(x, ssfa)
        hin = self.hin(x1)
        return self.add_norm_hin(x1, hin)


def default_stage_channels(in_bands: int, num_stages: int = 4) -> list:
    """Channel schedule of Fig. 2: B/2, B/4, B/6, B/8 (integer division).

    REPRODUCTION ASSUMPTION: the paper writes the schedule as fractions
    ``B/2 -> B/4 -> B/6 -> B/8 -> 16`` but never states the rounding rule.
    We use floor division (``B // k``), which reproduces the labels for even
    band counts and is the most natural integer reading of the figure.
    """
    in_bands = int(in_bands)
    if in_bands < 2:
        raise ValueError("CP-Transformer needs at least 2 spectral bands")
    divisors = (2, 4, 6, 8)
    channels = [max(1, in_bands // divisors[i]) for i in range(int(num_stages))]
    return channels


class CPTransformer(nn.Module):
    """Full CP-Transformer classifier (Fig. 2).

    Args:
        in_bands: number of input spectral bands (B in Fig. 2).
        num_classes: number of HSI classes.
        patch_size: spatial size of the input patch (only used for validation).
        dropout: dropout rate (paper default 0.3).
        num_stages: number of stages (paper uses four, Fig. 10 / Sec. III-D-2).
        num_hibs: HIBs per HIN (paper uses three, Sec. II-C).
        feature_dim: channel width of the final C=16 feature map.
    """

    def __init__(
        self,
        in_bands: int,
        num_classes: int,
        patch_size: int = 13,
        dropout: float = 0.3,
        num_stages: int = 4,
        num_hibs: int = 3,
        feature_dim: int = 16,
    ) -> None:
        super().__init__()
        self.in_bands = int(in_bands)
        self.num_classes = int(num_classes)
        self.patch_size = int(patch_size)
        self.dropout = float(dropout)
        self.num_stages = int(num_stages)
        self.num_hibs = int(num_hibs)
        self.feature_dim = int(feature_dim)

        channels = default_stage_channels(self.in_bands, self.num_stages)

        self.ipe = InitialPixelEmbedding(self.in_bands, channels[0])
        self.stages = nn.ModuleList(
            [
                CPTransformerStage(ch, dropout=self.dropout, num_hibs=self.num_hibs)
                for ch in channels
            ]
        )

        projections = []
        for index, ch in enumerate(channels):
            out_channels = channels[index + 1] if index + 1 < len(channels) else self.feature_dim
            projections.append(ChannelProjection(ch, out_channels))
        self.projections = nn.ModuleList(projections)

        self.gap = nn.AdaptiveAvgPool2d(1)
        self.classifier = nn.Linear(self.feature_dim, self.num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.dim() != 4:
            raise ValueError(f"expected B x C x H x W input, got shape {tuple(x.shape)}")
        x = self.ipe(x)  # IPE (Fig. 2)
        for stage, projection in zip(self.stages, self.projections):
            x = stage(x)
            x = projection(x)
        x = self.gap(x).flatten(1)  # GAP classifier
        return self.classifier(x)


def count_parameters(model: nn.Module) -> int:
    """Number of trainable parameters."""
    return int(sum(p.numel() for p in model.parameters() if p.requires_grad))
