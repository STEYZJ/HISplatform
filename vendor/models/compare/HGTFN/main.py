#main.py
import numpy as np
import scipy.io as sio
import matplotlib.pyplot as plt
import random
from sklearn import preprocessing
from skimage.segmentation import mark_boundaries
from sklearn import metrics
import time
import torch
import SLIC
import model
import os
import sys
import argparse
import json
from pathlib import Path
from sklearn.decomposition import PCA
from scipy.spatial.distance import cdist

# 1) 新增：导入 ListedColormap 并定义自定义颜色表
from matplotlib.colors import ListedColormap

print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "No GPU available")

COMPARISON_ROOT = Path(__file__).resolve().parents[1]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import DEFAULT_DATA_ROOT, DEFAULT_TRAIN_COUNT_PER_CLASS, REQUESTED_DATASETS, build_unified_split, load_dataset


DATASET_FLAGS = {
    "Botswana": 5,
    "PaviaU": 2,
    "KSC": 5,
    "WHU-Hi-LongKou": 4,
}


def build_argparser():
    parser = argparse.ArgumentParser(description="Run HGTFN with the unified HSI split protocol.")
    parser.add_argument("--dataset", default="PaviaU", choices=REQUESTED_DATASETS)
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--split-mode", default="auto", choices=["auto", "predefined", "stratified_fixed_count", "reference_protocol", "fixed_count"])
    parser.add_argument("--train-count-per-class", type=int, default=None)
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--seed-list", default="0,1333,3595")
    parser.add_argument("--val-ratio", type=float, default=0.0)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--epochs", type=int, default=300)
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--superpixel-scale", type=int, default=300)
    parser.add_argument("--pca-components", type=int, default=30)
    parser.add_argument("--key-pixel-ratio", type=float, default=0.5)
    parser.add_argument("--top-k", type=int, default=9)
    parser.add_argument("--token-chunk-size", type=int, default=1024)
    parser.add_argument("--eval-interval", type=int, default=10)
    parser.add_argument("--patience", type=int, default=10)
    parser.add_argument("--no-save-map", action="store_true")
    parser.add_argument("--no-save-segmentation", action="store_true")
    parser.add_argument("--patch-size", type=int, default=13, help="accepted for protocol consistency; HGTFN is graph-based")
    parser.add_argument("--output-root", default="result")
    return parser


args = build_argparser().parse_args()
results_dir = args.output_root
model_dir = os.path.join(args.output_root, "model")
os.makedirs(results_dir, exist_ok=True)
os.makedirs(model_dir, exist_ok=True)

my_colors = [
     'white', 'Coral', 'darkorange', 'gold', 'limegreen', 'green', 'LawnGreen', 'Turquoise', 'cyan', 'PowDerBlue','DeepSkyBlue', 'LightSkyBlue', 'mediumorchid', 'plum', 'HotPink', 'magenta', 'pink'
    ]
my_cmap = ListedColormap(my_colors)

def apply_pca(data, num_components=30):
    h, w, d = data.shape
    num_components = min(num_components, d)
    reshaped_data = data.reshape(-1, d)
    pca = PCA(n_components=num_components, whiten=True)
    pca_data = pca.fit_transform(reshaped_data)
    return pca_data.reshape(h, w, num_components)

device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
sample_type = ['ratio', 'same'][1]

