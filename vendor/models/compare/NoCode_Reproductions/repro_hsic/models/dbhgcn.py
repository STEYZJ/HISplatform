from typing import Optional, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from skimage.segmentation import slic
from sklearn.decomposition import PCA


def _grid_superpixels(height: int, width: int, n_segments: int) -> np.ndarray:
    side = max(1, int(np.sqrt((height * width) / max(n_segments, 1))))
    rows = np.arange(height)[:, None] // side
    cols = np.arange(width)[None, :] // side
    return (rows * (cols.max() + 1) + cols).astype(np.int64)


def make_superpixels(cube: np.ndarray, n_segments: int = 300, compactness: float = 10.0) -> np.ndarray:
    try:
        pca = PCA(n_components=min(3, cube.shape[-1]), random_state=0)
        rgb = pca.fit_transform(cube.reshape(-1, cube.shape[-1])).reshape(cube.shape[0], cube.shape[1], -1)
        rgb = (rgb - rgb.min()) / max(float(rgb.max() - rgb.min()), 1e-6)
        labels = slic(rgb, n_segments=n_segments, compactness=compactness, start_label=0, channel_axis=-1)
        return labels.astype(np.int64)
    except Exception:
        return _grid_superpixels(cube.shape[0], cube.shape[1], n_segments)


def superpixel_features(image_features: np.ndarray, superpixels: np.ndarray) -> Tuple[torch.Tensor, torch.Tensor]:
    h, w, c = image_features.shape
    flat_features = image_features.reshape(-1, c)
    flat_sp = superpixels.reshape(-1)
    num_nodes = int(flat_sp.max()) + 1
    q = np.zeros((h * w, num_nodes), dtype=np.float32)
    q[np.arange(h * w), flat_sp] = 1.0
    counts = np.maximum(q.sum(axis=0, keepdims=True), 1.0)
    q_norm = q / counts
    nodes = q_norm.T @ flat_features
    return torch.from_numpy(nodes.astype(np.float32)), torch.from_numpy(q.astype(np.float32))


def adjacency_from_superpixels(superpixels: np.ndarray) -> np.ndarray:
    n = int(superpixels.max()) + 1
    adj = np.eye(n, dtype=np.float32)
    for shift in [(1, 0), (0, 1)]:
        a = superpixels[:-shift[0] or None, :-shift[1] or None]
        b = superpixels[shift[0]:, shift[1]:]
        mask = a != b
        adj[a[mask], b[mask]] = 1.0
        adj[b[mask], a[mask]] = 1.0
    return adj


def incidence_from_adjacency(adj: np.ndarray, node_features: torch.Tensor, k_neighbors: int = 8, hops: int = 2) -> torch.Tensor:
    n = adj.shape[0]
    reach = adj.copy()
    frontier = adj.copy()
    for _ in range(2, hops + 1):
        frontier = (frontier @ adj > 0).astype(np.float32)
        reach = np.maximum(reach, frontier)
    features = F.normalize(node_features, dim=1)
    sim = (features @ features.t()).detach().cpu().numpy()
    hyperedges = []
    for i in range(n):
        candidates = np.flatnonzero(reach[i] > 0)
        candidates = candidates[candidates != i]
        if candidates.size == 0:
            hyperedges.append([i])
            continue
        order = candidates[np.argsort(sim[i, candidates])[::-1]]
        hyperedges.append(np.unique(np.concatenate([[i], order[:k_neighbors]])))
    h = np.zeros((n, len(hyperedges)), dtype=np.float32)
    for edge_id, nodes in enumerate(hyperedges):
        h[nodes, edge_id] = 1.0
    return torch.from_numpy(h)


class HypergraphConv(nn.Module):
    def __init__(self, in_dim: int, out_dim: int):
        super().__init__()
        self.linear = nn.Linear(in_dim, out_dim, bias=False)

    def forward(self, x: torch.Tensor, incidence: torch.Tensor) -> torch.Tensor:
        dv = incidence.sum(dim=1).clamp_min(1.0)
        de = incidence.sum(dim=0).clamp_min(1.0)
        x = self.linear(x)
        edge = incidence.t() @ (x / dv.unsqueeze(1))
        node = incidence @ (edge / de.unsqueeze(1))
        return node


