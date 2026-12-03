import torch
import argparse
import torch.nn as nn
import torch.utils.data as Data
import torch.backends.cudnn as cudnn
from scipy.io import loadmat
from scipy.io import savemat
from torch import optim
from torch.autograd import Variable
from vit_pytorch import ViT
from sklearn.metrics import confusion_matrix

import matplotlib.pyplot as plt
from matplotlib import colors
import numpy as np
import time
import os
import sys
from pathlib import Path

COMPARISON_ROOT = Path(__file__).resolve().parents[1]
if str(COMPARISON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPARISON_ROOT))

from common_hsi import DEFAULT_DATA_ROOT, DEFAULT_PATCH_SIZE, REQUESTED_DATASETS, load_legacy_split_masks, save_prediction_outputs


DATASET_ALIASES = {
    "bot": "Botswana",
    "botswana": "Botswana",
    "ksc": "KSC",
    "pavia": "PaviaU",
    "paviau": "PaviaU",
    "pavia_u": "PaviaU",
    "pavia-u": "PaviaU",
    "lk": "WHU-Hi-LongKou",
    "longkou": "WHU-Hi-LongKou",
    "whu-hi-longkou": "WHU-Hi-LongKou",
    "whu_hi_longkou": "WHU-Hi-LongKou",
}


def resolve_requested_dataset(name):
    return DATASET_ALIASES.get(name.strip().lower(), name)


def limit_points_balanced(points, mask, max_samples, num_classes):
    if not max_samples or points.shape[0] <= max_samples:
        return points
    per_class = max(1, int(np.ceil(max_samples / max(1, num_classes))))
    selected = []
    for class_id in range(1, num_classes + 1):
        class_points = points[mask[points[:, 0], points[:, 1]] == class_id]
        if class_points.size:
            selected.append(class_points[:per_class])
    if not selected:
        return points[:max_samples]
    limited = np.vstack(selected)
    return limited[:max_samples].astype(int, copy=False)

parser = argparse.ArgumentParser("HSI")
parser.add_argument('--dataset', default='PaviaU', help='dataset to use')
parser.add_argument('--data-root', default=DEFAULT_DATA_ROOT, help='root directory for unified datasets')
parser.add_argument('--split-mode', default='auto', choices=['auto', 'predefined', 'stratified_fixed_count', 'reference_protocol', 'fixed_count'])
parser.add_argument('--train-count-per-class', type=int, default=None)
parser.add_argument('--sample-size', type=int, default=None)
parser.add_argument('--val-ratio', type=float, default=0.0)
parser.add_argument('--no-train-as-val', action='store_true')
parser.add_argument('--output-root', default='result')
parser.add_argument('--flag_test', choices=['test', 'train'], default='train', help='testing mark')
parser.add_argument('--mode', choices=['ViT', 'CAF'], default='ViT', help='mode choice')
parser.add_argument('--gpu_id', default='0', help='gpu id')
parser.add_argument('--seed', type=int, default=0, help='number of seed')
parser.add_argument('--batch_size', type=int, default=64, help='number of batch size')
parser.add_argument('--max-train-samples', type=int, default=0)
parser.add_argument('--max-val-samples', type=int, default=0)
parser.add_argument('--max-test-samples', type=int, default=0)
parser.add_argument('--test_freq', type=int, default=5, help='number of evaluation')
parser.add_argument('--patches', type=int, default=DEFAULT_PATCH_SIZE, help='spatial patch size')
parser.add_argument('--patch-size', type=int, default=None, help='alias for --patches')
parser.add_argument('--band_patches', type=int, default=1, help='number of related band')
parser.add_argument('--epoches', type=int, default=300, help='epoch number')
parser.add_argument('--learning_rate', type=float, default=5e-4, help='learning rate')
parser.add_argument('--gamma', type=float, default=0.9, help='gamma')
parser.add_argument('--weight_decay', type=float, default=0, help='weight_decay')
parser.add_argument('--save-prediction-map', action='store_true')
args = parser.parse_args()
if args.patch_size is not None:
    args.patches = args.patch_size
