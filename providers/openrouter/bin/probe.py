#!/usr/bin/python3
"""Router readiness probe for the `openrouter` destination (contract dispatch-probe/1).

Prints one JSON object and exits 0. The key is read, never printed. At most one GET,
8 s timeout, status code and a defensive read of the body. Stdlib only, Python 3.9.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

CONTRACT = "dispatch-probe/1"
DESTINATION = "openrouter"
ENDPOINT = "https://openrouter.ai/api/v1/key"
KEY_FILE_ENV = "OPENROUTER_KEY_FILE"
KEY_ENV = "OPENROUTER_API_KEY"
DEFAULT_KEY_FILE = pathlib.Path.home() / ".config" / "openrouter" / "api-key"
TIMEOUT_S = 8
EXPOSURE_NOTE = "external: OpenRouter free models, public data only"
REMEDY_NO_KEY = (
    "put the key on one line in the OpenRouter key file "
    "(or set OPENROUTER_API_KEY)"
)
REMEDY_CAP_RESET = "the free-model daily cap resets daily; wait for the reset"
REMEDY_BAD_KEY = "the OpenRouter key is invalid or lacks access; replace it"
REMEDY_NEGATIVE_BALANCE = "the OpenRouter account has a negative credit balance, which blocks free models; top up credits"


def _key_file() -> pathlib.Path:
    override = os.environ.get(KEY_FILE_ENV, "").strip()
    return pathlib.Path(override) if override else DEFAULT_KEY_FILE


def find_key():
    """Return (key, source), where source names where the key came from, never its value."""
    env_key = os.environ.get(KEY_ENV, "").strip()
    if env_key:
        return env_key, f"env:{KEY_ENV}"
    path = _key_file()
    if path.exists():
        value = path.read_text(errors="replace").strip()
        if value:
            return value, str(path)
    return None, None


def _get(obj, key):
    """A dict-shaped `.get`, defensive against a body that isn't a dict."""
    return obj.get(key) if isinstance(obj, dict) else None


def probe_key(key):
    """One GET. Returns (http_status or None, facts-minus-key_source)."""
    request = urllib.request.Request(
        ENDPOINT, headers={"Authorization": f"Bearer {key}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as raw:
            status = raw.status
            body = raw.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except Exception:  # network, DNS, timeout: unknown, not "down"
        return None, {}

    facts = {
        "is_free_tier": None,
        "free_model_daily_requests_limit": None,
        "free_model_daily_requests_remaining": None,
    }
    if status == 200:
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        # Field names are unverified: the real shape may nest under "data" or not.
        # A missing field is null, never 0 or False.
        data = _get(parsed, "data")
        if data is None:
            data = parsed
        facts["is_free_tier"] = _get(data, "is_free_tier")
        daily = _get(data, "free_model_daily_requests")
        facts["free_model_daily_requests_limit"] = _get(daily, "limit")
        facts["free_model_daily_requests_remaining"] = _get(daily, "remaining")
    return status, facts


def assess(offline):
    key, source = find_key()
    base_facts = {
        "key_source": source,
        "http_status": None,
        "is_free_tier": None,
        "free_model_daily_requests_limit": None,
        "free_model_daily_requests_remaining": None,
    }
    if key is None:
        return False, "no OpenRouter key in the environment or the key file", REMEDY_NO_KEY, "human", base_facts
    if offline:
        return None, "key present; --offline, so the endpoint was not consulted", None, None, base_facts

    status, extra = probe_key(key)
    facts = dict(base_facts, http_status=status, **extra)
    if status == 200:
        remaining = facts["free_model_daily_requests_remaining"]
        if remaining == 0:
            return False, "OpenRouter free-model daily cap is exhausted", REMEDY_CAP_RESET, None, facts
        return True, "OpenRouter accepted the key", None, None, facts
    if status in (401, 403):
        return False, f"OpenRouter rejected the key (HTTP {status})", REMEDY_BAD_KEY, "human", facts
    if status == 402:
        return False, "OpenRouter reports a negative credit balance (HTTP 402)", REMEDY_NEGATIVE_BALANCE, "human", facts
    if status is None:
        why = "could not reach the OpenRouter endpoint within 8 s"
    else:
        why = f"OpenRouter answered HTTP {status}, which does not settle readiness"
    return None, why, None, None, facts


def main(argv=None):
    started = time.monotonic()
    parser = argparse.ArgumentParser(description="openrouter readiness probe (dispatch-probe/1)")
    parser.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    parser.add_argument("--offline", action="store_true", help="make no network call")
    args = parser.parse_args(argv)
    try:
        ready, why, remedy, fixable_by, facts = assess(args.offline)
    except Exception as exc:  # the probe itself broke: say so, never guess
        ready, why, remedy, fixable_by = None, f"probe failed ({type(exc).__name__})", None, None
        facts = {
            "key_source": None, "http_status": None, "is_free_tier": None,
            "free_model_daily_requests_limit": None,
            "free_model_daily_requests_remaining": None,
        }
    facts["exposure_note"] = EXPOSURE_NOTE
    doc = {
        "contract": CONTRACT,
        "destination": DESTINATION,
        "ready": ready,
        "why": why,
        "remedy": remedy,
        "fixable_by": fixable_by,
        "facts": facts,
        "probed_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "elapsed_s": round(time.monotonic() - started, 3),
    }
    sys.stdout.write(json.dumps(doc) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
