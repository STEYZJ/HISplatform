from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import replace

import numpy as np
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from hsi_platform.api.serializers import model_summary, run_summary
from hsi_platform.config import get_settings
from hsi_platform.db import get_session_factory
from hsi_platform.models import Artifact, Checkpoint, ModelCapability, ModelRegistry, Run
from hsi_platform.runner import execute_run
from hsi_platform.services.adapters import (
    build_inference_command,
    capability_truthy,
    load_adapter_files,
    normalize_capabilities,
)
from hsi_platform.services.dataset_ingest import ingest_dataset_dir
from hsi_platform.services.files import put_bytes_as_file
from hsi_platform.services.model_registry import sync_all_models
from hsi_platform.services.object_store import get_object_store
from hsi_platform.services.splits import create_split_record


def _write_fake_repo(root):
    repo = root / "repos" / "fake_infer"
    repo.mkdir(parents=True)
    (repo / "train.py").write_text("raise SystemExit('training is not used in this test')\n", encoding="utf-8")
    (repo / "infer.py").write_text(
        """
import argparse, json, os
import numpy as np

parser = argparse.ArgumentParser()
parser.add_argument('--checkpoint')
parser.add_argument('--dataset')
parser.add_argument('--data-root')
parser.add_argument('--seed', type=int, default=42)
parser.add_argument('--device', default='cpu')
parser.add_argument('--output-root')
parser.add_argument('--run-id')
parser.add_argument('--inference-mode', default='')
args, unknown = parser.parse_known_args()

if not args.checkpoint or not os.path.isfile(args.checkpoint):
    raise SystemExit(f'missing checkpoint: {args.checkpoint}')
if not args.data_root or not os.path.isdir(os.path.join(args.data_root, args.dataset)):
    raise SystemExit(f'missing dataset {args.dataset} under {args.data_root}')
os.makedirs(args.output_root, exist_ok=True)
labels = np.zeros((24, 24), dtype=np.int32)
labels[:12, :12] = 1
labels[:12, 12:] = 2
labels[12:, :12] = 3
labels[12:, 12:] = 4
np.save(os.path.join(args.output_root, 'classification_labels.npy'), labels)
with open(os.path.join(args.output_root, 'args.json'), 'w', encoding='utf-8') as handle:
    json.dump(
        {
            'checkpoint': args.checkpoint,
            'dataset': args.dataset,
            'seed': args.seed,
            'device': args.device,
            'run_id': args.run_id,
            'inference_mode': args.inference_mode,
            'unknown': unknown,
            'platform_env_keys': sorted(k for k in os.environ if k.startswith('HISPLATFORM_')),
            'minio_secret': os.environ.get('HISPLATFORM_MINIO_SECRET_KEY'),
            'data_root_env': os.environ.get('HSI_DATA_ROOT'),
            'mplbackend': os.environ.get('MPLBACKEND'),
        },
        handle,
    )
""",
        encoding="utf-8",
    )
    (repo / "infer_bad.py").write_text(
        """
import argparse, json, os
import numpy as np

parser = argparse.ArgumentParser()
parser.add_argument('--checkpoint')
parser.add_argument('--dataset')
parser.add_argument('--data-root')
parser.add_argument('--seed', type=int, default=42)
parser.add_argument('--device', default='cpu')
parser.add_argument('--output-root')
parser.add_argument('--run-id')
parser.add_argument('--mode', default='float')
args, _ = parser.parse_known_args()
os.makedirs(args.output_root, exist_ok=True)
if args.mode == 'float':
    labels = np.zeros((24, 24), dtype=np.float32)
    labels[:12, :12] = 1.0
elif args.mode == 'negative':
    labels = np.ones((24, 24), dtype=np.int32)
    labels[0, 0] = -1
elif args.mode == 'overflow':
    labels = np.ones((24, 24), dtype=np.int32)
    labels[0, 0] = 5
else:
    raise SystemExit(f'unknown mode: {args.mode}')
np.save(os.path.join(args.output_root, 'classification_labels.npy'), labels)
""",
        encoding="utf-8",
    )
    (repo / "infer_nolabels.py").write_text(
        "import argparse, sys\n"
        "parser = argparse.ArgumentParser()\n"
        "parser.add_argument('--output-root')\n"
        "args, _ = parser.parse_known_args()\n"
        "print('done without labels', flush=True)\n",
        encoding="utf-8",
    )
    (repo / "infer_slow.py").write_text(
        "import time\ntime.sleep(30)\n", encoding="utf-8"
    )
    (repo / "infer_stream.py").write_text(
        "import time\nwhile True:\n    print('tick', flush=True)\n    time.sleep(0.01)\n",
        encoding="utf-8",
    )
    return repo


