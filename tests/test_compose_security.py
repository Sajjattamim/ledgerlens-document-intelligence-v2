"""Compose boundaries, using only generated files and offline configuration."""

import ipaddress
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import UnixStreamServer
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[1]
PASSWORD_FILES = {
    "postgres_password",
    "postgres_api.conf",
    "postgres_worker.conf",
    "postgres_migrator_password",
}


def bootstrap(home):
    return subprocess.run(
        [sys.executable, ROOT / "scripts/bootstrap.py", "--data-dir", home], check=False, capture_output=True
    )


def test_bootstrap_retains_legacy_secret_and_adds_distinct_role_secrets(tmp_path):
    private = tmp_path / "secrets"
    private.mkdir(mode=0o700)
    legacy = os.urandom(32).hex().encode()
    (private / "postgres_password").write_bytes(legacy)
    first = bootstrap(tmp_path)
    assert first.returncode == 0
    assert {p.name for p in private.iterdir()} == PASSWORD_FILES
    files = {p: p.read_bytes() for p in private.iterdir()}
    assert files[private / "postgres_password"] == legacy
    passwords = {value.split(b"password=", 1)[-1].strip() for value in files.values()}
    assert len(passwords) == len(files)
    assert stat.S_IMODE(private.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o444 for p in files if p.name != "postgres_password")
    second = bootstrap(tmp_path)
    assert second.returncode == 0 and all(p.read_bytes() == value for p, value in files.items())
    output = first.stdout + first.stderr + second.stdout + second.stderr
    assert not any(secret in output for secret in passwords)


@pytest.mark.parametrize("kind", ["empty", "symlink"])
def test_bootstrap_refuses_invalid_existing_role_file(tmp_path, kind):
    private = tmp_path / "secrets"
    private.mkdir(mode=0o700)
    invalid = private / "postgres_api.conf"
    target = tmp_path / "unrelated"
    if kind == "empty":
        invalid.touch()
    else:
        target.write_text("synthetic sentinel")
        invalid.symlink_to(target)
    assert bootstrap(tmp_path).returncode != 0
    if kind == "symlink":
        assert target.read_text() == "synthetic sentinel"


