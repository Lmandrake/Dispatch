"""The openrouter readiness probe, run as a subprocess so HOME and env are the real ones."""

from __future__ import annotations

import io
import json
import pathlib
import subprocess
import sys
import urllib.error

import pytest

PROBE = pathlib.Path(__file__).resolve().parent.parent / "bin" / "probe.py"
PLANTED = "sk-or-v1-PLANTED-openrouter"


def run(home, *args, env_extra=None):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, str(PROBE), "--json", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout, json.loads(proc.stdout)


@pytest.fixture
def home(tmp_path):
    return tmp_path


def test_missing_key_is_not_ready_for_a_human(home):
    _, doc = run(home, "--offline")
    assert doc["contract"] == "dispatch-probe/1"
    assert doc["destination"] == "openrouter"
    assert doc["ready"] is False
    assert doc["fixable_by"] == "human"
    assert doc["facts"]["exposure_note"] == "external: OpenRouter free models, public data only"


def test_offline_is_ready_null_and_makes_no_network_call(home, monkeypatch):
    # Run the probe in-process so the monkeypatch is in effect: any call fails loudly.
    import importlib.util

    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    def forbidden(*args, **kwargs):
        raise AssertionError("--offline must not touch the network")

    spec = importlib.util.spec_from_file_location("probe", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.urllib.request, "urlopen", forbidden)
    ready, _, _, _, facts = module.assess(offline=True)
    assert ready is None
    assert facts["http_status"] is None


def _load_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("probe", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_planted_key_never_reaches_stdout(home):
    cfg = home / ".config" / "openrouter"
    cfg.mkdir(parents=True)
    (cfg / "api-key").write_text(f"{PLANTED}\n")
    out, doc = run(home, "--offline")
    assert doc["facts"]["key_source"] == str(cfg / "api-key")
    assert PLANTED not in out


def test_200_with_remaining_zero_is_not_ready(home, monkeypatch):
    module = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    body = json.dumps({
        "data": {
            "is_free_tier": True,
            "free_model_daily_requests": {"limit": 50, "remaining": 0},
        }
    }).encode()

    class FakeResponse:
        status = 200

        def read(self):
            return body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: FakeResponse())
    ready, why, remedy, fixable_by, facts = module.assess(offline=False)
    assert ready is False
    assert facts["free_model_daily_requests_remaining"] == 0
    assert "resets" in remedy


def test_200_is_ready(home, monkeypatch):
    module = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    body = json.dumps({
        "data": {
            "is_free_tier": True,
            "free_model_daily_requests": {"limit": 50, "remaining": 50},
        }
    }).encode()

    class FakeResponse:
        status = 200

        def read(self):
            return body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: FakeResponse())
    ready, why, remedy, fixable_by, facts = module.assess(offline=False)
    assert ready is True
    assert facts["free_model_daily_requests_remaining"] == 50
    assert PLANTED not in json.dumps({"why": why, "remedy": remedy, "facts": facts})


def test_401_from_endpoint_is_not_ready_for_a_human(home, monkeypatch):
    module = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    def rejected(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(module.urllib.request, "urlopen", rejected)
    ready, why, remedy, fixable_by, facts = module.assess(offline=False)
    assert ready is False
    assert fixable_by == "human"
    assert facts["http_status"] == 401
    assert PLANTED not in json.dumps({"why": why, "remedy": remedy, "facts": facts})


def test_402_negative_balance_is_not_ready_for_a_human(home, monkeypatch):
    module = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    def rejected(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 402, "Payment Required", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(module.urllib.request, "urlopen", rejected)
    ready, why, remedy, fixable_by, facts = module.assess(offline=False)
    assert ready is False
    assert fixable_by == "human"
    assert facts["http_status"] == 402


def test_network_error_is_unknown(home, monkeypatch):
    module = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", PLANTED)

    def broken(*args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(module.urllib.request, "urlopen", broken)
    ready, why, remedy, fixable_by, facts = module.assess(offline=False)
    assert ready is None
    assert facts["http_status"] is None
