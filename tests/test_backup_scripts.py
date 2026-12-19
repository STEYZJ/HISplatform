from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _setup_env(tmp_path: Path):
    root = tmp_path / "platform"
    var = root / "var"
    objects = var / "objects"
    objects.mkdir(parents=True)
    db = var / "hsi.db"
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, status TEXT)")
        con.execute("INSERT INTO runs(status) VALUES ('completed')")
        con.execute("CREATE TABLE marker (value TEXT)")
        con.execute("INSERT INTO marker(value) VALUES ('backup-data')")
        con.commit()
    finally:
        con.close()
    (objects / "a.bin").write_bytes(b"aaaa")
    (objects / "sub").mkdir()
    (objects / "sub" / "b.bin").write_bytes(b"bbbbbb")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir / "pgrep", "exit 1\n")
    _write_stub(bin_dir / "tmux", "exit 1\n")

    home = tmp_path / "home"
    home.mkdir()
    python_bin = str(Path(sys.executable).resolve().parent)
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "HISPLATFORM_ROOT_DIR": str(root),
            "HISPLATFORM_DATABASE_URL": f"sqlite:///{db}",
            "HISPLATFORM_LOCAL_OBJECTS_DIR": str(objects),
            "HISPLATFORM_STORAGE_BACKEND": "local",
            "HISPLATFORM_STORAGE_ENCRYPTION_ENABLED": "0",
            "HISPLATFORM_CACHE_DIR": str(var / "cache"),
            "HISPLATFORM_WORK_DIR": str(var / "work"),
            "HISPLATFORM_LOG_DIR": str(var / "logs"),
            "HISPLATFORM_DATA_DIR": str(root / "data"),
            "HISPLATFORM_ADAPTERS_DIR": str(root / "adapters"),
            "HISPLATFORM_API_PID_FILE": str(tmp_path / "no-api.pid"),
            "HISPLATFORM_PRE_RESTORE_DIR": str(tmp_path / "pre-restore"),
            "PATH": f"{bin_dir}:{python_bin}:{env.get('PATH', '')}",
        }
    )
    return env, root, db, objects, bin_dir


