import json
import os
import time
from pathlib import Path

import numpy as np
import torch

SRC_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SRC_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"
RESULTS_DIR = SRC_DIR / "res"
PARAMS_DIR = SRC_DIR / "params_use"


def _resolve_device():
    requested_device = os.environ.get("SCMT_DEVICE")
    if requested_device:
        return torch.device(requested_device)
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


device = _resolve_device()
config_path_prefix = str(PARAMS_DIR)

def check_convention(name):
    for a in ['knn', 'random_forest', 'svm']:
        if a in name:
            return True
    return False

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

    def get_avg(self):
        return self.avg

    def get_num(self):
        return self.cnt

class HSIRecoder(object):
    def __init__(self) -> None:
        self.record_data = {}
        self.pred = None

    def append_index_value(self, name, index, value):
        """
        index : int,
        value: Any
        save to dict
        {index: list, value: list}
        """
        if name not in self.record_data:
            self.record_data[name] = {
                "type": "index_value",
                "index": [],
                "value": []
            }
        self.record_data[name]['index'].append(index)
        self.record_data[name]['value'].append(value)

    def record_time(self, time):
        self.record_data['eval_time'] = time

    def record_param(self, param):
        self.record_data['param'] = param

    def record_eval(self, eval_obj):
        self.record_data['eval'] = eval_obj

    def record_pred(self, pred_matrix):
        self.pred = pred_matrix

    def to_file(self, path):
        time_str = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(time.time()))
        path_obj = Path(path)
        if path_obj.suffix == ".json":
            save_path_json = path_obj
        else:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
            save_path_json = path_obj.parent / f"{path_obj.name}_test_{time_str}.json"

        ss = json.dumps(self.record_data, indent=4)
        save_path_json.parent.mkdir(parents=True, exist_ok=True)
        with open(save_path_json, 'w', encoding='utf-8') as fout:
            fout.write(ss)
            fout.flush()
        print("save record of %s done!" % save_path_json)

    def reset(self):
        self.record_data = {}

# 全局 recorder
recorder = HSIRecoder()
