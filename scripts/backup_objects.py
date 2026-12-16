#!/usr/bin/env python
"""Stream all objects from the configured ObjectStore into a backup directory.

This helper is called by scripts/backup.sh but can also be run directly:

    python scripts/backup_objects.py --dest var/backups/<ts>/objects

It uses the platform's own get_object_store() so both local and MinIO backends
work. Objects are streamed through ObjectStore.download_to (never read fully
into memory). A per-object index (key, size, sha256, optional etag) is written
next to the objects directory as ``objects_index.json`` by default; incremental
backups verify same-size targets against the source/previous index hash and
re-download when content differs. Machine-readable summary is printed as JSON
on stdout; progress goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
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
from hsi_platform.utils import sha256_file  # noqa: E402

INDEX_SCHEMA = 1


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


def _load_existing_index(path: Path) -> dict[str, dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    objects = payload.get("objects") if isinstance(payload, dict) else None
    if isinstance(objects, dict):
        return {
            str(key): value
            for key, value in objects.items()
            if isinstance(value, dict)
        }
    if isinstance(objects, list):
        result: dict[str, dict] = {}
        for item in objects:
            if isinstance(item, dict) and item.get("key"):
                result[str(item["key"])] = item
        return result
    return {}


def _write_index(
    path: Path,
    *,
    backend: str,
    entries: dict[str, dict],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    total_bytes = sum(int(item.get("size") or 0) for item in entries.values())
    payload = {
        "schema": INDEX_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "backend": backend,
        "object_count": len(entries),
        "bytes": total_bytes,
        "objects": entries,
    }
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            handle.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="备份对象存储中的全部对象")
    parser.add_argument(
        "--dest",
        default="var/backups/objects",
        help="对象备份目标目录（默认 var/backups/objects）",
    )
    parser.add_argument(
        "--index",
        default=None,
        help="对象 sha256 索引输出路径（默认：目标目录同级的 objects_index.json）",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="不向 stderr 输出进度"
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        store = get_object_store()
    except Exception as exc:
        print(f"错误：无法初始化对象存储：{exc}", file=sys.stderr)
        return 2

    backend = _store_backend(store)
    if settings.storage_backend.strip().lower() == "minio":
        health = {}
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
                "为避免生成不完整备份，已中止。请先启动 MinIO 或检查配置。"
            )
            print(message, file=sys.stderr)
            return 2

    try:
        keys = sorted(str(key) for key in store.list_keys())
    except Exception as exc:
        print(f"错误：无法列举对象：{exc}", file=sys.stderr)
        return 2

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    index_path = (
        Path(args.index)
        if args.index
        else dest.resolve().parent / "objects_index.json"
    )
    previous_entries = _load_existing_index(index_path)

    total = len(keys)
    total_bytes = 0
    downloaded = 0
    downloaded_bytes = 0
    skipped = 0
    skipped_bytes = 0
    errors: list[dict] = []
    entries: dict[str, dict] = {}
    is_local = isinstance(store, LocalObjectStore)

    for index, key in enumerate(keys, start=1):
        parts = _safe_relative_parts(key)
        if parts is None:
            errors.append({"key": key, "error": "unsafe object key"})
            continue
        target = dest.joinpath(*parts)
        expected_size: int | None
        try:
            expected_size = int(store.object_size(key))
        except Exception:
            expected_size = None

        source_info: dict = {}
        if not is_local:
            # Remote stat is a cheap HEAD call and gives sha256 (if stored in
            # metadata) plus ETag for change detection.
            try:
                info = store.stat(key)
                if isinstance(info, dict):
                    source_info = info
                    if info.get("size") is not None:
                        expected_size = int(info["size"])
            except Exception:
                source_info = {}

        target_size: int | None = None
        try:
            if target.is_file():
                target_size = target.stat().st_size
        except OSError:
            target_size = None

        source_sha = str(source_info.get("sha256") or "").strip().lower()
        source_etag = str(source_info.get("etag") or "").strip().strip('"')

        if (
            target_size is not None
            and expected_size is not None
            and target_size == expected_size
        ):
            if is_local:
                try:
                    info = store.stat(key)
                    if isinstance(info, dict):
                        source_info = info
                        source_sha = str(info.get("sha256") or "").strip().lower()
                        source_etag = (
                            str(info.get("etag") or "").strip().strip('"')
                        )
                        if info.get("size") is not None:
                            expected_size = int(info["size"])
                except Exception:
                    source_sha = ""
                    source_etag = ""

            if expected_size == target_size:
                skipped_now = False
                if source_sha:
                    try:
                        target_sha = sha256_file(target)
                    except OSError:
                        target_sha = ""
                    if target_sha and target_sha == source_sha:
                        skipped_now = True
                        entry = {"size": target_size, "sha256": source_sha}
                        if source_etag:
                            entry["etag"] = source_etag
                        entries[key] = entry
                elif source_etag and expected_size == target_size:
                    previous = previous_entries.get(key) or {}
                    previous_etag = str(previous.get("etag") or "").strip('"')
                    previous_sha = str(previous.get("sha256") or "").lower()
                    if (
                        previous_etag
                        and previous_etag == source_etag
                        and previous_sha
                        and previous.get("size") == target_size
                    ):
                        try:
                            target_sha = sha256_file(target)
                        except OSError:
                            target_sha = ""
                        if target_sha and target_sha == previous_sha:
                            skipped_now = True
                            entries[key] = {
                                "size": target_size,
                                "sha256": previous_sha,
                                "etag": source_etag,
                            }
                if skipped_now:
                    skipped += 1
                    skipped_bytes += target_size
                    total_bytes += target_size
                    if not args.quiet and (index % 100 == 0 or index == total):
                        print(f"对象备份进度: {index}/{total}", file=sys.stderr)
                    continue

        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target.with_name(target.name + ".part")
        try:
            temp_path.unlink(missing_ok=True)
            store.download_to(key, temp_path)
            size = temp_path.stat().st_size
            digest = sha256_file(temp_path)
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
            temp_path.replace(target)
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            errors.append({"key": key, "error": str(exc)})
            print(f"错误：对象备份失败 {key}: {exc}", file=sys.stderr)
            if not args.quiet and (index % 100 == 0 or index == total):
                print(f"对象备份进度: {index}/{total}", file=sys.stderr)
            continue

        entry = {"size": size, "sha256": digest}
        if source_etag:
            entry["etag"] = source_etag
        entries[key] = entry
        downloaded += 1
        downloaded_bytes += size
        total_bytes += size
        if not args.quiet and (index % 100 == 0 or index == total):
            print(f"对象备份进度: {index}/{total}", file=sys.stderr)

    if errors:
        print(
            f"错误：{len(errors)} 个对象备份失败，备份不完整。", file=sys.stderr
        )

    index_written = False
    if not errors:
        _write_index(index_path, backend=backend, entries=entries)
        index_written = True

    summary = {
        "backend": backend,
        "object_count": total,
        "bytes": total_bytes,
        "downloaded": downloaded,
        "downloaded_bytes": downloaded_bytes,
        "skipped": skipped,
        "skipped_bytes": skipped_bytes,
        "error_count": len(errors),
        "errors": errors[:50],
        "index": str(index_path),
        "index_written": index_written,
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
