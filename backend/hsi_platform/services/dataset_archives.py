from __future__ import annotations

import logging
import tarfile
import zipfile
from pathlib import Path
from typing import BinaryIO

from ..utils import ensure_within
from .dataset_reader import DATA_SUFFIXES

logger = logging.getLogger(__name__)

ARCHIVE_SUFFIXES = (
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tbz2",
    ".tar.xz",
    ".txz",
)

MAX_ARCHIVE_BYTES = 5 * 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 20 * 1024 * 1024 * 1024
MAX_ARCHIVE_FILES = 20000


def limit_label(byte_count: int) -> str:
    """Render a byte limit as a whole-GB label for user-facing errors."""
    return f"{byte_count // (1024**3)} GB"


def is_dataset_archive(filename: str) -> bool:
    return filename.lower().endswith(ARCHIVE_SUFFIXES)


def archive_stem(filename: str) -> str:
    lower = filename.lower()
    for suffix in ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            return filename[: -len(suffix)]
    return Path(filename).stem


def _safe_member(name: str) -> Path | None:
    """Normalize an archive member path and reject traversal/absolute paths."""
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        raise ValueError(f"非法压缩包路径：{name}")
    parts: list[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"非法压缩包路径：{name}")
        # Skip macOS metadata and hidden files, matching collect_data_files.
        if part.startswith(".") or part == "__MACOSX":
            return None
        parts.append(part)
    if not parts:
        return None
    relative = Path(*parts)
    if relative.suffix.lower() not in DATA_SUFFIXES:
        return None
    return relative


def _copy_member(source: BinaryIO, target: Path, remaining: int) -> int:
    written = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        while chunk := source.read(1024 * 1024):
            written += len(chunk)
            if written > remaining:
                raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
            handle.write(chunk)
    return written


def _extract_zip(archive_path: Path, target_root: Path) -> int:
    with zipfile.ZipFile(archive_path) as archive:
        members = [info for info in archive.infolist() if not info.is_dir() and _safe_member(info.filename)]
        if len(members) > MAX_ARCHIVE_FILES:
            raise ValueError(f"压缩包内数据文件超过 {MAX_ARCHIVE_FILES} 个")
        if sum(info.file_size for info in members) > MAX_EXTRACTED_BYTES:
            raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        total = 0
        seen: set[Path] = set()
        for info in members:
            relative = _safe_member(info.filename)
            assert relative is not None
            if relative in seen:
                raise ValueError(f"压缩包内存在重复路径：{relative.as_posix()}")
            seen.add(relative)
            target = ensure_within(target_root, target_root / relative)
            with archive.open(info) as source:
                total += _copy_member(source, target, MAX_EXTRACTED_BYTES - total)
            if total > MAX_EXTRACTED_BYTES:
                raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        return len(members)


def _extract_tar(archive_path: Path, target_root: Path) -> int:
    with tarfile.open(archive_path, "r:*") as archive:
        # isfile() excludes symlinks, devices and directories.
        members = [member for member in archive.getmembers() if member.isfile() and _safe_member(member.name)]
        if len(members) > MAX_ARCHIVE_FILES:
            raise ValueError(f"压缩包内数据文件超过 {MAX_ARCHIVE_FILES} 个")
        if sum(member.size for member in members) > MAX_EXTRACTED_BYTES:
            raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        total = 0
        seen: set[Path] = set()
        for member in members:
            relative = _safe_member(member.name)
            assert relative is not None
            if relative in seen:
                raise ValueError(f"压缩包内存在重复路径：{relative.as_posix()}")
            seen.add(relative)
            source = archive.extractfile(member)
            if source is None:
                continue
            target = ensure_within(target_root, target_root / relative)
            with source:
                total += _copy_member(source, target, MAX_EXTRACTED_BYTES - total)
            if total > MAX_EXTRACTED_BYTES:
                raise ValueError(f"压缩包解压后超过 {limit_label(MAX_EXTRACTED_BYTES)} 上限")
        return len(members)


def extract_dataset_archive(archive_path: Path | str, target_root: Path | str) -> int:
    """Extract supported data files from a dataset archive.

    Returns the number of extracted files. Hidden files, macOS metadata,
    symlinks and non-data suffixes are skipped; path traversal and oversized
    archives raise ``ValueError``.
    """
    archive_path = Path(archive_path)
    target_root = Path(target_root)
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError(f"压缩包超过 {limit_label(MAX_ARCHIVE_BYTES)} 上限")
    target_root.mkdir(parents=True, exist_ok=True)
    try:
        if archive_path.name.lower().endswith(".zip"):
            return _extract_zip(archive_path, target_root)
        return _extract_tar(archive_path, target_root)
    except (zipfile.BadZipFile, tarfile.TarError) as exc:
        raise ValueError(f"无法读取压缩包：{exc}") from exc