os.makedirs(args.output_root, exist_ok=True)

os.environ["CUDA_VISIBLE_DEVICES"] = str(args.gpu_id)
#-------------------------------------------------------------------------------
# 定位训练和测试样本
def chooose_train_and_test_point(train_data, test_data, true_data, num_classes):
    number_train = []
    pos_train = {}
    number_test = []
    pos_test = {}
    number_true = []
    pos_true = {}
    #-------------------------for train data------------------------------------
    for i in range(num_classes):
        each_class = []
        each_class = np.argwhere(train_data==(i+1))
        number_train.append(each_class.shape[0])
        pos_train[i] = each_class

    total_pos_train = pos_train[0]
    for i in range(1, num_classes):
        total_pos_train = np.r_[total_pos_train, pos_train[i]] #(695,2)
    total_pos_train = total_pos_train.astype(int)
    #--------------------------for test data------------------------------------
    for i in range(num_classes):
        each_class = []
        each_class = np.argwhere(test_data==(i+1))
        number_test.append(each_class.shape[0])
        pos_test[i] = each_class

    total_pos_test = pos_test[0]
    for i in range(1, num_classes):
        total_pos_test = np.r_[total_pos_test, pos_test[i]] #(9671,2)
    total_pos_test = total_pos_test.astype(int)
    #--------------------------for true data------------------------------------
    for i in range(num_classes+1):
        each_class = []
        each_class = np.argwhere(true_data==i)
        number_true.append(each_class.shape[0])
        pos_true[i] = each_class

    total_pos_true = pos_true[0]
    for i in range(1, num_classes+1):
        total_pos_true = np.r_[total_pos_true, pos_true[i]]
    total_pos_true = total_pos_true.astype(int)

    return total_pos_train, total_pos_test, total_pos_true, number_train, number_test, number_true
#-------------------------------------------------------------------------------
# 边界拓展：镜像
def mirror_hsi(height,width,band,input_normalize,patch=5):
    padding=patch//2
    mirror_hsi=np.zeros((height+2*padding,width+2*padding,band),dtype=float)
    #中心区域
    mirror_hsi[padding:(padding+height),padding:(padding+width),:]=input_normalize
    #左边镜像
    for i in range(padding):
        mirror_hsi[padding:(height+padding),i,:]=input_normalize[:,padding-i-1,:]
    #右边镜像
    for i in range(padding):
        mirror_hsi[padding:(height+padding),width+padding+i,:]=input_normalize[:,width-1-i,:]
    #上边镜像
    for i in range(padding):
        mirror_hsi[i,:,:]=mirror_hsi[padding*2-i-1,:,:]
    #下边镜像
    for i in range(padding):
        mirror_hsi[height+padding+i,:,:]=mirror_hsi[height+padding-1-i,:,:]

    print("**************************************************")
    print("patch is : {}".format(patch))
    print("mirror_image shape : [{0},{1},{2}]".format(mirror_hsi.shape[0],mirror_hsi.shape[1],mirror_hsi.shape[2]))
    print("**************************************************")
    return mirror_hsi
#-------------------------------------------------------------------------------
# 获取patch的图像数据
def gain_neighborhood_pixel(mirror_image, point, i, patch=5):
    x = point[i,0]
    y = point[i,1]
    temp_image = mirror_image[x:(x+patch),y:(y+patch),:]
    return temp_image

