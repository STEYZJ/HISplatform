from __future__ import annotations

import os
import statistics
import subprocess
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import RunParam, RunResource

try:
    import psutil
except Exception:  # pragma: no cover - psutil is in the platform environment
    psutil = None


def gpu_index_for_run(session: Session, run_id: int) -> int | None:
    row = session.scalar(
        select(RunParam).where(
            RunParam.run_id == run_id,
            RunParam.section == "runtime",
            RunParam.key == "physical_gpu",
        )
    )
    if row is not None and row.value_text.isdigit():
        return int(row.value_text)
    visible = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    first = visible.split(",")[0].strip() if visible else ""
    return int(first) if first.isdigit() else None


def _gpu_usage(index: int) -> tuple[int | None, int | None]:
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.SubprocessError, OSError):
        return None, None
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 3 or not parts[0].isdigit() or int(parts[0]) != index:
            continue
        memory = int(float(parts[1])) if parts[1].replace(".", "", 1).isdigit() else None
        util = int(float(parts[2])) if parts[2].replace(".", "", 1).isdigit() else None
        return memory, util
    return None, None


class ResourceSampler:
    """Sample process-tree CPU/RAM and the assigned GPU while a run executes."""

    def __init__(self, gpu_index: int | None, interval: float = 3.0) -> None:
        self.gpu_index = gpu_index
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._samples: list[dict] = []
        self._process = psutil.Process(os.getpid()) if psutil is not None else None

    def start(self) -> None:
        if self._process is not None:
            # Prime cpu_percent once; Process keeps the per-instance delta.
            self._process.cpu_percent(None)
        self._thread = threading.Thread(target=self._loop, name="hsi-resource-sampler", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def _sample(self) -> None:
        memory = util = None
        if self.gpu_index is not None:
            memory, util = _gpu_usage(self.gpu_index)
        cpu = None
        rss_mb = None
        if self._process is not None:
            try:
                processes = [self._process, *self._process.children(recursive=True)]
                cpu = self._process.cpu_percent(None) + sum(
                    item.cpu_percent(None) for item in processes[1:]
                )
                rss_mb = sum(item.memory_info().rss for item in processes) / (1024 * 1024)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        with self._lock:
            self._samples.append({"gpu_memory_mb": memory, "gpu_util": util, "cpu": cpu, "ram_mb": rss_mb})

    def stop(self) -> dict:
        if self._thread is not None and self._thread.is_alive():
            self._stop.set()
            self._thread.join(timeout=5)
            self._sample()
        with self._lock:
            samples = list(self._samples)
        gpu_memory = [item["gpu_memory_mb"] for item in samples if item["gpu_memory_mb"] is not None]
        gpu_util = [item["gpu_util"] for item in samples if item["gpu_util"] is not None]
        cpu = [item["cpu"] for item in samples if item["cpu"] is not None]
        ram = [item["ram_mb"] for item in samples if item["ram_mb"] is not None]
        return {
            "gpu_index": self.gpu_index,
            "gpu_memory_peak_mb": max(gpu_memory) if gpu_memory else None,
            "gpu_memory_avg_mb": statistics.mean(gpu_memory) if gpu_memory else None,
            "gpu_util_avg": statistics.mean(gpu_util) if gpu_util else None,
            "gpu_util_max": max(gpu_util) if gpu_util else None,
            "cpu_peak_percent": max(cpu) if cpu else None,
            "ram_peak_mb": int(max(ram)) if ram else None,
            "samples": len(samples),
        }


def save_run_resources(session: Session, run_id: int, stats: dict, scope: str = "process") -> None:
    record = session.get(RunResource, run_id)
    if record is None:
        record = RunResource(run_id=run_id)
        session.add(record)
    record.gpu_index = stats.get("gpu_index")
    record.gpu_memory_peak_mb = stats.get("gpu_memory_peak_mb")
    record.gpu_memory_avg_mb = stats.get("gpu_memory_avg_mb")
    record.gpu_util_avg = stats.get("gpu_util_avg")
    record.gpu_util_max = stats.get("gpu_util_max")
    record.cpu_peak_percent = stats.get("cpu_peak_percent")
    record.ram_peak_mb = stats.get("ram_peak_mb")
    record.samples = int(stats.get("samples") or 0)
    record.scope = scope
    session.flush()
