"""Exercise the operator's synthetic-only probe using the worker's real configuration path."""

import json
import runpy
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from test_azure_responses import SNAPSHOT, URL, answer, offline_azure, serve  # noqa: F401

PROBE = Path(__file__).resolve().parents[1] / "scripts" / "probe_azure_gpt41.py"


def run(args=()):
    assert PROBE.is_file(), "Missing synthetic Azure probe"
    return runpy.run_path(str(PROBE))["main"](args)


def test_probe_verifies_one_synthetic_model_added_field(az, monkeypatch, capsys):
    def receive(request):
        body = json.loads(request.read())
        assert str(request.url) == URL and body["store"] is False and "tools" not in body
        candidates = json.loads(body["input"])["candidates"]
        assert candidates == [
            {"id": "c1", "label": "issued by", "field": "supplier_name", "layout": "same_line"}
        ]
        return httpx.Response(200, json=answer('{"selected":["c1"]}'))

    calls = serve(monkeypatch, receive)
    assert run() == 0 and len(calls) == 1
    out = capsys.readouterr()
    assert not out.err
    assert json.loads(out.out) == {
        "ok": True,
        "status": "augmented",
        "requested_model": "gpt-4.1",
        "model": SNAPSHOT,
        "added_fields": 1,
    }


@pytest.mark.parametrize(
    ("res", "status"),
    [
        (httpx.Response(200, json={"data": [{"id": "gpt-4.1"}]}), "invalid_response"),
        (httpx.Response(200, json=answer('{"selected":[]}')), "abstained"),
        (httpx.Response(200, json=answer('{"selected":["made-up"]}')), "invalid_response"),
        (httpx.Response(200, json=answer('{"selected":["c1"]}', model="gpt-4o")), "unsupported_model"),
        (httpx.Response(403, text="private upstream diagnostic"), "permission_denied"),
    ],
)
def test_probe_fails_without_proof_and_never_dumps_diagnostics(az, monkeypatch, capsys, res, status):
    calls = serve(monkeypatch, lambda _: res)
    assert run() != 0 and len(calls) == 1
    out = capsys.readouterr()
    assert not out.err
    result = json.loads(out.out)
    assert result["ok"] is False and result["status"] == status
    assert set(result) <= {"ok", "status", "requested_model", "model", "added_fields"}
    for private in ("private upstream", "unit-fixture", "http", "Issued by", "quote"):
        assert private not in out.out


def test_probe_never_activates_disabled_worker_or_reads_dotenv(tmp_path):
    (tmp_path / ".env").write_text("LEDGERLENS_LLM_ENABLED=1\n")
    p = subprocess.run(
        [sys.executable, str(PROBE)],
        cwd=tmp_path,
        capture_output=True,
        timeout=10,
        check=False,
        env={"LEDGERLENS_LLM_PROVIDER": "azure-responses", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert p.returncode != 0 and not p.stderr
    assert json.loads(p.stdout) == {"ok": False, "status": "disabled"}


def test_probe_accepts_no_file_key_or_user_text_arguments(az, monkeypatch, capsys):
    assert run(["--key", "no-echo"]) != 0
    monkeypatch.delenv("LEDGERLENS_LLM_PROVIDER")
    monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", "http://127.0.0.1:11434")
    assert run() != 0
    out = capsys.readouterr()
    assert not out.err and "no-echo" not in out.out
    assert [json.loads(line)["ok"] for line in out.out.splitlines()] == [False, False]
