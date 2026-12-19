from __future__ import annotations

import glob
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
from sqlalchemy.orm import Session

from ..models import Artifact, Checkpoint, DatasetVersion, FileRecord, ModelRegistry, Run, Split, decode_value, utcnow
from ..training.metrics import classification_metrics
from ..training.trainer import _add_metric, _commit
from ..utils import json_safe, write_json
from .adapters import (
    build_command,
    build_docker_command,
    build_inference_command,
    collect_artifacts,
    load_adapter,
    parse_history_line,
    parse_log_result,
    parse_result,
)
from .dataset_reader import class_ids_from_counts, class_ids_from_gt, map_original_to_internal
from .datasets import load_cube_gt, materialize_external_root
from .files import put_path_as_file
from .object_store import ObjectStore
from .preview import classification_map_png
from .records import save_final_metrics, set_run_summary
from .splits import load_split_record


def _upload(
    session: Session, run: Run, store: ObjectStore, path: Path, kind: str, name: str | None = None
) -> FileRecord:
    key = f"runs/{run.id}/{kind}/{path.name}"
    record = put_path_as_file(session, key, path, filename=name or path.name, store=store)
    session.add(
        Artifact(
            run_id=run.id,
            file_id=record.id,
            kind=kind,
            name=name or path.name,
        )
    )
    session.flush()
    return record


def _resolve_adapter(model_record: ModelRegistry):
    spec = None
    if model_record.adapter_file:
        from .adapters import load_adapter_files

        for item in load_adapter_files(Path(model_record.adapter_file).parent):
            if item.slug == model_record.slug:
                spec = item
                break
    if spec is None:
        spec = load_adapter(model_record.slug)
    return spec


_SAFE_ENV_KEYS = frozenset(
    {
        "HSI_DATA_ROOT",
        "PYTHONPATH",
        "CUDA_VISIBLE_DEVICES",
        "OMP_NUM_THREADS",
        "MPLBACKEND",
        "PYTHONNOUSERSITE",
    }
)
_SENSITIVE_ENV_MARKERS = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "ACCESS_KEY",
    "PRIVATE_KEY",
    "API_KEY",
    "CREDENTIAL",
)


def _is_sensitive_env_key(key: str) -> bool:
    upper = str(key).upper()
    return any(marker in upper for marker in _SENSITIVE_ENV_MARKERS)


def _safe_env_for_record(env: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in env.items()
        if key in _SAFE_ENV_KEYS and not _is_sensitive_env_key(key)
    }


def _relative_display_path(value: Path | str | None, base: Path) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text:
        return text
    path = Path(text)
    try:
        base_resolved = base.resolve()
        resolved = path.resolve()
    except OSError:
        return path.name or text
    try:
        return resolved.relative_to(base_resolved).as_posix()
    except ValueError:
        try:
            return Path(os.path.relpath(resolved, base_resolved)).as_posix()
        except ValueError:
            return path.name or text


def _record_safe_command(command: list[str], work_dir: Path) -> list[str]:
    safe: list[str] = []
    for item in command:
        token = str(item)
        if token.startswith("-") and "=" in token:
            flag, value = token.split("=", 1)
            if os.path.isabs(value):
                token = f"{flag}={_relative_display_path(value, work_dir)}"
            safe.append(token)
            continue
        if token and os.path.isabs(token):
            token = _relative_display_path(token, work_dir) or token
        safe.append(token)
    return safe


def _safe_bridge_payload(bridge: dict | None, work_dir: Path) -> dict | None:
    if not isinstance(bridge, dict):
        return bridge
    safe = dict(bridge)
    if safe.get("directory"):
        safe["directory"] = _relative_display_path(safe.get("directory"), work_dir)
    return safe


