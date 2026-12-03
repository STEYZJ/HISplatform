#vit_gcn.py
import torch
import torch.nn as nn
import torch.nn.functional as F

device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
from einops import rearrange, repeat


def gain_neighborhood_band(x_train, band, band_patch, patch_all):
    nn = band_patch // 2
    pp = (patch_all) // 2
    x_train_band = torch.zeros((x_train.shape[0], patch_all * band_patch, band), dtype=float)  # 64*27*200

    x_train_band[:, nn * patch_all:(nn + 1) * patch_all, :] = x_train

    for i in range(nn):
        if pp > 0:
            x_train_band[:, i * patch_all:(i + 1) * patch_all, :i + 1] = x_train[:, :, band - i - 1:]
            x_train_band[:, i * patch_all:(i + 1) * patch_all, i + 1:] = x_train[:, :, :band - i - 1]
        else:
            x_train_band[:, i:(i + 1), :(nn - i)] = x_train[:, 0:1, (band - nn + i):]
            x_train_band[:, i:(i + 1), (nn - i):] = x_train[:, 0:1, :(band - nn + i)]

    for i in range(nn):
        if pp > 0:
            x_train_band[:, (nn + i + 1) * patch_all:(nn + i + 2) * patch_all, :band - i - 1] = x_train[:, :, i + 1:]
            x_train_band[:, (nn + i + 1) * patch_all:(nn + i + 2) * patch_all, band - i - 1:] = x_train[:, :, :i + 1]
        else:
            x_train_band[:, (nn + 1 + i):(nn + 2 + i), (band - i - 1):] = x_train[:, 0:1, :(i + 1)]
            x_train_band[:, (nn + 1 + i):(nn + 2 + i), :(band - i - 1)] = x_train[:, 0:1, (i + 1):]
    return x_train_band


class Residual(nn.Module):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def forward(self, x, **kwargs):
        return self.fn(x, **kwargs) + x


class PreNorm(nn.Module):
    def __init__(self, dim, fn):
        super().__init__()
        self.norm = nn.LayerNorm(dim)
        self.fn = fn

    def forward(self, x, **kwargs):
        return self.fn(self.norm(x), **kwargs)


class FeedForward(nn.Module):
    def __init__(self, dim, hidden_dim, dropout=0.):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(dim, hidden_dim),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim, dim),
            nn.Dropout(dropout)
        )

    def forward(self, x):
        return self.net(x)

class CAF(nn.Module):
    def __init__(self, dim, hidden_dim, dropout=0.):
        super().__init__()
        self.fc1 = nn.Linear(dim, hidden_dim)
        self.relu = nn.ReLU()
        self.global_context = nn.AdaptiveAvgPool1d(1)
        self.fc2 = nn.Linear(hidden_dim, dim)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x):  # x: [B, N, dim]
        residual = x
        x = self.fc1(x)
        x = self.relu(x)
        # Context modulation
        context = x.permute(0, 2, 1)                 # [B, dim, N]
        context = self.global_context(context)       # [B, dim, 1]
        context = context.permute(0, 2, 1)           # [B, 1, dim]
        x = x * context                              # [B, N, dim] × [B, 1, dim]
        x = self.fc2(x)
        x = self.dropout(x)
        return residual + x

class Attention(nn.Module):
    def __init__(self, dim, heads, dim_head, dropout):
        super().__init__()
        inner_dim = dim_head * heads
        self.heads = heads
        self.scale = dim_head ** -0.5

        self.to_qkv = nn.Linear(dim, inner_dim * 3, bias=False)
        self.to_out = nn.Sequential(
            nn.Linear(inner_dim, dim),
            nn.Dropout(dropout)
        )

    def forward(self, x, mask=None):
        b, n, _, h = *x.shape, self.heads

        qkv = self.to_qkv(x).chunk(3, dim=-1)
        q, k, v = map(lambda t: rearrange(t, 'b n (h d) -> b h n d', h=h), qkv)

        dots = torch.einsum('bhid,bhjd->bhij', q, k) * self.scale
        mask_value = -torch.finfo(dots.dtype).max

        # mask value: -inf
        if mask is not None:
            mask = F.pad(mask.flatten(1), (1, 0), value=True)
            assert mask.shape[-1] == dots.shape[-1], 'mask has incorrect dimensions'
            mask = mask[:, None, :] * mask[:, :, None]
            dots.masked_fill_(~mask, mask_value)
            del mask

        attn = dots.softmax(dim=-1)
        out = torch.einsum('bhij,bhjd->bhid', attn, v)
        out = rearrange(out, 'b h n d -> b n (h d)')
        out = self.to_out(out)
        return out