def _write_adapters(root, repo):
    adapters_dir = root / "adapters"
    adapters_dir.mkdir(parents=True, exist_ok=True)
    valid = {
        "slug": "fake_infer",
        "name": "Fake Infer",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "dataset_flag": "--dataset",
        "data_root_flag": "--data-root",
        "seed_flag": "--seed",
        "device_flag": "--device",
        "output_flag": "--output-root",
        "run_id_flag": "--run-id",
        "output_subdir": "outputs",
        "fixed_args": ["--training-only-flag", "1"],
        "capabilities": {"per_epoch_metrics": False, "classification_map": True, "checkpoints": True},
        "inference": {
            "entry": "infer.py",
            "labels_glob": "**/classification_labels.npy",
            "fixed_args": ["--inference-mode", "full"],
        },
    }
    no_infer = {
        "slug": "fake_no_infer",
        "name": "Fake No Infer",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"classification_map": True, "checkpoints": True, "inference": True},
    }
    disabled = {
        "slug": "fake_disabled_infer",
        "name": "Fake Disabled Infer",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"inference": False, "checkpoints": True},
        "inference": {"entry": "infer.py"},
    }
    for name, payload in [
        ("fake_infer.yaml", valid),
        ("fake_no_infer.yaml", no_infer),
        ("fake_disabled_infer.yaml", disabled),
    ]:
        (adapters_dir / name).write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return adapters_dir