for (FLAG, train_num, Scale) in [(
    DATASET_FLAGS[args.dataset],
    args.train_count_per_class or DEFAULT_TRAIN_COUNT_PER_CLASS[args.dataset],
    args.superpixel_scale,
)]:
    torch.cuda.empty_cache()
    OA_ALL = []
    AA_ALL = []
    KPP_ALL = []
    AVG_ALL = []
    Train_Time_ALL = []
    Test_Time_ALL = []

    if args.seed_list.strip():
        Seed_List = [int(seed.strip()) for seed in args.seed_list.split(",") if seed.strip()]
        Seed_List = Seed_List[: args.runs]
    else:
        Seed_List = [args.seed + idx for idx in range(args.runs)]
    data, gt = load_dataset(args.dataset, args.data_root)
    class_count = int(np.max(gt))
    learning_rate = args.learning_rate
    max_epoch = args.epochs
    dataset_name = args.dataset.replace("-", "_") + "_"

    h, w, d = data.shape
    data = data.reshape(-1, d)
    minMax = preprocessing.StandardScaler()
    data = minMax.fit_transform(data)
    data = data.reshape(h, w, d)

    pca_components = args.pca_components
    raw_data = data  # 保留原始图像用于可视化
    data = apply_pca(data, num_components=pca_components)  # PCA 降维

    superpixel_scale = Scale
    train_samples_per_class = train_num
    val_samples = class_count
    train_ratio = 0.01
    height, width, bands = data.shape
    m, n, d = height, width, bands

    # 自动适配可视化波段，防止 IndexError
    if raw_data.shape[2] >= 3:
        rgb_bands = [0, 1, 2]
    else:
        rgb_bands = list(range(raw_data.shape[2]))

    def GT_To_One_Hot(gt, class_count):
        gt_int = gt.astype(np.int64)
        one_hot = np.zeros((height, width, class_count), dtype=np.float32)
        valid = gt_int != 0
        one_hot[valid, gt_int[valid] - 1] = 1.0
        return one_hot

    def convert_A_to_list(A: np.ndarray):
        M, N = A.shape[0], A.shape[1]
        A_list = []
        for i in range(M):
            for j in range(i + 1, N):
                if A[i, j] != 0:
                    A_list.append(tuple([i, j]))
        return A_list

    pathset = []
    hopset = []

    def Get_k_hop(k_hop, n_graph):
        print(' Generating ', k_hop, ' hop HyperEdge')
        e = []
        SuperPixel_count = n_graph.shape[0]
        for center in range(SuperPixel_count):
            path = [center]
            e_hop = DFS_get_path(center, k_hop, path, n_graph)
            e_hop.insert(0, center)
            e.append(tuple(e_hop))
            pathset.clear()
            hopset.clear()
        return e

    def DFS_get_path(start_node, n_k, get_path, A):
        if len(get_path) == n_k + 1:
            pathset.append(get_path[:])
            k_hop = get_path[-1]
            if k_hop not in hopset:
                hopset.append(k_hop)
        else:
            sub_node = list(np.where(A[start_node] != 0)[0])
            for next_node in sub_node:
                if next_node not in get_path:
                    get_path.append(next_node)
                    DFS_get_path(next_node, n_k, get_path, A)
                    get_path.pop()
        return hopset

    def knn_neighbors(data, hop_graph, K=3):
        print(' From 2-hop Generating KNN HyperEdge K=', K)
        distances = torch.norm(data[:, None, :] - data[None, :, :], dim=2)
        e = []
        for i, graph in enumerate(hop_graph):
            if len(graph) > K:
                diss = distances[i, graph]
                knn_indices = torch.argsort(diss)[:K]
                e.append(tuple([graph[index] for index in knn_indices]))
            elif len(graph) <= K:
                e.append(graph)
        return e


    def generate_W_e(X: torch.Tensor, hyperedge, superpixel_center):
        print('Calculating W')
        X = np.asarray(X, dtype=np.float32)
        e = hyperedge
        w_spa = []
        w_fea = []

        superpixel_count = X.shape[0]
        centers = np.stack([superpixel_center[0], superpixel_center[1]], axis=1).astype(np.float32)
        spatial_distance = cdist(centers, centers, metric="euclidean")
        feature_distance = cdist(X, X, metric="sqeuclidean")

        sigma1 = max(float(np.mean(spatial_distance)), 1e-6)
        sigma2 = max(float(np.mean(feature_distance)), 1e-6)

        # ✅ 或者使用标准差（方案 B）
        # sigma1 = np.std(spatial_distance)
        # sigma2 = np.std(feature_distance)

        # 计算每条超边的权重
        for edge in e:
            edge = np.asarray(edge, dtype=np.int64)
            n = edge.shape[0]
            Distance_matrix = np.zeros((n, n))
            Similarity_matrix = np.zeros((n, n))
            for i in range(n):
                for j in range(n):
                    if i != j:
                        x = int(edge[i])
                        y = int(edge[j])
                        Distance_matrix[i, j] = spatial_distance[x, y]
                        Similarity_matrix[i, j] = feature_distance[x, y]
            Distance_matrix1 = np.exp(-Distance_matrix / (2 * sigma1 ** 2))
            Similarity_matrix1 = np.exp(-Similarity_matrix / (2 * sigma2 ** 2))
            np.fill_diagonal(Distance_matrix1, 0)
            np.fill_diagonal(Similarity_matrix1, 0)

            spatial_nonzero = max(len(np.where(Distance_matrix1 != 0)[0]), 1)
            feature_nonzero = max(len(np.where(Similarity_matrix1 != 0)[0]), 1)
            Spatial_Distance = np.sum(Distance_matrix1) / spatial_nonzero
            Similarity_Distance = np.sum(Similarity_matrix1) / feature_nonzero

            w_spa.append(Spatial_Distance)
            w_fea.append(Similarity_Distance)

        W_spa = torch.Tensor(w_spa)
        W_fea = torch.Tensor(w_fea)
        alpha = 0.5  # 可调，取值范围为 0~1（0表示全用feature距离，1表示全用空间距离）
        W = alpha * W_spa + (1 - alpha) * W_fea
        return W

    def cal_Dv_De(H: torch.Tensor):
        H_dense = H
        edge_degrees = torch.sum(H_dense, dim=0)
        node_degrees = torch.sum(H_dense, dim=-1)
        indices_edge = torch.arange(edge_degrees.size(0)).unsqueeze(0).repeat(2, 1).to(H.device)
        indices_node = torch.arange(node_degrees.size(0)).unsqueeze(0).repeat(2, 1).to(H.device)
        e_diag = torch.sparse_coo_tensor(indices_edge, edge_degrees,
                                         size=(edge_degrees.size(0), edge_degrees.size(0))).to_dense().to(device)
        v_diag = torch.sparse_coo_tensor(indices_node, node_degrees,
                                         size=(node_degrees.size(0), node_degrees.size(0))).to_dense().to(device)
        return e_diag, v_diag

    def build_incidence_matrix(nodes, hyperedges):
        n_nodes = len(nodes)
        n_hyperedges = len(hyperedges)
        incidence_matrix = torch.zeros((n_nodes, n_hyperedges), dtype=torch.float32)
        for j, hyperedge in enumerate(hyperedges):
            incidence_matrix[list(hyperedge), j] = 1.0
        return incidence_matrix

    ls = SLIC.Segment(data, class_count - 1, FLAG)
    tic0 = time.time()
    Q, S, A, Seg, x_center, y_center = ls.SLIC_Process(data, scale=superpixel_scale)
    superpixel_center = (x_center, y_center)
    toc0 = time.time()
    SLIC_Time = toc0 - tic0
    Q = torch.from_numpy(Q).to(device)