def gain_neighborhood_band(x_train, band, band_patch, patch=5):
    nn = band_patch // 2
    pp = (patch*patch) // 2
    x_train_reshape = x_train.reshape(x_train.shape[0], patch*patch, band)
    x_train_band = np.zeros((x_train.shape[0], patch*patch*band_patch, band), dtype=np.float32)
    # 中心区域
    x_train_band[:,nn*patch*patch:(nn+1)*patch*patch,:] = x_train_reshape
    #左边镜像
    for i in range(nn):
        if pp > 0:
            x_train_band[:,i*patch*patch:(i+1)*patch*patch,:i+1] = x_train_reshape[:,:,band-i-1:]
            x_train_band[:,i*patch*patch:(i+1)*patch*patch,i+1:] = x_train_reshape[:,:,:band-i-1]
        else:
            x_train_band[:,i:(i+1),:(nn-i)] = x_train_reshape[:,0:1,(band-nn+i):]
            x_train_band[:,i:(i+1),(nn-i):] = x_train_reshape[:,0:1,:(band-nn+i)]
    #右边镜像
    for i in range(nn):
        if pp > 0:
            x_train_band[:,(nn+i+1)*patch*patch:(nn+i+2)*patch*patch,:band-i-1] = x_train_reshape[:,:,i+1:]
            x_train_band[:,(nn+i+1)*patch*patch:(nn+i+2)*patch*patch,band-i-1:] = x_train_reshape[:,:,:i+1]
        else:
            x_train_band[:,(nn+1+i):(nn+2+i),(band-i-1):] = x_train_reshape[:,0:1,:(i+1)]
            x_train_band[:,(nn+1+i):(nn+2+i),:(band-i-1)] = x_train_reshape[:,0:1,(i+1):]
    return x_train_band


class SpectralFormerPointDataset(Data.Dataset):
    def __init__(self, mirror_image, points, label_image, band, patch=5, band_patch=3):
        self.mirror_image = mirror_image
        self.points = np.asarray(points, dtype=np.int64)
        self.label_image = label_image
        self.band = int(band)
        self.patch = int(patch)
        self.band_patch = int(band_patch)

    def __len__(self):
        return int(self.points.shape[0])

    def __getitem__(self, index):
        patch = gain_neighborhood_pixel(self.mirror_image, self.points, index, self.patch)
        patch_band = gain_neighborhood_band(patch[np.newaxis, :, :, :], self.band, self.band_patch, self.patch)[0]
        x = torch.from_numpy(patch_band.transpose(1, 0)).type(torch.FloatTensor)
        row, col = self.points[index]
        y = torch.tensor(int(self.label_image[row, col]) - 1, dtype=torch.long)
        return x, y
#-------------------------------------------------------------------------------
# 汇总训练数据和测试数据
def train_and_test_data(mirror_image, band, train_point, test_point, true_point, patch=5, band_patch=3):
    x_train = np.zeros((train_point.shape[0], patch, patch, band), dtype=np.float32)
    x_test = None if test_point is None else np.zeros((test_point.shape[0], patch, patch, band), dtype=np.float32)
    x_true = None if true_point is None else np.zeros((true_point.shape[0], patch, patch, band), dtype=np.float32)
    for i in range(train_point.shape[0]):
        x_train[i,:,:,:] = gain_neighborhood_pixel(mirror_image, train_point, i, patch)
    if test_point is not None:
        for j in range(test_point.shape[0]):
            x_test[j,:,:,:] = gain_neighborhood_pixel(mirror_image, test_point, j, patch)
    if true_point is not None:
        for k in range(true_point.shape[0]):
            x_true[k,:,:,:] = gain_neighborhood_pixel(mirror_image, true_point, k, patch)
    print("x_train shape = {}, type = {}".format(x_train.shape,x_train.dtype))
    if x_test is not None:
        print("x_test  shape = {}, type = {}".format(x_test.shape,x_test.dtype))
    else:
        print("x_test  shape = lazy loader")
    if x_true is not None:
        print("x_true  shape = {}, type = {}".format(x_true.shape,x_true.dtype))
    else:
        print("x_true  shape = skipped for training")
    print("**************************************************")
    
    x_train_band = gain_neighborhood_band(x_train, band, band_patch, patch)
    x_test_band = None if x_test is None else gain_neighborhood_band(x_test, band, band_patch, patch)
    x_true_band = None if x_true is None else gain_neighborhood_band(x_true, band, band_patch, patch)
    print("x_train_band shape = {}, type = {}".format(x_train_band.shape,x_train_band.dtype))
    if x_test_band is not None:
        print("x_test_band  shape = {}, type = {}".format(x_test_band.shape,x_test_band.dtype))
    else:
        print("x_test_band  shape = lazy loader")
    if x_true_band is not None:
        print("x_true_band  shape = {}, type = {}".format(x_true_band.shape,x_true_band.dtype))
    else:
        print("x_true_band  shape = skipped for training")
    print("**************************************************")
    return x_train_band, x_test_band, x_true_band