def _prepare_runtime_command(
    spec,
    host_command: list[str],
    *,
    settings,
    run: Run,
    work_dir: Path,
    external_root: Path,
):
    import shutil

    runtime = (spec.runtime or settings.model_runtime or "host").lower()
    command = host_command
    if runtime == "docker":
        docker_bin = shutil.which("docker")
        if not docker_bin:
            raise RuntimeError("Docker runtime requested but docker executable is not available")
        image = spec.docker_image or settings.docker_image
        try:
            probe = subprocess.run(
                [docker_bin, "image", "inspect", image],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except Exception as exc:
            raise RuntimeError(f"Docker is not accessible: {exc}") from exc
        if probe.returncode != 0:
            raise RuntimeError(
                f"Docker image {image} not found. Run scripts/build_model_image.sh first."
            )
        command = build_docker_command(
            spec,
            host_command,
            image=image,
            docker_python=spec.docker_python or settings.docker_python,
            data_root=str(external_root.parent),
            work_dir=work_dir,
            device=run.device,
            extra_args=spec.docker_extra_args,
        )
        command[0] = docker_bin
    cwd = spec.resolved_source_path if (spec.cwd_mode == "repo" and runtime != "docker") else work_dir
    if spec.cwd_mode != "repo":
        for link in spec.sandbox_links:
            source = spec.resolved_source_path / link
            target = work_dir / link
            if source.exists() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(source)
    # Child processes do not need platform credentials (MinIO keys, tokens,
    # etc.). Drop all HISPLATFORM_* variables and anything that looks like a
    # credential, then add only the runtime variables external repos expect.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("HISPLATFORM_") and not _is_sensitive_env_key(key)
    }
    env["HSI_DATA_ROOT"] = str(external_root.parent)
    env["PYTHONNOUSERSITE"] = "1"
    env["MPLBACKEND"] = "Agg"
    extra_paths = [str(spec.resolved_source_path), str(spec.resolved_source_path.parent)]
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(extra_paths + ([existing] if existing else []))
    env.setdefault("OMP_NUM_THREADS", "4")
    return command, cwd, env


_NO_LINE = object()


