from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path
from typing import BinaryIO

from ..utils import ensure_within, repair_filename_encoding
from .upload_limits import MAX_EXTRACTED_BYTES, MAX_UPLOAD_BYTES, limit_label

ARCHIVE_SUFFIXES = (
    ".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz",
)
MAX_ARCHIVE_BYTES = MAX_UPLOAD_BYTES
# The 5 GB archive cap is the primary limit; this count only guards against
# pathological archives made of a huge number of tiny PDFs.
MAX_ARCHIVE_PDFS = 10000
MAX_PDF_BYTES = MAX_UPLOAD_BYTES


def is_pdf_archive(filename: str) -> bool:
    return filename.lower().endswith(ARCHIVE_SUFFIXES)


def _safe_member(name: str) -> Path | None:
    normalized = name.replace("\\", "/")
    if normalized.startswith("/"):
        return None
    parts: list[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    return Path(*parts) if parts else None


def _target_for(root: Path, relative: Path) -> Path:
    target = ensure_within(root, root / relative)
    if target.exists():
        stem, suffix = target.stem, target.suffix
        index = 2
        while target.exists():
            target = target.with_name(f"{stem}_{index}{suffix}")
            index += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _copy_member(source: BinaryIO, target: Path, max_bytes: int) -> int:
    size = 0
    with open(target, "wb") as handle:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"PDF 超过 {limit_label(max_bytes)} 上限：{target.name}")
            handle.write(chunk)
    if size == 0:
        target.unlink(missing_ok=True)
        raise ValueError(f"PDF 文件为空：{target.name}")
    return size


def _extract_zip(archive_path: Path, target_root: Path) -> list[Path]:
    results: list[Path] = []
    with zipfile.ZipFile(archive_path) as archive:
        infos = [
            info
            for info in archive.infolist()
            if not info.is_dir() and info.filename.lower().endswith(".pdf")
        ]
        if len(infos) > MAX_ARCHIVE_PDFS:
            raise ValueError(f"压缩包内 PDF 数量超过 {MAX_ARCHIVE_PDFS} 个")
        if sum(info.file_size for info in infos) > MAX_EXTRACTED_BYTES:
            raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        total = 0
        for info in infos:
            display_name = repair_filename_encoding(info.filename)
            relative = _safe_member(display_name)
            if relative is None:
                raise ValueError(f"非法压缩包路径：{display_name}")
            target = _target_for(target_root, relative)
            with archive.open(info) as source:
                total += _copy_member(source, target, MAX_PDF_BYTES)
            if total > MAX_EXTRACTED_BYTES:
                raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
            results.append(target)
    return results


def _extract_tar(archive_path: Path, target_root: Path) -> list[Path]:
    results: list[Path] = []
    with tarfile.open(archive_path, "r:*") as archive:
        members = [
            member
            for member in archive.getmembers()
            if member.isfile() and member.name.lower().endswith(".pdf")
        ]
        if len(members) > MAX_ARCHIVE_PDFS:
            raise ValueError(f"压缩包内 PDF 数量超过 {MAX_ARCHIVE_PDFS} 个")
        if sum(member.size for member in members) > MAX_EXTRACTED_BYTES:
            raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        total = 0
        for member in members:
            display_name = repair_filename_encoding(member.name)
            relative = _safe_member(display_name)
            if relative is None:
                raise ValueError(f"非法压缩包路径：{display_name}")
            source = archive.extractfile(member)
            if source is None:
                continue
            target = _target_for(target_root, relative)
            with source:
                total += _copy_member(source, target, MAX_PDF_BYTES)
            if total > MAX_EXTRACTED_BYTES:
                raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
            results.append(target)
    return results


def extract_pdf_archive(archive_path: Path, target_root: Path) -> list[Path]:
    """Extract PDFs from a zip/tar archive with path and size guards."""
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError(f"压缩包超过 {limit_label(MAX_ARCHIVE_BYTES)} 上限")
    target_root.mkdir(parents=True, exist_ok=True)
    if archive_path.name.lower().endswith(".zip"):
        return _extract_zip(archive_path, target_root)
    return _extract_tar(archive_path, target_root)
