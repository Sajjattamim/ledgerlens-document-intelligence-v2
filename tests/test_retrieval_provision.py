"""Provisioning tests use the CLI or local byte streams, never the public hub."""

import hashlib
import io
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fetch_search_model.py"


def test_verify_only_reports_missing_assets_without_creating_directory(tmp_path):
    dest = tmp_path / "not-installed"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--model-dir", str(dest), "--verify-only"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "tokenizer.json" in result.stderr
    assert not dest.exists()


@pytest.fixture
def fetcher(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parents[1] / "backend"))
    spec = spec_from_file_location("fetch_search_model", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = b"verified test bytes"
    files = {"onnx/model_quantized.onnx": (len(payload), hashlib.sha256(payload).hexdigest())}
    monkeypatch.setattr(module, "MODEL_FILES", files)
    return module, payload


def test_fetches_pinned_assets_and_reuses_verified_bytes_offline(tmp_path, fetcher):
    module, payload = fetcher
    urls = []

    def open_asset(url, *, timeout):
        urls.append(url)
        return io.BytesIO(payload)

    module.provision(tmp_path, opener=open_asset)
    (name,) = module.MODEL_FILES
    assert (tmp_path / name).read_bytes() == payload
    assert urls == [f"https://huggingface.co/{module.MODEL_REPO}/resolve/{module.MODEL_REVISION}/{name}"]
    module.provision(tmp_path, opener=lambda *a, **kw: pytest.fail("unexpected network"))


@pytest.mark.parametrize(
    "bad",
    [b"wrong", b"x" * len(b"verified test bytes"), b"x" * 1000],
    ids=["truncated", "wrong-sha256", "oversize"],
)
def test_rejects_bad_download_without_publishing_it(tmp_path, fetcher, bad):
    module, _ = fetcher
    (name,) = module.MODEL_FILES
    path = tmp_path / name
    path.parent.mkdir()
    path.write_bytes(b"old")
    with pytest.raises(module.SearchUnavailable):
        module.provision(tmp_path, opener=lambda *a, **kw: io.BytesIO(bad))
    assert path.read_bytes() == b"old"
    assert list(path.parent.iterdir()) == [path]


def test_verify_only_detects_same_size_tampering_and_provision_repairs_it(tmp_path, fetcher):
    module, payload = fetcher
    (name,) = module.MODEL_FILES
    path = tmp_path / name
    path.parent.mkdir()
    path.write_bytes(b"!" * len(payload))

    def no_network(*args, **kwargs):
        pytest.fail("verification must not download")

    with pytest.raises(module.SearchUnavailable, match="SHA-256"):
        module.provision(tmp_path, verify_only=True, opener=no_network)
    module.provision(tmp_path, opener=lambda *a, **kw: io.BytesIO(payload))
    module.provision(tmp_path, verify_only=True, opener=no_network)
    assert path.read_bytes() == payload
