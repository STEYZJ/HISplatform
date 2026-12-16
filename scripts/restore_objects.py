#!/usr/bin/env python
"""Restore objects from a backup directory into the configured ObjectStore.

Usage:
    python scripts/restore_objects.py <backup>/objects [--force]

Local backend copies files directly into local_objects_dir; MinIO backend
uploads with ObjectStore.put_file. Same-size targets are skipped only when the
backup index's sha256/etag confirms target content (or, for legacy backups
without an index, by size); ``--force`` always rewrites. An empty backup
directory is reported explicitly and is a no-op unless its index expects
objects.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT / "backend", ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from hsi_platform.config import get_settings  # noqa: E402
from hsi_platform.services.object_store import (  # noqa: E402
    LocalObjectStore,
    get_object_store,
)
from hsi_platform.utils import ensure_within, sha256_file  # noqa: E402


def _safe_relative_parts(key: str) -> tuple[str, ...] | None:
    normalized = key.replace("\\", "/")
    pure = PurePosixPath(normalized)
    if pure.is_absolute():
        return None
    parts = tuple(part for part in pure.parts if part not in ("", "."))
    if not parts or any(part == ".." for part in parts):
        return None
    return parts


def _store_backend(store) -> str:
    status = getattr(store, "status", None) or {}
    return str(status.get("backend") or getattr(store, "backend_name", "unknown"))


def _local_target(store: LocalObjectStore, parts: tuple[str, ...]) -> Path:
    root = store.root.resolve()
    candidate = root.joinpath(*parts)
    return ensure_within(root, candidate)


def _normalize_entry(item: dict) -> dict:
    entry: dict = {}
    if item.get("size") is not None:
        try:
            entry["size"] = int(item["size"])
        except (TypeError, ValueError):
            pass
    sha = str(item.get("sha256") or "").strip().lower()
    if sha:
        entry["sha256"] = sha
    etag = str(item.get("etag") or "").strip().strip('"')
    if etag:
        entry["etag"] = etag
    return entry


def _normalize_entries(raw) -> dict[str, dict]:
    result: dict[str, dict] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                result[str(key)] = _normalize_entry(value)
            elif isinstance(value, str):
                entry = {"sha256": value.strip().lower()}
                if entry["sha256"]:
                    result[str(key)] = entry
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("key"):
                result[str(item["key"])] = _normalize_entry(item)
    return result


def _read_index_file(path: Path) -> dict[str, dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"无法解析对象索引 {path}: {exc}") from exc
    if isinstance(payload, dict):
        return _normalize_entries(payload.get("objects"))
    return _normalize_entries(payload)


def _load_index(
    source: Path, explicit_index: str | None
) -> tuple[dict[str, dict], Path | None]:
    source_parent = source.resolve().parent
    if explicit_index:
        path = Path(explicit_index)
        if not path.is_file():
            raise ValueError(f"对象索引文件不存在：{path}")
        return _read_index_file(path), path

    sibling = source_parent / "objects_index.json"
    if sibling.is_file():
        return _read_index_file(sibling), sibling

    manifest_path = source_parent / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = None
        if isinstance(manifest, dict):
            section = manifest.get("objects")
            if isinstance(section, dict):
                for field in ("files", "hashes", "sha256"):
                    raw = section.get(field)
                    if isinstance(raw, dict):
                        return _normalize_entries(raw), manifest_path
                index_rel = section.get("index") or section.get("index_file")
                if index_rel:
                    candidate = (manifest_path.parent / str(index_rel)).resolve()
                    try:
                        candidate.relative_to(manifest_path.parent.resolve())
                    except ValueError:
                        candidate = None
                    if candidate is not None and candidate.is_file():
                        return _read_index_file(candidate), candidate
    return {}, None


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="恢复对象备份到当前对象存储")
    parser.add_argument("source", help="备份中的 objects 目录")
    parser.add_argument(
        "--force", action="store_true", help="即使大小/校验相同也重新写入"
    )
    parser.add_argument(
        "--index",
        default=None,
        help="对象索引路径（默认自动查找同级 objects_index.json 或 manifest.json）",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="不向 stderr 输出进度"
    )
    args = parser.parse_args(argv)

    source = Path(args.source)
    if not source.is_dir():
        print(f"错误：对象备份目录不存在：{source}", file=sys.stderr)
        return 2

    try:
        index_entries, index_path = _load_index(source, args.index)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    files = sorted(
        path
        for path in source.rglob("*")
        if path.is_file() and not path.is_symlink()
    )
    total = len(files)
    if total == 0:
        if index_entries:
            print(
                f"错误：对象备份目录为空，但对象索引记录了 {len(index_entries)} 个对象：{source}",
                file=sys.stderr,
            )
            return 1
        print(f"对象备份目录为空：{source}，没有需要恢复的对象。")
        return 0

    settings = get_settings()
    try:
        store = get_object_store()
    except Exception as exc:
        print(f"错误：无法初始化对象存储：{exc}", file=sys.stderr)
        return 2

    backend = _store_backend(store)
    if settings.storage_backend.strip().lower() == "minio":
        try:
            health = store.health() or {}
        except Exception as exc:
            print(f"错误：无法检查 MinIO 状态：{exc}", file=sys.stderr)
            return 2
        if (
            backend == "local-fallback"
            or str(health.get("backend") or "") == "local-fallback"
            or str(health.get("backend") or "") != "minio"
            or not bool(health.get("ready", True))
        ):
            message = (
                "错误：配置要求 MinIO 后端，但 MinIO 不可用并回退了本地存储；"
                "为避免把对象恢复到错误位置，已中止。请先启动 MinIO 或检查配置。"
            )
            print(message, file=sys.stderr)
            return 2

    restored = 0
    restored_bytes = 0
    skipped = 0
    skipped_bytes = 0
    errors: list[dict] = []

    for index, path in enumerate(files, start=1):
        key = path.relative_to(source).as_posix()
        parts = _safe_relative_parts(key)
        if parts is None:
            errors.append({"key": key, "error": "unsafe object key"})
            continue
        try:
            size = path.stat().st_size
        except OSError as exc:
            errors.append({"key": key, "error": str(exc)})
            continue

        index_entry = index_entries.get(key) or {}
        expected_sha = str(index_entry.get("sha256") or "").strip().lower()
        expected_etag = str(index_entry.get("etag") or "").strip().strip('"')
        expected_index_size = index_entry.get("size")
        if expected_index_size is not None and int(expected_index_size) != size:
            message = (
                f"备份对象大小与索引不一致：期望 {expected_index_size}，实际 {size}"
            )
            errors.append({"key": key, "error": message})
            print(f"错误：对象恢复失败 {key}: {message}", file=sys.stderr)
            continue

        target_path: Path | None = None
        target_info: dict = {}
        existing_size: int | None = None
        try:
            if isinstance(store, LocalObjectStore):
                target_path = _local_target(store, parts)
                if target_path.is_file():
                    existing_size = target_path.stat().st_size
            else:
                info = store.stat(key)
                if isinstance(info, dict):
                    target_info = info
                    existing_size = int(info.get("size", 0))
        except Exception:
            existing_size = None

        if not args.force and existing_size is not None and existing_size == size:
            should_skip = False
            if expected_sha:
                if isinstance(store, LocalObjectStore):
                    try:
                        target_sha = sha256_file(target_path)  # type: ignore[arg-type]
                    except OSError:
                        target_sha = ""
                    should_skip = bool(target_sha) and target_sha == expected_sha
                else:
                    target_sha = str(target_info.get("sha256") or "").strip().lower()
                    if target_sha:
                        should_skip = target_sha == expected_sha
                    else:
                        target_etag = (
                            str(target_info.get("etag") or "").strip().strip('"')
                        )
                        should_skip = bool(
                            expected_etag
                            and target_etag
                            and target_etag == expected_etag
                        )
            elif expected_etag:
                target_etag = str(target_info.get("etag") or "").strip().strip('"')
                should_skip = bool(target_etag) and target_etag == expected_etag
            else:
                # Legacy backup without per-object hash: keep old size-only
                # behaviour.
                should_skip = True

            if should_skip:
                skipped += 1
                skipped_bytes += size
                if not args.quiet and (index % 100 == 0 or index == total):
                    print(f"对象恢复进度: {index}/{total}", file=sys.stderr)
                continue

        try:
            if isinstance(store, LocalObjectStore):
                target = target_path or _local_target(store, parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                temp_path = target.with_name(
                    f"{target.name}.restore.{os.getpid()}.tmp"
                )
                try:
                    temp_path.unlink(missing_ok=True)
                    shutil.copyfile(path, temp_path)
                    try:
                        os.chmod(temp_path, 0o600)
                    except OSError:
                        pass
                    temp_path.replace(target)
                    try:
                        os.chmod(target, 0o600)
                    except OSError:
                        pass
                finally:
                    temp_path.unlink(missing_ok=True)
            else:
                stored = store.put_file(key, path)
                stored_sha = str(getattr(stored, "sha256", "") or "").lower()
                if expected_sha and stored_sha and stored_sha != expected_sha:
                    raise ValueError(
                        "上传内容 sha256 与索引不一致 "
                        f"（期望 {expected_sha[:16]}...，实际 {stored_sha[:16]}...）"
                    )
        except Exception as exc:
            errors.append({"key": key, "error": str(exc)})
            print(f"错误：对象恢复失败 {key}: {exc}", file=sys.stderr)
            if not args.quiet and (index % 100 == 0 or index == total):
                print(f"对象恢复进度: {index}/{total}", file=sys.stderr)
            continue

        restored += 1
        restored_bytes += size
        if not args.quiet and (index % 100 == 0 or index == total):
            print(f"对象恢复进度: {index}/{total}", file=sys.stderr)

    print(
        f"对象恢复完成：后端={backend}，总计={total}，恢复={restored}，"
        f"跳过={skipped}，失败={len(errors)}，恢复字节={restored_bytes}"
    )
    if index_path is not None:
        print(f"已使用对象索引：{index_path}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
