import os
import sys

import numpy as np
import scipy.io as sio
from sklearn.decomposition import PCA

COMPARISON_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if COMPARISON_ROOT not in sys.path:
    sys.path.insert(0, COMPARISON_ROOT)

from common_hsi import build_unified_split

def pca_whitening(image, number_of_pc):

    shape = image.shape

    image = np.reshape(image, [shape[0]*shape[1], shape[2]])
    number_of_rows = shape[0]
    number_of_columns = shape[1]
    pca = PCA(n_components = number_of_pc)
    image = pca.fit_transform(image)
    pc_images = np.zeros(shape=(number_of_rows, number_of_columns, number_of_pc),dtype=np.float32)
    for i in range(number_of_pc):
        pc_images[:, :, i] = np.reshape(image[:, i], (number_of_rows, number_of_columns))
    return pc_images

def resolve_data_dir(data_dir):
    candidates = [
        os.path.abspath(os.path.expanduser(data_dir)),
        '/data2/lzj/lab/Mamba_test/dataset',
        '/home/hlb/dataset',
    ]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return candidate
    return candidates[0]


def normalize_dataset_name(dataset):
    dataset_key = dataset.strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    aliases = {
        'botswana': 'Botswana',
        'indian': 'IndianPines',
        'indianpines': 'IndianPines',
        'ksc': 'KSC',
        'longkou': 'WHU-Hi-LongKou',
        'pavia': 'Pavia',
        'paviau': 'PaviaU',
        'paviauniversity': 'PaviaU',
        'houston': 'Houston',
        'houstonu': 'HoustonU',
        'whuhilongkou': 'WHU-Hi-LongKou',
    }
    if dataset_key not in aliases:
        raise ValueError(f'Unsupported dataset: {dataset}')
    return aliases[dataset_key]


def load_mat_variable(file_path, candidates):
    data = sio.loadmat(file_path)
    for key in candidates:
        if key in data:
            return data[key]
    available_keys = [key for key in data.keys() if not key.startswith('__')]
    raise KeyError(f'Could not find any of {candidates} in {file_path}. Available keys: {available_keys}')


def load_data(dataset, data_dir):
    ###下面是讲解python怎么读取.mat文件以及怎么处理得到的结果###
    data_dir = resolve_data_dir(data_dir)
    dataset_name = normalize_dataset_name(dataset)
    dataset_configs = {
        'Botswana': {
            'image_files': [os.path.join(data_dir, 'Botswana', 'Botswana.mat')],
            'label_files': [os.path.join(data_dir, 'Botswana', 'Botswana_gt.mat')],
            'image_keys': ['Botswana', 'Botswana_corrected'],
            'label_keys': ['Botswana_gt'],
        },
        'IndianPines': {
            'image_files': [
                os.path.join(data_dir, 'Indian_pines', 'Indian_pines_corrected.mat'),
                os.path.join(data_dir, 'Indian', 'Indian_pines_corrected.mat'),
            ],
            'label_files': [
                os.path.join(data_dir, 'Indian_pines', 'Indian_pines_gt.mat'),
                os.path.join(data_dir, 'Indian', 'Indian_pines_gt.mat'),
            ],
            'image_keys': ['indian_pines_corrected', 'Indian_pines_corrected', 'Indian_pines'],
            'label_keys': ['indian_pines_gt', 'Indian_pines_gt'],
        },
        'Pavia': {
            'image_files': [os.path.join(data_dir, 'Pavia', 'Pavia.mat')],
            'label_files': [
                os.path.join(data_dir, 'Pavia', 'Pavia_gt.mat'),
                os.path.join(data_dir, 'Pavia', 'Pavia_groundtruth.mat'),
            ],
            'image_keys': ['pavia', 'Pavia'],
            'label_keys': ['pavia_gt', 'Pavia_gt'],
        },
        'PaviaU': {
            'image_files': [
                os.path.join(data_dir, 'PaviaU', 'PaviaU.mat'),
                os.path.join(data_dir, 'Pavia', 'Pavia.mat'),
            ],
            'label_files': [
                os.path.join(data_dir, 'PaviaU', 'PaviaU_gt.mat'),
                os.path.join(data_dir, 'Pavia', 'Pavia_groundtruth.mat'),
            ],
            'image_keys': ['paviaU', 'PaviaU'],
            'label_keys': ['paviaU_gt', 'PaviaU_gt'],
        },
        'Houston': {
            'image_files': [
                os.path.join(data_dir, 'Houston', 'Houston.mat'),
                os.path.join(data_dir, 'Houston', 'CASI.mat'),
            ],
            'label_files': [
                os.path.join(data_dir, 'Houston', 'Houston_GT.mat'),
                os.path.join(data_dir, 'Houston', 'CASI_gnd_flag.mat'),
            ],
            'image_keys': ['Houston', 'CASI'],
            'label_keys': ['Houston_GT', 'gnd_flag', 'CASI_gnd_flag'],
        },
        'HoustonU': {
            'image_files': [os.path.join(data_dir, 'HoustonU', 'HoustonU.mat')],
            'label_files': [os.path.join(data_dir, 'HoustonU', 'HoustonU_gt.mat')],
            'image_keys': ['HoustonU'],
            'label_keys': ['HoustonU_gt'],
        },
        'KSC': {
            'image_files': [os.path.join(data_dir, 'KSC', 'KSC.mat')],
            'label_files': [os.path.join(data_dir, 'KSC', 'KSC_gt.mat')],
            'image_keys': ['KSC', 'ksc'],
            'label_keys': ['KSC_gt', 'ksc_gt'],
        },
        'WHU-Hi-LongKou': {
            'image_files': [os.path.join(data_dir, 'WHU-Hi-LongKou', 'WHU_Hi_LongKou.mat')],
            'label_files': [os.path.join(data_dir, 'WHU-Hi-LongKou', 'WHU_Hi_LongKou_gt.mat')],
            'image_keys': ['WHU_Hi_LongKou'],
            'label_keys': ['WHU_Hi_LongKou_gt'],
        },
    }
    config = dataset_configs[dataset_name]
    image_file = next((path for path in config['image_files'] if os.path.exists(path)), config['image_files'][0])
    label_file = next((path for path in config['label_files'] if os.path.exists(path)), config['label_files'][0])
    for file_path in (image_file, label_file):
        if not os.path.exists(file_path):
            raise FileNotFoundError(
                f"Missing dataset file: {file_path}. "
                f"Set --data_dir or SS_MAMBA_DATA_DIR to the dataset root."
            )
    image = load_mat_variable(image_file, config['image_keys'])
    label = load_mat_variable(label_file, config['label_keys'])
    image = image.astype(np.float32)
    return image, label


