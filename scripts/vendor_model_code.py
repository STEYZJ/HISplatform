#!/usr/bin/env python3
"""Copy external model source code into the platform repository.

The original repositories are only read. Destination is ``vendor/models/compare``.
Copies exclude weights, datasets, run outputs, logs, caches and VCS metadata.
A manifest records the source path, Git revision (when available), dirty state
and per-file SHA-256 so the snapshot is reproducible and auditable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT.parent / "lab" / "对比模型"
DEFAULT_DEST = ROOT / "vendor" / "models" / "compare"

# Repositories backing the 19 external model adapters, plus the shared helper
# package they import. Names match the directories under 对比模型.
REPOS = [
    "CSPT",
    "CSPT2",
    "WD-SSMamba",
    "NoCode_Reproductions",
    "DGFNet",
    "SSEFN",
    "HGTFN",
    "SCMT",
    "CSCANet-main",
    "DBMGNet",
    "IEEE_TGRS_SpectralFormer",
    "SS_Mamba",
    "Mamba-in-Mamba",
    "IEEE_TGRS_GCN",
    "common_hsi",
]

EXCLUDED_DIRS = {
    ".git", ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "__pycache__", "node_modules", ".venv", "venv", "env",
    "result", "results", "output", "outputs", "logs", "runs", "checkpoints",
    "official_splits", "train test gt", "tmp", "temp", "wandb", "lightning_logs",
    "dataset", "datasets",
}

# Files that are code or configuration. Binary weights, datasets, plots and
# archives are not copied; small .mat assets under data/ are allowed below.
TEXT_EXTENSIONS = {
    ".py", ".m", ".sh", ".bash", ".yaml", ".yml", ".json", ".cfg", ".toml",
    ".ini", ".md", ".txt", ".c", ".h", ".cpp", ".cu", ".prototxt", ".solver",
    ".patch", ".diff", ".bib", ".tex", ".html", ".css", ".js", ".ts",
}

BINARY_DENY_EXTENSIONS = {
    ".pth", ".pt", ".ckpt", ".mat", ".npy", ".npz", ".h5", ".hdf5", ".pkl",
    ".joblib", ".bin", ".zip", ".tar", ".gz", ".7z", ".rar", ".pdf", ".png",
    ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".mp4", ".avi", ".gif", ".so",
    ".o", ".a", ".pyc", ".pyo",
}

SMALL_ASSET_LIMIT = 1_000_000  # 1 MB; lets tiny colormap/test assets through
MAX_TEXT_FILE = 2_000_000      # skip generated JSON/blobs larger than this


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_info(repo: Path) -> dict:
    if not (repo / ".git").exists():
        return {"revision": None, "dirty": None}
    try:
        revision = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
        status = subprocess.check_output(
            ["git", "-C", str(repo), "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL
        )
        return {"revision": revision, "dirty": bool(status.strip())}
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {"revision": None, "dirty": None}


def wanted(relative: Path, size: int) -> bool:
    suffix = relative.suffix.lower()
    if size > MAX_TEXT_FILE:
        return False
    if suffix in TEXT_EXTENSIONS:
        return True
    # Tiny files under data/ are code assets (e.g. AVIRIS_colormap.mat), not
    # datasets or run artifacts. Everything else binary stays out of the copy.
    if relative.parts and relative.parts[0] == "data" and suffix == ".mat" and size <= SMALL_ASSET_LIMIT:
        return True
    return False


def copy_repo(source: Path, dest: Path) -> dict:
    files: list[dict] = []
    skipped = 0
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(
            name for name in dirnames
            if name not in EXCLUDED_DIRS and not name.startswith(".git")
        )
        current = Path(dirpath)
        for name in sorted(filenames):
            src = current / name
            if src.is_symlink() or not src.is_file():
                continue
            rel = src.relative_to(source)
            try:
                size = src.stat().st_size
            except OSError:
                continue
            if not wanted(rel, size):
                skipped += 1
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            files.append({
                "path": str(rel),
                "bytes": size,
                "sha256": sha256(src),
            })
    return {
        "source": str(source.relative_to(ROOT.parent)),
        "destination": str(dest.relative_to(ROOT)),
        "files": len(files),
        "bytes": sum(item["bytes"] for item in files),
        "skipped": skipped,
        "git": git_info(source),
        "_files": files,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="对比模型 root")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="vendor destination")
    parser.add_argument("--clean", action="store_true", help="remove destination before copying")
    args = parser.parse_args()

    source_root = args.source.resolve()
    dest_root = args.dest.resolve()
    if args.clean and dest_root.exists():
        shutil.rmtree(dest_root)

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_root": os.path.relpath(source_root, ROOT.parent),
        "note": "Source snapshots copied for platform use. Original repositories are not modified.",
        "repositories": {},
    }

    for repo_name in REPOS:
        source = source_root / repo_name
        if not source.is_dir():
            raise SystemExit(f"missing source repository: {source}")
        print(f"copying {repo_name} ...")
        info = copy_repo(source, dest_root / repo_name)
        manifest["repositories"][repo_name] = info
        checksum_lines = [
            f"{item['sha256']}  {item['path']}" for item in info.pop("_files")
        ]
        (dest_root / repo_name / "FILES.sha256").write_text(
            "\n".join(checksum_lines) + "\n", encoding="utf-8"
        )

    manifest_path = dest_root.parent / "MANIFEST.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    total_files = sum(item["files"] for item in manifest["repositories"].values())
    total_bytes = sum(item["bytes"] for item in manifest["repositories"].values())
    print(f"copied {total_files} files, {total_bytes / 1e6:.1f} MB -> {dest_root}")
    print(f"manifest: {manifest_path}")


if __name__ == "__main__":
    main()
