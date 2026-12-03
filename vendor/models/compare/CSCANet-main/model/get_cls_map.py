import numpy as np
import matplotlib.pyplot as plt
from pathlib import Path

CLASSIFICATION_MAP_DIR = Path(__file__).resolve().parents[1] / 'classification_maps'

def get_classification_map(y_pred, y):

    height = y.shape[0]
    width = y.shape[1]
    k = 0
    cls_labels = np.zeros((height, width))
    for i in range(height):
        for j in range(width):
            target = int(y[i, j])
            if target == 0:
                continue
            else:
                if(k < y_pred.shape[0]):
                    cls_labels[i][j] = y_pred[k]+1
                k += 1

    return  cls_labels


def build_class_colors(num_classes):
    colors = np.zeros((num_classes + 1, 3), dtype=np.uint8)
    cmap = plt.get_cmap('gist_ncar', num_classes)
    for class_index in range(1, num_classes + 1):
        colors[class_index] = (np.array(cmap(class_index - 1)[:3]) * 255).astype(np.uint8)
    return colors


def labels_to_colormap(label_map, class_colors):
    labels = np.asarray(label_map, dtype=np.int64)
    if labels.min() < 0 or labels.max() >= len(class_colors):
        raise ValueError(
            f'Label values must be in [0, {len(class_colors) - 1}], got '
            f'[{labels.min()}, {labels.max()}].'
        )
    return class_colors[labels] / 255.0

def classification_map(map, ground_truth, dpi, save_path):
    fig = plt.figure(frameon=False)
    fig.set_size_inches(ground_truth.shape[1]*2.0/dpi, ground_truth.shape[0]*2.0/dpi)

    ax = plt.Axes(fig, [0., 0., 1., 1.])
    ax.set_axis_off()
    ax.xaxis.set_visible(False)
    ax.yaxis.set_visible(False)
    fig.add_axes(ax)

    ax.imshow(map)
    fig.savefig(save_path, dpi=dpi)
    plt.close(fig)

    return 0

def test(device, net, test_loader):
    count = 0
    # 模型测试
    net.eval()
    y_pred_test = 0
    y_test = 0
    for inputs, labels in test_loader:
        inputs = inputs.to(device)
        outputs = net(inputs)
        outputs = np.argmax(outputs.detach().cpu().numpy(), axis=1)
        if count == 0:
            y_pred_test = outputs
            y_test = labels
            count = 1
        else:
            y_pred_test = np.concatenate((y_pred_test, outputs))
            y_test = np.concatenate((y_test, labels))

    return y_pred_test, y_test

def get_cls_map(net, device, all_data_loader, y, idx, output_prefix='HC', output_dir=None):

    output_path = Path(output_dir) if output_dir is not None else CLASSIFICATION_MAP_DIR
    output_path.mkdir(parents=True, exist_ok=True)
    y_pred, y_new = test(device, net, all_data_loader)
    cls_labels = get_classification_map(y_pred, y).astype(np.int64)
    gt_labels = np.asarray(y, dtype=np.int64)
    class_colors = build_class_colors(int(gt_labels.max()))

    y_re = labels_to_colormap(cls_labels, class_colors)
    gt_re = labels_to_colormap(gt_labels, class_colors)
    classification_map(y_re, y, 300,
                       output_path / f'{output_prefix}_predictions_{idx}.eps')
    classification_map(y_re, y, 300,
                       output_path / f'{output_prefix}_predictions_{idx}.png')
    classification_map(gt_re, y, 300,
                       output_path / f'{output_prefix}_gt.png')
    print('------Get classification maps successful-------')
