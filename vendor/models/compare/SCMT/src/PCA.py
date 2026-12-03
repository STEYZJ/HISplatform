from pathlib import Path
import sys

import numpy as np
import scipy.io as sio
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler
import torch

from utils import DATA_DIR, SRC_DIR

COMPARISON_ROOT = Path(__file__).resolve().parents[2]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import build_unified_split, load_dataset, split_to_masks

""" Training dataset"""

DEFAULT_EXTERNAL_DATA_DIR = Path("/data2/lzj/lab/Mamba_test/dataset")

DATA_SIGN_ALIASES = {
    "indian": "Indian",
    "indian_pines": "Indian",
    "indian-pines": "Indian",
    "indian pines": "Indian",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "pavia-u": "PaviaU",
    "pavia university": "PaviaU",
    "honghu": "Honghu",
    "honghuu": "Honghu",
    "honghu-10": "Honghu",
    "whu-hi-honghu": "Honghu",
    "whu_hi_honghu": "Honghu",
    "whu hi honghu": "Honghu",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "whu_hi_longkou": "WHU-Hi-LongKou",
    "whu hi longkou": "WHU-Hi-LongKou",
}

SPLIT_DIR_CANDIDATES = {
    "Indian": ["Indian", "IndianPines", "Indian_pines"],
    "PaviaU": ["PaviaU", "Pavia_U"],
    "Honghu": ["Honghu", "HongHu", "WHU-Hi-HongHu", "WHU_Hi_HongHu"],
}

SPLIT_FILE_CANDIDATES = {
    "Indian": ["Indian_10_1", "Indian_10", "IndianPines_10_1", "Indian_pines_10_1"],
    "PaviaU": ["PaviaU_10_1", "PaviaU_10", "Pavia_U_10_1"],
    "Honghu": ["Honghu_10_1", "Honghu_10", "HongHu_10_1", "WHU_Hi_HongHu_10_1", "WHU_Hi_HongHu_10"],
}

RAW_DIR_CANDIDATES = {
    "Indian": ["Indian_pines", "Indian", "IndianPines"],
    "PaviaU": ["PaviaU", "Pavia_U"],
    "Honghu": ["WHU-Hi-HongHu", "WHU_Hi_HongHu", "Honghu", "HongHu"],
}

RAW_HSI_FILE_CANDIDATES = {
    "Indian": ["Indian_pines_corrected.mat", "Indian_pines.mat"],
    "PaviaU": ["PaviaU.mat"],
    "Honghu": ["WHU_Hi_HongHu.mat"],
}

RAW_GT_FILE_CANDIDATES = {
    "Indian": ["Indian_pines_gt.mat"],
    "PaviaU": ["PaviaU_gt.mat"],
    "Honghu": ["WHU_Hi_HongHu_gt.mat"],
}


def canonicalize_data_sign(data_sign):
    normalized = str(data_sign).strip()
    return DATA_SIGN_ALIASES.get(normalized.lower(), normalized)


def _load_mat_file(file_path):
    return sio.loadmat(file_path)

class DataSetIter(torch.utils.data.Dataset):
    def __init__(self, _base_img, _base_labels, _index2pos, _margin, _patch_size, _append_dim, augment=True) -> None:
        self.base_img = _base_img
        self.base_labels = _base_labels
        self.index2pos = _index2pos
        self.size = len(_index2pos)

        self.margin = _margin
        self.patch_size = _patch_size
        self.append_dim = _append_dim
        self.augment = augment

    def __getitem__(self, index):
        start_x, start_y = self.index2pos[index]
        patch = self.base_img[start_x:start_x + 2 * self.margin + 1, start_y:start_y + 2 * self.margin + 1, :]
        if self.augment:
            temp = patch
            for i in range(np.random.randint(0, 4)):
                temp = np.transpose(temp, (1, 0, 2))  # 转置操作
                temp = np.flipud(temp)  # 垂直翻转操作
            patch = temp
        if self.append_dim:
            patch = np.expand_dims(patch, 0)  # [channel=1, h, w, spe]
            patch = patch.transpose((0, 3, 1, 2))  # [c, spe, h, w]
        else:
            patch = patch.transpose((2, 0, 1))  # [spe, h, w]
        label = self.base_labels[start_x, start_y] - 1
        return torch.FloatTensor(patch.copy()), torch.LongTensor(label.reshape(-1))[0]


    def __len__(self):
        return self.size


