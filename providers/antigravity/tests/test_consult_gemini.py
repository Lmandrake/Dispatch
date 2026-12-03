"""ConsultGemini against a fake `agy`: the guards hold and the ledger row carries what a
comparison needs. Runs in a temp git repo with a temp overlay, so no real ledger is touched."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

TOOL = pathlib.Path(__file__).resolve().parents[1] / "bin" / "consult_gemini.py"
CONSULT = pathlib.Path(__file__).resolve().parents[2] / "chatgpt" / "bin" / "consult.py"

FAKE = """#!/bin/sh
if [ "$2" = "/usage" ]; then
  printf 'Gemini Models\\tFive Hour Limit Remaining\\t97%%\\t2026-12-01T02:07:57Z\\n'
  exit 0
fi
cat > "$FAKE_SEEN"
echo '{"conversation_id":"c1","status":"SUCCESS","response":"looks fine\\\\n","duration_seconds":1.0,"usage":{"total_tokens":123,"thinking_tokens":7},"rc":99}'
"""


def setup(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    agy = tmp_path / "agy"
    agy.write_text(FAKE)
    agy.chmod(0o755)
    ov = tmp_path / "overlay"
    (ov / "antigravity").mkdir(parents=True)
    (ov / "chatgpt").mkdir(parents=True)
    env = dict(os.environ, HOME=str(tmp_path), AGY_BIN=str(agy), DISPATCH_OVERLAY=str(ov),
               FAKE_SEEN=str(tmp_path / "seen.txt"),
               CHATGPT_CONSULT_CONFIG=str(tmp_path / "none.json"))
    return repo, env, ov


def run(repo, env, *args):
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=60)


def enroll(repo, env):
    subprocess.run([sys.executable, str(CONSULT), "--enroll"], cwd=repo, env=env,
                   capture_output=True, text=True, check=True, timeout=60)


def test_an_unenrolled_repo_is_refused_and_nothing_is_sent(tmp_path):
    repo, env, _ = setup(tmp_path)
    r = run(repo, env, "hello")
    assert r.returncode == 2 and "not enrolled" in r.stderr
    assert not (tmp_path / "seen.txt").exists()


def test_a_secret_in_an_attachment_is_refused_and_nothing_is_sent(tmp_path):
    repo, env, _ = setup(tmp_path)
    enroll(repo, env)
    f = repo / "k.txt"
    f.write_text("token sk-ant-" + "a1B2c3D4e5F6g7H8i9J0" * 2 + "\n")
    r = run(repo, env, "review", "--attach", str(f))
    assert r.returncode == 2 and "secret" in r.stderr
    assert not (tmp_path / "seen.txt").exists()


def test_a_consult_ledgers_usage_quota_and_packet_hash_and_keeps_our_rc(tmp_path):
    repo, env, ov = setup(tmp_path)
    enroll(repo, env)
    f = repo / "a.py"
    f.write_text("x = 1\n")
    r = run(repo, env, "review this", "--attach", str(f), "--kind", "code_review")
    assert r.returncode == 0, r.stderr
    assert "looks fine" in r.stdout
    seen = (tmp_path / "seen.txt").read_text()
    assert "review this" in seen and "x = 1" in seen        # the packet went on stdin
    rows = [json.loads(l) for l in (ov / "antigravity" / "ledger" / "consults.jsonl").read_text().splitlines()]
    row = rows[-1]
    assert row["sent"] and row["usage"]["total_tokens"] == 123
    assert row["quota_after"]["gemini_models_five_hour"]["pct"] == 97.0
    assert len(row["packet_sha256"]) == 64
    quota = (ov / "antigravity" / "ledger" / "quota.jsonl").read_text().splitlines()
    assert len(quota) == 2                                   # before and after


def test_the_same_packet_is_not_sent_twice(tmp_path):
    repo, env, _ = setup(tmp_path)
    enroll(repo, env)
    assert run(repo, env, "same").returncode == 0
    (tmp_path / "seen.txt").unlink()
    r = run(repo, env, "same")
    assert r.returncode == 0 and "not re-sending" in r.stderr
    assert not (tmp_path / "seen.txt").exists()


def test_a_finding_is_refused_as_confirmed_without_verification(tmp_path):
    repo, env, ov = setup(tmp_path)
    enroll(repo, env)
    run(repo, env, "q")
    cid = json.loads((ov / "antigravity" / "ledger" / "consults.jsonl").read_text().splitlines()[-1])["consult_id"]
    r = run(repo, env, "--record-finding", cid, "--correctness", "confirmed")
    assert r.returncode == 2 and "not verification" in r.stderr
