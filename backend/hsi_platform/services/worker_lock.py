"""单机调度 Worker 文件锁。

API 内置调度器与独立 worker 进程（python -m hsi_platform.worker）通过
var/worker.lock 的文件锁保证同一时刻只有一个调度器/任务 worker/保留清理器在运行。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from ..config import get_settings

try:  # Linux/macOS
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

_lock = threading.Lock()
_held_fd: int | None = None
_held_path: Path | None = None


def lock_path() -> Path:
    return get_settings().var_dir / "worker.lock"


def acquire_worker_lock(path: Path | str | None = None) -> bool:
    """尝试非阻塞获取 worker 锁；成功返回 True，已被占用返回 False。"""
    global _held_fd, _held_path
    target = Path(path) if path is not None else lock_path()
    with _lock:
        if _held_fd is not None:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        if fcntl is None:
            # 无 fcntl 平台的兜底实现（仅单进程/开发测试用）。
            if target.exists():
                try:
                    pid = int(target.read_text(encoding="utf-8").strip() or "0")
                except (OSError, ValueError):
                    pid = 0
                if pid and pid != os.getpid():
                    try:
                        os.kill(pid, 0)
                        return False
                    except OSError:
                        pass
            target.write_text(f"{os.getpid()}\n", encoding="utf-8")
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            _held_fd = -1
            _held_path = target
            return True
        fd = os.open(str(target), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            os.close(fd)
            return False
        try:
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            os.chmod(target, 0o600)
        except OSError:
            pass
        _held_fd = fd
        _held_path = target
        return True


def release_worker_lock() -> None:
    global _held_fd, _held_path
    with _lock:
        fd = _held_fd
        _held_fd = None
        _held_path = None
        if fd is None:
            return
        if fd >= 0 and fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
        elif fd == -1 and _held_path is not None:
            try:
                _held_path.unlink(missing_ok=True)
            except OSError:
                pass


def worker_lock_held() -> bool:
    return _held_fd is not None
