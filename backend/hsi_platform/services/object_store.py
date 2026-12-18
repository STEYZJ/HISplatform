from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from ..config import get_settings
from ..utils import ensure_within, guess_content_type, sha256_bytes, sha256_file
from .storage_crypto import (
    HEADER_LENGTH,
    StorageDecryptError,
    decrypt_bytes,
    decrypt_file,
    decrypt_stream_to,
    encrypt_bytes,
    encrypt_file,
    is_encrypted_bytes,
    iter_decrypted_file,
    plaintext_size_from_head,
)

logger = logging.getLogger(__name__)


class ObjectStoreError(RuntimeError):
    """Base class for object store failures."""


class ObjectStoreUnavailableError(ObjectStoreError):
    """The object store could not be queried (network/auth/backend error)."""


class ObjectMissingError(ObjectStoreError):
    """The requested object is definitively missing from the store."""


@dataclass
class StoredObject:
    key: str
    sha256: str
    size: int
    content_type: str

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "sha256": self.sha256,
            "size": self.size,
            "content_type": self.content_type,
        }


class ObjectStore:
    backend_name = "unknown"

    def __init__(self) -> None:
        self.status: dict = {"backend": self.backend_name, "ready": True, "detail": ""}

    def health(self) -> dict:
        return dict(self.status)

    def put_bytes(
        self, key: str, data: bytes, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        raise NotImplementedError

    def put_file(
        self, key: str, path: Path | str, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        path = Path(path)
        return self.put_bytes(
            key,
            path.read_bytes(),
            content_type=content_type or guess_content_type(filename or path.name),
            filename=filename or path.name,
        )

    def put_fileobj(
        self,
        key: str,
        fileobj: BinaryIO,
        content_type: str | None = None,
        filename: str = "",
    ) -> StoredObject:
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename).suffix) as tmp:
            shutil.copyfileobj(fileobj, tmp, length=1024 * 1024)
            temp_path = Path(tmp.name)
        try:
            return self.put_file(key, temp_path, content_type=content_type, filename=filename)
        finally:
            temp_path.unlink(missing_ok=True)

    def download_to(self, key: str, path: Path | str) -> Path:
        raise NotImplementedError

    def read_head(self, key: str, length: int = 64) -> bytes:
        """读取对象开头若干字节（用于识别加密头），默认回退为 read_bytes。"""
        return self.read_bytes(key)[: max(0, int(length))]

    def read_bytes(self, key: str, max_size: int | None = None) -> bytes:
        raise NotImplementedError

    def iter_bytes(self, key: str, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
        data = self.read_bytes(key)
        for start in range(0, len(data), chunk_size):
            yield data[start : start + chunk_size]

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        raise NotImplementedError

    def stat(self, key: str) -> dict:
        raise NotImplementedError

    def object_size(self, key: str) -> int:
        """Cheap size lookup; subclasses should override to avoid hashing."""
        return int(self.stat(key).get("size") or 0)

    def list_keys(self) -> list[str]:
        """Return all object keys in the store.

        Implementations should avoid reading object contents. The base class
        deliberately does not enumerate unknown backends.
        """
        raise NotImplementedError

    def presigned_url(self, key: str, expires_seconds: int = 3600) -> str | None:
        return None

    def copy(self, source_key: str, target_key: str) -> StoredObject:
        data = self.read_bytes(source_key)
        info = self.stat(source_key)
        return self.put_bytes(
            target_key,
            data,
            content_type=info.get("content_type", "application/octet-stream"),
        )


class LocalObjectStore(ObjectStore):
    backend_name = "local"

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            detail = str(self.root.resolve().relative_to(get_settings().root_dir.resolve()))
        except ValueError:
            detail = str(self.root)
        self.status = {"backend": "local", "ready": True, "detail": detail}

    def _path(self, key: str) -> Path:
        clean = key.lstrip("/").replace("\\", "/")
        if ".." in clean.split("/"):
            raise ValueError("Invalid object key")
        return ensure_within(self.root, self.root / clean)

    def put_bytes(
        self, key: str, data: bytes, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        digest = sha256_bytes(data)
        return StoredObject(
            key=key,
            sha256=digest,
            size=len(data),
            content_type=content_type or guess_content_type(filename or key),
        )

    def put_file(
        self, key: str, path: Path | str, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        path = Path(path)
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        shutil.copyfile(path, tmp)
        tmp.replace(target)
        return StoredObject(
            key=key,
            sha256=sha256_file(target),
            size=target.stat().st_size,
            content_type=content_type or guess_content_type(filename or path.name),
        )

    def download_to(self, key: str, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._path(key), target)
        return target

    def read_head(self, key: str, length: int = 64) -> bytes:
        with open(self._path(key), "rb") as handle:
            return handle.read(max(0, int(length)))

    def read_bytes(self, key: str, max_size: int | None = None) -> bytes:
        path = self._path(key)
        if max_size is not None and path.stat().st_size > max_size:
            raise ValueError(f"Object too large to read: {key}")
        return path.read_bytes()

    def iter_bytes(self, key: str, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
        with open(self._path(key), "rb") as handle:
            while chunk := handle.read(chunk_size):
                yield chunk

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        try:
            info = self._path(key).stat()
        except FileNotFoundError:
            return False
        return stat.S_ISREG(info.st_mode)

    def stat(self, key: str) -> dict:
        path = self._path(key)
        return {
            "key": key,
            "size": path.stat().st_size,
            "content_type": guess_content_type(path.name),
            "sha256": sha256_file(path),
        }

    def object_size(self, key: str) -> int:
        return self._path(key).stat().st_size

    def list_keys(self) -> list[str]:
        if not self.root.is_dir() or self.root.is_symlink():
            return []
        keys: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = sorted(
                name for name in dirnames if not (base / name).is_symlink()
            )
            for name in sorted(filenames):
                if name.endswith((".tmp", ".part")):
                    continue
                path = base / name
                try:
                    info = path.lstat()
                except OSError:
                    continue
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    continue
                try:
                    keys.append(path.relative_to(self.root).as_posix())
                except ValueError:
                    continue
        return sorted(keys)


class MinioObjectStore(ObjectStore):
    backend_name = "minio"

    def __init__(self) -> None:
        super().__init__()
        import boto3
        from botocore.config import Config

        settings = get_settings()
        self.bucket = settings.minio_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=f"http{'s' if settings.minio_secure else ''}://{settings.minio_endpoint}",
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name="us-east-1",
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=60,
                retries={"max_attempts": 3},
            ),
        )
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            try:
                self.client.create_bucket(Bucket=self.bucket)
            except Exception as exc:  # pragma: no cover - network dependent
                raise RuntimeError(f"Cannot create MinIO bucket {self.bucket}: {exc}") from exc
        self.status = {
            "backend": "minio",
            "ready": True,
            "detail": f"{settings.minio_endpoint}/{self.bucket}",
        }

    def health(self) -> dict:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return dict(self.status, ready=True)
        except Exception as exc:
            return dict(self.status, ready=False, detail=str(exc))

    def put_bytes(
        self, key: str, data: bytes, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        digest = sha256_bytes(data)
        content_type = content_type or guess_content_type(filename or key)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": digest},
        )
        return StoredObject(key=key, sha256=digest, size=len(data), content_type=content_type)

    def put_file(
        self, key: str, path: Path | str, content_type: str | None = None, filename: str = ""
    ) -> StoredObject:
        path = Path(path)
        digest = sha256_file(path)
        content_type = content_type or guess_content_type(filename or path.name)
        with open(path, "rb") as handle:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=handle,
                ContentType=content_type,
                Metadata={"sha256": digest},
            )
        return StoredObject(
            key=key, sha256=digest, size=path.stat().st_size, content_type=content_type
        )

    def download_to(self, key: str, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, key, str(target))
        return target

    def read_head(self, key: str, length: int = 64) -> bytes:
        length = max(1, int(length))
        response = self.client.get_object(
            Bucket=self.bucket, Key=key, Range=f"bytes=0-{length - 1}"
        )
        body = response["Body"]
        try:
            return body.read(length)
        finally:
            body.close()

    def read_bytes(self, key: str, max_size: int | None = None) -> bytes:
        if max_size is not None:
            info = self.stat(key)
            if info.get("size", 0) > max_size:
                raise ValueError(f"Object too large to read: {key}")
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        return response["Body"].read()

    def iter_bytes(self, key: str, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            while chunk := body.read(chunk_size):
                yield chunk
        finally:
            body.close()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            response = getattr(exc, "response", {}) or {}
            code = str((response.get("Error") or {}).get("Code") or "")
            status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if status == 404 or code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise ObjectStoreUnavailableError(
                f"object existence check failed for {key}: {exc}"
            ) from exc
        except Exception as exc:
            raise ObjectStoreUnavailableError(
                f"object existence check failed for {key}: {exc}"
            ) from exc

    def stat(self, key: str) -> dict:
        response = self.client.head_object(Bucket=self.bucket, Key=key)
        return {
            "key": key,
            "size": response.get("ContentLength", 0),
            "content_type": response.get("ContentType", "application/octet-stream"),
            "sha256": (response.get("Metadata") or {}).get("sha256", ""),
            "etag": str(response.get("ETag") or "").strip('"'),
        }

    def object_size(self, key: str) -> int:
        response = self.client.head_object(Bucket=self.bucket, Key=key)
        return int(response.get("ContentLength", 0))

    def list_keys(self) -> list[str]:
        keys: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket):
            for item in page.get("Contents") or []:
                key = item.get("Key")
                if key is not None:
                    keys.append(key)
        return keys

    def presigned_url(self, key: str, expires_seconds: int = 3600) -> str | None:
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires_seconds,
            )
        except Exception:
            return None


