"""对象存储静态加密：分块 AES-256-GCM 流式加解密。

文件格式（HISENC1）：
    magic "HISENC1" (7 bytes)
    plaintext_size (8 bytes big-endian unsigned)
    repeated chunks:
        ciphertext_length (4 bytes big-endian unsigned)
        nonce (12 bytes)
        ciphertext (plaintext_len + 16 bytes GCM tag)

- 每个 chunk 独立 nonce，使用 chunk 序号作为 AAD 防止重排/截断混淆。
- 读取时若无 magic 头则按历史明文对象原样处理（向后兼容）。
- 密钥来自 HISPLATFORM_STORAGE_ENCRYPTION_KEY（sha256 派生），未设置时使用/生成
  var/storage-encryption.key（权限 600）。密钥丢失将无法解密已有加密对象。
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
import threading
import time
from pathlib import Path
from typing import BinaryIO, Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..config import get_settings

MAGIC = b"HISENC1"
HEADER_STRUCT = struct.Struct(">Q")
HEADER_LENGTH = len(MAGIC) + HEADER_STRUCT.size
CHUNK_SIZE = 1024 * 1024
NONCE_SIZE = 12
MAX_CHUNK_SIZE = 64 * 1024 * 1024
_KEY_LOCK = threading.Lock()
_KEY_CACHE: dict[str, bytes] = {}


class StorageDecryptError(ValueError):
    """对象解密失败（密钥不匹配或数据损坏）。"""


def _derive_key(secret: str | bytes) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    return hashlib.sha256(b"hsi-storage-encryption:" + raw).digest()


def _key_path() -> Path:
    return get_settings().var_dir / "storage-encryption.key"


def get_storage_key() -> bytes:
    settings = get_settings()
    configured = str(getattr(settings, "storage_encryption_key", "") or "").strip()
    if configured:
        cache_key = "env:" + hashlib.sha256(configured.encode("utf-8")).hexdigest()
        cached = _KEY_CACHE.get(cache_key)
        if cached is None:
            cached = _derive_key(configured)
            _KEY_CACHE.clear()
            _KEY_CACHE[cache_key] = cached
        return cached
    path = _key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cache_key = f"file:{path.resolve()}"
    with _KEY_LOCK:
        cached = _KEY_CACHE.get(cache_key)
        if cached is not None:
            return cached
        if path.is_file():
            for _attempt in range(5):
                data = path.read_bytes().strip()
                if data:
                    try:
                        os.chmod(path, 0o600)
                    except OSError:
                        pass
                    key = _derive_key(data)
                    _KEY_CACHE.clear()
                    _KEY_CACHE[cache_key] = key
                    return key
                time.sleep(0.05)
            raise StorageDecryptError(
                "对象存储加密密钥文件为空或不可读，请检查 var/storage-encryption.key"
            )
        token = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            data = path.read_bytes().strip()
            if not data:
                raise StorageDecryptError("对象存储加密密钥文件为空，请检查 var/storage-encryption.key")
            key = _derive_key(data)
        else:
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(token)
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            key = _derive_key(token)
        _KEY_CACHE.clear()
        _KEY_CACHE[cache_key] = key
        return key


def encryption_enabled(settings=None) -> bool:
    settings = settings or get_settings()
    return bool(getattr(settings, "storage_encryption_enabled", False))


def is_encrypted_bytes(data: bytes) -> bool:
    return bytes(data or b"").startswith(MAGIC)


def parse_header(head: bytes) -> tuple[int, int] | None:
    """返回 (plaintext_size, header_length)；不是加密对象返回 None。"""
    if len(head) < HEADER_LENGTH or not head.startswith(MAGIC):
        return None
    size = HEADER_STRUCT.unpack(head[len(MAGIC):HEADER_LENGTH])[0]
    return int(size), HEADER_LENGTH


def plaintext_size_from_head(head: bytes) -> int | None:
    parsed = parse_header(head)
    return parsed[0] if parsed else None


def encrypt_bytes(data: bytes) -> bytes:
    raw = bytes(data)
    key = get_storage_key()
    aes = AESGCM(key)
    out = bytearray(MAGIC)
    out += HEADER_STRUCT.pack(len(raw))
    index = 0
    for start in range(0, len(raw), CHUNK_SIZE):
        chunk = raw[start:start + CHUNK_SIZE]
        nonce = os.urandom(NONCE_SIZE)
        ciphertext = aes.encrypt(nonce, chunk, str(index).encode("ascii"))
        out += struct.pack(">I", len(ciphertext))
        out += nonce
        out += ciphertext
        index += 1
    return bytes(out)


def decrypt_bytes(data: bytes) -> bytes:
    raw = bytes(data)
    parsed = parse_header(raw[:HEADER_LENGTH])
    if parsed is None:
        return raw
    expected_size, offset = parsed
    key = get_storage_key()
    aes = AESGCM(key)
    parts: list[bytes] = []
    index = 0
    total = 0
    while offset < len(raw):
        if offset + 4 > len(raw):
            raise StorageDecryptError("加密对象被截断（缺少块长度）")
        (length,) = struct.unpack(">I", raw[offset:offset + 4])
        offset += 4
        if length < NONCE_SIZE + 16 or length > MAX_CHUNK_SIZE:
            raise StorageDecryptError("加密对象块长度非法")
        if offset + NONCE_SIZE + length > len(raw):
            raise StorageDecryptError("加密对象被截断（数据块不完整）")
        nonce = raw[offset:offset + NONCE_SIZE]
        ciphertext = raw[offset + NONCE_SIZE:offset + NONCE_SIZE + length]
        offset += NONCE_SIZE + length
        try:
            chunk = aes.decrypt(nonce, ciphertext, str(index).encode("ascii"))
        except InvalidTag as exc:
            raise StorageDecryptError(
                "对象解密失败：密钥不匹配或数据损坏，请检查 "
                "HISPLATFORM_STORAGE_ENCRYPTION_KEY / var/storage-encryption.key"
            ) from exc
        parts.append(chunk)
        total += len(chunk)
        index += 1
    if total != expected_size:
        raise StorageDecryptError("加密对象长度校验失败")
    return b"".join(parts)


def encrypt_stream(source: BinaryIO, target: BinaryIO, plaintext_size: int) -> str:
    """流式加密；返回明文字节 sha256（hex）。"""
    key = get_storage_key()
    aes = AESGCM(key)
    target.write(MAGIC)
    target.write(HEADER_STRUCT.pack(int(plaintext_size)))
    digest = hashlib.sha256()
    index = 0
    remaining = int(plaintext_size)
    while remaining > 0:
        chunk = source.read(min(CHUNK_SIZE, remaining))
        if not chunk:
            raise ValueError("源文件读取提前结束，大小与预期不一致")
        remaining -= len(chunk)
        digest.update(chunk)
        nonce = os.urandom(NONCE_SIZE)
        ciphertext = aes.encrypt(nonce, chunk, str(index).encode("ascii"))
        target.write(struct.pack(">I", len(ciphertext)))
        target.write(nonce)
        target.write(ciphertext)
        index += 1
    if source.read(1):
        raise ValueError("源文件大小与预期不一致")
    return digest.hexdigest()


def encrypt_file(source_path: Path | str, target_path: Path | str) -> tuple[str, int]:
    source = Path(source_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    size = source.stat().st_size
    with open(source, "rb") as src, open(target, "wb") as dst:
        digest = encrypt_stream(src, dst, size)
    return digest, int(size)


def decrypt_stream_to(source: BinaryIO, target: BinaryIO) -> bool:
    """解密流到目标；返回 True 表示源对象是加密格式，False 表示明文原样复制。"""
    head = source.read(HEADER_LENGTH)
    if not head.startswith(MAGIC):
        target.write(head)
        while chunk := source.read(CHUNK_SIZE):
            target.write(chunk)
        return False
    parsed = parse_header(head)
    if parsed is None:
        raise StorageDecryptError("加密对象头不完整")
    expected_size, _ = parsed
    key = get_storage_key()
    aes = AESGCM(key)
    total = 0
    index = 0
    while True:
        length_bytes = source.read(4)
        if not length_bytes:
            break
        if len(length_bytes) != 4:
            raise StorageDecryptError("加密对象被截断（缺少块长度）")
        (length,) = struct.unpack(">I", length_bytes)
        if length < NONCE_SIZE + 16 or length > MAX_CHUNK_SIZE:
            raise StorageDecryptError("加密对象块长度非法")
        nonce = source.read(NONCE_SIZE)
        if len(nonce) != NONCE_SIZE:
            raise StorageDecryptError("加密对象被截断（nonce 不完整）")
        ciphertext = source.read(length)
        if len(ciphertext) != length:
            raise StorageDecryptError("加密对象被截断（数据块不完整）")
        try:
            chunk = aes.decrypt(nonce, ciphertext, str(index).encode("ascii"))
        except InvalidTag as exc:
            raise StorageDecryptError(
                "对象解密失败：密钥不匹配或数据损坏，请检查 "
                "HISPLATFORM_STORAGE_ENCRYPTION_KEY / var/storage-encryption.key"
            ) from exc
        target.write(chunk)
        total += len(chunk)
        index += 1
    if total != expected_size:
        raise StorageDecryptError("加密对象长度校验失败")
    return True


def decrypt_file(source_path: Path | str, target_path: Path | str) -> bool:
    source = Path(source_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(source, "rb") as src, open(target, "wb") as dst:
        return decrypt_stream_to(src, dst)


def iter_decrypted_file(path: Path | str, chunk_size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """流式读取（自动识别加密/明文）并产出明文块。"""
    file_path = Path(path)
    chunk_size = max(1024, int(chunk_size))
    with open(file_path, "rb") as handle:
        head = handle.read(HEADER_LENGTH)
        if not head.startswith(MAGIC):
            handle.seek(0)
            while chunk := handle.read(chunk_size):
                yield chunk
            return
        parsed = parse_header(head)
        if parsed is None:
            raise StorageDecryptError("加密对象头不完整")
        expected_size, _ = parsed
        key = get_storage_key()
        aes = AESGCM(key)
        total = 0
        index = 0
        while True:
            length_bytes = handle.read(4)
            if not length_bytes:
                break
            if len(length_bytes) != 4:
                raise StorageDecryptError("加密对象被截断（缺少块长度）")
            (length,) = struct.unpack(">I", length_bytes)
            if length < NONCE_SIZE + 16 or length > MAX_CHUNK_SIZE:
                raise StorageDecryptError("加密对象块长度非法")
            nonce = handle.read(NONCE_SIZE)
            ciphertext = handle.read(length)
            if len(nonce) != NONCE_SIZE or len(ciphertext) != length:
                raise StorageDecryptError("加密对象被截断")
            try:
                chunk = aes.decrypt(nonce, ciphertext, str(index).encode("ascii"))
            except InvalidTag as exc:
                raise StorageDecryptError(
                    "对象解密失败：密钥不匹配或数据损坏，请检查 "
                    "HISPLATFORM_STORAGE_ENCRYPTION_KEY / var/storage-encryption.key"
                ) from exc
            total += len(chunk)
            index += 1
            for start in range(0, len(chunk), chunk_size):
                yield chunk[start:start + chunk_size]
        if total != expected_size:
            raise StorageDecryptError("加密对象长度校验失败")
