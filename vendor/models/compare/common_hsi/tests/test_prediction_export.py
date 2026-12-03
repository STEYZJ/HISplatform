import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from common_hsi.prediction_export import save_prediction_outputs


class PredictionExportTest(unittest.TestCase):
    def test_save_prediction_outputs_masks_background_and_writes_metadata(self):
        gt = np.array(
            [
                [0, 1, 2],
                [3, 0, 1],
            ],
            dtype=np.int16,
        )
        predictions = np.array([2, 1, 0, 1], dtype=np.int64)
        coords = np.array([[0, 1], [0, 2], [1, 0], [1, 2]], dtype=np.int64)

        with tempfile.TemporaryDirectory() as tmp_dir:
            paths = save_prediction_outputs(
                output_dir=tmp_dir,
                dataset="TinyHSI",
                model="UnitModel",
                gt=gt,
                predictions=predictions,
                coords=coords,
                num_classes=3,
                metadata={"seed": 3407},
            )

            labels = np.load(paths["labels"])
            self.assertEqual(labels.tolist(), [[0, 3, 2], [1, 0, 2]])

            metadata = json.loads(paths["metadata"].read_text(encoding="utf-8"))
            self.assertEqual(metadata["dataset"], "TinyHSI")
            self.assertEqual(metadata["model"], "UnitModel")
            self.assertEqual(metadata["gt_shape"], [2, 3])
            self.assertEqual(metadata["num_classes"], 3)
            self.assertEqual(metadata["non_background_predictions"], 4)
            self.assertEqual(metadata["seed"], 3407)
            self.assertTrue(paths["color"].exists())


if __name__ == "__main__":
    unittest.main()