@pytest.fixture(params=[False, True], ids=["loopback", "public"])
def model(request, tmp_path):
    exe = os.getenv("COMPOSE_TEST_CLI") or shutil.which("docker-compose")
    if exe:
        cli = [exe]
    elif docker := shutil.which("docker"):
        cli = [docker, "compose"]
    else:
        pytest.skip("Set COMPOSE_TEST_CLI to a Compose v2 executable for offline render checks")
    args = [*cli, "--env-file", os.devnull, "-f", str(ROOT / "compose.yaml")]
    if request.param:
        args += ["-f", str(ROOT / "deploy/public.compose.yaml")]
    # No daemon, user Docker config, checkout .env, or real secret file is needed.
    result = subprocess.run(
        [*args, "config", "--format", "json"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        env={"HOME": str(tmp_path), "PATH": os.defpath, "LEDGERLENS_HOST": "review.example.test"},
    )
    config = json.loads(result.stdout)
    edge = config["services"]["gateway"]["ports"]
    origin = config["services"]["api"]["environment"]["LEDGERLENS_ORIGIN"]
    if request.param:
        assert {(port["published"], port["protocol"]) for port in edge} == {
            ("80", "tcp"),
            ("443", "tcp"),
            ("443", "udp"),
        }
        assert origin == "https://review.example.test"
    else:
        assert [(port["host_ip"], port["published"]) for port in edge] == [("127.0.0.1", "8080")]
        assert origin == "http://127.0.0.1:8080"
    return config


def test_runtimes_get_only_their_own_login_after_schema_setup(model):
    s = model["services"]

    def secrets(service):
        return {v["source"] for v in service["secrets"]}

    for name in ("api", "worker"):
        env = s[name]["environment"]
        role, secret = f"ledgerlens_{name}", f"postgres_{name}.conf"
        assert secrets(s[name]) == {secret}
        assert env["PGSERVICEFILE"] == f"/run/secrets/{secret}" and env["PGSERVICE"] == role
        assert not {"LEDGERLENS_DB_PASSWORD_FILE", "PGPASSWORD", "POSTGRES_PASSWORD"}.intersection(env)
        assert env["LEDGERLENS_COMPOSE_ROLE"] == role
        assert env["DATABASE_URL"] == f"postgresql+psycopg://{role}@db/ledgerlens"
        assert s[name]["depends_on"]["schema-init"]["condition"] == "service_completed_successfully"
    assert secrets(s["db"]) == {"postgres_password"}
    assert secrets(s["db-provision"]) == PASSWORD_FILES
    assert secrets(s["schema-init"]) == {"postgres_migrator_password"}
    assert s["schema-init"]["depends_on"]["db-provision"]["condition"] == "service_completed_successfully"
    assert s["db-provision"]["depends_on"]["db"]["condition"] == "service_healthy"
    # initdb briefly serves only a local Unix socket; don't release the TCP provisioner then.
    assert s["db"]["healthcheck"]["test"] == [
        "CMD",
        "pg_isready",
        "-h",
        "127.0.0.1",
        "-U",
        "ledgerlens",
        "-d",
        "ledgerlens",
    ]
    for job in ("db-provision", "schema-init"):
        assert s[job]["restart"] == "no" and set(s[job]["networks"]) == {"dbnet"}
        assert all(
            v["type"] == "bind" and v["read_only"] and Path(v["source"]) == ROOT / "deploy/compose-db.py"
            for v in s[job]["volumes"]
        )
    assert not any(s[name].get("secrets") for name in ("web", "gateway"))


def test_only_caddy_can_supply_client_address_and_scheme(model, monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.types import ASGIApp
    from uvicorn import Config

    services = model["services"]
    api, gateway = services["api"], services["gateway"]
    (net,) = api["networks"].keys() & gateway["networks"].keys()
    assert model["networks"][net]["internal"]
    trusted = api["environment"].get("FORWARDED_ALLOW_IPS")
    assert trusted and trusted == (gateway["networks"][net] or {}).get("ipv4_address")
    addr = ipaddress.IPv4Address(trusted)  # no wildcard, subnet or second peer
    (pool,) = model["networks"][net]["ipam"]["config"]
    assert addr.is_private and addr in ipaddress.IPv4Network(pool["subnet"])
    dynamic = ipaddress.IPv4Network(pool["ip_range"])
    assert addr not in dynamic and all(not s.get("ports") for n, s in services.items() if n != "gateway")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", trusted)

    async def endpoint(scope, receive, send):
        req = Request(scope)
        assert req.client is not None
        await JSONResponse([req.client.host, req.url.scheme])(scope, receive, send)

    cfg = Config(endpoint, log_config=None, interface="asgi3", ws="none")
    cfg.load()
    forwarded = {"X-Forwarded-For": "198.51.100.8", "X-Forwarded-Proto": "https"}
    sibling = str(next(dynamic.hosts()))
    for peer, expected in [
        (trusted, ["198.51.100.8", "https"]),
        (sibling, [sibling, "http"]),
        ("127.0.0.1", ["127.0.0.1", "http"]),
    ]:
        with closing(TestClient(cast(ASGIApp, cfg.loaded_app), client=(peer, 4321))) as client:
            assert client.get("/", headers=forwarded).json() == expected


def test_caddy_replaces_incoming_forwarded_headers_on_api_and_forward_auth():
    """Exercise the shipped handlers; replace only listeners/destinations with private test sockets."""
    import httpx

    caddy = os.getenv("CADDY_TEST_CLI") or shutil.which("caddy")
    if not caddy:
        pytest.skip("Set CADDY_TEST_CLI to a Caddy v2 executable for the private proxy test")

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            # A non-2xx forward_auth response must be passed back rather than continuing to web.
            self.send_response(403 if self.path == "/api/v1/auth/gateway" else 200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    [self.headers.get_all("X-Forwarded-" + k) for k in ("For", "Proto", "Host")]
                ).encode()
            )

        def log_message(self, format, *args):
            pass

    with tempfile.TemporaryDirectory(prefix="ll-edge-") as tmp:
        home = Path(tmp)
        env = {"HOME": tmp, "PATH": os.defpath, "LEDGERLENS_SITE": ":8080"}
        adapted = subprocess.check_output([caddy, "adapt", "--config", ROOT / "deploy/Caddyfile"], env=env)
        config = json.loads(adapted)
        (server,) = config["apps"]["http"]["servers"].values()
        assert "trusted_proxies" not in server
        # Caddy derives X-Forwarded-* from an IP peer (a Unix client has no IP).
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        ready, backend = home / "ready", home / "up"
        server["listen"] = [f"127.0.0.1:{port}", f"unix/{ready}"]
        server["automatic_https"] = {"disable": True}
        config["admin"] = {"disabled": True}
        # Change endpoint addresses only, not headers, routing, or forward_auth behavior.
        config_file = home / "caddy.json"
        content = json.dumps(config)
        for upstream in ("api:8200", "web:3000"):
            content = content.replace(json.dumps(upstream), json.dumps(f"unix/{backend}"))
        config_file.write_text(content)
        with UnixStreamServer(str(backend), Upstream) as upstream_server:
            proc = subprocess.Popen(
                [caddy, "run", "--config", config_file],
                env=env,
                cwd=home,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            thread = threading.Thread(target=upstream_server.serve_forever)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert ready.exists() and proc.poll() is None
                with httpx.Client(
                    trust_env=False, base_url=f"http://127.0.0.1:{port}", headers={"Host": "edge.test"}
                ) as client:
                    for path, status in [("/api/probe", 200), ("/dashboard", 403)]:
                        clean = client.get(path)
                        incoming = client.get(
                            path,
                            headers={
                                "X-Forwarded-For": "198.51.100.7, 192.0.2.9",
                                "X-Forwarded-Proto": "https",
                                "X-Forwarded-Host": "incorrect.test",
                            },
                        )
                        assert clean.status_code == incoming.status_code == status
                        assert incoming.json() == clean.json()
                        assert clean.json() == [["127.0.0.1"], ["http"], ["edge.test"]]
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                upstream_server.shutdown()
                thread.join()
