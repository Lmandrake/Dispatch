"""The antigravity probe, run as a subprocess against a fake `agy` (AGY_BIN)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

PROBE = pathlib.Path(__file__).resolve().parent.parent / "bin" / "probe.py"

USAGE_OK = (
    "Gemini Models\tWeekly Limit Remaining\t100%\t2026-12-07T21:07:57Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t42%\t2026-12-01T02:07:57Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t100%\t2026-12-07T21:11:03Z\n"
)


def fake_agy(tmp_path, body, rc=0, sleep=0):
    p = tmp_path / "agy"
    p.write_text(f"#!/bin/sh\nsleep {sleep}\ncat <<'X'\n{body}X\nexit {rc}\n")
    p.chmod(0o755)
    return p


def run(tmp_path, agy, *args):
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "AGY_BIN": str(agy)}
    proc = subprocess.run([sys.executable, str(PROBE), "--json", *args], env=env,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["contract"] == "dispatch-probe/1" and doc["destination"] == "antigravity"
    return doc


def test_missing_cli_is_not_ready(tmp_path):
    doc = run(tmp_path, tmp_path / "nope")
    assert doc["ready"] is False and doc["fixable_by"] == "agent"


def test_offline_is_unknown_and_never_runs_agy(tmp_path):
    marker = tmp_path / "ran"
    p = tmp_path / "agy"
    p.write_text(f"#!/bin/sh\ntouch {marker}\n")
    p.chmod(0o755)
    doc = run(tmp_path, p, "--offline")
    assert doc["ready"] is None and not marker.exists()


def test_quota_left_is_ready_and_reports_each_window(tmp_path):
    doc = run(tmp_path, fake_agy(tmp_path, USAGE_OK))
    assert doc["ready"] is True
    assert doc["facts"]["gemini_models_five_hour_pct"] == 42.0
    assert doc["facts"]["usage_rows"] == 3


def test_exhausted_gemini_window_is_not_ready(tmp_path):
    doc = run(tmp_path, fake_agy(tmp_path, USAGE_OK.replace("42%", "0%")))
    assert doc["ready"] is False and "reset" in doc["remedy"]


def test_unparseable_output_is_unknown_not_zero(tmp_path):
    doc = run(tmp_path, fake_agy(tmp_path, "something new\n"))
    assert doc["ready"] is None and doc["facts"]["usage_rows"] == 0


def test_signed_out_is_not_ready_for_a_human(tmp_path):
    doc = run(tmp_path, fake_agy(tmp_path, "Please sign in to continue\n", rc=1))
    assert doc["ready"] is False and doc["fixable_by"] == "human"


def test_a_hung_cli_is_unknown(tmp_path):
    doc = run(tmp_path, fake_agy(tmp_path, USAGE_OK, sleep=20))
    assert doc["ready"] is None