###################### 新增：超像素分割可视化 ###########################
# 根据不同数据集选择显示波段
    if FLAG == 1 or FLAG == 3:  # Indian Pines/Salinas
        rgb_bands = [50, 27, 17]
    elif FLAG == 2:  # PaviaU
        rgb_bands = [102, 56, 31]
    elif FLAG == 4:  # WHU-Hi-HongHu
        rgb_bands = [58, 28, 8]
    else:  # 其他数据集默认使用前三个波段
        rgb_bands = [0, 1, 2]

    # 创建RGB图像并进行归一化处理
    rgb_img = raw_data[:, :, rgb_bands].astype(np.float32)  # 正确变量名
    for i in range(3):
        min_val = np.min(rgb_img[:, :, i])
        max_val = np.max(rgb_img[:, :, i])
        if max_val > min_val:
            rgb_img[:, :, i] = (rgb_img[:, :, i] - min_val) / (max_val - min_val)
        else:
            rgb_img[:, :, i] = np.zeros_like(rgb_img[:, :, i])

# 生成超像素边界标注图
    if not args.no_save_segmentation:
        plt.figure(figsize=(10, 10))
        out = mark_boundaries(rgb_img, Seg, color=(1, 1, 0))  # 黄色边界
        plt.imshow(out)
        plt.xticks([])
        plt.yticks([])
        plt.title(f'Superpixel Segmentation (Scale={superpixel_scale})', fontsize=12)
        seg_filename = os.path.join(results_dir, f'{dataset_name}Seg_{superpixel_scale}.png')
        plt.savefig(seg_filename, bbox_inches='tight', dpi=300)
        plt.close()
