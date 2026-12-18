"""HISplatform 轻量 Python SDK。"""

from .hsi_client import DEFAULT_BASE_URL, HSIClient, HSIClientError

__all__ = ["HSIClient", "HSIClientError", "DEFAULT_BASE_URL"]
