import sys
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from common_hsi.splits import build_unified_split


PAPER_COUNTS = {
    "Botswana": {
        1: (20, 14, 236),
        2: (20, 5, 76),
        3: (20, 13, 218),
        4: (20, 11, 184),
        5: (20, 13, 236),
        6: (20, 13, 236),
        7: (20, 13, 226),
        8: (20, 10, 173),
        9: (20, 16, 278),
        10: (20, 12, 216),
        11: (20, 15, 270),
        12: (20, 9, 152),
        13: (20, 13, 235),
        14: (20, 5, 70),
    },
    "KSC": {
        1: (20, 38, 703),
        2: (20, 12, 211),
        3: (20, 13, 223),
        4: (20, 13, 219),
        5: (20, 8, 133),
        6: (20, 11, 198),
        7: (20, 5, 80),
        8: (20, 22, 389),
        9: (20, 26, 474),
        10: (20, 20, 364),
        11: (20, 21, 378),
        12: (20, 25, 458),
        13: (20, 46, 861),
    },
    "PaviaU": {
        1: (20, 0, 6611),
        2: (20, 0, 18629),
        3: (20, 0, 2079),
        4: (20, 0, 3044),
        5: (20, 0, 1325),
        6: (20, 0, 5009),
        7: (20, 0, 1310),
        8: (20, 0, 3662),
        9: (20, 0, 927),
    },
    "WHU-Hi-LongKou": {
        1: (20, 172, 34239),
        2: (20, 41, 8233),
        3: (20, 15, 2916),
        4: (20, 315, 62797),
        5: (20, 20, 4031),
        6: (20, 59, 11695),
        7: (20, 335, 66621),
        8: (20, 35, 6989),
        9: (20, 36, 5103),
    },
}


def synthetic_gt(dataset):
    values = []
    for class_id, (train_count, val_count, test_count) in PAPER_COUNTS[dataset].items():
        extra = 710 if dataset == "WHU-Hi-LongKou" and class_id == 1 else 0
        values.extend([class_id] * (train_count + val_count + test_count + extra))
    return np.asarray(values, dtype=np.int16).reshape(-1, 1)


def label_counts(labels):
    return {int(label + 1): int(np.sum(labels == label)) for label in np.unique(labels)}


class ReferenceProtocolSplitTest(unittest.TestCase):
    def test_paper_protocol_alias_uses_table_2_to_5_counts(self):
        for dataset, expected in PAPER_COUNTS.items():
            with self.subTest(dataset=dataset):
                split = build_unified_split(
                    synthetic_gt(dataset),
                    dataset,
                    split_mode="paper_protocol",
                    seed=3407,
                    use_train_as_val=False,
                )

                self.assertEqual(split.metadata["split_mode"], "reference_protocol")
                self.assertEqual(split.metadata["requested_split_mode"], "paper_protocol")
                self.assertEqual(split.metadata["reference_counts_source"], "paper_tables_2_to_5")
                self.assertEqual(label_counts(split.train_labels), {cid: counts[0] for cid, counts in expected.items()})
                self.assertEqual(label_counts(split.val_labels), {cid: counts[1] for cid, counts in expected.items() if counts[1] > 0})
                self.assertEqual(label_counts(split.test_labels), {cid: counts[2] for cid, counts in expected.items()})

                unused = 710 if dataset == "WHU-Hi-LongKou" else 0
                self.assertEqual(split.metadata["unused_count"], unused)


if __name__ == "__main__":
    unittest.main()
