from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from scipy.io import savemat


@pytest.fixture()
def isolated_platform(tmp_path, monkeypatch):
    from hsi_platform.config import reset_settings_cache
    from hsi_platform.db import init_db, reset_database_state
    from hsi_platform.services.object_store import reset_object_store
    from hsi_platform.services.rate_limit import reset_rate_limiter

    root = tmp_path / "platform"
    root.mkdir()
    adapters = root / "adapters"
    adapters.mkdir()
    var = root / "var"
    var.mkdir()
    monkeypatch.setenv("HISPLATFORM_ROOT_DIR", str(root))
    monkeypatch.setenv("HISPLATFORM_ROOT", str(root))
    monkeypatch.setenv("HISPLATFORM_DATABASE_URL", f"sqlite:///{var / 'test.db'}")
    monkeypatch.setenv("HISPLATFORM_STORAGE_BACKEND", "local")
    monkeypatch.setenv("HISPLATFORM_LOCAL_OBJECTS_DIR", str(var / "objects"))
    monkeypatch.setenv("HISPLATFORM_CACHE_DIR", str(var / "cache"))
    monkeypatch.setenv("HISPLATFORM_WORK_DIR", str(var / "work"))
    monkeypatch.setenv("HISPLATFORM_LOG_DIR", str(var / "logs"))
    monkeypatch.setenv("HISPLATFORM_DATA_DIR", str(root / "data"))
    monkeypatch.setenv("HISPLATFORM_ADAPTERS_DIR", str(adapters))
    monkeypatch.setenv("HISPLATFORM_MODEL_RUNTIME", "host")
    # 既有测试主要验证对象内容/备份原始文件，默认关闭静态加密；专门测试再开启。
    monkeypatch.setenv("HISPLATFORM_STORAGE_ENCRYPTION_ENABLED", "0")
    monkeypatch.setenv("HISPLATFORM_AUTH_DISABLED", "1")
    monkeypatch.setenv("HISPLATFORM_DATASET_SOURCE_ROOT", str(root / "source"))
    monkeypatch.setenv("HISPLATFORM_EXTERNAL_REPOS_ROOT", str(root / "repos"))
    monkeypatch.setenv("HISPLATFORM_AGENT_ONLINE_ENRICH", "0")
    # 旧测试默认禁用通用 API 限流；专门的限流测试会显式覆盖该环境变量。
    monkeypatch.setenv("HISPLATFORM_RATE_LIMIT_ENABLED", "0")
    reset_settings_cache()
    reset_database_state()
    reset_object_store()
    reset_rate_limiter()
    init_db()
    # Existing tests exercise the deterministic paths; agent autopilot is
    # tested explicitly with a fake ZCode.
    from hsi_platform.db import get_session_factory
    from hsi_platform.services.app_settings import update_app_settings

    session = get_session_factory()()
    try:
        update_app_settings(
            session,
            {
                "autopilot.literature_upload": "legacy",
                "autopilot.model_import": "legacy",
                "autopilot.dataset_bridge": "legacy",
                "autopilot.dataset_script": "legacy",
                "autopilot.enabled": False,
                "orca.autostart": False,
                "orca.stop_with_platform": False,
            },
        )
    finally:
        session.close()
    yield root
    reset_rate_limiter()
    reset_settings_cache()
    reset_database_state()
    reset_object_store()


@pytest.fixture()
def synthetic_dataset(tmp_path) -> Path:
    root = tmp_path / "Toy"
    root.mkdir()
    rng = np.random.default_rng(0)
    cube = rng.normal(size=(24, 24, 20)).astype(np.float32)
    gt = np.zeros((24, 24), dtype=np.uint8)
    for index in range(4):
        row = 2 + index * 5
        col = 3 + (index % 2) * 2
        gt[row : row + 4, col : col + 8] = index + 1
    savemat(root / "toy_cube.mat", {"toy": cube})
    savemat(root / "toy_gt.mat", {"toy_gt": gt})
    return root