#######################################################################
    print("SLIC costs time: {}".format(SLIC_Time))
    print("start generate hypergraph")

    if isinstance(A, np.ndarray):
        pass
    elif isinstance(A, torch.Tensor):
        A = A.cpu().numpy()

    hyperedges = []
    hyperedge_A = convert_A_to_list(A)
    hyperedges.extend(hyperedge_A)
    hyperedge_1hop = Get_k_hop(1, A)
    hyperedges.extend(hyperedge_1hop)

    S_tensor = torch.from_numpy(S)
    hyperedge_2hop = Get_k_hop(2, A)
    if FLAG == 1:
        knn_num = 3
    if FLAG == 2:
        knn_num = 3
    if FLAG == 3:
        knn_num = 9
    if FLAG == 4:
        knn_num = 3
    if FLAG == 5:
        knn_num = 3
    hyperedge_knn = knn_neighbors(S_tensor, hyperedge_2hop, K=knn_num)
    hyperedges.extend(hyperedge_knn)

    w_e = generate_W_e(S_tensor, hyperedges, superpixel_center)
    W = torch.diag(w_e)
    superpixel_count = S.shape[0]
    nodes = list(range(superpixel_count))
    incidence_mat_H = build_incidence_matrix(nodes, hyperedges)
    D_e, D_v = cal_Dv_De(incidence_mat_H)
    print("successfully generate hypergraph")
    A = torch.from_numpy(A).to(device)
    incidence_mat_H = incidence_mat_H.to(device)
    W = W.to(device)

    for curr_seed in Seed_List:
        random.seed(curr_seed)
        gt_reshape = np.reshape(gt, [-1])
        split = build_unified_split(
            gt,
            args.dataset,
            data_root=args.data_root,
            split_mode=args.split_mode,
            train_count_per_class=args.train_count_per_class,
            sample_size=args.sample_size,
            seed=curr_seed,
            val_ratio=float(args.val_ratio),
            use_train_as_val=True,
        )

        def flatten_coords(coords):
            coords = coords.astype(np.int64)
            if coords.size == 0:
                return np.empty((0,), dtype=np.int64)
            return coords[:, 0] * width + coords[:, 1]

        train_data_index = flatten_coords(split.train_coords)
        val_data_index = flatten_coords(split.val_coords)
        test_data_index = flatten_coords(split.test_coords)
        eval_val_data_index = val_data_index if len(val_data_index) > 0 else train_data_index
        val_samples = int(len(val_data_index))
        print(
            "unified split: dataset={} mode={} seed={} train={} val={} test={} patch={}".format(
                args.dataset,
                split.metadata.get("split_mode"),
                curr_seed,
                len(train_data_index),
                len(val_data_index),
                len(test_data_index),
                args.patch_size,
            )
        )

        train_samples_gt = np.zeros(gt_reshape.shape)
        train_samples_gt[train_data_index] = gt_reshape[train_data_index]

        test_samples_gt = np.zeros(gt_reshape.shape)
        test_samples_gt[test_data_index] = gt_reshape[test_data_index]

        Test_GT = np.reshape(test_samples_gt, [m, n])

        val_samples_gt = np.zeros(gt_reshape.shape)
        val_samples_gt[eval_val_data_index] = gt_reshape[eval_val_data_index]

        train_samples_gt = np.reshape(train_samples_gt, [height, width])
        test_samples_gt = np.reshape(test_samples_gt, [height, width])
        val_samples_gt = np.reshape(val_samples_gt, [height, width])

        train_samples_gt_onehot = GT_To_One_Hot(train_samples_gt, class_count)
        test_samples_gt_onehot = GT_To_One_Hot(test_samples_gt, class_count)
        val_samples_gt_onehot = GT_To_One_Hot(val_samples_gt, class_count)

        train_samples_gt_onehot = np.reshape(train_samples_gt_onehot, [-1, class_count]).astype(int)
        test_samples_gt_onehot = np.reshape(test_samples_gt_onehot, [-1, class_count]).astype(int)
        val_samples_gt_onehot = np.reshape(val_samples_gt_onehot, [-1, class_count]).astype(int)

        train_samples_gt = np.reshape(train_samples_gt, [m * n])
        test_samples_gt = np.reshape(test_samples_gt, [m * n])
        val_samples_gt = np.reshape(val_samples_gt, [m * n])
        train_label_mask = np.repeat((train_samples_gt[:, None] != 0), class_count, axis=1).astype(np.float32)
        test_label_mask = np.repeat((test_samples_gt[:, None] != 0), class_count, axis=1).astype(np.float32)
        val_label_mask = np.repeat((val_samples_gt[:, None] != 0), class_count, axis=1).astype(np.float32)

        print("seed:{}".format(str(curr_seed)))

        train_samples_gt = torch.from_numpy(train_samples_gt.astype(np.float32)).to(device)
        test_samples_gt = torch.from_numpy(test_samples_gt.astype(np.float32)).to(device)
        val_samples_gt = torch.from_numpy(val_samples_gt.astype(np.float32)).to(device)

        train_samples_gt_onehot = torch.from_numpy(train_samples_gt_onehot.astype(np.float32)).to(device)
        test_samples_gt_onehot = torch.from_numpy(test_samples_gt_onehot.astype(np.float32)).to(device)
        val_samples_gt_onehot = torch.from_numpy(val_samples_gt_onehot.astype(np.float32)).to(device)

        train_label_mask = torch.from_numpy(train_label_mask.astype(np.float32)).to(device)
        test_label_mask = torch.from_numpy(test_label_mask.astype(np.float32)).to(device)
        val_label_mask = torch.from_numpy(val_label_mask.astype(np.float32)).to(device)

        net_input = np.array(data, np.float32)
        net_input = torch.from_numpy(net_input.astype(np.float32)).to(device)

        net = model.HGCN_MHF(height, width, bands, class_count, Q, W_e=W,
                             Hyperedge=hyperedges, H=incidence_mat_H, D_v=D_v, D_e=D_e,
                             key_pixel_ratio=args.key_pixel_ratio,
                             top_k=args.top_k,
                             token_chunk_size=args.token_chunk_size)
        print('参数量:' + str(sum(p.numel() for p in net.parameters())))
        net.to(device)


        def compute_loss(predict: torch.Tensor, real_label_onehot: torch.Tensor, real_label_mask: torch.Tensor):
            real_labels = real_label_onehot
            we = -torch.mul(real_labels, torch.log(predict))
            we = torch.mul(we, real_label_mask)
            pool_cross_entropy = torch.sum(we)
            return pool_cross_entropy

        zeros = torch.zeros([m * n]).to(device).float()

        def evaluate_performance(network_output, train_samples_gt, train_samples_gt_onehot,
                                 require_AA_KPP=False, printFlag=True):
            if not require_AA_KPP:
                with torch.no_grad():
                    available_label_idx = (train_samples_gt != 0).float()
                    available_label_count = available_label_idx.sum()
                    correct_prediction = torch.where(
                        torch.argmax(network_output, 1) == torch.argmax(train_samples_gt_onehot, 1),
                        available_label_idx, zeros).sum()
                    OA = correct_prediction.cpu() / available_label_count
                    return OA
            else:
                with torch.no_grad():
                    available_label_idx = (train_samples_gt != 0).float()
                    available_label_count = available_label_idx.sum()
                    correct_prediction = torch.where(
                        torch.argmax(network_output, 1) == torch.argmax(train_samples_gt_onehot, 1),
                        available_label_idx, zeros).sum()
                    OA = correct_prediction.cpu() / available_label_count
                    OA = OA.cpu().numpy()

                    output_data = network_output.cpu().numpy()
                    train_samples_gt = train_samples_gt.cpu().numpy()
                    output_data = np.reshape(output_data, [m * n, class_count])
                    idx = np.argmax(output_data, axis=-1) + 1
                    valid_train = train_samples_gt != 0
                    train_label_ids = train_samples_gt[valid_train].astype(np.int64) - 1
                    train_hits = (idx[valid_train] == train_samples_gt[valid_train]).astype(np.float32)
                    count_perclass = np.bincount(train_label_ids, minlength=class_count).astype(np.float32)
                    correct_perclass = np.bincount(train_label_ids, weights=train_hits, minlength=class_count).astype(np.float32)
                    test_AC_list = correct_perclass / (count_perclass + 1e-6)
                    test_AA = np.average(test_AC_list)

                    test_gt_flat = Test_GT.reshape(-1)
                    valid_test = test_gt_flat != 0
                    test_pre_label_list = idx[valid_test]
                    test_real_label_list = test_gt_flat[valid_test]
                    kappa = metrics.cohen_kappa_score(test_pre_label_list.astype(np.int16),
                                                      test_real_label_list.astype(np.int16))
                    test_kpp = kappa

                    if printFlag:
                        print("test OA=", OA, "AA=", test_AA, 'kpp=', test_kpp)
                        print('acc per class:')
                        print(test_AC_list)

                    OA_ALL.append(OA)
                    AA_ALL.append(test_AA)
                    KPP_ALL.append(test_kpp)
                    AVG_ALL.append(test_AC_list)

                    f = open(os.path.join(results_dir, dataset_name + '_results.txt'), 'a+')
                    str_results = '\n======================' \
                                  + " learning rate=" + str(learning_rate) \
                                  + " epochs=" + str(max_epoch) \
                                  + " train number=" + str(train_num) \
                                  + " val num=" + str(val_samples) \
                                  + " ======================" \
                                  + "\nOA=" + str(OA) \
                                  + "\nAA=" + str(test_AA) \
                                  + '\nkpp=' + str(test_kpp) \
                                  + '\nacc per class:' + str(test_AC_list) + "\n"
                    f.write(str_results)
                    f.close()
                    return OA

        optimizer = torch.optim.Adam(net.parameters(), lr=learning_rate, weight_decay=1e-3)

        best_loss = 99999
        net.train()
        tic1 = time.perf_counter()
        early_stop_counter = 0
        patience = args.patience
        best_loss = 99999
        for i in range(max_epoch + 1):
            optimizer.zero_grad()


            output = net(net_input)
            loss = compute_loss(output, train_samples_gt_onehot, train_label_mask)
            loss.backward(retain_graph=False)
            optimizer.step()


            if i % args.eval_interval == 0:
                with torch.no_grad():
                    net.eval()

                    output = net(net_input)
                    trainloss = compute_loss(output, train_samples_gt_onehot, train_label_mask)
                    trainOA = evaluate_performance(output, train_samples_gt, train_samples_gt_onehot)
                    valloss = compute_loss(output, val_samples_gt_onehot, val_label_mask)
                    valOA = evaluate_performance(output, val_samples_gt, val_samples_gt_onehot)
                    print("{}\ttrain loss={}\t train OA={} val loss={}\t val OA={}".format(
                        str(i + 1), trainloss, trainOA, valloss, valOA))

                    if valloss < best_loss:
                        best_loss = valloss
                        torch.save(net.state_dict(), os.path.join(model_dir, "best_model.pt"))
                        early_stop_counter = 0
                        print('保存模型: 验证损失改进至', valloss.item())
                    else:
                        early_stop_counter += 1
                        print(f'验证损失未改进，计数器: {early_stop_counter}/{patience}')
                    if early_stop_counter >= patience:
                        print("⚠️ 早停触发：连续 {} 个周期验证损失未下降".format(patience))
                        break
                torch.cuda.empty_cache()
                net.train()
        toc1 = time.perf_counter()
        print("\n\n====================training done. starting evaluation...========================\n")
        training_time = toc1 - tic1
        Train_Time_ALL.append(training_time)

        torch.cuda.empty_cache()
        with torch.no_grad():
            net.load_state_dict(torch.load(os.path.join(model_dir, "best_model.pt")))
            net.eval()
            tic2 = time.perf_counter()

            output = net(net_input)
            toc2 = time.perf_counter()
            testloss = compute_loss(output, test_samples_gt_onehot, test_label_mask)
            testOA = evaluate_performance(output, test_samples_gt, test_samples_gt_onehot,
                                          require_AA_KPP=True, printFlag=False)
            print("{}\ttest loss={}\t test OA={}".format(str(i + 1), testloss, testOA))

            if not args.no_save_map:
                classification_map = torch.argmax(output, 1).reshape([height, width]).cpu().numpy()
                classification_map += 1
                classification_map[gt == 0] = 0
                plt.figure()
                plt.imshow(classification_map, cmap=my_cmap,
                           vmin=0, vmax=len(my_colors) - 1)
                plt.xticks([])
                plt.yticks([])
                plt.savefig(os.path.join(results_dir,
                                         'HGCN-MHF_' + dataset_name + str(train_num) +
                                         '_' + str(testOA) + '.png'),
                            bbox_inches='tight', dpi=300)
                plt.close()

            testing_time = toc2 - tic2
            Test_Time_ALL.append(testing_time)
        torch.cuda.empty_cache()
        del net

    OA_ALL = np.array(OA_ALL)
    AA_ALL = np.array(AA_ALL)
    KPP_ALL = np.array(KPP_ALL)
    AVG_ALL = np.array(AVG_ALL)
    Train_Time_ALL = np.array(Train_Time_ALL)
    Test_Time_ALL = np.array(Test_Time_ALL)

    print("\ntrain_num={}".format(train_num),
          "\n==============================================================================")
    print('OA=', np.mean(OA_ALL), '+-', np.std(OA_ALL))
    print('AA=', np.mean(AA_ALL), '+-', np.std(AA_ALL))
    print('Kpp=', np.mean(KPP_ALL), '+-', np.std(KPP_ALL))
    print('AVG=', np.mean(AVG_ALL, 0), '+-', np.std(AVG_ALL, 0))
    print("Average training time:{}".format(np.mean(Train_Time_ALL)))
    print("Average testing time:{}".format(np.mean(Test_Time_ALL)))

    f = open(os.path.join(results_dir, dataset_name + '_results.txt'), 'a+')
    str_results = '\n\n************************************************' \
                  + "\ntrain_num={}".format(train_num) \
                  + "\nknn_num={}".format(knn_num) \
                  + "\nscale={}".format(Scale) \
                  + '\nOA=' + str(np.mean(OA_ALL)) + '+-' + str(np.std(OA_ALL)) \
                  + '\nAA=' + str(np.mean(AA_ALL)) + '+-' + str(np.std(AA_ALL)) \
                  + '\nKpp=' + str(np.mean(KPP_ALL)) + '+-' + str(np.std(KPP_ALL)) \
                  + '\nAVG=' + str(np.mean(AVG_ALL, 0)) + '+-' + str(np.std(AVG_ALL, 0)) \
                  + "\nAverage training time:{}".format(np.mean(Train_Time_ALL)) \
                  + "\nAverage testing time:{}".format(np.mean(Test_Time_ALL))
    f.write(str_results)
    f.close()

    metrics_summary = {
        "oa": float(np.mean(OA_ALL) * 100.0),
        "aa": float(np.mean(AA_ALL) * 100.0),
        "kappa": float(np.mean(KPP_ALL) * 100.0),
        "oa_std": float(np.std(OA_ALL) * 100.0),
        "aa_std": float(np.std(AA_ALL) * 100.0),
        "kappa_std": float(np.std(KPP_ALL) * 100.0),
        "per_class_accuracy": (np.mean(AVG_ALL, 0) * 100.0).tolist(),
        "train_seconds": float(np.mean(Train_Time_ALL)),
        "test_seconds": float(np.mean(Test_Time_ALL)),
        "sample_count": int(len(test_data_index)) if "test_data_index" in locals() else 0,
    }
    summary = {
        "model": "HGTFN",
        "dataset": args.dataset,
        "data_root": args.data_root,
        "patch_size": int(args.patch_size),
        "split_mode": split.metadata.get("split_mode") if "split" in locals() else args.split_mode,
        "split_metadata": split.metadata if "split" in locals() else {},
        "train_count_per_class": int(train_num),
        "superpixel_scale": int(Scale),
        "pca_components": int(pca_components),
        "key_pixel_ratio": float(args.key_pixel_ratio),
        "top_k": int(args.top_k),
        "runs": int(args.runs),
        "epochs_requested": int(max_epoch),
        "test_metrics": metrics_summary,
    }
    with open(os.path.join(results_dir, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(results_dir, "metrics.json"), "w", encoding="utf-8") as handle:
        json.dump(metrics_summary, handle, ensure_ascii=False, indent=2)