#-------------------------------------------------------------------------------
# 标签y_train, y_test
def train_and_test_label(number_train, number_test, number_true, num_classes):
    y_train = []
    y_test = []
    y_true = []
    for i in range(num_classes):
        for j in range(number_train[i]):
            y_train.append(i)
        for k in range(number_test[i]):
            y_test.append(i)
    if number_true is not None:
        for i in range(num_classes+1):
            for j in range(number_true[i]):
                y_true.append(i)
    y_train = np.array(y_train)
    y_test = np.array(y_test)
    y_true = None if number_true is None else np.array(y_true)
    print("y_train: shape = {} ,type = {}".format(y_train.shape,y_train.dtype))
    print("y_test: shape = {} ,type = {}".format(y_test.shape,y_test.dtype))
    if y_true is not None:
        print("y_true: shape = {} ,type = {}".format(y_true.shape,y_true.dtype))
    else:
        print("y_true: shape = skipped for training")
    print("**************************************************")
    return y_train, y_test, y_true
#-------------------------------------------------------------------------------
class AvgrageMeter(object):

  def __init__(self):
    self.reset()

  def reset(self):
    self.avg = 0
    self.sum = 0
    self.cnt = 0

  def update(self, val, n=1):
    self.sum += val * n
    self.cnt += n
    self.avg = self.sum / self.cnt
#-------------------------------------------------------------------------------
def accuracy(output, target, topk=(1,)):
  maxk = max(topk)
  batch_size = target.size(0)

  _, pred = output.topk(maxk, 1, True, True)
  pred = pred.t()
  correct = pred.eq(target.view(1, -1).expand_as(pred))

  res = []
  for k in topk:
    correct_k = correct[:k].view(-1).float().sum(0)
    res.append(correct_k.mul_(100.0/batch_size))
  return res, target, pred.squeeze()
#-------------------------------------------------------------------------------
# train model
def train_epoch(model, train_loader, criterion, optimizer):
    objs = AvgrageMeter()
    top1 = AvgrageMeter()
    tar = np.array([])
    pre = np.array([])
    for batch_idx, (batch_data, batch_target) in enumerate(train_loader):
        batch_data = batch_data.cuda()
        batch_target = batch_target.cuda()   

        optimizer.zero_grad()
        batch_pred = model(batch_data)
        loss = criterion(batch_pred, batch_target)
        loss.backward()
        optimizer.step()       

        prec1, t, p = accuracy(batch_pred, batch_target, topk=(1,))
        n = batch_data.shape[0]
        objs.update(loss.data, n)
        top1.update(prec1[0].data, n)
        tar = np.append(tar, t.data.cpu().numpy())
        pre = np.append(pre, p.data.cpu().numpy())
    return top1.avg, objs.avg, tar, pre