def _terminate_process_group(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.terminate()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _run_streamed_process(
    session: Session,
    run: Run,
    command: list[str],
    *,
    cwd: Path,
    env: dict,
    log_path: Path,
    timeout_seconds: float | None = None,
    on_line=None,
) -> tuple[int, float, float]:
    """Run a subprocess while streaming logs and reliably handling cancel/timeout.

    The stdout reader runs in a background thread so the control loop keeps
    checking ``run.cancel_requested`` and the timeout even if the process emits
    a continuous stream of output.
    """
    started_at = time.time()
    cancelled = False
    timed_out = False
    returncode: int | None = None
    with open(log_path, "a", encoding="utf-8", buffering=1) as log:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        try:
            run.pid = process.pid
            session.flush()
            _commit(session)
        except Exception:
            session.rollback()
        lines: queue.Queue = queue.Queue()

        def _reader() -> None:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        reader = threading.Thread(target=_reader, name="external-process-log", daemon=True)
        reader.start()
        last_control = time.monotonic()
        line_count = 0

        def _check_control() -> tuple[bool, bool]:
            nonlocal last_control
            last_control = time.monotonic()
            try:
                session.refresh(run)
            except Exception:
                pass
            if run.cancel_requested:
                return True, False
            if timeout_seconds is not None and (time.time() - started_at) >= timeout_seconds:
                return False, True
            return False, False

        try:
            while True:
                try:
                    item = lines.get(timeout=0.5)
                except queue.Empty:
                    item = _NO_LINE
                now = time.monotonic()
                if item is _NO_LINE or now - last_control >= 0.5:
                    cancelled, timed_out = _check_control()
                    if cancelled or timed_out:
                        _terminate_process_group(process)
                        break
                if item is _NO_LINE:
                    continue
                if item is None:
                    break
                line = item
                log.write(line)
                log.flush()
                print(line, end="", flush=True)
                line_count += 1
                if on_line is not None:
                    on_line(line)
                if line_count % 50 == 0:
                    cancelled, timed_out = _check_control()
                    if cancelled or timed_out:
                        _terminate_process_group(process)
                        break
            returncode = process.poll()
            if returncode is None:
                returncode = process.wait()
        finally:
            if process.poll() is None:
                _terminate_process_group(process)
            reader.join(timeout=2)
            try:
                run.pid = None
                session.flush()
            except Exception:
                pass
    if cancelled:
        raise RuntimeError("cancelled")
    if timed_out:
        raise TimeoutError(
            f"外部进程执行超时（超过 {timeout_seconds} 秒） (external process timed out after {timeout_seconds}s)"
        )
    return int(returncode if returncode is not None else 0), started_at, time.time() - started_at


def run_external_training(
    session: Session,
    run: Run,
    store: ObjectStore,
    work_dir: Path,
) -> dict:
    model_record = session.get(ModelRegistry, run.model_id)
    version = session.get(DatasetVersion, run.dataset_version_id)
    if model_record is None or version is None:
        raise ValueError("Run is missing model or dataset version")
    spec = _resolve_adapter(model_record)
    if spec is None:
        raise ValueError(f"No adapter configuration found for {model_record.slug}")
    dataset = version.dataset
    if dataset is None:
        raise ValueError("Dataset relation is missing")
    from .agent.agent_datasets import bridge_for_run

    bridge = bridge_for_run(session, dataset, spec)
    if not spec.accepts_dataset(dataset.slug) and bridge is None:
        raise ValueError(
            f"{spec.name} does not support dataset {dataset.slug}; supported: {spec.supported_datasets}. "
            "Run the OCRA dataset adaptation to generate a bridge first."
        )
    dataset_arg = (bridge or {}).get("alias") or dataset.slug

    external_root = materialize_external_root(session, version, store)
    output_dir = work_dir / spec.output_subdir
    output_dir.mkdir(parents=True, exist_ok=True)
    host_command = build_command(
        spec,
        params=run.params or {},
        dataset_slug=dataset_arg,
        seed=run.seed,
        device=run.device,
        output_dir=output_dir,
        run_id=run.id,
        data_root=str(external_root.parent),
    )
    from ..config import get_settings

    settings = get_settings()
    command, cwd, env = _prepare_runtime_command(
        spec,
        host_command,
        settings=settings,
        run=run,
        work_dir=work_dir,
        external_root=external_root,
    )

    write_json(
        work_dir / "command.json",
        {
            "command": _record_safe_command(command, work_dir),
            "cwd": _relative_display_path(cwd, work_dir),
            "env": _safe_env_for_record(env),
            "adapter": spec.slug,
            "source": _relative_display_path(spec.resolved_source_path, work_dir),
            "dataset": dataset.slug,
            "dataset_arg": dataset_arg,
            "bridge": _safe_bridge_payload(bridge, work_dir),
        },
    )
    print("external command:", " ".join(command), flush=True)
    log_path = work_dir / "train.log"
    seen_epochs: set[int] = set()

    def handle_training_line(line: str) -> None:
        parsed_line = parse_history_line(line)
        if parsed_line and parsed_line.get("epoch") not in seen_epochs:
            epoch = int(parsed_line["epoch"])
            seen_epochs.add(epoch)
            metrics = {
                "oa": parsed_line.get("oa"),
                "aa": parsed_line.get("aa"),
                "kappa": parsed_line.get("kappa"),
            }
            metrics = {k: v for k, v in metrics.items() if v is not None}
            if metrics or parsed_line.get("loss") is not None:
                phase = "test" if any(key in metrics for key in ("oa", "aa", "kappa")) else "train"
                _add_metric(
                    session,
                    run,
                    epoch,
                    phase,
                    parsed_line.get("loss"),
                    metrics,
                    None,
                )
                try:
                    _commit(session)
                except Exception:
                    session.rollback()

    returncode, _, duration = _run_streamed_process(
        session,
        run,
        command,
        cwd=cwd,
        env=env,
        log_path=log_path,
        on_line=handle_training_line,
    )
    try:
        session.refresh(run)
    except Exception:
        pass
    if run.cancel_requested:
        raise RuntimeError("cancelled")
    if returncode != 0:
        raise RuntimeError(f"external model exited with code {returncode}")

    parsed = parse_result(spec, output_dir)
    # Some repositories write under their source tree instead of the requested
    # output directory; fall back to the repository for discovery.
    if not parsed.get("metrics"):
        parsed = parse_result(spec, spec.resolved_source_path)
    metrics = parsed.get("metrics") or {}
    if log_path.is_file():
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        log_parsed = parse_log_result(spec, log_text)
        for key, value in (log_parsed.get("metrics") or {}).items():
            metrics.setdefault(key, value)
        if parsed.get("best_epoch") is None and log_parsed.get("best_epoch") is not None:
            parsed["best_epoch"] = log_parsed["best_epoch"]
        parsed["metrics"] = metrics
    artifacts = collect_artifacts(spec, output_dir)
    if not artifacts:
        artifacts = collect_artifacts(spec, spec.resolved_source_path)

    uploaded_checkpoints: list[Path] = []
    for path, kind in artifacts:
        if kind == "checkpoint":
            uploaded_checkpoints.append(path)
            continue
        try:
            _upload(session, run, store, path, kind)
        except Exception:
            print(f"warning: failed to upload artifact {path}", flush=True)
    try:
        if len(uploaded_checkpoints) == 1:
            ckpt_path = uploaded_checkpoints[0]
        elif len(uploaded_checkpoints) > 1:
            import zipfile

            ckpt_path = work_dir / "checkpoints.zip"
            with zipfile.ZipFile(ckpt_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in uploaded_checkpoints:
                    archive.write(path, arcname=path.name)
        else:
            ckpt_path = None
        if ckpt_path is not None:
            record = _upload(session, run, store, ckpt_path, "checkpoint")
            session.add(
                Checkpoint(
                    run_id=run.id,
                    file_id=record.id,
                    epoch=int(parsed.get("best_epoch") or 0),
                    is_best=True,
                )
            )
    except Exception:
        print("warning: failed to upload checkpoint bundle", flush=True)

    # Logs are uploaded by the runner after status is finalized.
    summary = {
        "metrics": metrics,
        "best_epoch": parsed.get("best_epoch"),
        "result_file": _relative_display_path(parsed.get("result_file"), work_dir)
        if parsed.get("result_file")
        else None,
        "raw_result": parsed.get("raw", {}),
        "adapter": spec.slug,
        "command": _record_safe_command(command, work_dir),
        "duration_sec": duration,
        "metrics_source": "external_adapter",
    }
    write_json(work_dir / "summary.json", summary)
    try:
        _upload(session, run, store, work_dir / "summary.json", "summary")
    except Exception:
        pass
    best_epoch = parsed.get("best_epoch")
    if best_epoch is None:
        best_epoch = max(seen_epochs) if seen_epochs else 1
    if metrics:
        save_final_metrics(session, run, int(best_epoch), "test", metrics)
    set_run_summary(
        session,
        run,
        epochs_ran=max(seen_epochs) if seen_epochs else None,
        selection_mode="external",
        val_is_train=False,
        model_kind="external",
        metrics_source="external_adapter",
        result_file=(f"runs/{run.id}/result_json/{Path(parsed.get('result_file')).name}" if parsed.get("result_file") else ""),
    )
    run.best_epoch = int(best_epoch)
    run.updated_at = utcnow()
    session.flush()
    _commit(session)
    return summary


def _stream_external_process(
    session: Session,
    run: Run,
    command: list[str],
    *,
    cwd: Path,
    env: dict,
    log_path: Path,
    timeout_seconds: float | None = None,
) -> tuple[float, float]:
    returncode, started_at, duration = _run_streamed_process(
        session,
        run,
        command,
        cwd=cwd,
        env=env,
        log_path=log_path,
        timeout_seconds=timeout_seconds,
    )
    try:
        session.refresh(run)
    except Exception:
        pass
    if run.cancel_requested:
        raise RuntimeError("cancelled")
    if returncode != 0:
        raise RuntimeError(
            f"外部模型推理进程退出码 {returncode} (external inference exited with code {returncode})"
        )
    return duration, started_at


def _search_fresh_glob(
    search_dirs: list[Path],
    pattern: str,
    not_before: float,
) -> tuple[Path | None, list[Path]]:
    """Find the newest matching file produced during this inference run.

    Only files inside the per-run work/output directories are considered, and
    files older than ``not_before`` (the inference process start time) are
    reported as stale instead of being silently reused.
    """
    candidates: dict[Path, float] = {}
    for search_dir in search_dirs:
        if not search_dir.is_dir():
            continue
        try:
            base = search_dir.resolve()
        except OSError:
            continue
        for raw in glob.glob(str(search_dir / pattern), recursive=True):
            path = Path(raw)
            if not path.is_file():
                continue
            try:
                resolved = path.resolve()
                resolved.relative_to(base)
                mtime = path.stat().st_mtime
            except (OSError, ValueError):
                continue
            candidates[resolved] = max(candidates.get(resolved, float("-inf")), mtime)
    fresh: list[tuple[float, Path]] = []
    stale: list[Path] = []
    for path, mtime in candidates.items():
        if mtime >= not_before:
            fresh.append((mtime, path))
        else:
            stale.append(path)
    fresh.sort(key=lambda item: item[0], reverse=True)
    stale.sort(key=lambda item: str(item))
    return (fresh[0][1] if fresh else None), stale


def _parse_timeout_seconds(inference_cfg: dict) -> float | None:
    raw = inference_cfg.get("timeout_seconds")
    if raw in (None, ""):
        return None
    try:
        timeout = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"inference.timeout_seconds 必须是正数，实际为 {raw!r}") from exc
    if timeout <= 0:
        raise ValueError(f"inference.timeout_seconds 必须是正数，实际为 {timeout}")
    return timeout


def _validate_external_labels(labels: np.ndarray, num_classes: int) -> np.ndarray:
    if labels.dtype.kind not in "iu":
        raise ValueError(
            f"外部模型推理标签图必须是整数 dtype（不允许浮点/布尔截断），实际为 {labels.dtype}"
        )
    if labels.size:
        minimum = int(labels.min())
        maximum = int(labels.max())
        if minimum < 0 or maximum > num_classes:
            raise ValueError(
                f"外部模型推理标签值必须在 [0, {num_classes}] 范围内"
                f"（0 为背景，1..{num_classes} 为类别），实际范围 [{minimum}, {maximum}]"
            )
    return labels.astype(np.int32, copy=False)


def _resolve_external_num_classes(version: DatasetVersion, gt: np.ndarray | None) -> int:
    try:
        num_classes = int(version.classes) if version.classes is not None else 0
    except (TypeError, ValueError):
        num_classes = 0
    gt_array = np.asarray(gt) if gt is not None else None
    if gt_array is not None and gt_array.size:
        if gt_array.dtype.kind == "f":
            if not np.all(np.isfinite(gt_array)) or not np.all(gt_array == np.floor(gt_array)):
                raise ValueError("数据集 GT 必须为整数类别标签")
        if num_classes <= 0:
            num_classes = int(np.max(gt_array))
    if num_classes <= 0:
        raise ValueError("无法确定数据集类别数（version.classes 与 GT 均缺失），无法校验外部推理标签")
    if gt_array is not None and gt_array.size:
        gt_min = int(gt_array.min())
        gt_max = int(gt_array.max())
        if gt_min < 0 or gt_max > num_classes:
            raise ValueError(
                f"数据集 GT 类别值超出范围 [0, {num_classes}]：实际 [{gt_min}, {gt_max}]"
            )
    return num_classes


def run_external_inference(
    session: Session,
    run: Run,
    store: ObjectStore,
    work_dir: Path,
) -> dict:
    """Run an external adapter inference entry and import its label map/map image."""
    model_record = session.get(ModelRegistry, run.model_id)
    version = session.get(DatasetVersion, run.dataset_version_id)
    if model_record is None or version is None:
        raise ValueError("Run is missing model or dataset version")
    if model_record.source_type != "external":
        raise ValueError("run_external_inference only handles external models")
    spec = _resolve_adapter(model_record)
    if spec is None:
        raise ValueError(f"No adapter configuration found for {model_record.slug}")
    checkpoint = session.get(Checkpoint, run.checkpoint_id) if run.checkpoint_id else None
    if checkpoint is None:
        raise ValueError("外部模型推理缺少有效的 checkpoint（run.checkpoint_id）")
    file_record = session.get(FileRecord, checkpoint.file_id)
    if file_record is None:
        raise ValueError("Checkpoint file record is missing")
    work_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_name = Path(file_record.filename or "").name or f"checkpoint_{checkpoint.id}.bin"
    checkpoint_path = work_dir / checkpoint_name
    store.download_to(file_record.object_key, checkpoint_path)

    dataset = version.dataset
    if dataset is None:
        raise ValueError("Dataset relation is missing")
    from .agent.agent_datasets import bridge_for_run

    bridge = bridge_for_run(session, dataset, spec)
    if not spec.accepts_dataset(dataset.slug) and bridge is None:
        raise ValueError(
            f"{spec.name} does not support dataset {dataset.slug}; supported: {spec.supported_datasets}. "
            "Run the OCRA dataset adaptation to generate a bridge first."
        )
    dataset_arg = (bridge or {}).get("alias") or dataset.slug
    external_root = materialize_external_root(session, version, store)
    inference_cfg = spec.inference or {}
    timeout_seconds = _parse_timeout_seconds(inference_cfg)
    output_subdir = str(inference_cfg.get("output_subdir") or spec.output_subdir or "outputs")
    output_dir = work_dir / output_subdir
    output_dir.mkdir(parents=True, exist_ok=True)
    host_command = build_inference_command(
        spec,
        checkpoint_path=checkpoint_path,
        dataset_slug=dataset_arg,
        seed=run.seed,
        device=run.device,
        output_dir=output_dir,
        run_id=run.id,
        data_root=str(external_root.parent),
        params=run.params or {},
    )
    from ..config import get_settings

    settings = get_settings()
    command, cwd, env = _prepare_runtime_command(
        spec,
        host_command,
        settings=settings,
        run=run,
        work_dir=work_dir,
        external_root=external_root,
    )
    write_json(
        work_dir / "command.json",
        {
            "command": _record_safe_command(command, work_dir),
            "cwd": _relative_display_path(cwd, work_dir),
            "env": _safe_env_for_record(env),
            "adapter": spec.slug,
            "source": _relative_display_path(spec.resolved_source_path, work_dir),
            "dataset": dataset.slug,
            "dataset_arg": dataset_arg,
            "bridge": _safe_bridge_payload(bridge, work_dir),
            "checkpoint": _relative_display_path(checkpoint_path, work_dir),
            "kind": "inference",
        },
    )
    print("external inference command:", " ".join(command), flush=True)
    duration, started_at = _stream_external_process(
        session,
        run,
        command,
        cwd=cwd,
        env=env,
        log_path=work_dir / "train.log",
        timeout_seconds=timeout_seconds,
    )

    labels_pattern = str(inference_cfg.get("labels_glob") or "**/classification_labels.npy")
    map_pattern = inference_cfg.get("map_glob")
    map_pattern = str(map_pattern) if map_pattern else None
    search_dirs = [output_dir, work_dir]
    labels_path, stale_labels = _search_fresh_glob(search_dirs, labels_pattern, started_at)
    if labels_path is None and stale_labels:
        newest = max(stale_labels, key=lambda p: p.stat().st_mtime)
        raise RuntimeError(
            f"外部模型推理标签图文件过旧（早于本次推理开始时间），拒绝使用陈旧文件: "
            f"{_relative_display_path(newest, work_dir)}"
        )
    map_path = None
    if labels_path is None and map_pattern:
        map_path, stale_maps = _search_fresh_glob(search_dirs, map_pattern, started_at)
        if map_path is None and stale_maps:
            newest = max(stale_maps, key=lambda p: p.stat().st_mtime)
            raise RuntimeError(
                f"外部模型推理分类图文件过旧（早于本次推理开始时间），拒绝使用陈旧文件: "
                f"{_relative_display_path(newest, work_dir)}"
            )

    summary_common = {
        "inference": True,
        "checkpoint_id": checkpoint.id,
        "dataset_version_id": version.id,
        "adapter": spec.slug,
        "model_kind": "external",
        "command": _record_safe_command(command, work_dir),
        "duration_sec": duration,
    }

    if labels_path is not None:
        try:
            loaded_labels = np.load(labels_path, allow_pickle=False)
        except Exception as exc:
            raise ValueError(f"无法读取外部模型推理标签图 {labels_path}: {exc}") from exc
        labels = np.asarray(loaded_labels)
        if labels.ndim != 2:
            raise ValueError(
                f"外部模型推理标签图必须是二维数组，实际形状为 {labels.shape} ({labels_path})"
            )
        if labels.dtype.kind not in "iu":
            raise ValueError(
                f"外部模型推理标签图必须是整数 dtype（不允许浮点/布尔截断），实际为 {labels.dtype}"
            )
        cube = gt = None
        try:
            cube, gt, _ = load_cube_gt(session, version, store)
        except Exception as exc:
            print(f"warning: could not load dataset gt for inference validation: {exc}", flush=True)
        expected_shape = None
        if gt is not None:
            expected_shape = tuple(int(v) for v in gt.shape[:2])
        elif cube is not None:
            expected_shape = tuple(int(v) for v in cube.shape[:2])
        elif version.height and version.width:
            expected_shape = (int(version.height), int(version.width))
        if expected_shape is not None and tuple(int(v) for v in labels.shape) != expected_shape:
            raise ValueError(
                f"外部模型推理标签图形状 {tuple(int(v) for v in labels.shape)} "
                f"与数据集 GT 形状 {expected_shape} 不一致"
            )
        num_classes = _resolve_external_num_classes(version, gt)
        labels = _validate_external_labels(labels, num_classes)
        canonical_labels = work_dir / "classification_labels.npy"
        np.save(canonical_labels, labels)
        classification_map = work_dir / "classification_map.png"
        classification_map.write_bytes(classification_map_png(labels))
        # 与原生推理保持同一评测语义：只有显式/继承的 runtime split_id 才计算并
        # 保存可对比的标准 test 指标；否则全图指标仅作为 full_scene_metrics 参考，
        # 不写入标准 test 指标、对比或排行榜。
        runtime_params = {
            row.key: decode_value(row.value_text, row.value_type)
            for row in getattr(run, "param_rows", []) or []
            if getattr(row, "section", None) == "runtime"
        }
        raw_split_id = runtime_params.get("split_id", runtime_params.get("evaluation_split_id"))
        split = None
        split_data = None
        if raw_split_id not in (None, ""):
            try:
                split_id = int(raw_split_id)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"推理 run 的 split_id 无效：{raw_split_id!r}") from exc
            split = session.get(Split, split_id)
            if split is None:
                raise ValueError(f"推理评估 split #{split_id} 不存在")
            if split.dataset_version_id != version.id:
                raise ValueError(
                    f"推理评估 split #{split_id} 不属于数据集版本 #{version.id}"
                )
            split_data = load_split_record(session, split, store)

        class_ids = class_ids_from_counts(version.class_counts)
        if not class_ids and gt is not None:
            class_ids = class_ids_from_gt(gt)
        if not class_ids:
            class_ids = list(range(1, num_classes + 1))

        metrics: dict = {}
        full_scene_metrics: dict = {}
        eval_info: dict = {"evaluation_scope": "full_scene", "test_samples": 0}
        if split is not None and split_data is not None:
            coords = np.asarray(split_data.test_coords, dtype=np.int64)
            truth = np.asarray(split_data.test_labels, dtype=np.int64)
            if truth.size == 0:
                raise ValueError(f"推理评估 split #{split.id} 的 test 集为空，无法计算指标")
            h, w = labels.shape[:2]
            if (
                coords[:, 0].min() < 0
                or coords[:, 0].max() >= h
                or coords[:, 1].min() < 0
                or coords[:, 1].max() >= w
            ):
                raise ValueError(f"split #{split.id} 的 test 像元坐标超出数据集空间范围")
            pred = labels[coords[:, 0], coords[:, 1]].astype(np.int64) - 1
            if int(pred.min()) < 0:
                raise ValueError(f"split #{split.id} 的部分 test 像元未被当前推理标签图覆盖")
            if int(truth.min()) < 0 or int(truth.max()) >= num_classes:
                raise ValueError(f"split #{split.id} 的 test 标签超出类别数范围")
            metrics = classification_metrics(truth, pred, list(range(num_classes)))
            save_final_metrics(session, run, 1, "test", metrics)
            write_json(work_dir / "summary_metrics.json", metrics)
            eval_info = {
                "evaluation_scope": "test_split",
                "split_id": split.id,
                "split_fingerprint": split.fingerprint,
                "test_samples": int(truth.size),
            }
        elif gt is not None and labels.size:
            truth_all = map_original_to_internal(gt, class_ids)
            pred_all = labels.astype(np.int64) - 1
            valid = (truth_all >= 0) & (pred_all >= 0) & (pred_all < num_classes)
            if bool(valid.any()):
                full_scene_metrics = classification_metrics(
                    truth_all[valid], pred_all[valid], list(range(num_classes))
                )
            eval_info = {
                "evaluation_scope": "full_scene",
                "test_samples": 0,
                "metrics_note": (
                    "未指定 split_id：全图指标仅作为 full_scene_metrics 参考保存，"
                    "不写入标准 test 指标、对比或排行榜"
                ),
            }
        pixels = int(np.count_nonzero(labels > 0))
        summary = {
            **summary_common,
            "metrics": metrics,
            "pixels": pixels,
            "num_classes": num_classes,
            "labels_file": _relative_display_path(labels_path, work_dir),
            "labels_path": _relative_display_path(labels_path, work_dir),
            "map_file": _relative_display_path(classification_map, work_dir),
            **eval_info,
        }
        if full_scene_metrics:
            summary["full_scene_metrics"] = full_scene_metrics
        write_json(work_dir / "summary.json", summary)
        _upload(session, run, store, canonical_labels, "classification_labels")
        _upload(session, run, store, classification_map, "classification_map")
    elif map_path is not None:
        summary = {
            **summary_common,
            "metrics": {},
            "pixels": 0,
            "map_file": _relative_display_path(map_path, work_dir),
        }
        write_json(work_dir / "summary.json", summary)
        _upload(session, run, store, map_path, "classification_map")
    else:
        raise RuntimeError(
            f"外部模型推理未找到标签图（{labels_pattern}）"
            + (f"或分类图（{map_pattern}）" if map_pattern else "")
            + f": {_relative_display_path(output_dir, work_dir)}"
        )

    _upload(session, run, store, work_dir / "summary.json", "summary")
    if (work_dir / "summary_metrics.json").is_file():
        _upload(session, run, store, work_dir / "summary_metrics.json", "metrics_json")
    set_run_summary(
        session,
        run,
        epochs_ran=1,
        selection_mode="inference",
        val_is_train=False,
        model_kind="inference",
        metrics_source="external_inference",
        result_file=f"runs/{run.id}/summary/summary.json",
    )
    run.best_epoch = 1
    run.updated_at = utcnow()
    session.flush()
    _commit(session)
    print(
        f"external inference complete: adapter={spec.slug} pixels={summary.get('pixels', 0)}",
        flush=True,
    )
    return summary
