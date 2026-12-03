#!/usr/bin/python3
"""Router readiness probe for the `antigravity` destination (contract dispatch-probe/1).

Runs `agy -p /usage` once (a slash command, not a model turn) and reads its quota table:
one tab-separated row per (model family, window) with percent remaining and reset time.
Prints one JSON object and exits 0. Stdlib only, Python 3.9. Never prints a token.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import agy_lib  # noqa: E402  (one quota parser, shared with consult_gemini)

CONTRACT = "dispatch-probe/1"
DESTINATION = "antigravity"
TIMEOUT_S = 8
EXPOSURE_NOTE = "external: Google Antigravity (consumer terms, unread), public data only"


def find_agy():
    env = os.environ.get("AGY_BIN", "").strip()
    if env:
        return pathlib.Path(env)
    return pathlib.Path.home() / ".local" / "bin" / "agy"


parse_usage = agy_lib.parse_usage


def run_usage(agy):
    """Returns (returncode or None, stdout). None = did not finish or could not start."""
    try:
        proc = subprocess.run([str(agy), "-p", "/usage"], input="",  # a closed pipe: signed out, agy refuses instead of starting OAuth (DEVNULL waits 60 s on a login)
                           env=dict(os.environ, AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1"),
                              capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None, ""
    except OSError:
        return None, ""
    return proc.returncode, proc.stdout


def _assess_rows(rows, facts):
    facts["usage_rows"] = len(rows)
    for key, v in sorted(rows.items()):
        facts[f"{key}_pct"] = v["pct"]
        facts[f"{key}_reset"] = v["reset"]
    gemini = [(k, v["pct"]) for k, v in rows.items() if k.startswith("gemini")]
    empty = [k for k, pct in gemini if pct <= 0]
    if gemini and empty:
        resets = ", ".join(rows[k]["reset"] for k in empty)
        return False, f"Gemini quota exhausted ({', '.join(empty)})", (
            f"wait for the reset ({resets} UTC)"), None, facts
    if not gemini:
        return None, "quota table has no Gemini rows, which does not settle readiness", None, None, facts
    low = min(pct for _, pct in gemini)
    return True, f"agy signed in; Gemini quota at least {low:g}% left in every window", None, None, facts


def assess(offline, agy, fresh=False):
    facts = {"agy_path": str(agy), "agy_present": agy.exists(), "usage_rows": None}
    if not agy.exists():
        return False, "the Antigravity CLI `agy` is not installed", (
            "install it: curl -fsSL https://antigravity.google/cli/install.sh | bash"
        ), "agent", facts
    if offline:
        return None, "agy present; --offline, so quota was not read", None, None, facts
    if not fresh:
        cached_rows, source = agy_lib.read_augur_quota()
        if cached_rows:
            facts["quota_source"] = source
            return _assess_rows(cached_rows, facts)
    rc, out = run_usage(agy)
    facts["quota_source"] = "agy_cli"
    facts["usage_rc"] = rc
    if rc is None:
        return None, f"`agy -p /usage` did not answer within {TIMEOUT_S} s", None, None, facts
    rows = parse_usage(out)
    facts["usage_rows"] = len(rows)
    for key, v in sorted(rows.items()):
        facts[f"{key}_pct"] = v["pct"]
        facts[f"{key}_reset"] = v["reset"]
    if rc != 0 or not rows:
        if re.search(r"log ?in|sign ?in|auth", out, re.I):
            return False, "agy is not signed in", (
                "run `agy` once in a Terminal and sign in with Google (personal account)"
            ), "human", facts
        return None, "`agy -p /usage` gave no quota table, which does not settle readiness", None, None, facts
    return _assess_rows(rows, facts)


def main(argv=None):
    started = time.monotonic()
    parser = argparse.ArgumentParser(description="antigravity readiness probe (dispatch-probe/1)")
    parser.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    parser.add_argument("--offline", action="store_true", help="make no network call")
    parser.add_argument("--fresh", action="store_true", help="bypass Augur cache and query `agy -p /usage` directly")
    args = parser.parse_args(argv)
    agy = find_agy()
    try:
        ready, why, remedy, fixable_by, facts = assess(args.offline, agy, fresh=args.fresh)
    except Exception as exc:  # the probe itself broke: say so, never guess
        ready, why, remedy, fixable_by = None, f"probe failed ({type(exc).__name__})", None, None
        facts = {"agy_path": str(agy)}
    facts["exposure_note"] = EXPOSURE_NOTE
    doc = {
        "contract": CONTRACT, "destination": DESTINATION, "ready": ready, "why": why,
        "remedy": remedy, "fixable_by": fixable_by, "facts": facts,
        "probed_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    sys.stdout.write(json.dumps(doc) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
