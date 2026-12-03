#!/usr/bin/env python3
"""Copy local model papers into data/literature for the model detail pages.

The PDF files are local assets: copyrighted papers are not committed to Git.
The citation metadata lives in backend/hsi_platform/data/model_literature.json;
this script only makes the PDFs available when the source files exist.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT.parent / "lab" / "Mamba_test" / "论文"
DEST = ROOT / "data" / "literature"

FILES = {
    "cspt.pdf": "数据集划分依据文献/Concern_With_Center-Pixel_Labeling_Center-Specific_Perception_Transformer_Network_for_Hyperspectral_Image_Classification.pdf",
    "wd_ssmamba.pdf": "要用的论文/Zhang 等 - 2025 - Wavelet decomposition-based spectral–spatial mamba network for hyperspectral image classification.pdf",
    "no_code_mscdm.pdf": "要用的论文/A_CNN_With_Multiscale_Convolution_and_Diversified_Metric_for_Hyperspectral_Image_Classification.pdf",
    "no_code_miefsl.pdf": "要用的论文/Few-Shot_Learning_With_Mutual_Information_Enhancement_for_Hyperspectral_Image_Classification.pdf",
    "no_code_plgcn.pdf": "要用的论文/Integrating_Prototype_Learning_With_Graph_Convolution_Network_for_Effective_Active_Hyperspectral_Image_Classification.pdf",
    "no_code_bissformer.pdf": "要用的论文/Ding 等 - 2025 - Bi-SSFormer An ultralightweight binary spectral–spatial transformer for hyperspectral image classif.pdf",
    "no_code_s2dbft.pdf": "要用的论文/Zhang 等 - 2025 - S2DBFT Spectral–spatial dual-branch fusion transformer for hyperspectral image classification.pdf",
    "no_code_dbhgcn.pdf": "要用的论文/Jing 等 - 2025 - Dual-branch hypergraph convolutional network learning spectral–spatial–semantic features for hypersp.pdf",
    "dgfnet.pdf": "Dynamic gated fusion network with hierarchical multi-scale attention for hyperspectral image classification.pdf",
    "ssefn.pdf": "要用的论文/SpatialSpectral_Enhancement_and_Fusion_Network_for_Hyperspectral_Image_Classification_With_Few_Labeled_Samples.pdf",
    "hgtfn.pdf": "要用的论文/Zhao 等 - 2026 - HGTFN A hypergraph and transformer fusion network for hyperspectral image classification.pdf",
    "scmt.pdf": "Spectral_Channel_Mixing_Transformer_with_Spectral-.pdf",
    "dbmgnet.pdf": "要用的论文/Wang 等 - 2025 - DBMGNet a dual-branch mamba-GCN network for hyperspectral image classification.pdf",
    "spectralformer.pdf": "要用的论文/Hong 等 - 2022 - SpectralFormer Rethinking Hyperspectral Image Classification With Transformers.pdf",
    "ss_mamba.pdf": "Spectral-Spatial Mamba for Hyperspectral Image Classification .pdf",
    "mamba_in_mamba.pdf": "要用的论文/Zhou 等 - 2025 - Mamba-in-Mamba Centralized Mamba-Cross-Scan in Tokenized Mamba Model for Hyperspectral image classi.pdf",
    "ieee_tgrs_gcn.pdf": "要用的论文/Graph_Convolutional_Networks_for_Hyperspectral_Image_Classification.pdf",
    "cnn3d.pdf": "要用的论文/Ben Hamida 等 - 2018 - 3-D Deep Learning Approach for Remote Sensing Image Classification.pdf",
}


def main() -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    copied = 0
    for target, relative in FILES.items():
        source = SOURCE / relative
        if not source.is_file():
            print(f"skip (missing): {relative}")
            continue
        shutil.copy2(source, DEST / target)
        copied += 1
        print(f"copied {source.name} -> {target}")
    print(f"done: {copied} PDFs in {DEST}")


if __name__ == "__main__":
    main()