#-------------------------------------------------------------------------------
# validate model
def valid_epoch(model, valid_loader, criterion, optimizer):
    objs = AvgrageMeter()
    top1 = AvgrageMeter()
    tar = np.array([])
    pre = np.array([])
    for batch_idx, (batch_data, batch_target) in enumerate(valid_loader):
        batch_data = batch_data.cuda()
        batch_target = batch_target.cuda()   

        batch_pred = model(batch_data)
        
        loss = criterion(batch_pred, batch_target)

        prec1, t, p = accuracy(batch_pred, batch_target, topk=(1,))
        n = batch_data.shape[0]
        objs.update(loss.data, n)
        top1.update(prec1[0].data, n)
        tar = np.append(tar, t.data.cpu().numpy())
        pre = np.append(pre, p.data.cpu().numpy())
        
    return tar, pre

def test_epoch(model, test_loader, criterion, optimizer):
    objs = AvgrageMeter()
    top1 = AvgrageMeter()
    tar = np.array([])
    pre = np.array([])
    for batch_idx, (batch_data, batch_target) in enumerate(test_loader):
        batch_data = batch_data.cuda()
        batch_target = batch_target.cuda()   

        batch_pred = model(batch_data)

        _, pred = batch_pred.topk(1, 1, True, True)
        pp = pred.squeeze()
        pre = np.append(pre, pp.data.cpu().numpy())
    return pre
#-------------------------------------------------------------------------------
def output_metric(tar, pre):
    matrix = confusion_matrix(tar, pre)
    OA, AA_mean, Kappa, AA = cal_results(matrix)
    return OA, AA_mean, Kappa, AA
#-------------------------------------------------------------------------------
def cal_results(matrix):
    shape = np.shape(matrix)
    number = 0
    sum = 0
    AA = np.zeros([shape[0]], dtype=float)
    for i in range(shape[0]):
        number += matrix[i, i]
        AA[i] = matrix[i, i] / np.sum(matrix[i, :])
        sum += np.sum(matrix[i, :]) * np.sum(matrix[:, i])
    OA = number / np.sum(matrix)
    AA_mean = np.mean(AA)
    pe = sum / (np.sum(matrix) ** 2)
    Kappa = (OA - pe) / (1 - pe)
    return OA, AA_mean, Kappa, AA
#-------------------------------------------------------------------------------
# Parameter Setting
np.random.seed(args.seed)
torch.manual_seed(args.seed)
torch.cuda.manual_seed(args.seed)
cudnn.deterministic = True
cudnn.benchmark = False
# prepare data
requested_dataset = resolve_requested_dataset(args.dataset)
if requested_dataset in REQUESTED_DATASETS:
    input, label, TR, TE, split = load_legacy_split_masks(
        requested_dataset,
        data_root=args.data_root,
        split_mode=args.split_mode,
        train_count_per_class=args.train_count_per_class,
        sample_size=args.sample_size,
        seed=args.seed,
        val_ratio=args.val_ratio,
        use_train_as_val=not args.no_train_as_val,
    )
    args.dataset = requested_dataset
    print(
        "unified split: dataset={} mode={} train={} val={} test={} patch={}".format(
            requested_dataset,
            split.metadata.get("split_mode"),
            len(split.train_labels),
            len(split.val_labels),
            len(split.test_labels),
            args.patches,
        )
    )
elif args.dataset == 'Indian':
    data = loadmat('./data/IndianPine.mat')
    TR = data['TR']
    TE = data['TE']
    input = data['input'] #(145,145,200)
    label = TR + TE
elif args.dataset == 'Pavia':
    data = loadmat('./data/Pavia.mat')
    TR = data['TR']
    TE = data['TE']
    input = data['input'] #(145,145,200)
    label = TR + TE
elif args.dataset == 'Houston':
    data = loadmat('./data/Houston.mat')
    TR = data['TR']
    TE = data['TE']
    input = data['input'] #(145,145,200)
    label = TR + TE
else:
    raise ValueError("Unsupported dataset")
color_mat = loadmat('./data/AVIRIS_colormap.mat')
num_classes = int(np.max(label))

