from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class PaperProtocol:
    train_counts: Tuple[int, ...]
    val_counts: Tuple[int, ...]
    test_counts: Tuple[int, ...]
    patch_size: int
    expected_oa: float
    expected_aa: float
    expected_kappa: float


PAPER_PROTOCOLS: Dict[str, PaperProtocol] = {
    "PaviaU": PaperProtocol(
        train_counts=(22, 21, 16, 21, 11, 21, 15, 20, 9),
        val_counts=(63, 181, 18, 29, 11, 46, 10, 34, 8),
        test_counts=(6241, 17965, 1797, 2883, 1102, 4526, 971, 3330, 787),
        patch_size=8,
        expected_oa=92.48,
        expected_aa=89.96,
        expected_kappa=89.87,
    ),
    "WHU-Hi-LongKou": PaperProtocol(
        train_counts=(20, 20, 20, 20, 20, 20, 20, 20, 20),
        val_counts=(172, 41, 15, 315, 20, 59, 335, 35, 36),
        test_counts=(34239, 8233, 2916, 62797, 4031, 11695, 66621, 6989, 5103),
        patch_size=8,
        expected_oa=97.91,
        expected_aa=97.07,
        expected_kappa=97.27,
    ),
    "WHU-Hi-HongHu": PaperProtocol(
        train_counts=(20,) * 22,
        val_counts=(70, 17, 109, 816, 31, 222, 120, 20, 54, 61, 54, 44, 112, 36, 4, 36, 14, 16, 43, 17, 6, 20),
        test_counts=(13871, 3395, 21612, 162369, 6087, 44235, 23883, 3934, 10665, 12233, 10861, 8810, 22295, 7220, 898, 7126, 2896, 3101, 8569, 3369, 1222, 3920),
        patch_size=8,
        expected_oa=89.98,
        expected_aa=86.87,
        expected_kappa=87.39,
    ),
    "Houston": PaperProtocol(
        train_counts=(20, 19, 19, 19, 19, 18, 20, 19, 19, 19, 18, 19, 18, 18, 19),
        val_counts=(53, 53, 25, 53, 53, 7, 53, 52, 53, 52, 53, 52, 14, 12, 24),
        test_counts=(1000, 1011, 480, 1003, 1003, 136, 1019, 1001, 1006, 984, 1001, 989, 271, 235, 449),
        patch_size=8,
        expected_oa=87.00,
        expected_aa=88.48,
        expected_kappa=85.88,
    ),
}
