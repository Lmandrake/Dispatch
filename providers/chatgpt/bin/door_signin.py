"""door_signin.py: keep ONE Codex sign-in alive for any number of processes (design/specs/2026-11-23-one-codex-door).

A ChatGPT refresh token is single-use. Codex renews inside the last 300 s of a token's 10 days, and every running
process does so at that moment with the same token. `ensure_fresh` renews a day earlier instead, through Codex's own
app-server, by one process at a time for a home. This module never writes, copies or prints a token."""
from __future__ import annotations

import base64
import contextlib
import json
import os
import pathlib
import subprocess
import threading
import time

try:
    import fcntl
except ImportError:                 # a Windows Python: there is no Codex route there
    fcntl = None

RENEW_AHEAD_S = 24 * 3600           # danger: a token that ends inside a run makes every running Codex renew at once
RETRY_PAUSE_S = 600                 # danger: a dead login would cost every call the renewal's wait
RENEW_WAIT_S = 60                   # hang guard: a renewal is one request; measured under 2 s against a local fake
# Variables that would put a paid API key or another login in place of the ChatGPT account.
KEY_VARS = ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_IDENTITY_TOKEN_FILE",
            "OPENAI_FEDERATION_RULE_ID", "AZURE_OPENAI_API_KEY")


def jwt_exp(tok: str | None) -> int | None:
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        exp = json.loads(base64.urlsafe_b64decode(p)).get("exp")
        return int(exp) if exp else None
    except (AttributeError, IndexError, ValueError, TypeError):
        return None


def token_left(home) -> float | None:
    """Seconds of life left in the home's access token; negative when it is past; None when it cannot be read."""
    try:
        a = json.loads((pathlib.Path(home) / "auth.json").read_text())
        exp = jwt_exp((a.get("tokens") or {}).get("access_token"))
    except (OSError, ValueError, AttributeError):
        return None
    return None if exp is None else exp - time.time()


def _ask_codex_to_renew(codex, home, env) -> str:
    """'' when Codex said it read the account with a forced renewal, else the cause. The proof is the token on disk."""
    e = dict(env)
    e["CODEX_HOME"] = str(home)
    p = subprocess.Popen([str(codex), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, env=e, cwd=str(home), start_new_session=True)
    got: dict = {}

    def read():
        for line in p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if isinstance(m, dict) and m.get("id") == 2:
                got["answer"] = m
                return
    t = threading.Thread(target=read, daemon=True)
    t.start()
    try:
        for m in ({"method": "initialize", "id": 1,
                   "params": {"clientInfo": {"name": "gpt_door", "title": "gpt_door", "version": "0.2.0"}}},
                  {"method": "initialized", "params": {}},
                  {"method": "account/read", "id": 2, "params": {"refreshToken": True}}):
            p.stdin.write(json.dumps(m) + "\n")
            p.stdin.flush()
        t.join(RENEW_WAIT_S)
    except OSError as x:
        return "app-server closed: %s" % x
    finally:
        import signal
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        for fh in (p.stdin, p.stdout):
            with contextlib.suppress(OSError, ValueError):
                fh.close()
    if "answer" not in got:
        return "no reply from codex app-server in %d s" % RENEW_WAIT_S
    err = got["answer"].get("error")
    return str(err.get("message") if isinstance(err, dict) else err)[:300] if err else ""


def _read_stamp(f: pathlib.Path) -> dict:
    try:
        d = json.loads(f.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def ensure_fresh(home, codex, env=None, ahead_s: float = RENEW_AHEAD_S, renewer=_ask_codex_to_renew) -> tuple[str, str]:
    """(state, why). FRESH: enough life, nothing done. RENEWED: this process renewed it. FAILED: a renewal was due and
    did not happen (the old token may still work: the caller goes on). UNREADABLE: the token's end cannot be read, so
    nothing was tried."""
    home = pathlib.Path(home)
    left = token_left(home)
    if left is None:
        return "UNREADABLE", "%s/auth.json has no readable token end" % home
    if left > ahead_s:
        return "FRESH", ""
    if fcntl is None:
        return "FAILED", "no file locks on this platform"
    stamp = home / ".door_renew.json"
    with open(home / ".door_renew.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)        # the holder is bounded by RENEW_WAIT_S; the kernel frees a dead one's
        left = token_left(home)                 # another process may have renewed while this one waited
        if left is not None and left > ahead_s:
            return "FRESH", "renewed by another process"
        last = _read_stamp(stamp)
        if last.get("outcome") == "FAILED" and time.time() - float(last.get("t") or 0) < RETRY_PAUSE_S:
            return "FAILED", "renewal failed less than %d s ago: %s" % (RETRY_PAUSE_S, last.get("why"))
        why = renewer(codex, home, dict(os.environ if env is None else env))
        now_left = token_left(home)
        ok = now_left is not None and now_left > ahead_s
        if not ok and not why:
            why = "codex answered and the token on disk did not change"
        tmp = stamp.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": time.time(), "outcome": "RENEWED" if ok else "FAILED", "why": why}))
        os.replace(tmp, stamp)
    return ("RENEWED", "") if ok else ("FAILED", why)
