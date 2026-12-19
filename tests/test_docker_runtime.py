from __future__ import annotations

from pathlib import Path

from hsi_platform.services.adapters import AdapterSpec, build_docker_command


def test_docker_command_contains_mounts_and_image(isolated_platform):
    spec = AdapterSpec(
        slug="demo",
        name="Demo",
        source_path=Path("../demo"),
        entry="train.py",
    )
    host = ["/usr/bin/python", "/abs/demo/train.py", "--dataset", "PaviaU"]
    command = build_docker_command(
        spec,
        host,
        image="hsi-model-runner:cu118",
        docker_python="/opt/env/bin/python",
        data_root=str(isolated_platform / "var" / "cache" / "hsi_data"),
        work_dir=isolated_platform / "var" / "work" / "run_1",
        device="cuda:0",
    )
    assert command[0] == "docker"
    assert "hsi-model-runner:cu118" in command
    assert "--gpus" in command
    assert "/opt/env/bin/python" in command
    assert "/abs/demo/train.py" in command
    assert "-v" in command
    assert any(str(arg).endswith(":ro") for arg in command)
    assert "--network=none" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges" in command
    assert "--read-only" in command
    assert "--ipc=host" not in command
    mounts = [arg for arg in command if isinstance(arg, str) and arg.startswith("/") and ":" in arg]
    assert any(arg.endswith(":ro") for arg in mounts)
    assert not any(arg.startswith(str(isolated_platform) + ":" ) and not arg.endswith(":ro") and "run_1" not in arg for arg in mounts)
