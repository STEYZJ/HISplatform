import os
from utils import open_file
import numpy as np


def dfc2018_loader(folder):
    img = open_file(folder + "2018_IEEE_GRSS_DFC_HSI_TR.HDR")[:, :, :-2]
    gt = open_file(folder + "2018_IEEE_GRSS_DFC_GT_TR.tif")
    gt = gt.astype("uint8")

    rgb_bands = (47, 31, 15)

    label_values = [
        "Unclassified",
        "Healthy grass",
        "Stressed grass",
        "Artificial turf",
        "Evergreen trees",
        "Deciduous trees",
        "Bare earth",
        "Water",
        "Residential buildings",
        "Non-residential buildings",
        "Roads",
        "Sidewalks",
        "Crosswalks",
        "Major thoroughfares",
        "Highways",
        "Railways",
        "Paved parking lots",
        "Unpaved parking lots",
        "Cars",
        "Trains",
        "Stadium seats",
    ]
    ignored_labels = [0]
    palette = None
    return img, gt, rgb_bands, ignored_labels, label_values, palette


def _open_first_existing(folder, file_names):
    for file_name in file_names:
        file_path = folder + file_name
        if os.path.exists(file_path):
            return open_file(file_path)
    raise FileNotFoundError("Could not find any of {} under {}.".format(file_names, folder))

def Houston_loader(folder):
        img = open_file(folder + 'Houston.mat')[:,:,:-2]
        gt_content = _open_first_existing(folder, ['Houston_gt.mat', 'Houston_GT.mat'])
        gt_key = 'Houston_gt' if 'Houston_gt' in gt_content else 'Houston_GT'
        gt = gt_content[gt_key]
        gt = gt.astype('uint8')

        rgb_bands = (59, 40, 23)

        label_values = ['Undefined','Healthy grass','Stressed grass','Synthetic grass','Trees',
         'Soil','Water','Residential','Commercial','Road','Highway',
         'Railway','Parking Lot1','Parking Lot2','Tennis court','Running track']

        ignored_labels = [0]
        palette = None
        return img, gt, rgb_bands, ignored_labels, label_values, palette


def LongKou_loader(folder):
    content = open_file(folder + 'WHU_Hi_LongKou.mat')
    img = content['WHU_Hi_LongKou'].astype(np.float32)
    gt = open_file(folder + 'WHU_Hi_LongKou_gt.mat')['WHU_Hi_LongKou_gt']
    gt = gt.astype('uint8')

    rgb_bands = (80, 40, 20)
    label_values = [
        'Undefined',
        'Corn',
        'Cotton',
        'Sesame',
        'Broad-leaf soybean',
        'Narrow-leaf soybean',
        'Rice',
        'Water',
        'Roads and houses',
        'Mixed weed',
    ]
    ignored_labels = [0]
    palette = None
    return img, gt, rgb_bands, ignored_labels, label_values, palette


CUSTOM_DATASETS_CONFIG = {
    "Houston2018": {
        "img": "2018_IEEE_GRSS_DFC_HSI_TR.HDR",
        "gt": "2018_IEEE_GRSS_DFC_GT_TR.tif",
        "download": False,
        "folders": ["Houston2018"],
        "loader": lambda folder: dfc2018_loader(folder),
    },
    'Houston2013': {
        'img': 'Houston.mat',
        'gt': 'Houston_gt.mat',
        'download': False,
        'folders': ['Houston'],
        'loader': lambda folder: Houston_loader(folder)
    },
    'WHU-Hi-LongKou': {
        'img': 'WHU_Hi_LongKou.mat',
        'gt': 'WHU_Hi_LongKou_gt.mat',
        'download': False,
        'folders': ['WHU-Hi-LongKou'],
        'loader': lambda folder: LongKou_loader(folder),
    },
}
