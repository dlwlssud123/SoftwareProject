import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent


def docker_config(tmp_path):
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Docker Compose CLI is not installed")
    env = {
        **os.environ,
        "API_IMAGE": "fixture:image",
        "POSTGRES_PASSWORD": "fixture-password",
        "DATABASE_URL": "postgresql+psycopg://fixture:fixture@db/fixture",
        "KAKAO_APP_ID": "1",
        "VALUEFLOW_RETRY_ROOT": str(tmp_path),
        "VALUEFLOW_RETRY_UID": "1000",
        "VALUEFLOW_RETRY_GID": "1000",
        "DATA_RETRY_ENABLED": "true",
        "DATA_GO_KR_SERVICE_KEY": "fixture-data-key",
        "FOODSAFETY_API_KEY": "fixture-food-key",
        "NVIDIA_API_KEY": "fixture-ai-key",
    }
    result = subprocess.run(
        [
            docker,
            "compose",
            "--file",
            str(DEPLOY / "compose.yaml"),
            "--file",
            str(DEPLOY / "retry.compose.yaml"),
            "--profile",
            "data-retry",
            "config",
            "--format",
            "json",
        ],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if (
        "compose" in result.stderr.lower()
        and "not a docker command" in result.stderr.lower()
    ):
        pytest.skip("Docker Compose CLI unavailable")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_retry_consumer_is_private_and_collection_keys_stay_out_of_api(tmp_path):
    services = docker_config(tmp_path)["services"]
    api = services["api"]
    worker = services["retry-worker"]
    assert api["environment"]["DATA_RETRY_ENABLED"] == "true"
    assert (
        "FOODSAFETY_API_KEY" not in api["environment"]
        and "DATA_GO_KR_SERVICE_KEY" not in api["environment"]
    )
    assert worker["environment"]["FOODSAFETY_API_KEY"] == "fixture-food-key"
    assert worker["environment"]["DATA_GO_KR_SERVICE_KEY"] == "fixture-data-key"
    assert "NVIDIA_API_KEY" not in worker["environment"]
    assert not worker.get("ports") and worker["read_only"]
    assert worker["user"] == "1000:1000"
    assert worker["command"] == ["python", "-m", "app.jobs.retry_worker"]
    assert int(worker["mem_limit"]) == 1536 * 1024 * 1024
    assert {v["target"] for v in worker["volumes"]} == {
        "/opt/valueflow/data",
        "/opt/valueflow/state",
    }
    assert "docker.sock" not in json.dumps(worker)


def test_retry_launcher_takes_shared_lock_and_requires_config(tmp_path):
    bash = shutil.which("bash")
    flock = shutil.which("flock")
    if not bash or not flock or os.name != "posix":
        pytest.skip("Requires native Linux bash/flock")
    root = tmp_path / "server"
    root.mkdir()
    for name in ("compose.yaml", "retry.compose.yaml"):
        shutil.copy(DEPLOY / name, root / name)
    (root / ".env").write_text("DATA_RETRY_ENABLED=true\n", encoding="utf-8")
    binary = tmp_path / "bin"
    binary.mkdir()
    log = tmp_path / "docker.log"
    fake = binary / "docker"
    fake.write_text(
        '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$CALLS"\n', encoding="utf-8"
    )
    fake.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(binary) + os.pathsep + os.environ["PATH"],
        "CALLS": str(log),
    }
    result = subprocess.run(
        [bash, str(DEPLOY / "retry-worker.sh"), str(root), "start"],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    calls = log.read_text()
    assert "--check-config" in calls and "--force-recreate retry-worker" in calls
    assert "--profile data-retry" in calls and "--env-file" in calls
    assert "--privileged" not in calls and "docker.sock" not in calls
    import fcntl

    with (root / ".state/deploy.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = log.read_text()
        blocked = subprocess.run(
            [bash, str(DEPLOY / "retry-worker.sh"), str(root), "start"],
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        assert blocked.returncode == 3 and log.read_text() == before