def _run(script: str, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(REPO_ROOT / "scripts" / script), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def _query_one(db: Path, sql: str):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchone()
    finally:
        con.close()


def test_backup_refuses_db_directory_dest_and_preserves_database(tmp_path):
    env, _root, db, _objects, _bin = _setup_env(tmp_path)
    original = db.read_bytes()

    result = _run("backup.sh", ["--dest", str(db.parent)], env)

    assert result.returncode == 2
    assert "备份目录" in result.stderr or "hsi.db" in result.stderr
    assert db.exists()
    assert db.read_bytes() == original
    assert _query_one(db, "PRAGMA integrity_check") == ("ok",)
    assert _query_one(db, "SELECT value FROM marker") == ("backup-data",)
    assert not (db.parent / "objects" / "hsi.db").exists()


def test_backup_and_restore_roundtrip_hash_permissions_and_force(tmp_path):
    env, _root, db, objects, _bin = _setup_env(tmp_path)
    backup = tmp_path / "backup"

    first = _run("backup.sh", ["--dest", str(backup)], env)
    assert first.returncode == 0, first.stderr
    assert (backup / "manifest.json").is_file()
    assert (backup / "objects_index.json").is_file()
    assert (backup / "objects" / "a.bin").read_bytes() == b"aaaa"
    assert (backup / "objects" / "sub" / "b.bin").read_bytes() == b"bbbbbb"

    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["database"]["sha256"]
    assert manifest["objects"]["count"] == 2
    assert manifest["objects"]["bytes"] == 10
    assert manifest["objects"]["index"] == "objects_index.json"
    assert manifest["objects"]["index_sha256"]
    index = json.loads(
        (backup / "objects_index.json").read_text(encoding="utf-8")
    )
    assert index["objects"]["a.bin"]["sha256"] == _sha256_bytes(b"aaaa")

    # Privacy: new backup directory/files are tightened to 700/600.
    assert stat.S_IMODE(backup.stat().st_mode) == 0o700
    assert stat.S_IMODE((backup / "hsi.db").stat().st_mode) == 0o600
    assert stat.S_IMODE((backup / "manifest.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((backup / "objects_index.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((backup / "objects" / "a.bin").stat().st_mode) == 0o600

    # Same-size changed source object must not be skipped on incremental backup.
    (objects / "a.bin").write_bytes(b"zzzz")
    second = _run("backup.sh", ["--dest", str(backup)], env)
    assert second.returncode == 0, second.stderr
    assert (backup / "objects" / "a.bin").read_bytes() == b"zzzz"
    manifest2 = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest2["objects"]["downloaded"] == 1
    assert manifest2["objects"]["skipped"] == 1
    index2 = json.loads(
        (backup / "objects_index.json").read_text(encoding="utf-8")
    )
    assert index2["objects"]["a.bin"]["sha256"] == _sha256_bytes(b"zzzz")
    assert index2["objects"]["sub/b.bin"]["sha256"] == _sha256_bytes(b"bbbbbb")

    # A tampered manifest (missing sha256) must be rejected before mutation.
    bad_backup = tmp_path / "bad-backup"
    shutil.copytree(backup, bad_backup)
    bad_manifest = json.loads((bad_backup / "manifest.json").read_text(encoding="utf-8"))
    bad_manifest["database"]["sha256"] = ""
    (bad_backup / "manifest.json").write_text(
        json.dumps(bad_manifest), encoding="utf-8"
    )
    rejected = _run("restore.sh", [str(bad_backup), "--yes"], env)
    assert rejected.returncode != 0
    assert "sha256" in rejected.stderr
    assert _query_one(db, "SELECT value FROM marker") == ("backup-data",)

    # Prepare changed target DB, same-size wrong object, and WAL/SHM files.
    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE marker SET value = 'changed'")
        con.commit()
    finally:
        con.close()
    (objects / "a.bin").write_bytes(b"xxxx")
    (objects / "sub" / "b.bin").write_bytes(b"bbbbbb")
    (db.parent / "hsi.db-wal").write_bytes(b"old-wal-data")
    (db.parent / "hsi.db-shm").write_bytes(b"old-shm-data")

    restored = _run("restore.sh", [str(backup), "--yes"], env)
    assert restored.returncode == 0, restored.stderr
    assert "恢复=1" in restored.stdout
    assert "跳过=1" in restored.stdout
    assert _query_one(db, "SELECT value FROM marker") == ("backup-data",)
    assert (objects / "a.bin").read_bytes() == b"zzzz"
    assert (objects / "sub" / "b.bin").read_bytes() == b"bbbbbb"
    assert not (db.parent / "hsi.db-wal").exists()
    assert not (db.parent / "hsi.db-shm").exists()
    assert stat.S_IMODE(db.stat().st_mode) == 0o600

    pre = tmp_path / "pre-restore"
    assert stat.S_IMODE(pre.stat().st_mode) == 0o700
    assert (pre / "hsi.db").is_file()
    assert (pre / "hsi.db-wal").read_bytes() == b"old-wal-data"
    assert (pre / "hsi.db-shm").read_bytes() == b"old-shm-data"
    assert (pre / "objects").is_dir()

    # --force is accepted by restore.sh and forwarded to restore_objects.py.
    env2 = dict(env)
    env2["HISPLATFORM_PRE_RESTORE_DIR"] = str(tmp_path / "pre-restore-force")
    forced = _run("restore.sh", [str(backup), "--yes", "--force"], env2)
    assert forced.returncode == 0, forced.stderr
    assert "恢复=2" in forced.stdout
    assert "跳过=0" in forced.stdout


def test_restore_refuses_running_api_pid_pgrep_tmux_and_active_run(tmp_path):
    env, _root, db, _objects, bin_dir = _setup_env(tmp_path)
    backup = tmp_path / "backup"
    created = _run("backup.sh", ["--dest", str(backup)], env)
    assert created.returncode == 0, created.stderr

    # PID file pointing at a live process (the test process itself).
    pid_env = dict(env)
    pid_file = tmp_path / "api.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    pid_env["HISPLATFORM_API_PID_FILE"] = str(pid_file)
    pid_result = _run("restore.sh", [str(backup), "--yes"], pid_env)
    assert pid_result.returncode != 0
    assert "API" in pid_result.stderr or "pid" in pid_result.stderr

    # pgrep match (simulated).
    _write_stub(bin_dir / "pgrep", "printf '424242\\n'\nexit 0\n")
    pgrep_result = _run("restore.sh", [str(backup), "--yes"], env)
    assert pgrep_result.returncode != 0
    assert "uvicorn" in pgrep_result.stderr or "API" in pgrep_result.stderr
    _write_stub(bin_dir / "pgrep", "exit 1\n")

    # tmux hsi-run* session (simulated).
    _write_stub(bin_dir / "tmux", "printf 'hsi-run-42\\n'\nexit 0\n")
    tmux_result = _run("restore.sh", [str(backup), "--yes"], env)
    assert tmux_result.returncode != 0
    assert "tmux" in tmux_result.stderr or "hsi-run" in tmux_result.stderr
    _write_stub(bin_dir / "tmux", "exit 1\n")

    # Active run recorded in the target database.
    con = sqlite3.connect(db)
    try:
        con.execute("INSERT INTO runs(status) VALUES ('running')")
        con.commit()
    finally:
        con.close()
    active_result = _run("restore.sh", [str(backup), "--yes"], env)
    assert active_result.returncode != 0
    assert "活动 run" in active_result.stderr
    assert db.exists()
    assert _query_one(db, "SELECT value FROM marker") == ("backup-data",)


def test_restore_rejects_object_count_mismatch_before_modifying_db(tmp_path):
    env, _root, db, _objects, _bin = _setup_env(tmp_path)
    backup = tmp_path / "backup"
    created = _run("backup.sh", ["--dest", str(backup)], env)
    assert created.returncode == 0, created.stderr
    (backup / "objects" / "extra.bin").write_bytes(b"extra")

    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE marker SET value = 'still-here'")
        con.commit()
    finally:
        con.close()

    result = _run("restore.sh", [str(backup), "--yes"], env)
    assert result.returncode != 0
    assert "实际文件数量" in result.stderr or "不一致" in result.stderr
    assert _query_one(db, "SELECT value FROM marker") == ("still-here",)
    assert not (tmp_path / "pre-restore").exists()


def test_restore_objects_empty_directory_is_explicit(tmp_path):
    env, _root, _db, _objects, _bin = _setup_env(tmp_path)
    empty = tmp_path / "empty-objects"
    empty.mkdir()
    result = subprocess.run(
        [
            "python",
            str(REPO_ROOT / "scripts" / "restore_objects.py"),
            str(empty),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert "为空" in result.stdout

def test_backup_keep_prunes_only_timestamp_dirs_inside_base(tmp_path):
    env, _root, _db, _objects, _bin = _setup_env(tmp_path)
    base = tmp_path / "backups"
    base.mkdir()
    env["HISPLATFORM_BACKUP_BASE"] = str(base)
    old1 = base / "20260101T000000Z"
    old2 = base / "20251231T000000Z"
    keep_dir = base / "pre-restore-20260101T000000Z"
    unrelated = base / "notes"
    for directory in (old1, old2, keep_dir, unrelated):
        directory.mkdir()
        (directory / "keep.txt").write_text("x", encoding="utf-8")
    target = base / "20260102T000000Z"
    result = _run(
        "backup.sh",
        ["--dest", str(target), "--keep", "1"],
        env,
    )
    assert result.returncode == 0, result.stderr
    assert target.is_dir() and (target / "hsi.db").is_file()
    assert not old1.exists()
    assert not old2.exists()
    assert keep_dir.is_dir()
    assert unrelated.is_dir()

    # 显式 --dest 位于备份基准目录之外时不做 --keep 清理。
    outside_base = tmp_path / "outside"
    outside_base.mkdir()
    outside_old = outside_base / "20250101T000000Z"
    outside_old.mkdir()
    outside_dest = outside_base / "20260103T000000Z"
    result2 = _run(
        "backup.sh",
        ["--dest", str(outside_dest), "--keep", "1"],
        env,
    )
    assert result2.returncode == 0, result2.stderr
    assert outside_old.is_dir()


def test_backup_fails_when_database_references_missing_object(tmp_path):
    env, _root, db, objects, _bin = _setup_env(tmp_path)
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE files (id INTEGER PRIMARY KEY, object_key TEXT)")
        con.execute("INSERT INTO files(object_key) VALUES ('a.bin')")
        con.execute("INSERT INTO files(object_key) VALUES ('missing.bin')")
        con.commit()
    finally:
        con.close()
    backup = tmp_path / "backup-missing"
    result = _run("backup.sh", ["--dest", str(backup)], env)
    assert result.returncode != 0
    assert "对象备份中" in result.stderr or "missing.bin" in result.stderr
    assert not (backup / "manifest.json").exists()

    # 移除缺失引用后备份应成功并生成 manifest。
    con = sqlite3.connect(db)
    try:
        con.execute("DELETE FROM files WHERE object_key = 'missing.bin'")
        con.commit()
    finally:
        con.close()
    ok = _run("backup.sh", ["--dest", str(backup)], env)
    assert ok.returncode == 0, ok.stderr
    assert (backup / "manifest.json").is_file()


def test_restore_refuses_worker_lock_process_pid_and_queued_run(tmp_path):
    import fcntl

    env, root, db, _objects, bin_dir = _setup_env(tmp_path)
    backup = tmp_path / "backup"
    created = _run("backup.sh", ["--dest", str(backup)], env)
    assert created.returncode == 0, created.stderr

    # Queued runs must also block restore (not just starting/running/cancelling).
    con = sqlite3.connect(db)
    try:
        con.execute("INSERT INTO runs(status) VALUES ('queued')")
        con.commit()
    finally:
        con.close()
    queued = _run("restore.sh", [str(backup), "--yes"], env)
    assert queued.returncode != 0
    assert "活动 run" in queued.stderr
    assert "queued" in queued.stderr
    con = sqlite3.connect(db)
    try:
        con.execute("DELETE FROM runs WHERE status = 'queued'")
        con.commit()
    finally:
        con.close()

    # Held worker flock (var/worker.lock) blocks restore even without a pid.
    lock_dir = root / "var"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / "worker.lock"
    with open(lock_file, "w", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            locked = _run("restore.sh", [str(backup), "--yes"], env)
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    assert locked.returncode != 0
    assert "Worker" in locked.stderr or "worker" in locked.stderr
    lock_file.unlink(missing_ok=True)

    # Simulated python -m hsi_platform.worker process via pgrep.
    _write_stub(bin_dir / "pgrep", "printf '424242\\n'\nexit 0\n")
    worker_proc = _run("restore.sh", [str(backup), "--yes"], env)
    assert worker_proc.returncode != 0
    assert "Worker" in worker_proc.stderr or "worker" in worker_proc.stderr
    _write_stub(bin_dir / "pgrep", "exit 1\n")

    # Optional worker pid file pointing at a live process.
    pid_file = root / "var" / "worker.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    pid_result = _run("restore.sh", [str(backup), "--yes"], env)
    assert pid_result.returncode != 0
    assert "Worker" in pid_result.stderr or "worker" in pid_result.stderr
    pid_file.unlink(missing_ok=True)

    # With all stop conditions cleared, restore succeeds again.
    restored = _run("restore.sh", [str(backup), "--yes"], env)
    assert restored.returncode == 0, restored.stderr


def test_restore_object_failure_preserves_objects_and_rolls_back_db(tmp_path):
    env, _root, db, objects, _bin = _setup_env(tmp_path)
    backup = tmp_path / "backup"
    assert _run("backup.sh", ["--dest", str(backup)], env).returncode == 0

    # Craft a backup whose object key conflicts with an existing live file:
    # stage/a.bin is a file, while restoring a.bin/inner.bin requires a dir.
    backup_objects = backup / "objects"
    (backup_objects / "a.bin").unlink()
    (backup_objects / "a.bin").mkdir()
    (backup_objects / "a.bin" / "inner.bin").write_bytes(b"xx")

    index_path = backup / "objects_index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index["objects"] = {
        "a.bin/inner.bin": {"size": 2, "sha256": _sha256_bytes(b"xx")},
        "sub/b.bin": {
            "size": 6,
            "sha256": _sha256_bytes(b"bbbbbb"),
        },
    }
    index["object_count"] = 2
    index["bytes"] = 8
    index_path.write_text(json.dumps(index), encoding="utf-8")

    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"]["count"] = 2
    manifest["objects"]["bytes"] = 8
    manifest["objects"]["index_sha256"] = hashlib.sha256(index_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE marker SET value = 'before-failed-restore'")
        con.commit()
    finally:
        con.close()
    (objects / "a.bin").write_bytes(b"live-aaaa")
    (objects / "sub" / "b.bin").write_bytes(b"bbbbbb")

    result = _run("restore.sh", [str(backup), "--yes"], env)
    assert result.returncode != 0, result.stdout
    assert "回滚" in result.stderr or "对象恢复失败" in result.stderr
    # Database rolls back and live objects remain unchanged.
    assert _query_one(db, "SELECT value FROM marker") == ("before-failed-restore",)
    assert (objects / "a.bin").read_bytes() == b"live-aaaa"
    assert (objects / "sub" / "b.bin").read_bytes() == b"bbbbbb"
    leftovers = sorted((objects.parent).glob(".objects.restore.*"))
    assert leftovers == []