color_mat_list = list(color_mat)
color_matrix = color_mat[color_mat_list[3]] #(17,3)
# normalize data by band norm
input = np.asarray(input, dtype=np.float32)
input_normalize = np.zeros(input.shape, dtype=np.float32)
for i in range(input.shape[2]):
    input_max = np.max(input[:,:,i])
    input_min = np.min(input[:,:,i])
    denom = input_max - input_min
    if denom == 0:
        input_normalize[:,:,i] = 0
    else:
        input_normalize[:,:,i] = (input[:,:,i]-input_min)/denom
# data size
height, width, band = input.shape
print("height={0},width={1},band={2}".format(height, width, band))
#-------------------------------------------------------------------------------
# obtain train and test data
total_pos_train, total_pos_test, total_pos_true, number_train, number_test, number_true = chooose_train_and_test_point(TR, TE, label, num_classes)
if args.max_train_samples and total_pos_train.shape[0] > args.max_train_samples:
    total_pos_train = limit_points_balanced(total_pos_train, TR, args.max_train_samples, num_classes)
    number_train = [int(np.sum(TR[total_pos_train[:, 0], total_pos_train[:, 1]] == (i + 1))) for i in range(num_classes)]
if args.max_test_samples and total_pos_test.shape[0] > args.max_test_samples:
    total_pos_test = limit_points_balanced(total_pos_test, TE, args.max_test_samples, num_classes)
    number_test = [int(np.sum(TE[total_pos_test[:, 0], total_pos_test[:, 1]] == (i + 1))) for i in range(num_classes)]
mirror_image = mirror_hsi(height, width, band, input_normalize, patch=args.patches)
use_true_map = args.flag_test == 'test' or args.save_prediction_map
x_train_band, x_test_band, x_true_band = train_and_test_data(
    mirror_image,
    band,
    total_pos_train,
    None,
    None,
    patch=args.patches,
    band_patch=args.band_patches,
)
y_train, y_test, y_true = train_and_test_label(number_train, number_test, None, num_classes)
#-------------------------------------------------------------------------------
# load data
x_train=torch.from_numpy(x_train_band.transpose(0,2,1)).type(torch.FloatTensor) #[695, 200, 7, 7]
y_train=torch.from_numpy(y_train).type(torch.LongTensor) #[695]
Label_train=Data.TensorDataset(x_train,y_train)

label_train_loader=Data.DataLoader(Label_train,batch_size=args.batch_size,shuffle=True)
Label_test = SpectralFormerPointDataset(mirror_image, total_pos_test, label, band, patch=args.patches, band_patch=args.band_patches)
label_test_loader=Data.DataLoader(Label_test,batch_size=args.batch_size,shuffle=False)
if "split" in globals() and split.val_coords.size > 0:
    eval_points = split.val_coords.astype(np.int64)
else:
    eval_points = total_pos_test
Label_eval = SpectralFormerPointDataset(mirror_image, eval_points, label, band, patch=args.patches, band_patch=args.band_patches)
label_eval_loader=Data.DataLoader(Label_eval,batch_size=args.batch_size,shuffle=False)
if use_true_map:
    Label_true = SpectralFormerPointDataset(mirror_image, total_pos_true, label, band, patch=args.patches, band_patch=args.band_patches)
    label_true_loader=Data.DataLoader(Label_true,batch_size=args.batch_size,shuffle=False)
else:
    label_true_loader=None

