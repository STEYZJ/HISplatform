from __future__ import annotations

import zipfile

import pytest


def test_all_user_uploads_share_the_five_gb_limit():
    from hsi_platform.services import dataset_archives, paper_archives, papers, upload_limits

    assert upload_limits.MAX_UPLOAD_BYTES == 5 * 1024**3
    assert upload_limits.MAX_EXTRACTED_BYTES == 20 * 1024**3
    assert dataset_archives.MAX_ARCHIVE_BYTES == upload_limits.MAX_UPLOAD_BYTES
    assert paper_archives.MAX_ARCHIVE_BYTES == upload_limits.MAX_UPLOAD_BYTES
    assert paper_archives.MAX_PDF_BYTES == upload_limits.MAX_UPLOAD_BYTES
    assert papers.MAX_PAPER_BYTES == upload_limits.MAX_UPLOAD_BYTES


def test_paper_archive_size_gate_uses_five_gb(tmp_path):
    from hsi_platform.services import paper_archives, upload_limits

    oversized = tmp_path / "papers.zip"
    with open(oversized, "wb") as handle:
        handle.truncate(upload_limits.MAX_UPLOAD_BYTES + 1)
    with pytest.raises(ValueError, match="5 GB"):
        paper_archives.extract_pdf_archive(oversized, tmp_path / "out")

    # Exactly 5 GB passes the size gate; it fails later as an unreadable ZIP.
    at_limit = tmp_path / "at-limit.zip"
    with open(at_limit, "wb") as handle:
        handle.truncate(upload_limits.MAX_UPLOAD_BYTES)
    with pytest.raises(zipfile.BadZipFile):
        paper_archives.extract_pdf_archive(at_limit, tmp_path / "out-at-limit")


def test_paper_archive_accepts_more_than_300_pdfs(tmp_path):
    from hsi_platform.services import paper_archives

    archive_path = tmp_path / "many-papers.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for index in range(301):
            archive.writestr(f"papers/paper-{index:03d}.pdf", b"%PDF-1.4\n%%EOF\n")

    extracted = paper_archives.extract_pdf_archive(archive_path, tmp_path / "many-out")
    assert len(extracted) == 301
