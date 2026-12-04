from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy.orm import Session

from ..models import Artifact, Checkpoint, DatasetVersion, FileRecord, ModelRegistry, Run, utcnow
from ..utils import json_safe, write_json
from .adapters import (
    build_command,
    build_docker_command,
    collect_artifacts,
    load_adapter,
    parse_history_line,
    parse_log_result,
    parse_result,
)
from .datasets import materialize_external_root
from .files import put_path_as_file
from .object_store import ObjectStore
from ..training.trainer import _add_metric, _commit
from .records import save_final_metrics, set_run_summary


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
    spec = None
    if model_record.adapter_file:
        from .adapters import load_adapter_files

        for item in load_adapter_files(Path(model_record.adapter_file).parent):
            if item.slug == model_record.slug:
                spec = item
                break
    if spec is None:
        spec = load_adapter(model_record.slug)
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
    import shutil

    settings = get_settings()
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
    env = dict(os.environ)
    env["HSI_DATA_ROOT"] = str(external_root.parent)
    env["PYTHONNOUSERSITE"] = "1"
    env["MPLBACKEND"] = "Agg"
    extra_paths = [str(spec.resolved_source_path), str(spec.resolved_source_path.parent)]
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(extra_paths + ([existing] if existing else []))
    env.setdefault("OMP_NUM_THREADS", "4")

    write_json(
        work_dir / "command.json",
        {
            "command": command,
            "cwd": str(cwd),
            "env": {k: v for k, v in env.items() if k.startswith(("HSI", "PYTHON", "CUDA", "OMP"))},
            "adapter": spec.slug,
            "source": str(spec.resolved_source_path),
            "dataset": dataset.slug,
            "dataset_arg": dataset_arg,
            "bridge": bridge,
        },
    )
    print("external command:", " ".join(command), flush=True)
    log_path = work_dir / "train.log"
    start = time.time()
    with open(log_path, "a", encoding="utf-8", buffering=1) as log:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        run.pid = process.pid
        session.flush()
        _commit(session)
        assert process.stdout is not None
        seen_epochs: set[int] = set()
        for line in process.stdout:
            log.write(line)
            log.flush()
            print(line, end="", flush=True)
            parsed = parse_history_line(line)
            if parsed and parsed.get("epoch") not in seen_epochs:
                epoch = int(parsed["epoch"])
                seen_epochs.add(epoch)
                metrics = {
                    "oa": parsed.get("oa"),
                    "aa": parsed.get("aa"),
                    "kappa": parsed.get("kappa"),
                }
                metrics = {k: v for k, v in metrics.items() if v is not None}
                if metrics or parsed.get("loss") is not None:
                    phase = "test" if any(key in metrics for key in ("oa", "aa", "kappa")) else "train"
                    _add_metric(
                        session,
                        run,
                        epoch,
                        phase,
                        parsed.get("loss"),
                        metrics,
                        None,
                    )
                    try:
                        _commit(session)
                    except Exception:
                        session.rollback()
        returncode = process.wait()
        run.pid = None
        session.flush()

    duration = time.time() - start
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
        "result_file": parsed.get("result_file"),
        "raw_result": parsed.get("raw", {}),
        "adapter": spec.slug,
        "command": command,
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