#-------------------------------------------------------------------------------
# create model
model = ViT(
    image_size = args.patches,
    near_band = args.band_patches,
    num_patches = band,
    num_classes = num_classes,
    dim = 64,
    depth = 5,
    heads = 4,
    mlp_dim = 8,
    dropout = 0.1,
    emb_dropout = 0.1,
    mode = args.mode
)
model = model.cuda()
# criterion
criterion = nn.CrossEntropyLoss().cuda()
# optimizer
optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate, weight_decay=args.weight_decay)
scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=max(1, args.epoches//10), gamma=args.gamma)
#-------------------------------------------------------------------------------
if args.flag_test == 'test':
    if args.mode == 'ViT':
        model.load_state_dict(torch.load('./ViT.pt'))      
    elif (args.mode == 'CAF') & (args.patches == 1):
        model.load_state_dict(torch.load('./SpectralFormer_pixel.pt'))
    elif (args.mode == 'CAF') & (args.patches == 7):
        model.load_state_dict(torch.load('./SpectralFormer_patch.pt'))
    else:
        raise ValueError("Wrong Parameters") 
    model.eval()
    tar_v, pre_v = valid_epoch(model, label_test_loader, criterion, optimizer)
    OA2, AA_mean2, Kappa2, AA2 = output_metric(tar_v, pre_v)

    # output classification maps
    pre_u = test_epoch(model, label_true_loader, criterion, optimizer)
    prediction_matrix = np.zeros((height, width), dtype=float)
    for i in range(total_pos_true.shape[0]):
        prediction_matrix[total_pos_true[i,0], total_pos_true[i,1]] = pre_u[i] + 1
    plt.subplot(1,1,1)
    plt.imshow(prediction_matrix, colors.ListedColormap(color_matrix))
    plt.xticks([])
    plt.yticks([])
    plt.show()
    savemat(os.path.join(args.output_root, 'matrix.mat'), {'P': prediction_matrix, 'label': label})
elif args.flag_test == 'train':
    print("start training")
    tic = time.time()
    for epoch in range(args.epoches): 
        scheduler.step()

        # train model
        model.train()
        train_acc, train_obj, tar_t, pre_t = train_epoch(model, label_train_loader, criterion, optimizer)
        OA1, AA_mean1, Kappa1, AA1 = output_metric(tar_t, pre_t) 
        print("Epoch: {:03d} train_loss: {:.4f} train_acc: {:.4f}"
                        .format(epoch+1, train_obj, train_acc))
        

        if (epoch % args.test_freq == 0) | (epoch == args.epoches - 1):         
            model.eval()
            current_eval_loader = label_test_loader if epoch == args.epoches - 1 else label_eval_loader
            tar_v, pre_v = valid_epoch(model, current_eval_loader, criterion, optimizer)
            OA2, AA_mean2, Kappa2, AA2 = output_metric(tar_v, pre_v)

    toc = time.time()
    print("Running Time: {:.2f}".format(toc-tic))
    print("**************************************************")

print("Final result:")
print("OA: {:.4f} | AA: {:.4f} | Kappa: {:.4f}".format(OA2, AA_mean2, Kappa2))
print(AA2)
with open(os.path.join(args.output_root, "summary.txt"), "w", encoding="utf-8") as handle:
    handle.write("OA: {:.4f} | AA: {:.4f} | Kappa: {:.4f}\n".format(OA2, AA_mean2, Kappa2))
    handle.write(str(AA2) + "\n")
if args.save_prediction_map:
    if label_true_loader is None:
        raise RuntimeError("label_true_loader is required for --save-prediction-map")
    model.eval()
    pre_u = test_epoch(model, label_true_loader, criterion, optimizer).astype(np.int64)
    paths = save_prediction_outputs(
        output_dir=args.output_root,
        dataset=args.dataset,
        model="SpectralFormer",
        gt=label,
        predictions=pre_u,
        coords=total_pos_true.astype(np.int64),
        num_classes=num_classes,
        metadata={
            "seed": int(args.seed),
            "split_mode": split.metadata.get("split_mode") if "split" in globals() else args.split_mode,
            "oa": float(OA2),
            "aa": float(AA_mean2),
            "kappa": float(Kappa2),
            "source": "SpectralFormer true_point inference",
        },
    )
    print(f"prediction labels saved to {paths['labels']}")
print("**************************************************")
print("Parameter:")

def print_args(args):
    for k, v in zip(args.keys(), args.values()):
        print("{0}: {1}".format(k,v))

print_args(vars(args))