def test_external_inference_contract_and_end_to_end(
    isolated_platform, synthetic_dataset, monkeypatch
):
    repo = _write_fake_repo(isolated_platform)
    adapters_dir = _write_adapters(isolated_platform, repo)

    specs = {spec.slug: spec for spec in load_adapter_files(adapters_dir)}
    spec = specs["fake_infer"]
    assert spec.inference["entry"] == "infer.py"
    assert spec.capabilities["inference"] is True
    assert specs["fake_no_infer"].capabilities["inference"] is False
    assert specs["fake_disabled_infer"].capabilities["inference"] is False
    assert capability_truthy({"inference": "false"}) is False
    assert capability_truthy({"inference": "0"}) is False
    assert capability_truthy({"inference": "no"}) is False
    assert capability_truthy({}) is False
    assert normalize_capabilities({"inference": "false"})["inference"] is False
    assert normalize_capabilities({})["inference"] is False

    work = isolated_platform / "command-test"
    work.mkdir()
    checkpoint_dummy = work / "best.pt"
    checkpoint_dummy.write_bytes(b"fake")
    output_dir = work / "outputs"
    output_dir.mkdir()
    command = build_inference_command(
        spec,
        checkpoint_path=checkpoint_dummy,
        dataset_slug="Toy",
        seed=7,
        device="cpu",
        output_dir=output_dir,
        run_id=123,
        data_root="/tmp/data-root",
    )
    assert command[0] == sys.executable
    assert command[1] == str(spec.resolved_source_path / "infer.py")
    assert command[command.index("--checkpoint") + 1] == str(checkpoint_dummy)
    assert command[command.index("--dataset") + 1] == "Toy"
    assert command[command.index("--data-root") + 1] == "/tmp/data-root"
    assert command[command.index("--seed") + 1] == "7"
    assert command[command.index("--device") + 1] == "cpu"
    assert command[command.index("--output-root") + 1] == str(output_dir)
    assert command[command.index("--run-id") + 1] == "platform_run_123"
    assert "--inference-mode" in command and "full" in command
    assert "--training-only-flag" not in command

    no_inference_fixed = replace(
        spec,
        inference={key: value for key, value in spec.inference.items() if key != "fixed_args"},
    )
    command_no_fixed = build_inference_command(
        no_inference_fixed,
        checkpoint_path=checkpoint_dummy,
        dataset_slug="Toy",
        seed=7,
        device="cpu",
        output_dir=output_dir,
        run_id=123,
        data_root="/tmp/data-root",
    )
    assert "--training-only-flag" not in command_no_fixed
    assert "--inference-mode" not in command_no_fixed
    for bad_entry in ("../escape.py", "/tmp/escape.py"):
        bad_spec = replace(spec, inference={**spec.inference, "entry": bad_entry})
        try:
            build_inference_command(
                bad_spec,
                checkpoint_path=checkpoint_dummy,
                dataset_slug="Toy",
                seed=7,
                device="cpu",
                output_dir=output_dir,
                run_id=123,
                data_root="/tmp/data-root",
            )
            raise AssertionError(f"unsafe inference.entry must be rejected: {bad_entry}")
        except ValueError as exc:
            assert "inference.entry" in str(exc)
    try:
        build_inference_command(
            specs["fake_no_infer"],
            checkpoint_path=checkpoint_dummy,
            dataset_slug="Toy",
            seed=7,
            device="cpu",
            output_dir=output_dir,
            run_id=123,
            data_root="/tmp/data-root",
        )
        raise AssertionError("adapter without inference.entry must not build a command")
    except ValueError as exc:
        assert "inference.entry" in str(exc)

    session = get_session_factory()()
    sync_all_models(session)
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "fake_infer"))
    no_infer_model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == "fake_no_infer"))
    assert model is not None and no_infer_model is not None
    assert model.capabilities.get("inference") is True
    assert no_infer_model.capabilities.get("inference") is False

    def _parent_run(model_record, label):
        record = put_bytes_as_file(
            session,
            f"runs/{label}/checkpoints/best.pt",
            f"fake-checkpoint-{label}".encode(),
            filename="best.pt",
        )
        parent = Run(
            name=f"{label} parent",
            kind="train",
            dataset_version_id=version.id,
            split_id=split.id,
            model_id=model_record.id,
            seed=7,
            device="cpu",
            status="completed",
        )
        session.add(parent)
        session.flush()
        checkpoint = Checkpoint(run_id=parent.id, file_id=record.id, epoch=1, is_best=True)
        session.add(checkpoint)
        session.flush()
        return parent, checkpoint

    parent, checkpoint = _parent_run(model, "fake-infer-parent")
    no_infer_parent, no_infer_checkpoint = _parent_run(no_infer_model, "fake-no-infer-parent")
    session.commit()
    parent_id = parent.id
    checkpoint_id = checkpoint.id
    no_infer_parent_id = no_infer_parent.id
    no_infer_checkpoint_id = no_infer_checkpoint.id
    version_id = version.id
    split_id = split.id
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        detail = client.get(f"/api/runs/{parent_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["model"]["capabilities"]["inference"] is True
        response = client.post(
            f"/api/runs/{parent_id}/inference",
            json={
                "checkpoint_id": checkpoint_id,
                "dataset_version_id": version_id,
                "split_id": split_id,
                "device": "cpu",
            },
        )
        assert response.status_code == 200, response.text
        inference_id = response.json()["id"]
        assert response.json()["kind"] == "inference"

        rejected = client.post(
            f"/api/runs/{no_infer_parent_id}/inference",
            json={
                "checkpoint_id": no_infer_checkpoint_id,
                "dataset_version_id": version_id,
                "device": "cpu",
            },
        )
        assert rejected.status_code == 400, rejected.text
        assert "inference 入口" in rejected.json()["detail"]

    monkeypatch.setenv("HISPLATFORM_MINIO_SECRET_KEY", "super-secret-value")
    monkeypatch.setenv("HISPLATFORM_MINIO_ACCESS_KEY", "secret-access-key")
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "secret-token")
    assert execute_run(inference_id) == 0
    session = get_session_factory()()
    inference_run = session.get(Run, inference_id)
    assert inference_run.status == "completed", inference_run.error
    assert inference_run.metrics.get("oa") is not None
    artifacts = session.scalars(select(Artifact).where(Artifact.run_id == inference_id)).all()
    kinds = {item.kind for item in artifacts}
    assert {"classification_map", "classification_labels", "summary", "metrics_json"} <= kinds
    summary = inference_run.summary
    assert summary["model_kind"] == "inference"
    assert summary["metrics_source"] == "external_inference"
    assert summary["selection_mode"] == "inference"

    store = get_object_store()
    summary_artifact = next(item for item in artifacts if item.kind == "summary")
    summary_json = json.loads(store.read_bytes(summary_artifact.file.object_key).decode("utf-8"))
    assert summary_json["inference"] is True
    assert summary_json["adapter"] == "fake_infer"
    assert summary_json["checkpoint_id"] == checkpoint_id
    assert summary_json["dataset_version_id"] == version_id
    assert summary_json["pixels"] == 24 * 24
    assert summary_json["evaluation_scope"] == "test_split"
    assert summary_json["split_id"] == split_id
    assert summary_json["metrics"]["oa"] is not None
    run_work = get_settings().work_dir / f"run_{inference_id}"
    assert not os.path.isabs(summary_json["labels_file"])
    assert not os.path.isabs(summary_json["labels_path"])
    assert not os.path.isabs(summary_json["map_file"])
    for token in summary_json["command"]:
        assert not os.path.isabs(token)
    assert str(run_work) not in json.dumps(summary_json)

    args_json = json.loads((run_work / "outputs" / "args.json").read_text(encoding="utf-8"))
    assert args_json["checkpoint"] == str(run_work / "best.pt")
    assert args_json["dataset"] == "toy"
    assert args_json["seed"] == 7
    assert args_json["run_id"] == f"platform_run_{inference_id}"
    assert args_json["inference_mode"] == "full"
    assert args_json["platform_env_keys"] == []
    assert args_json["minio_secret"] is None
    assert args_json["data_root_env"]

    command_record = json.loads((run_work / "command.json").read_text(encoding="utf-8"))
    assert set(command_record["env"]) <= {
        "HSI_DATA_ROOT",
        "PYTHONPATH",
        "CUDA_VISIBLE_DEVICES",
        "OMP_NUM_THREADS",
        "MPLBACKEND",
        "PYTHONNOUSERSITE",
    }
    for key in command_record["env"]:
        assert not any(marker in key.upper() for marker in ("SECRET", "TOKEN", "PASSWORD", "KEY"))
    assert "HISPLATFORM_MINIO_SECRET_KEY" not in json.dumps(command_record)
    assert "super-secret-value" not in json.dumps(command_record)
    assert "secret-token" not in json.dumps(command_record)
    assert not os.path.isabs(command_record["cwd"])
    assert not os.path.isabs(command_record["source"])
    assert not os.path.isabs(command_record["checkpoint"])
    for token in command_record["command"]:
        assert not os.path.isabs(token)
    session.close()