class SSRFM(nn.Module):
    def __init__(self, in_dim: int, hidden_dim: int, paths: int = 4):
        super().__init__()
        self.encoder = nn.Sequential(nn.Linear(in_dim, hidden_dim // 2), nn.LeakyReLU(0.2, inplace=True))
        self.path_weights = nn.Parameter(torch.randn(paths, hidden_dim // 2))
        self.fuse = nn.Linear(hidden_dim // 2 + paths, hidden_dim)

    def forward(self, x: torch.Tensor, incidence: torch.Tensor) -> torch.Tensor:
        encoded = self.encoder(x)
        propagated = []
        for weight in self.path_weights:
            alpha = torch.softmax(encoded @ weight, dim=0).unsqueeze(1)
            edge = incidence.t() @ alpha
            node = incidence @ edge
            propagated.append(node)
        return self.fuse(torch.cat([encoded] + propagated, dim=1))


class BranchHGCN(nn.Module):
    def __init__(self, in_dim: int, hidden_dim: int, use_ssrfm: bool = False, paths: int = 4):
        super().__init__()
        self.pre = SSRFM(in_dim, hidden_dim, paths=paths) if use_ssrfm else nn.Linear(in_dim, hidden_dim)
        self.hg1 = HypergraphConv(hidden_dim, hidden_dim)
        self.bn1 = nn.BatchNorm1d(hidden_dim)
        self.hg2 = HypergraphConv(hidden_dim, hidden_dim)
        self.bn2 = nn.BatchNorm1d(hidden_dim)

    def forward(self, x: torch.Tensor, incidence: torch.Tensor) -> torch.Tensor:
        x = self.pre(x, incidence) if isinstance(self.pre, SSRFM) else self.pre(x)
        x = F.leaky_relu(self.bn1(self.hg1(x, incidence)), negative_slope=0.2, inplace=True)
        x = F.leaky_relu(self.bn2(self.hg2(x, incidence)), negative_slope=0.2, inplace=True)
        return x


class CrossAttentionFusion(nn.Module):
    def __init__(self, hidden_dim: int):
        super().__init__()
        self.q_sem = nn.Linear(hidden_dim, hidden_dim)
        self.k_hsi = nn.Linear(hidden_dim, hidden_dim)
        self.v_hsi = nn.Linear(hidden_dim, hidden_dim)
        self.q_hsi = nn.Linear(hidden_dim, hidden_dim)
        self.k_sem = nn.Linear(hidden_dim, hidden_dim)
        self.v_sem = nn.Linear(hidden_dim, hidden_dim)

    def forward(self, sem: torch.Tensor, hsi: torch.Tensor) -> torch.Tensor:
        scale = sem.size(1) ** -0.5
        sem_gate = torch.sigmoid((self.q_sem(sem) * self.k_hsi(hsi)).sum(dim=1, keepdim=True) * scale)
        hsi_gate = torch.sigmoid((self.q_hsi(hsi) * self.k_sem(sem)).sum(dim=1, keepdim=True) * scale)
        sem_out = sem + sem_gate * self.v_hsi(hsi)
        hsi_out = hsi + hsi_gate * self.v_sem(sem)
        return torch.cat([sem_out, hsi_out], dim=1)


class DBHGCN(nn.Module):
    def __init__(self, sem_dim: int, hsi_dim: int, num_classes: int, hidden_dim: int = 64, ssrfm_paths: int = 4):
        super().__init__()
        self.semantic_branch = BranchHGCN(sem_dim, hidden_dim, use_ssrfm=False)
        self.spectral_branch = BranchHGCN(hsi_dim, hidden_dim, use_ssrfm=True, paths=ssrfm_paths)
        self.fusion = CrossAttentionFusion(hidden_dim)
        self.head = nn.Linear(hidden_dim * 2, num_classes)
        self.sem_head = nn.Linear(hidden_dim, num_classes)
        self.hsi_head = nn.Linear(hidden_dim, num_classes)

    def forward(
        self,
        sem_nodes: torch.Tensor,
        hsi_nodes: torch.Tensor,
        incidence_sem: torch.Tensor,
        incidence_hsi: torch.Tensor,
        q_sem: torch.Tensor,
        q_hsi: torch.Tensor,
    ):
        sem = self.semantic_branch(sem_nodes, incidence_sem)
        hsi = self.spectral_branch(hsi_nodes, incidence_hsi)
        sem_px = q_sem @ sem
        hsi_px = q_hsi @ hsi
        fused = self.fusion(sem_px, hsi_px)
        return self.head(fused), self.sem_head(sem_px), self.hsi_head(hsi_px)


def build_dbhgcn_inputs(
    cube: np.ndarray,
    semantic_features: Optional[np.ndarray],
    num_classes: int,
    pca_dim: int = 3,
    n_segments: int = 300,
    k_neighbors: int = 8,
    hops: int = 2,
):
    h, w, c = cube.shape
    pca = PCA(n_components=min(pca_dim, c), random_state=0)
    pca_features = pca.fit_transform(cube.reshape(-1, c)).reshape(h, w, -1).astype(np.float32)
    if semantic_features is None:
        semantic_features = np.zeros((h, w, num_classes), dtype=np.float32)
    sem_image = np.concatenate([pca_features, semantic_features.astype(np.float32)], axis=-1)
    hsi_image = cube.astype(np.float32)

    sem_sp = make_superpixels(pca_features, n_segments=n_segments)
    hsi_sp = sem_sp
    sem_nodes, q_sem = superpixel_features(sem_image, sem_sp)
    hsi_nodes, q_hsi = superpixel_features(hsi_image, hsi_sp)
    adj = adjacency_from_superpixels(sem_sp)
    incidence_sem = incidence_from_adjacency(adj, sem_nodes, k_neighbors=k_neighbors, hops=hops)
    incidence_hsi = incidence_from_adjacency(adj, hsi_nodes, k_neighbors=k_neighbors, hops=hops)
    return sem_nodes, hsi_nodes, incidence_sem, incidence_hsi, q_sem, q_hsi