class EncryptedObjectStore(ObjectStore):
    """对象存储静态加密包装：写时加密、读时解密，兼容历史明文对象。"""

    def __init__(self, inner: ObjectStore) -> None:
        super().__init__()
        self.inner = inner
        self.backend_name = inner.backend_name
        self.status = inner.health()

    def health(self) -> dict:
        return self.inner.health()

    def list_keys(self) -> list[str]:
        return self.inner.list_keys()

    def read_head(self, key: str, length: int = 64) -> bytes:
        return self.inner.read_head(key, length)

    def _raw_plaintext_size(self, key: str) -> tuple[int, bool]:
        raw_size = int(self.inner.object_size(key))
        try:
            head = self.inner.read_head(key, HEADER_LENGTH)
        except Exception:
            return raw_size, False
        parsed = plaintext_size_from_head(head)
        if parsed is None:
            return raw_size, False
        return int(parsed), True

    def object_size(self, key: str) -> int:
        size, _encrypted = self._raw_plaintext_size(key)
        return size

    def stat(self, key: str) -> dict:
        info = self.inner.stat(key)
        raw_size, encrypted = self._raw_plaintext_size(key)
        if not encrypted:
            return info
        # 计算明文 SHA-256 与大小（流式，避免一次性加载大对象）。
        digest = hashlib.sha256()
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            raw_path = Path(tmp.name)
        try:
            self.inner.download_to(key, raw_path)
            for chunk in iter_decrypted_file(raw_path, 1024 * 1024):
                digest.update(chunk)
        finally:
            raw_path.unlink(missing_ok=True)
        return {
            "key": key,
            "size": raw_size,
            "content_type": info.get("content_type", "application/octet-stream"),
            "sha256": digest.hexdigest(),
            "etag": info.get("etag", ""),
            "encrypted": True,
        }

    def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str | None = None,
        filename: str = "",
    ) -> StoredObject:
        raw = bytes(data)
        ciphertext = encrypt_bytes(raw)
        stored = self.inner.put_bytes(key, ciphertext, content_type=content_type, filename=filename)
        return StoredObject(
            key=key,
            sha256=sha256_bytes(raw),
            size=len(raw),
            content_type=stored.content_type or content_type or guess_content_type(filename or key),
        )

    def put_file(
        self,
        key: str,
        path: Path | str,
        content_type: str | None = None,
        filename: str = "",
    ) -> StoredObject:
        source = Path(path)
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            digest, size = encrypt_file(source, temp_path)
            stored = self.inner.put_file(
                key,
                temp_path,
                content_type=content_type,
                filename=filename or source.name,
            )
        finally:
            temp_path.unlink(missing_ok=True)
        return StoredObject(
            key=key,
            sha256=digest,
            size=size,
            content_type=stored.content_type or content_type or guess_content_type(filename or source.name),
        )

    def put_fileobj(
        self,
        key: str,
        fileobj: BinaryIO,
        content_type: str | None = None,
        filename: str = "",
    ) -> StoredObject:
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(filename or key).suffix) as tmp:
            shutil.copyfileobj(fileobj, tmp, length=1024 * 1024)
            temp_path = Path(tmp.name)
        try:
            return self.put_file(key, temp_path, content_type=content_type, filename=filename)
        finally:
            temp_path.unlink(missing_ok=True)

    def download_to(self, key: str, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            raw_path = Path(tmp.name)
        try:
            self.inner.download_to(key, raw_path)
            decrypt_file(raw_path, target)
        finally:
            raw_path.unlink(missing_ok=True)
        return target

    def read_bytes(self, key: str, max_size: int | None = None) -> bytes:
        size, encrypted = self._raw_plaintext_size(key)
        if max_size is not None and size > max_size:
            raise ValueError(f"Object too large to read: {key}")
        raw = self.inner.read_bytes(key)
        if not encrypted:
            return raw
        return decrypt_bytes(raw)

    def iter_bytes(self, key: str, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            raw_path = Path(tmp.name)
        try:
            self.inner.download_to(key, raw_path)
            yield from iter_decrypted_file(raw_path, chunk_size=chunk_size)
        finally:
            raw_path.unlink(missing_ok=True)

    def delete(self, key: str) -> None:
        self.inner.delete(key)

    def exists(self, key: str) -> bool:
        return self.inner.exists(key)

    def copy(self, source_key: str, target_key: str) -> StoredObject:
        info = self.stat(source_key)
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            self.download_to(source_key, temp_path)
            stored = self.put_file(
                target_key,
                temp_path,
                content_type=info.get("content_type", "application/octet-stream"),
            )
            return stored
        finally:
            temp_path.unlink(missing_ok=True)

    def presigned_url(self, key: str, expires_seconds: int = 3600) -> str | None:
        # 加密对象不能直接通过预签名 URL 读取密文。
        return None


_store: ObjectStore | None = None
_store_lock = threading.Lock()


def create_object_store() -> ObjectStore:
    settings = get_settings()
    if settings.storage_backend.lower() == "local":
        return LocalObjectStore(settings.local_objects_dir)
    try:
        return MinioObjectStore()
    except Exception as exc:  # pragma: no cover - depends on local services
        logger.warning("MinIO unavailable (%s); falling back to local object store", exc)
        store = LocalObjectStore(settings.local_objects_dir)
        store.status = {
            "backend": "local-fallback",
            "ready": True,
            "detail": f"MinIO unavailable: {exc}",
        }
        return store


def get_object_store() -> ObjectStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                base = create_object_store()
                settings = get_settings()
                if bool(getattr(settings, "storage_encryption_enabled", False)):
                    _store = EncryptedObjectStore(base)
                else:
                    _store = base
    return _store


def reset_object_store() -> None:
    global _store
    _store = None