def _setup_external_parent(session, synthetic_dataset, repo, adapter_payload):
    adapters_dir = get_settings().adapters_dir
    adapters_dir.mkdir(parents=True, exist_ok=True)
    slug = adapter_payload["slug"]
    adapter_path = adapters_dir / f"{slug}.yaml"
    adapter_path.write_text(
        yaml.safe_dump(adapter_payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    sync_all_models(session)
    version = ingest_dataset_dir(session, synthetic_dataset, slug="Toy", name="Toy")
    split = create_split_record(
        session,
        version,
        {"method": "ratio", "train_ratio": 0.3, "val_ratio": 0.2, "seed": 1, "use_train_as_val": False},
    )
    model = session.scalar(select(ModelRegistry).where(ModelRegistry.slug == slug))
    assert model is not None
    record = put_bytes_as_file(
        session,
        f"runs/{slug}/checkpoints/best.pt",
        f"fake-checkpoint-{slug}".encode(),
        filename="best.pt",
    )
    parent = Run(
        name=f"{slug} parent",
        kind="train",
        dataset_version_id=version.id,
        split_id=split.id,
        model_id=model.id,
        seed=7,
        device="cpu",
        status="completed",
    )
    session.add(parent)
    session.flush()
    checkpoint = Checkpoint(run_id=parent.id, file_id=record.id, epoch=1, is_best=True)
    session.add(checkpoint)
    session.flush()
    return adapters_dir, adapter_path, model, parent, checkpoint, version, split


def _create_inference_run(session, model, parent, checkpoint, version):
    run = Run(
        name=f"{model.slug} inference",
        kind="inference",
        parent_run_id=parent.id,
        dataset_version_id=version.id,
        split_id=parent.split_id,
        model_id=model.id,
        checkpoint_id=checkpoint.id,
        seed=7,
        device="cpu",
        status="queued",
    )
    session.add(run)
    session.flush()
    return run


def test_external_inference_rejects_invalid_labels(isolated_platform, synthetic_dataset):
    repo = _write_fake_repo(isolated_platform)
    adapter = {
        "slug": "fake_bad",
        "name": "Fake Bad Labels",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "dataset_flag": "--dataset",
        "data_root_flag": "--data-root",
        "seed_flag": "--seed",
        "device_flag": "--device",
        "output_flag": "--output-root",
        "run_id_flag": "--run-id",
        "capabilities": {"classification_map": True, "checkpoints": True},
        "inference": {
            "entry": "infer_bad.py",
            "labels_glob": "**/classification_labels.npy",
            "fixed_args": ["--mode", "float"],
        },
    }
    session = get_session_factory()()
    adapters_dir, adapter_path, model, parent, checkpoint, version, _ = _setup_external_parent(
        session, synthetic_dataset, repo, adapter
    )
    assert model.capabilities.get("inference") is True
    parent_id = parent.id
    checkpoint_id = checkpoint.id
    model_id = model.id
    version_id = version.id
    split_id = parent.split_id
    session.commit()
    session.close()

    for mode, expected in [
        ("float", "整数 dtype"),
        ("negative", "范围"),
        ("overflow", "范围"),
    ]:
        updated = dict(adapter)
        updated["inference"] = {**adapter["inference"], "fixed_args": ["--mode", mode]}
        adapter_path.write_text(
            yaml.safe_dump(updated, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        session = get_session_factory()()
        run = Run(
            name=f"invalid labels {mode}",
            kind="inference",
            parent_run_id=parent_id,
            dataset_version_id=version_id,
            split_id=split_id,
            model_id=model_id,
            checkpoint_id=checkpoint_id,
            seed=7,
            device="cpu",
            status="queued",
        )
        session.add(run)
        session.commit()
        run_id = run.id
        session.close()

        assert execute_run(run_id) == 1
        session = get_session_factory()()
        failed = session.get(Run, run_id)
        assert failed.status == "failed"
        assert expected in failed.error
        session.close()


def test_external_inference_rejects_stale_source_and_output_labels(
    isolated_platform, synthetic_dataset
):
    repo = _write_fake_repo(isolated_platform)
    old_source_labels = repo / "classification_labels.npy"
    np.save(old_source_labels, np.ones((24, 24), dtype=np.int32))
    old_time = time.time() - 3600
    os.utime(old_source_labels, (old_time, old_time))
    adapter = {
        "slug": "fake_nolabels",
        "name": "Fake No Labels",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"checkpoints": True},
        "inference": {
            "entry": "infer_nolabels.py",
            "labels_glob": "**/classification_labels.npy",
        },
    }
    session = get_session_factory()()
    _, _, model, parent, checkpoint, version, _ = _setup_external_parent(
        session, synthetic_dataset, repo, adapter
    )
    assert model.capabilities.get("inference") is True
    parent_id = parent.id
    checkpoint_id = checkpoint.id
    model_id = model.id
    version_id = version.id
    split_id = parent.split_id
    run1 = _create_inference_run(session, model, parent, checkpoint, version)
    run1_id = run1.id
    session.commit()
    session.close()

    assert execute_run(run1_id) == 1
    session = get_session_factory()()
    failed1 = session.get(Run, run1_id)
    assert failed1.status == "failed"
    assert "未找到标签图" in failed1.error
    parent_record = session.get(Run, parent_id)
    model_record = session.get(ModelRegistry, model_id)
    checkpoint_record = session.get(Checkpoint, checkpoint_id)
    version_record = session.get(Run, parent_id).dataset_version
    run2 = _create_inference_run(
        session, model_record, parent_record, checkpoint_record, version_record
    )
    session.flush()
    run2_id = run2.id
    stale_output = get_settings().work_dir / f"run_{run2_id}" / "outputs" / "classification_labels.npy"
    stale_output.parent.mkdir(parents=True, exist_ok=True)
    np.save(stale_output, np.ones((24, 24), dtype=np.int32))
    os.utime(stale_output, (old_time, old_time))
    session.commit()
    session.close()

    assert execute_run(run2_id) == 1
    session = get_session_factory()()
    failed2 = session.get(Run, run2_id)
    assert failed2.status == "failed"
    assert "过旧" in failed2.error
    session.close()


def test_external_inference_timeout_kills_process(isolated_platform, synthetic_dataset):
    repo = _write_fake_repo(isolated_platform)
    adapter = {
        "slug": "fake_slow",
        "name": "Fake Slow",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"inference": True, "checkpoints": True},
        "inference": {"entry": "infer_slow.py", "timeout_seconds": 0.5},
    }
    session = get_session_factory()()
    _, _, model, parent, checkpoint, version, _ = _setup_external_parent(
        session, synthetic_dataset, repo, adapter
    )
    run = _create_inference_run(session, model, parent, checkpoint, version)
    run_id = run.id
    session.commit()
    session.close()

    started = time.time()
    assert execute_run(run_id) == 1
    assert time.time() - started < 10
    session = get_session_factory()()
    failed = session.get(Run, run_id)
    assert failed.status == "failed"
    assert "超时" in failed.error
    session.close()


def test_external_inference_cancel_under_continuous_output(
    isolated_platform, synthetic_dataset
):
    repo = _write_fake_repo(isolated_platform)
    adapter = {
        "slug": "fake_stream",
        "name": "Fake Stream",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"inference": True, "checkpoints": True},
        "inference": {"entry": "infer_stream.py"},
    }
    session = get_session_factory()()
    _, _, model, parent, checkpoint, version, _ = _setup_external_parent(
        session, synthetic_dataset, repo, adapter
    )
    run = _create_inference_run(session, model, parent, checkpoint, version)
    run_id = run.id
    session.commit()
    session.close()

    results: list[int] = []
    worker = threading.Thread(target=lambda: results.append(execute_run(run_id)))
    worker.start()
    deadline = time.time() + 10
    requested = False
    while time.time() < deadline:
        session = get_session_factory()()
        current = session.get(Run, run_id)
        log_path = get_settings().work_dir / f"run_{run_id}" / "train.log"
        if current is not None and current.status == "running" and log_path.is_file() and log_path.stat().st_size > 0:
            current.cancel_requested = True
            session.commit()
            requested = True
            session.close()
            break
        session.close()
        time.sleep(0.05)
    assert requested, "worker did not start in time"
    worker.join(timeout=15)
    assert not worker.is_alive()
    assert results == [1]
    session = get_session_factory()()
    run = session.get(Run, run_id)
    assert run.status == "cancelled"
    session.close()


def test_inference_api_rejects_missing_adapter_and_bad_capabilities(
    isolated_platform, synthetic_dataset
):
    repo = _write_fake_repo(isolated_platform)
    adapter = {
        "slug": "fake_api",
        "name": "Fake API",
        "family": "Test",
        "source_path": str(repo),
        "entry": "train.py",
        "python": sys.executable,
        "supported_datasets": ["*"],
        "capabilities": {"checkpoints": True, "classification_map": True},
        "inference": {"entry": "infer.py", "labels_glob": "**/classification_labels.npy"},
    }
    session = get_session_factory()()
    adapters_dir, adapter_path, model, parent, checkpoint, version, split = _setup_external_parent(
        session, synthetic_dataset, repo, adapter
    )
    assert model.capabilities.get("inference") is True
    parent_id = parent.id
    checkpoint_id = checkpoint.id
    model_id = model.id
    version_id = version.id
    session.commit()
    session.close()

    from hsi_platform.main import create_app

    app = create_app(start_scheduler=False)
    with TestClient(app) as client:
        # Modify capability rows after app startup model sync so we can test
        # legacy string/missing values through serializers and the API.
        session = get_session_factory()()
        cap = session.scalar(
            select(ModelCapability).where(
                ModelCapability.model_id == model_id, ModelCapability.key == "inference"
            )
        )
        assert cap is not None
        cap.value_text = "0"
        cap.value_type = "str"
        session.commit()
        session.expire_all()
        model = session.get(ModelRegistry, model_id)
        parent = session.get(Run, parent_id)
        assert model_summary(session, model)["capabilities"]["inference"] is False
        assert run_summary(session, parent)["model"]["capabilities"]["inference"] is False
        session.close()
        rejected = client.post(
            f"/api/runs/{parent_id}/inference",
            json={"checkpoint_id": checkpoint_id, "dataset_version_id": version_id, "device": "cpu"},
        )
        assert rejected.status_code == 400, rejected.text
        assert "inference 入口" in rejected.json()["detail"]

        session = get_session_factory()()
        cap = session.scalar(
            select(ModelCapability).where(
                ModelCapability.model_id == model_id, ModelCapability.key == "inference"
            )
        )
        session.delete(cap)
        session.commit()
        session.expire_all()
        model = session.get(ModelRegistry, model_id)
        parent = session.get(Run, parent_id)
        assert model_summary(session, model)["capabilities"]["inference"] is False
        assert run_summary(session, parent)["model"]["capabilities"]["inference"] is False
        session.close()
        rejected_missing_cap = client.post(
            f"/api/runs/{parent_id}/inference",
            json={"checkpoint_id": checkpoint_id, "dataset_version_id": version_id, "device": "cpu"},
        )
        assert rejected_missing_cap.status_code == 400, rejected_missing_cap.text

        session = get_session_factory()()
        sync_all_models(session)
        session.commit()
        session.close()
        adapter_path.unlink()
        rejected_missing_spec = client.post(
            f"/api/runs/{parent_id}/inference",
            json={"checkpoint_id": checkpoint_id, "dataset_version_id": version_id, "device": "cpu"},
        )
        assert rejected_missing_spec.status_code == 400, rejected_missing_spec.text
        assert "适配器" in rejected_missing_spec.json()["detail"]
