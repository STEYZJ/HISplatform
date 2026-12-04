from __future__ import annotations

from hsi_platform.services.papers import parse_filename_metadata
from hsi_platform.utils import repair_filename_encoding


def test_repair_cp437_mojibake():
    assert repair_filename_encoding("（明审）论文20150920".encode("utf-8").decode("cp437")) == "（明审）论文20150920"
    assert repair_filename_encoding("Yang 等 - 2022 - Test".encode("utf-8").decode("cp437")) == "Yang 等 - 2022 - Test"
    assert repair_filename_encoding("normal.pdf") == "normal.pdf"


def test_parse_zotero_filename_formats():
    meta = parse_filename_metadata("Yang 等 - MaRS A Multi-Modality Model.pdf")
    assert meta["title"].startswith("MaRS")
    assert meta["authors"] == "Yang et al."

    meta = parse_filename_metadata("IET Image Processing - 2020 - Xue - Semi-supervised network.pdf")
    assert meta["title"] == "Semi-supervised network"
    assert meta["year"] == 2020
    assert meta["authors"] == "Xue"
