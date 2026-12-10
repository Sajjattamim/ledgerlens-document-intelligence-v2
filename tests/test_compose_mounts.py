"""Check the effective Compose service mounts, including the inherited worker mount."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("public", [False, True], ids=["loopback", "https"])
def test_each_service_has_one_bounded_tmpfs(public):
    binary = os.environ.get("LEDGERLENS_TEST_COMPOSE_BIN") or shutil.which("docker-compose")
    if binary:
        command = [binary]
    elif shutil.which("docker"):
        command = ["docker", "compose"]
    else:
        pytest.skip("A Compose v2 CLI is required to check the rendered configuration")
    command += ["-f", "compose.yaml"]
    if public:
        command += ["-f", "deploy/public.compose.yaml"]
    result = subprocess.run(
        command + ["config", "--format", "json"],
        cwd=ROOT,
        env={**os.environ, "LEDGERLENS_HOST": "ledger.test"},
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    services = json.loads(result.stdout)["services"]
    for service, size in (("api", "256m"), ("worker", "256m"), ("web", "64m")):
        mounts = services[service]["tmpfs"]
        assert len(mounts) == 1, service
        target, options = mounts[0].split(":", 1)
        assert target == "/tmp"
        assert set(options.split(",")) == {"rw", "nosuid", "nodev", "noexec", "size=" + size}