class Transformer(nn.Module):
    def __init__(self, dim, depth, heads, dim_head, mlp_head, dropout, num_channel, mode):
        super().__init__()

        self.layers = nn.ModuleList([])
        for _ in range(depth):
            if mode == 'CAF':
                ff_block = CAF(dim, mlp_head, dropout=dropout)
            else:
                ff_block = FeedForward(dim, mlp_head, dropout=dropout)

            self.layers.append(nn.ModuleList([
                Residual(PreNorm(dim, Attention(dim, heads=heads, dim_head=dim_head, dropout=dropout))),
                Residual(PreNorm(dim, ff_block))
            ]))

        self.mode = mode
        self.skipcat = nn.ModuleList([])
        for _ in range(depth - 2):
            self.skipcat.append(nn.Conv2d(num_channel + 1, num_channel + 1, [1, 2], 1, 0))

    def forward(self, x, mask=None):
        if self.mode == 'ViT':
            for attn, ff in self.layers:
                x = attn(x, mask=mask)
                x = ff(x)
        elif self.mode == 'CAF':
            last_output = []
            nl = 0
            for attn, ff in self.layers:
                last_output.append(x)
                if nl > 1:
                    x = self.skipcat[nl - 2](
                        torch.cat([x.unsqueeze(3), last_output[nl - 2].unsqueeze(3)], dim=3)).squeeze(3)
                x = attn(x, mask=mask)
                x = ff(x)
                nl += 1

        return x


class ViT(nn.Module):
    def __init__(self, n_gcn, num_patches, num_classes, dim, depth, heads, mlp_dim, pool='cls', channels=1, dim_head=16,
                 dropout=0., emb_dropout=0., mode='CAF'):
        super().__init__()

        patch_dim = n_gcn

        self.pos_embedding = nn.Parameter(torch.randn(1, 9, dim))  # 对于每个9-token序列

        self.cls_token = nn.Parameter(torch.randn(1, 1, dim))

        self.dropout = nn.Dropout(emb_dropout)
        self.transformer = Transformer(dim, depth, heads, dim_head, mlp_dim, dropout, num_patches, mode)

        self.pool = pool
        self.to_latent = nn.Identity()

        self.mlp_head = nn.Sequential(
            nn.LayerNorm(dim),
            nn.Linear(dim, num_classes)
        )

    def forward(self, x, mask=None):
        # 输入: [H*W, 9, 192]
        b, n, _ = x.shape
        pos = self.pos_embedding[:, :n].squeeze(0)  # [9, 192]
        x = x + pos.unsqueeze(0)  # [b, 9, 192]
        x = self.dropout(x)
        x = self.transformer(x, mask)
        x = x.mean(dim=1)  # 每像素 9 token 平均池化 → [b, 192]
        x = self.mlp_head(x)  # → [b, class_count]
        return x

class SpectralConv1D(nn.Module):
    def __init__(self, in_channels, out_channels, kernel_size=5):
        super(SpectralConv1D, self).__init__()
        self.pad = (kernel_size - 1) // 2
        self.conv = nn.Conv1d(1, 1, kernel_size=kernel_size, padding=self.pad, bias=False)
        self.bn = nn.BatchNorm1d(in_channels)  # 对通道维进行标准化
        self.relu = nn.ReLU(inplace=True)
        self.proj = nn.Linear(in_channels, out_channels)

    def forward(self, x):  # x: [N, in_channels]
        x_conv = self.conv(x.unsqueeze(1)).squeeze(1)  # [N, C]
        x_conv = self.bn(x_conv)
        x_conv = self.relu(x_conv)

        x_proj = self.proj(x)        # 原始频谱信息
        x_conv_proj = self.proj(x_conv)  # 卷积+激活后的信息
        return x_proj + x_conv_proj  # 残差融合


class neigh_Conv(nn.Module):
    def __init__(self, channel, neigh_number):
        super(neigh_Conv, self).__init__()
        self.neigh_Branch = nn.Sequential()
        self.neigh_number = neigh_number
        for i in range(channel - neigh_number + 1):
            self.neigh_Branch.add_module('neigh_Branch' + str(i),
                                         nn.Conv2d(neigh_number, 1, kernel_size=(1, 1), stride=1))

    def forward(self, x):
        batch, c, w, h = x.shape
        for i in range(c - self.neigh_number + 1):
            if i == 0:
                A = self.neigh_Branch[i](x[:, i:i + self.neigh_number, :, :])
            if i > 0:
                B = self.neigh_Branch[i](x[:, i:i + self.neigh_number, :, :])
                A = torch.cat((A, B), 1)
        return A


class neigh_Conv2(nn.Module):
    def __init__(self, channel, neigh_number):
        super(neigh_Conv2, self).__init__()
        self.neigh_Branch = nn.Sequential()
        self.neigh_number = neigh_number
        for i in range(channel):
            self.neigh_Branch.add_module('neigh_Branch' + str(i),
                                         nn.Conv2d(neigh_number, 1, kernel_size=(1, 1), stride=1))

    def forward(self, x):
        batch, c, w, h = x.shape
        start = int((self.neigh_number - 1) / 2)  # 3 1
        end = int(c - 1 - start)  # c-1
        for i in range(c):
            self_c = x[:, i, :, :]
            self_c = self_c.unsqueeze(1)
            if i == 0:
                A = self_c + self.neigh_Branch[i](x[:, i:i + self.neigh_number, :, :])  # [64 1 21 1]
            if i > 0:
                if i < start:
                    B = self_c + self.neigh_Branch[i](x[:, 0:self.neigh_number, :, :])  # [64 1 21 1]
                if i >= start and i <= end:
                    B = self_c + self.neigh_Branch[i](
                        x[:, (i - start):(i - start + self.neigh_number), :, :])  # [64 1 21 1]
                if i > end:
                    B = self_c + self.neigh_Branch[i](x[:, c - self.neigh_number:c, :, :])  # [64 1 21 1]
                A = torch.cat((A, B), 1)
        return A







