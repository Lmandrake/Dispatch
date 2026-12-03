"""Unit tests for Antigravity Augur-first quota reading (`agy_lib`, `probe.py`, `consult_gemini.py`).

Covers: fresh `snapshot.json` hit (zero `agy` subprocess spawn), fresh `latest_quota.json` hit
(zero spawn, preferred over `snapshot.json`), stale Augur fallback (> 900 s), missing/malformed
Augur fallback, and `--fresh` bypass.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
from unittest.mock import patch

BIN_DIR = pathlib.Path(__file__).resolve().parent.parent / "bin"
PROBE = BIN_DIR / "probe.py"
CONSULT = BIN_DIR / "consult_gemini.py"
sys.path.insert(0, str(BIN_DIR))
import agy_lib  # noqa: E402

USAGE_CLI = (
    "Gemini Models\tWeekly Limit Remaining\t88%\t2026-12-08T00:00:00Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t55%\t2026-12-02T12:00:00Z\n"
)


def make_marker_agy(tmp_path: pathlib.Path, body: str = USAGE_CLI, rc: int = 0):
    marker = tmp_path / "agy_spawned"
    agy = tmp_path / "agy"
    agy.write_text(f"#!/bin/sh\ntouch {marker}\ncat <<'X'\n{body}X\nexit {rc}\n")
    agy.chmod(0o755)
    return agy, marker


def write_snapshot(path: pathlib.Path, *, written_at: float, measured_at: float | None = None,
                   rows: list[dict] | None = None, use_ts: bool = False, extra: dict | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    m_at = written_at if measured_at is None else measured_at
    if rows is None:
        rows = [
            {"pool": "Gemini Models", "window": "Weekly", "left_pct": 70.0,
             "resets_at": 1796709837.0, "measured_at": m_at},
            {"pool": "Gemini Models", "window": "Five Hour", "left_pct": 95.0,
             "resets_at": 1796239743.0, "measured_at": m_at},
            {"pool": "Claude and GPT models", "window": "Weekly", "left_pct": 100.0,
             "resets_at": 1796709837.0, "measured_at": m_at},
        ]
    doc = {
        "schema": "augur.snapshot",
        "version": "1.17",
        ("ts" if use_ts else "written_at"): written_at,
        "fleet": {
            "antigravity": {
                "observed_at": written_at,
                "rows": rows,
            }
        },
    }
    if extra:
        doc.update(extra)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def write_latest_quota(path: pathlib.Path, *, mtime: float | None = None,
                       gemini_5h: float = 0.84, gemini_weekly: float = 0.62):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "quota": {
            "gemini-5h": {"remaining_fraction": gemini_5h, "reset_time": "2026-12-02T15:00:00Z"},
            "gemini-weekly": {"remaining_fraction": gemini_weekly, "reset_in_seconds": 3600},
            "claude-gpt-weekly": {"remaining_fraction": 1.0, "reset_time": "2026-12-09T00:00:00Z"},
        }
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def run_probe(tmp_path: pathlib.Path, agy: pathlib.Path, *args, extra_env: dict | None = None):
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "AGY_BIN": str(agy)}
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run([sys.executable, str(PROBE), "--json", *args], env=env,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_probe_fresh_augur_snapshot_hit_does_not_spawn_agy(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=time.time() - 30)

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "augur_snapshot"
    assert doc["facts"]["usage_rows"] == 3
    assert doc["facts"]["gemini_models_weekly_pct"] == 70.0
    assert doc["facts"]["gemini_models_five_hour_pct"] == 95.0
    assert doc["facts"]["gemini_models_five_hour_reset"].endswith("Z")
    assert not marker.exists(), "fresh Augur snapshot must not spawn `agy -p /usage`"


def test_probe_fresh_augur_live_dir_env_and_ts_field(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    live_dir = tmp_path / "custom_live"
    write_snapshot(live_dir / "snapshot.json", written_at=time.time() - 10, use_ts=True)

    doc = run_probe(tmp_path, agy, extra_env={"AUGUR_LIVE_DIR": str(live_dir)})
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "augur_snapshot"
    assert not marker.exists()


def test_probe_fresh_latest_quota_hit_does_not_spawn_agy_and_beats_snapshot(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=time.time() - 60)
    tap = tmp_path / ".cache" / "augur" / "agy-status" / "latest_quota.json"
    write_latest_quota(tap, gemini_5h=0.84, gemini_weekly=0.62)

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "augur_statusline"
    assert doc["facts"]["gemini_models_five_hour_pct"] == 84.0
    assert doc["facts"]["gemini_models_weekly_pct"] == 62.0
    assert doc["facts"]["gemini_models_five_hour_reset"] == "2026-12-02T15:00:00Z"
    assert doc["facts"]["gemini_models_weekly_reset"].endswith("Z")
    assert not marker.exists(), "fresh latest_quota.json must not spawn `agy -p /usage`"


def test_probe_exhausted_augur_quota_is_not_ready_without_spawning(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=time.time() - 15, rows=[
        {"pool": "Gemini Models", "window": "Five Hour", "left_pct": 0.0,
         "resets_at": 1796239743.0, "measured_at": time.time() - 15},
    ])

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is False
    assert "reset" in doc["remedy"]
    assert doc["facts"]["quota_source"] == "augur_snapshot"
    assert not marker.exists()


def test_probe_stale_augur_falls_back_to_agy_cli(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    stale_t = time.time() - 1200
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=stale_t)
    tap = tmp_path / ".cache" / "augur" / "agy-status" / "latest_quota.json"
    write_latest_quota(tap, mtime=stale_t)

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "agy_cli"
    assert doc["facts"]["gemini_models_five_hour_pct"] == 55.0
    assert marker.exists(), "stale Augur data must fall back to `agy -p /usage`"


def test_probe_stale_row_measured_at_falls_back_to_agy_cli(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    now = time.time()
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=now - 5, measured_at=now - 1200)

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "agy_cli"
    assert marker.exists()


def test_probe_missing_or_malformed_augur_falls_back_to_agy_cli(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text("{not valid json", encoding="utf-8")

    doc = run_probe(tmp_path, agy)
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "agy_cli"
    assert doc["facts"]["gemini_models_weekly_pct"] == 88.0
    assert marker.exists()


def test_probe_fresh_flag_bypasses_augur_cache(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=time.time() - 5)

    doc = run_probe(tmp_path, agy, "--fresh")
    assert doc["ready"] is True
    assert doc["facts"]["quota_source"] == "agy_cli"
    assert doc["facts"]["gemini_models_five_hour_pct"] == 55.0
    assert marker.exists()


def test_agy_lib_read_quota_augur_hit_and_fallbacks(tmp_path, monkeypatch):
    live_dir = tmp_path / "live"
    status_dir = tmp_path / "status"
    monkeypatch.setenv("AUGUR_LIVE_DIR", str(live_dir))
    monkeypatch.setenv("AUGUR_AGY_STATUS_DIR", str(status_dir))

    # 1. Fresh snapshot hit -> subprocess.run never called
    write_snapshot(live_dir / "snapshot.json", written_at=time.time() - 20)
    with patch.object(agy_lib.subprocess, "run", side_effect=AssertionError("must not spawn")):
        q = agy_lib.read_quota()
    assert q is not None
    assert q["gemini_models_weekly"]["pct"] == 70.0
    assert q["gemini_models_five_hour"]["pct"] == 95.0

    # 2. Fresh latest_quota.json hit -> preferred over snapshot, zero spawn
    write_latest_quota(status_dir / "latest_quota.json", gemini_5h=0.77, gemini_weekly=0.51)
    with patch.object(agy_lib.subprocess, "run", side_effect=AssertionError("must not spawn")):
        q2 = agy_lib.read_quota()
    assert q2 is not None
    assert q2["gemini_models_five_hour"]["pct"] == 77.0
    assert q2["gemini_models_weekly"]["pct"] == 51.0

    # 3. Stale caches -> falls back to subprocess.run
    old = time.time() - 1500
    write_snapshot(live_dir / "snapshot.json", written_at=old)
    write_latest_quota(status_dir / "latest_quota.json", mtime=old)
    agy, marker = make_marker_agy(tmp_path)
    monkeypatch.setenv("AGY_BIN", str(agy))
    q3 = agy_lib.read_quota()
    assert q3 is not None
    assert q3["gemini_models_five_hour"]["pct"] == 55.0
    assert marker.exists()


def test_consult_gemini_quota_uses_augur_without_spawning_agy(tmp_path):
    agy, marker = make_marker_agy(tmp_path)
    ov = tmp_path / "overlay"
    (ov / "antigravity").mkdir(parents=True)
    snap = tmp_path / "ClaudeWork" / "augur" / "live" / "snapshot.json"
    write_snapshot(snap, written_at=time.time() - 15)
    env = {
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin",
        "AGY_BIN": str(agy),
        "DISPATCH_OVERLAY": str(ov),
    }
    proc = subprocess.run([sys.executable, str(CONSULT), "--quota"], env=env,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert "gemini_models_five_hour" in proc.stdout
    assert "95.0% left" in proc.stdout
    assert not marker.exists()

    # --fresh forces spawning `agy -p /usage`
    proc_fresh = subprocess.run([sys.executable, str(CONSULT), "--quota", "--fresh"], env=env,
                                capture_output=True, text=True, timeout=30)
    assert proc_fresh.returncode == 0, proc_fresh.stderr
    assert "55.0% left" in proc_fresh.stdout
    assert marker.exists()
