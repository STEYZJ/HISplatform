#model.py
import torch
import torch.nn as nn
import torch.nn.functional as F
import math
from vit_gcn import SpectralConv1D  # ✅ 添加导入
from vit_gcn import ViT  # ✅ 引入 ViT

device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")

class SpatialAttention(nn.Module):
    def __init__(self, in_features):
        super().__init__()
        self.query = nn.Linear(in_features, in_features, bias=False)
        self.key = nn.Linear(in_features, in_features, bias=False)
        self.value = nn.Linear(in_features, in_features, bias=False)
        self.scale = in_features ** -0.5

    def forward(self, x):
        Q = self.query(x)
        K = self.key(x)
        V = self.value(x)
        attn_scores = torch.matmul(Q, K.transpose(-2, -1)) * self.scale
        attn_weights = torch.softmax(attn_scores, dim=-1)
        output = torch.matmul(attn_weights, V)
        output += x
        return output, attn_weights

class HGNNPLayer(nn.Module):
    def __init__(self, input_dim, output_dim, W_e, Hyperedge, H, D_v, D_e):
        super(HGNNPLayer, self).__init__()
        self.W_e = W_e
        self.e = Hyperedge
        self.H = H
        self.D_v = D_v
        self.D_e = D_e
        self.BN = nn.BatchNorm1d(input_dim)
        self.Activition = nn.LeakyReLU()
        self.theta = nn.Parameter(torch.Tensor(input_dim, output_dim))
        self.spatial_attention = SpatialAttention(output_dim)
        self.reset_parameters()

    def reset_parameters(self):
        stdv = 1. / math.sqrt(self.theta.size(1))
        self.theta.data.uniform_(-stdv, stdv)

    def forward(self, X):
        S = self.BN(X)
        D_e = torch.where(self.D_e != 0, torch.pow(self.D_e, -1), self.D_e)
        D_v = torch.where(self.D_v != 0, torch.pow(self.D_v, -1), self.D_v)
        W = self.W_e
        Y = torch.mm(torch.mm(torch.mm(W, D_e), self.H.T), S)
        output = torch.mm(torch.mm(torch.mm(D_v, self.H), Y), self.theta)
        output = self.Activition(output)
        output, attn_weights = self.spatial_attention(output)
        output = F.dropout(output, p=0.5, training=self.training)
        return output, attn_weights

def build_topk_tokens_chunked(hgcn_output: torch.Tensor, top_k: int = 9, chunk_size: int = 1024):
    N, dim = hgcn_output.shape
    top_k = max(1, min(top_k, N))
    normalized = F.normalize(hgcn_output, p=2, dim=-1)
    token_sequences = []
    for start in range(0, N, chunk_size):
        end = min(start + chunk_size, N)
        chunk = normalized[start:end]  # [chunk, dim]
        sim = torch.matmul(chunk, normalized.T)  # [chunk, N]
        _, topk_idx = torch.topk(sim, k=top_k, dim=-1)
        for i in range(end - start):
            token = hgcn_output.index_select(0, topk_idx[i])
            token_sequences.append(token.unsqueeze(0))
    return torch.cat(token_sequences, dim=0)


class HGCN_MHF(nn.Module):
    def __init__(
        self,
        height,
        width,
        channel,
        class_count,
        Q,
        W_e,
        Hyperedge,
        H,
        D_v,
        D_e,
        key_pixel_ratio=0.5,
        top_k=9,
        token_chunk_size=1024,
    ):
        super(HGCN_MHF, self).__init__()
        self.class_count = class_count
        self.channel = channel
        self.height = height
        self.width = width
        self.key_pixel_ratio = key_pixel_ratio
        self.top_k = top_k
        self.token_chunk_size = token_chunk_size
        self.Q = Q
        self.H = H
        self.Hyperedge = Hyperedge
        self.D_v = D_v
        self.D_e = D_e
        self.norm_col_Q = Q / (torch.sum(Q, 0, keepdim=True))
        self.w = W_e

        mid_channel = 128
        out_channel = 64  # ViT 需要输入与此匹配

        self.spectral_encoder = SpectralConv1D(
            in_channels=self.channel,  # 原始频谱通道（PCA后约30）
            out_channels=mid_channel  # 输出给 HGCN 的维度（128）
        )

        layers_count = 2
        self.HGCN_Branch = nn.Sequential()
        for i in range(layers_count):
            if i < layers_count - 1:
                self.HGCN_Branch.add_module(
                    f'HGCN_Branch{i}',
                    HGNNPLayer(mid_channel, mid_channel, self.w, self.Hyperedge, self.H, self.D_v, self.D_e)
                )
            else:
                self.HGCN_Branch.add_module(
                    f'HGCN_Branch{i}',
                    HGNNPLayer(mid_channel, out_channel, self.w, self.Hyperedge, self.H, self.D_v, self.D_e)
                )

        # ✅ 串联 ViT
        self.vit = ViT(
            n_gcn=64,  # ✅ 与 HGCN 输出维度一致
            num_patches=top_k,
            num_classes=class_count,
            dim=64,  # ✅ 保持一致！不要写成 16！
            depth=2,
            heads=4,
            mlp_dim=128,
            dropout=0.1,
            emb_dropout=0.1,
            mode='ViT'
        )
        self.aux_head = nn.Linear(out_channel, self.class_count)

    def select_key_pixels(self, hgcn_output, attn_weight, ratio=0.5, alpha=0.5):
        # Step 1: 特征范数
        feature_norm = torch.norm(hgcn_output, dim=1)  # [N]
        # Step 2: attention 权重
        attn_score = attn_weight  # [N]，已在 forward 中计算好
        # 将超像素注意力映射回像素
        pixel_attn_score = torch.matmul(self.Q, attn_score.unsqueeze(1)).squeeze(1)  # [H*W]
        score = alpha * feature_norm + (1 - alpha) * pixel_attn_score  # [H*W]
        # Step 4: Top-k
        num_select = max(1, int(ratio * len(score)))
        indices = torch.topk(score, k=num_select)[1]
        return indices, hgcn_output[indices]

    def forward(self, x):
        h, w, c = x.shape
        x_flat = x.reshape([h * w, -1])
        x_flat = self.spectral_encoder(x_flat)  # 使用残差卷积编码频谱特征
        superpixels_flat = torch.mm(self.norm_col_Q.t(), x_flat)

        H_hg = superpixels_flat
        attn_all = []
        for layer in self.HGCN_Branch:
            H_hg, attn = layer(H_hg)
            attn_all.append(attn)

        attn_last = attn_all[-1]  # shape: [N, N]
        attn_weight = attn_last.mean(dim=1)  # shape: [N]
        HGCN_result = torch.matmul(self.Q, H_hg)

        # 全像素预测
        hgcn_logits = self.aux_head(HGCN_result)

        # 关键像素选择 + ViT 推理
        indices, selected_features = self.select_key_pixels(
            HGCN_result,
            attn_weight,
            ratio=self.key_pixel_ratio,
            alpha=0.6,
        )
        tokens = build_topk_tokens_chunked(
            selected_features,
            top_k=self.top_k,
            chunk_size=self.token_chunk_size,
        )
        vit_out = self.vit(tokens)

        # 残差融合
        final_logits = hgcn_logits.clone()
        final_logits[indices] = vit_out
        final_logits = final_logits + 0.5 * hgcn_logits
        return F.softmax(final_logits, dim=-1)
