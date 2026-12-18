from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

import pytest


def _enable_encryption(monkeypatch, root):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.object_store import reset_object_store

    monkeypatch.setenv("HISPLATFORM_STORAGE_ENCRYPTION_ENABLED", "1")
    monkeypatch.delenv("HISPLATFORM_STORAGE_ENCRYPTION_KEY", raising=False)
    reset_settings_cache()
    reset_object_store()
    root_path = root / "var" / "objects"
    root_path.mkdir(parents=True, exist_ok=True)
    return root_path


def test_encrypted_object_store_roundtrip_and_plaintext_fallback(isolated_platform, monkeypatch):
    from hsi_platform.config import get_settings
    from hsi_platform.services.object_store import get_object_store

    objects_dir = _enable_encryption(monkeypatch, isolated_platform)
    store = get_object_store()
    assert store.backend_name == "local"

    payload = b"secret dataset bytes " * 5000  # 多分块
    stored = store.put_bytes("datasets/demo/cube.bin", payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()
    assert stored.size == len(payload)
    assert store.read_bytes("datasets/demo/cube.bin") == payload
    assert store.object_size("datasets/demo/cube.bin") == len(payload)
    info = store.stat("datasets/demo/cube.bin")
    assert info["size"] == len(payload)
    assert info["sha256"] == hashlib.sha256(payload).hexdigest()
    assert store.presigned_url("datasets/demo/cube.bin") is None
    assert b"".join(store.iter_bytes("datasets/demo/cube.bin", chunk_size=8192)) == payload

    raw_path = objects_dir / "datasets/demo/cube.bin"
    raw_bytes = raw_path.read_bytes()
    assert raw_bytes.startswith(b"HISENC1")
    assert payload[:64] not in raw_bytes

    # put_file / download_to / copy
    source = isolated_platform / "source.bin"
    source.write_bytes(payload)
    store.put_file("runs/1/artifact.bin", source)
    target = isolated_platform / "download.bin"
    store.download_to("runs/1/artifact.bin", target)
    assert target.read_bytes() == payload
    copied = store.copy("runs/1/artifact.bin", "runs/1/copy.bin")
    assert copied.size == len(payload)
    assert store.read_bytes("runs/1/copy.bin") == payload

    # 历史明文对象可直接读取，stat 返回原值
    legacy = objects_dir / "legacy" / "old.txt"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"plain legacy")
    assert store.read_bytes("legacy/old.txt") == b"plain legacy"
    assert store.object_size("legacy/old.txt") == len(b"plain legacy")
    assert store.stat("legacy/old.txt")["sha256"] == hashlib.sha256(b"plain legacy").hexdigest()

    key_file = isolated_platform / "var" / "storage-encryption.key"
    assert key_file.is_file()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    # 密钥不匹配时给出中文错误，不返回错误明文。
    from hsi_platform.services.storage_crypto import StorageDecryptError

    monkeypatch.setenv("HISPLATFORM_STORAGE_ENCRYPTION_KEY", "different-secret")
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.object_store import reset_object_store

    reset_settings_cache()
    reset_object_store()
    wrong_store = get_object_store()
    with pytest.raises(StorageDecryptError, match="解密失败"):
        wrong_store.read_bytes("datasets/demo/cube.bin")


def test_encrypted_object_store_can_be_disabled(isolated_platform, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.services.object_store import get_object_store, reset_object_store

    monkeypatch.setenv("HISPLATFORM_STORAGE_ENCRYPTION_ENABLED", "0")
    reset_settings_cache()
    reset_object_store()
    store = get_object_store()
    store.put_bytes("plain/key.bin", b"hello")
    raw = (isolated_platform / "var" / "objects" / "plain" / "key.bin").read_bytes()
    assert raw == b"hello"