def get_paper_train_counts(dataset_name, class_counts, train_num):
    if dataset_name == 'IndianPines' and int(train_num) == 20 and len(class_counts) == 16:
        # Table 1 in the paper uses 15 training samples for Oats (class 9),
        # leaving 5 test samples because that class has only 20 labeled pixels.
        return np.array([20, 20, 20, 20, 20, 20, 20, 20, 15, 20, 20, 20, 20, 20, 20, 20], dtype=np.int32)
    return np.minimum(class_counts, np.ones(len(class_counts), dtype=np.int32) * train_num).astype(np.int32)


def _count_labels(labels, number_class):
    counts = np.zeros(number_class, dtype=np.int32)
    if labels.size == 0:
        return counts
    values, value_counts = np.unique(labels.astype(np.int64), return_counts=True)
    for value, count in zip(values, value_counts):
        if 0 <= int(value) < number_class:
            counts[int(value)] = int(count)
    return counts


def _build_index_by_class(split, number_class, halfsize):
    index = []
    for class_index in range(number_class):
        pieces = []
        for coords, labels in (
            (split.train_coords, split.train_labels),
            (split.val_coords, split.val_labels),
            (split.test_coords, split.test_labels),
        ):
            class_coords = coords[labels == class_index]
            if class_coords.size > 0:
                pieces.append(class_coords.astype(np.int64) + halfsize)
        if pieces:
            index.append(np.concatenate(pieces, axis=0).astype(np.int64))
        else:
            index.append(np.empty((0, 2), dtype=np.int64))
    return index


def _extract_patches(image, coords, labels, windowsize, halfsize):
    bands = np.size(image, 2)
    patches = np.zeros([labels.shape[0], windowsize, windowsize, bands], dtype=np.float32)
    for idx, (row, col) in enumerate(coords.astype(np.int64) + halfsize):
        patches[idx, :, :, :] = image[
            (row - halfsize):(row + halfsize + 1),
            (col - halfsize):(col + halfsize + 1),
        ]
    return patches, labels.astype(np.int32, copy=False)


