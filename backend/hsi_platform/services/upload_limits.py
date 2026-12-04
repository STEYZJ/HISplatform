"""Shared size limits for every user-facing upload.

Dataset files, paper PDFs/archives and model packages all use the same
5 GB per-file upload cap. Archives may expand up to 20 GB in total.
"""

from __future__ import annotations

MAX_UPLOAD_BYTES = 5 * 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 20 * 1024 * 1024 * 1024


def limit_label(byte_count: int) -> str:
    """Render a byte limit as a whole-GB label for user-facing errors."""
    return f"{byte_count // (1024**3)} GB"
