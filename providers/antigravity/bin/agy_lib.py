"""Shared helpers for the Antigravity CLI (`agy`): locate it, read the quota table, run one turn.

Stdlib only, Python 3.9. No token or key ever passes through here: `agy` holds its own sign-in
in the macOS keyring, shared with the desktop app.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import pathlib
import re
import subprocess
import time

ROW = re.compile(r"^(?P<family>[^\t]+)\t(?P<window>[^\t]+?) Limit Remaining\t"
                 r"(?P<pct>\d+(?:\.\d+)?)%\t(?P<reset>\S+)\s*$")

AUGUR_MAX_AGE_S = 900.0
_FUTURE_SKEW_S = 300.0

_WINDOW_SUFFIXES = (
    ("-five-hour", "Five Hour"),
    ("-5-hour", "Five Hour"),
    ("-fivehour", "Five Hour"),
    ("-5h", "Five Hour"),
    ("-weekly", "Weekly"),
    ("-week", "Weekly"),
    ("-7d", "Weekly"),
    ("-daily", "Daily"),
    ("-day", "Daily"),
    ("-24h", "Daily"),
    ("-1d", "Daily"),
    ("-monthly", "Monthly"),
    ("-month", "Monthly"),
    ("-30d", "Monthly"),
)
_POOL_ALIASES = {
    "gemini": "Gemini Models",
    "gemini-models": "Gemini Models",
    "gemini-model": "Gemini Models",
    "claude": "Claude and GPT models",
    "claude-gpt": "Claude and GPT models",
    "claude-and-gpt": "Claude and GPT models",
    "claude-and-gpt-models": "Claude and GPT models",
    "claude-gpt-models": "Claude and GPT models",
    "gpt": "Claude and GPT models",
    "third-party": "Claude and GPT models",
    "partner": "Claude and GPT models",
}


def agy_path() -> pathlib.Path:
    env = os.environ.get("AGY_BIN", "").strip()
    return pathlib.Path(env).expanduser().resolve() if env else pathlib.Path.home() / ".local" / "bin" / "agy"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def parse_usage(text: str) -> dict:
    """{'gemini_models_five_hour': {'pct': 100.0, 'reset': '...Z'}, ...}; {} when nothing parsed."""
    rows = {}
    for line in text.splitlines():
        m = ROW.match(line)
        if m:
            rows[f"{slug(m['family'])}_{slug(m['window'])}"] = {"pct": float(m["pct"]),
                                                               "reset": m["reset"]}
    return rows


def _is_finite_number(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _to_epoch(val) -> float | None:
    if _is_finite_number(val):
        return float(val)
    if isinstance(val, str) and val.strip():
        try:
            return datetime.datetime.fromisoformat(val.strip().replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _is_fresh(ts: float | None, now: float, max_age_s: float) -> bool:
    return ts is not None and (now - ts) <= max_age_s and ts <= now + _FUTURE_SKEW_S


def _format_reset(val) -> str:
    if isinstance(val, str) and val.strip():
        return val.strip()
    if _is_finite_number(val):
        return datetime.datetime.fromtimestamp(float(val), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ""


def _parse_quota_bucket(key: str) -> tuple[str, str]:
    raw = str(key).strip()
    norm = raw.lower().replace("_", "-")
    window = "Quota"
    pool_raw = norm
    for suf, wname in _WINDOW_SUFFIXES:
        if norm.endswith(suf) and len(norm) > len(suf):
            pool_raw = norm[:-len(suf)].rstrip("-")
            window = wname
            break
    if pool_raw in _POOL_ALIASES:
        pool = _POOL_ALIASES[pool_raw]
    elif pool_raw.startswith("gemini"):
        pool = "Gemini Models"
    elif pool_raw.startswith("claude") or pool_raw.startswith("gpt"):
        pool = "Claude and GPT models"
    else:
        pool = pool_raw.replace("-", " ").title() if pool_raw else raw
    return pool, window


def agy_status_quota_path() -> pathlib.Path:
    env = os.environ.get("AUGUR_AGY_STATUS_DIR", "").strip()
    if env:
        return pathlib.Path(env).expanduser() / "latest_quota.json"
    return pathlib.Path.home() / ".cache" / "augur" / "agy-status" / "latest_quota.json"


def augur_snapshot_path() -> pathlib.Path:
    live = os.environ.get("AUGUR_LIVE_DIR", "").strip()
    if live:
        return pathlib.Path(live).expanduser() / "snapshot.json"
    home = os.environ.get("AUGUR_HOME", "").strip()
    if home:
        return pathlib.Path(home).expanduser() / "live" / "snapshot.json"
    return pathlib.Path.home() / "ClaudeWork" / "augur" / "live" / "snapshot.json"


def read_statusline_quota(path: pathlib.Path | None = None, *,
                          max_age_s: float = AUGUR_MAX_AGE_S,
                          now: float | None = None) -> dict | None:
    """Zero-spawn reader for `~/.cache/augur/agy-status/latest_quota.json` when fresh."""
    p = path if path is not None else agy_status_quota_path()
    try:
        st = os.stat(p)
    except OSError:
        return None
    now_s = time.time() if now is None else float(now)
    if not _is_fresh(st.st_mtime, now_s, max_age_s):
        return None
    try:
        doc = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    quota = doc.get("quota") if isinstance(doc, dict) else None
    if not isinstance(quota, dict) or not quota:
        return None
    rows = {}
    for bucket, entry in quota.items():
        if not isinstance(entry, dict):
            continue
        frac = entry.get("remaining_fraction")
        if not _is_finite_number(frac):
            continue
        pool, window = _parse_quota_bucket(bucket)
        pct = round(max(0.0, min(100.0, float(frac) * 100.0)), 1)
        reset = _format_reset(entry.get("reset_time"))
        if not reset:
            ris = entry.get("reset_in_seconds")
            if _is_finite_number(ris):
                reset = _format_reset(st.st_mtime + float(ris))
        rows[f"{slug(pool)}_{slug(window)}"] = {"pct": pct, "reset": reset}
    return rows or None


def read_snapshot_quota(path: pathlib.Path | None = None, *,
                        max_age_s: float = AUGUR_MAX_AGE_S,
                        now: float | None = None) -> dict | None:
    """Zero-spawn reader for Augur `snapshot.json` (`fleet.antigravity`) when fresh."""
    p = path if path is not None else augur_snapshot_path()
    try:
        doc = json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("off") is True:
        return None
    now_s = time.time() if now is None else float(now)
    snap_ts = _to_epoch(doc.get("written_at"))
    if snap_ts is None:
        snap_ts = _to_epoch(doc.get("ts"))
    if not _is_fresh(snap_ts, now_s, max_age_s):
        return None
    agy_sig = (doc.get("fleet") or {}).get("antigravity")
    if not isinstance(agy_sig, dict) or agy_sig.get("unknown"):
        return None
    obs_ts = _to_epoch(agy_sig.get("observed_at"))
    if obs_ts is not None and not _is_fresh(obs_ts, now_s, max_age_s):
        return None
    raw_rows = agy_sig.get("rows")
    if not isinstance(raw_rows, list) or not raw_rows:
        return None
    rows = {}
    for entry in raw_rows:
        if not isinstance(entry, dict):
            continue
        pool = entry.get("pool")
        window = entry.get("window")
        left = entry.get("left_pct")
        if not isinstance(pool, str) or not pool.strip() or not isinstance(window, str) or not window.strip():
            continue
        if not _is_finite_number(left):
            continue
        m_ts = _to_epoch(entry.get("measured_at"))
        if m_ts is not None and not _is_fresh(m_ts, now_s, max_age_s):
            continue
        key = f"{slug(pool)}_{slug(window)}"
        if not key:
            continue
        rows[key] = {"pct": round(max(0.0, min(100.0, float(left))), 1),
                     "reset": _format_reset(entry.get("resets_at"))}
    return rows or None


def read_augur_quota(*, max_age_s: float = AUGUR_MAX_AGE_S,
                     now: float | None = None) -> tuple[dict | None, str | None]:
    """Read Antigravity quota from Augur's zero-spawn caches (`latest_quota.json`, then
    `snapshot.json`). Returns `(rows, source)` when fresh, else `(None, None)`."""
    rows = read_statusline_quota(max_age_s=max_age_s, now=now)
    if rows:
        return rows, "augur_statusline"
    rows = read_snapshot_quota(max_age_s=max_age_s, now=now)
    if rows:
        return rows, "augur_snapshot"
    return None, None


def read_quota(timeout: float = 30.0, *, fresh: bool = False,
               max_age_s: float = AUGUR_MAX_AGE_S) -> dict | None:
    """The quota table, or None when it could not be read (never {} for 'could not look').

    Checks Augur's zero-spawn caches first unless `fresh=True`, falling back to `agy -p /usage`
    when Augur data is absent, malformed, or older than `max_age_s`."""
    if not fresh:
        rows, _source = read_augur_quota(max_age_s=max_age_s)
        if rows:
            return rows
    try:
        p = subprocess.run([str(agy_path()), "-p", "/usage"], input="",  # a closed pipe: signed out, agy refuses instead of starting OAuth (DEVNULL waits 60 s on a login)
                           env=dict(os.environ, AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1"),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows = parse_usage(p.stdout)
    return rows if (p.returncode == 0 and rows) else None


def _last_json_object(text: str) -> dict | None:
    """The whole stdout as one JSON object, else the last newline-separated line that is one.
    Splits on '\n' only: str.splitlines() also breaks on U+2028/U+2029 inside a JSON string."""
    for cand in [text.strip(), *reversed(text.strip().split("\n"))]:
        try:
            doc = json.loads(cand)
        except ValueError:
            continue
        if isinstance(doc, dict):
            return doc
    return None


def run_turn(prompt: str, model: str, cwd: pathlib.Path, deadline: float) -> dict:
    """One headless turn. The prompt goes on stdin (so its size is not bounded by argv), tools
    are not auto-approved (a tool call is denied and reported, so the model answers from the
    packet alone). Returns agy's JSON plus `wall_seconds` and `rc`; on failure, `status` says why."""
    started = time.monotonic()
    try:
        p = subprocess.run([str(agy_path()), "--model", model, "--output-format", "json"],
                           input=prompt, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=deadline)
    except subprocess.TimeoutExpired:
        return {"status": "DEADLINE", "error": f"no answer within {deadline:g} s",
                "wall_seconds": round(time.monotonic() - started, 1), "rc": None}
    except OSError as e:
        return {"status": "NOT_RUN", "error": str(e), "wall_seconds": 0.0, "rc": None}
    doc = _last_json_object(p.stdout)
    if doc is None:
        out = {"status": "UNPARSED", "error": ((p.stderr.strip() + "\n" + p.stdout.strip()).strip())[-500:]}
    else:
        out = dict(doc)
        if p.returncode != 0 and out.get("status") == "SUCCESS":
            out["status"] = "NONZERO_EXIT"
        out.setdefault("status", "SUCCESS" if p.returncode == 0 else "NONZERO_EXIT")
    # Ours last, so a key in agy's JSON can never overwrite what we measured.
    out.update(wall_seconds=round(time.monotonic() - started, 1), rc=p.returncode)
    if p.stderr.strip():
        out["stderr_tail"] = p.stderr.strip()[-500:]
    return out