class HSIDataLoader(object):
    def __init__(self, param) -> None:
        self.data_param = param['data']
        self.train_count_per_class = self.data_param.get('train_count_per_class')
        self.random_seed = int(self.data_param.get('random_seed', self.data_param.get('seed', 0)))
        self.split_mode = self.data_param.get('split_mode')
        if self.split_mode is None:
            self.split_mode = 'stratified_fixed_count' if self.train_count_per_class else 'predefined_split'

        raw_data_path_prefix = self.data_param.get('data_path_prefix')
        if raw_data_path_prefix:
            data_path_prefix = Path(raw_data_path_prefix)
            if not data_path_prefix.is_absolute():
                data_path_prefix = (SRC_DIR / data_path_prefix).resolve()
        else:
            data_path_prefix = DEFAULT_EXTERNAL_DATA_DIR if self.split_mode == 'stratified_fixed_count' else DATA_DIR
        self.data_path_prefix = data_path_prefix
        self.data = None
        self.labels = None
        self.TR = None
        self.TE = None

        self.if_numpy = self.data_param.get('if_numpy', False)
        self.data_sign = canonicalize_data_sign(self.data_param.get('data_sign', 'Indian'))
        self.data_file = self.data_param.get('data_file', self.data_sign)
        self.data_dirname = self.data_param.get('data_dirname')
        self.hsi_file = self.data_param.get('hsi_file')
        self.gt_file = self.data_param.get('gt_file')
        self.patch_size = self.data_param.get('patch_size', 13)  # n * n
        self.remove_zeros = self.data_param.get('remove_zeros', True)
        self.test_ratio = self.data_param.get('test_ratio', 0.9)
        self.batch_size = self.data_param.get('batch_size', 256)
        self.none_zero_num = self.data_param.get('none_zero_num', 0)
        self.spectracl_size = self.data_param.get("spectral_size", 0)
        self.append_dim = self.data_param.get("append_dim", False)
        self.use_norm = self.data_param.get("use_norm", True)
        self.norm_type = self.data_param.get("norm_type", 'max_min')

    def load_split_data(self):
        valid_data_signs = ['Indian', 'PaviaU', 'Houston', 'Salinas', 'WH', 'Honghu', 'KSC', 'Botswana', 'LongKou', 'HanChuan', 'Xuzhou']
        assert self.data_sign in valid_data_signs
        data_path = self.resolve_split_data_path()

        all_data = _load_mat_file(data_path)
        data = all_data['input']
        TR = all_data['TR']  # train label
        TE = all_data['TE']  # test label
        labels = TR + TE
        return data, labels, TR, TE

    def resolve_split_data_path(self):
        dir_candidates = SPLIT_DIR_CANDIDATES.get(self.data_sign, [self.data_sign])
        file_candidates = [self.data_file]
        file_candidates.extend(SPLIT_FILE_CANDIDATES.get(self.data_sign, []))

        checked_paths = []
        seen = set()
        for dir_name in dir_candidates:
            for file_stem in file_candidates:
                candidate = self.data_path_prefix / dir_name / f"{file_stem}_split.mat"
                candidate_str = str(candidate)
                if candidate_str in seen:
                    continue
                seen.add(candidate_str)
                checked_paths.append(candidate)
                if candidate.exists():
                    return candidate

        checked_hint = "\n".join(f"  - {path}" for path in checked_paths)
        raise FileNotFoundError(
            f"Split dataset file not found for data_sign={self.data_sign}, data_file={self.data_file}.\n"
            f"Checked:\n{checked_hint}"
        )

    def resolve_raw_dataset_paths(self):
        dir_candidates = []
        if self.data_dirname:
            dir_candidates.append(self.data_dirname)
        dir_candidates.extend(RAW_DIR_CANDIDATES.get(self.data_sign, [self.data_sign]))

        hsi_candidates = []
        if self.hsi_file:
            hsi_candidates.append(self.hsi_file)
        hsi_candidates.extend(RAW_HSI_FILE_CANDIDATES.get(self.data_sign, []))

        gt_candidates = []
        if self.gt_file:
            gt_candidates.append(self.gt_file)
        gt_candidates.extend(RAW_GT_FILE_CANDIDATES.get(self.data_sign, []))

        checked_pairs = []
        seen = set()
        for dir_name in dir_candidates:
            dataset_dir = self.data_path_prefix / dir_name
            for hsi_name in hsi_candidates:
                for gt_name in gt_candidates:
                    hsi_path = dataset_dir / hsi_name
                    gt_path = dataset_dir / gt_name
                    pair_key = (str(hsi_path), str(gt_path))
                    if pair_key in seen:
                        continue
                    seen.add(pair_key)
                    checked_pairs.append((hsi_path, gt_path))
                    if hsi_path.exists() and gt_path.exists():
                        return hsi_path, gt_path

        checked_hint = "\n".join(f"  - {hsi_path} | {gt_path}" for hsi_path, gt_path in checked_pairs)
        raise FileNotFoundError(
            f"Raw dataset files not found for data_sign={self.data_sign}.\n"
            f"Checked:\n{checked_hint}"
        )

    def load_raw_hsi_and_gt(self):
        hsi_path, gt_path = self.resolve_raw_dataset_paths()
        hsi_mat = _load_mat_file(hsi_path)
        gt_mat = _load_mat_file(gt_path)

        hsi_key = next((key for key in hsi_mat.keys() if not key.startswith('__')), None)
        if hsi_key is None:
            raise KeyError(f'No valid HSI variable found in {hsi_path}')
        gt_key = next((key for key in gt_mat.keys() if 'gt' in key.lower()), None)
        if gt_key is None:
            gt_key = next((key for key in gt_mat.keys() if not key.startswith('__')), None)
        if gt_key is None:
            raise KeyError(f'No valid GT variable found in {gt_path}')

        data = np.asarray(hsi_mat[hsi_key], dtype=np.float32)
        labels = np.asarray(gt_mat[gt_key], dtype=np.int32).squeeze()
        if labels.ndim != 2:
            raise ValueError(f'Ground truth must be 2D, got shape={labels.shape} from {gt_path}')
        if data.ndim != 3:
            raise ValueError(f'HSI data must be 3D, got shape={data.shape} from {hsi_path}')
        if data.shape[:2] != labels.shape:
            raise ValueError(f'HSI and GT shape mismatch: data={data.shape}, gt={labels.shape}')
        return data, labels

    def build_fixed_count_masks(self, labels):
        if self.train_count_per_class is None or int(self.train_count_per_class) <= 0:
            raise ValueError('train_count_per_class must be a positive integer for fixed-count sampling')

        train_count_per_class = int(self.train_count_per_class)
        rng = np.random.default_rng(self.random_seed)
        TR = np.zeros_like(labels, dtype=np.int32)
        TE = np.zeros_like(labels, dtype=np.int32)

        class_ids = sorted(int(class_id) for class_id in np.unique(labels) if int(class_id) > 0)
        for class_id in class_ids:
            positions = np.argwhere(labels == class_id)
            class_count = int(positions.shape[0])
            if class_count < train_count_per_class:
                raise ValueError(
                    f'class {class_id} has only {class_count} samples, '
                    f'which is fewer than train_count_per_class={train_count_per_class}'
                )

            shuffled_positions = positions[rng.permutation(class_count)]
            train_positions = shuffled_positions[:train_count_per_class]
            test_positions = shuffled_positions[train_count_per_class:]
            TR[train_positions[:, 0], train_positions[:, 1]] = class_id
            if test_positions.size > 0:
                TE[test_positions[:, 0], test_positions[:, 1]] = class_id

        return TR, TE

    def load_data(self):
        requested_datasets = {'Botswana', 'PaviaU', 'KSC', 'WHU-Hi-LongKou'}
        if self.data_sign in requested_datasets or self.data_param.get('unified_split', False):
            dataset_name = self.data_param.get('dataset', self.data_sign)
            data_root = self.data_param.get('data_root', str(DEFAULT_EXTERNAL_DATA_DIR))
            ori_data, labels = load_dataset(dataset_name, data_root)
            split_mode = self.split_mode
            if split_mode == 'fixed_count':
                split_mode = 'stratified_fixed_count'
            split = build_unified_split(
                labels,
                dataset_name,
                data_root=data_root,
                split_mode=split_mode,
                train_count_per_class=self.data_param.get('train_count_per_class'),
                sample_size=self.data_param.get('sample_size'),
                seed=self.random_seed,
                val_ratio=float(self.data_param.get('val_ratio', 0.0)),
                use_train_as_val=True,
            )
            TR, _, TE = split_to_masks(split, labels.shape, one_based_labels=True)
            print(
                "[unified split] dataset=%s mode=%s train=%d val=%d test=%d patch=%s"
                % (
                    dataset_name,
                    split.metadata.get("split_mode"),
                    len(split.train_labels),
                    len(split.val_labels),
                    len(split.test_labels),
                    self.patch_size,
                )
            )
            return ori_data, labels, TR, TE

        if self.split_mode == 'stratified_fixed_count':
            ori_data, labels = self.load_raw_hsi_and_gt()
            TR, TE = self.build_fixed_count_masks(labels)
            return ori_data, labels, TR, TE

        ori_data, labels, TR, TE = self.load_split_data()
        return ori_data, labels, TR, TE

    def _padding(self, X, margin=2):
        w, h, c = X.shape
        new_x, new_h, new_c = w + margin * 2, h + margin * 2, c
        returnX = np.zeros((new_x, new_h, new_c))
        start_x, start_y = margin, margin
        returnX[start_x:start_x + w, start_y:start_y + h, :] = X
        return returnX

    def get_valid_num(self, y):
        tempy = y.reshape(-1)
        validy = tempy[tempy > 0]
        return validy.shape[0]

    def get_train_test_num(self, TR, TE):
        train_num, test_num = TR[TR > 0].reshape(-1).size, TE[TE > 0].reshape(-1).size
        print("train_num=%s, test_num=%s" % (train_num, test_num))
        return train_num, test_num

    def get_train_test_patches(self, X, y, TR, TE):
        windowSize = self.patch_size
        margin = int((windowSize - 1) / 2)
        zeroPaddedX = self._padding(X, margin=margin)

        trainX_index2pos = {}
        testX_index2pos = {}
        all_index2pos = {}

        patchIndex = 0
        trainIndex = 0
        testIndex = 0
        for r in range(margin, zeroPaddedX.shape[0] - margin):
            for c in range(margin, zeroPaddedX.shape[1] - margin):
                start_x, start_y = r - margin, c - margin
                temp_tr = TR[start_x, start_y]
                temp_te = TE[start_x, start_y]
                if temp_tr > 0 and temp_te > 0:
                    raise Exception("data error, find sample in trainset as well as testset.")

                if temp_tr > 0:  # train data
                    trainX_index2pos[trainIndex] = [start_x, start_y]
                    trainIndex += 1
                elif temp_te > 0:
                    testX_index2pos[testIndex] = [start_x, start_y]
                    testIndex += 1
                all_index2pos[patchIndex] = [start_x, start_y]
                patchIndex = patchIndex + 1
        return zeroPaddedX, y, trainX_index2pos, testX_index2pos, all_index2pos, margin, self.patch_size



    def applyPCA(self, X, numComponents=30):
        newX = np.reshape(X, (-1, X.shape[2]))
        pca = PCA(n_components=numComponents, whiten=True)
        newX = pca.fit_transform(newX)
        newX = np.reshape(newX, (X.shape[0], X.shape[1], numComponents))
        return newX

    def mean_var_norm(self, data):
        h, w, c = data.shape
        data = data.reshape(h * w, c)
        data = StandardScaler().fit_transform(data)
        data = data.reshape(h, w, c)
        return data

    def data_preprocessing(self, data):  # 对数据进行归一化
        '''
        1. normalization
        2. pca
        3. spectral filter
        data: [h, w, spectral]
        '''
        if self.norm_type == 'max_min':
            norm_data = np.zeros(data.shape)
            for i in range(data.shape[2]):
                input_max = np.max(data[:, :, i])
                input_min = np.min(data[:, :, i])
                denominator = input_max - input_min
                if denominator == 0:
                    norm_data[:, :, i] = 0
                else:
                    norm_data[:, :, i] = (data[:, :, i] - input_min) / denominator
        elif self.norm_type == 'mean_var':
            norm_data = self.mean_var_norm(data)
        else:
            norm_data = data
        pca_num = self.data_param.get('pca', 0)
        if pca_num > 0:
            pca_data = self.applyPCA(norm_data, min(int(self.data_param['pca']), norm_data.shape[2]))
            norm_data = pca_data
        if self.spectracl_size > 0:  # 按照给定的spectral size截取数据
            norm_data = norm_data[:, :, :self.spectracl_size]
        return norm_data

    def reconstruct_pred(self, y_pred):
        '''
        根据原始label信息 对一维预测结果重建图像
        y_pred: [h*w]
        return: pred: [h, w]
        '''
        h, w = self.labels.shape
        return y_pred.reshape((h, w))

    def prepare_data(self):

        self.data, self.labels, self.TR, self.TE = self.load_data()
        norm_data = self.data_preprocessing(self.data)

        base_img, labels, train_index2pos, test_index2pos, all_index2pos, margin, patch_size \
            = self.get_train_test_patches(norm_data, self.labels, self.TR, self.TE)

        trainset = DataSetIter(base_img, labels, train_index2pos, margin, patch_size, self.append_dim, augment=True)
        unlabelset = DataSetIter(base_img, labels, test_index2pos, margin, patch_size, self.append_dim, augment=False)
        testset = DataSetIter(base_img, labels, test_index2pos, margin, patch_size, self.append_dim, augment=False)
        allset = DataSetIter(base_img, labels, all_index2pos, margin, patch_size, self.append_dim, augment=False)

        return trainset, unlabelset, testset, allset

    def generate_torch_dataset(self):
        trainset, unlabelset, testset, allset = self.prepare_data()

        multi = self.data_param.get('unlabelled_multiple', 1)
        train_loader = torch.utils.data.DataLoader(dataset=trainset,
                                                   batch_size=self.batch_size,
                                                   shuffle=True,
                                                   drop_last=False
                                                   )
        unlabel_loader = torch.utils.data.DataLoader(dataset=unlabelset,
                                                     batch_size=int(self.batch_size * multi),
                                                     shuffle=False,
                                                     num_workers=0,
                                                     drop_last=False)
        test_loader = torch.utils.data.DataLoader(dataset=testset,
                                                  batch_size=self.batch_size,
                                                  shuffle=False,
                                                  num_workers=0,
                                                  drop_last=False
                                                  )
        all_loader = torch.utils.data.DataLoader(dataset=allset,
                                                 batch_size=self.batch_size,
                                                 shuffle=False,
                                                 num_workers=0,
                                                 drop_last=False
                                                 )

        return train_loader, unlabel_loader, test_loader, all_loader


if __name__ == "__main__":
    dataloader = HSIDataLoader({"data": {"data_path_prefix": str(DATA_DIR), "data_sign": "Indian",
                                         "data_file": "Indian_10", "use_dump": True}})
    train_loader, unlabel_loader, test_loader, all_loader = dataloader.generate_torch_dataset()