def _readdata_common_split(args, num, dataset_name, or_label, image, label, windowsize, halfsize):
    split = build_unified_split(
        or_label,
        dataset_name,
        data_root=resolve_data_dir(args.data_dir),
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=int(args.seed) + int(num),
        val_ratio=float(getattr(args, "val_ratio", 0.0)),
        use_train_as_val=not args.no_train_as_val,
    )
    number_class = int(np.max(or_label))
    train_image, train_label = _extract_patches(
        image,
        split.train_coords,
        split.train_labels,
        windowsize,
        halfsize,
    )
    validation_image, validation_label = _extract_patches(
        image,
        split.val_coords,
        split.val_labels,
        windowsize,
        halfsize,
    )
    nTrain_perClass = _count_labels(split.train_labels, number_class)
    nvalid_perClass = _count_labels(split.val_labels, number_class)
    index = _build_index_by_class(split, number_class, halfsize)
    s = int(np.count_nonzero(label))
    return train_image, train_label, validation_image, validation_label, nTrain_perClass, nvalid_perClass, index, image, label, s

def readdata(args, num):

    dataset_name = normalize_dataset_name(args.dataset)
    or_image, or_label = load_data(args.dataset, args.data_dir)
    windowsize = args.windowsize
    train_num = args.train_num
    halfsize = int((windowsize-1)/2)
    number_class = np.max(or_label)
    
    #preprocessing
    image = np.pad(or_image, ((halfsize, halfsize), (halfsize, halfsize), (0, 0)), 'edge')
    label = np.pad(or_label, ((halfsize, halfsize), (halfsize, halfsize)), 'constant',constant_values=0)
    if args.type == 'PCA':
        image1 = pca_whitening(image, number_of_pc = 30)
    if args.type == 'none':
        image1 = image
    image = image1
    image = (image - np.min(image)) / (np.max(image) - np.min(image))

    if args.split_mode != 'legacy' and dataset_name in {'Botswana', 'PaviaU', 'KSC', 'WHU-Hi-LongKou'}:
        return _readdata_common_split(
            args,
            num,
            dataset_name,
            or_label.astype(np.int64, copy=False),
            image,
            label,
            windowsize,
            halfsize,
        )

    #set the manner of selecting training samples

    n = np.zeros(number_class,dtype=np.int64)
    for i in range(number_class):
        temprow, tempcol = np.where(label == i + 1)
        n[i] = len(temprow)
    total = np.sum(n)

    ####每类按固定数量选择训练样本
    if args.paper_protocol:
        nTrain_perClass = get_paper_train_counts(dataset_name, n, train_num)
    else:
        nTrain_perClass = np.minimum(n, np.ones(number_class, dtype=np.int32) * train_num).astype(np.int32)

    num_vali = max(int(args.val_num), 0)
    if num_vali > 0:
        nValidation_perClass = (n / total) * num_vali
        nvalid_perClass = nValidation_perClass.astype(np.int32)
        nvalid_perClass = np.minimum(nvalid_perClass, np.maximum(n - nTrain_perClass, 0)).astype(np.int32)
    else:
        nvalid_perClass = np.zeros(number_class, dtype=np.int32)


    index = []
    s = 0
    flag = 0
    f = 0
    bands = np.size(image,2)
    validation_image = np.zeros([np.sum(nvalid_perClass), windowsize, windowsize, bands], dtype=np.float32)
    validation_label = np.zeros(np.sum(nvalid_perClass), dtype=np.int32)
    train_image = np.zeros([np.sum(nTrain_perClass), windowsize, windowsize, bands], dtype=np.float32)
    train_label = np.zeros(np.sum(nTrain_perClass),dtype=np.int32)


    for i in range(number_class):

        temprow, tempcol = np.where(label == i + 1)
        s = s + len(temprow)
        matrix = np.zeros([len(temprow),2], dtype=np.int64)
        matrix[:,0] = temprow
        matrix[:,1] = tempcol
        np.random.seed(num)
        np.random.shuffle(matrix)

        temprow = matrix[:,0]
        tempcol = matrix[:,1]
        index.append(matrix)

        for j in range(nTrain_perClass[i]):
            train_image[flag + j, :, :, :] = image[(temprow[j] - halfsize):(temprow[j] + halfsize + 1),
                                            (tempcol[j] - halfsize):(tempcol[j] + halfsize + 1)]
            train_label[flag + j] = i
        flag = flag + nTrain_perClass[i]

        for j in range(nTrain_perClass[i], nTrain_perClass[i] + nvalid_perClass[i]):
            validation_image[f -nTrain_perClass[i]+ j, :, :, :] = image[(temprow[j] - halfsize):(temprow[j] + halfsize + 1),
                                            (tempcol[j] - halfsize):(tempcol[j] + halfsize + 1)]
            validation_label[f-nTrain_perClass[i] + j] = i
        f = f + nvalid_perClass[i]

    return train_image, train_label,validation_image, validation_label, nTrain_perClass, nvalid_perClass, index, image, label, s
