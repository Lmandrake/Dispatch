#!/usr/bin/env python3
"""shared_home_refresh_trial.py: can N Codex processes renew ONE sign-in at the same moment?

    shared_home_refresh_trial.py [-n 8] [--mode shared|copies|both] [--rounds 1] [--codex PATH]

Runs the real Codex CLI against two local fakes: a token endpoint that rotates single-use refresh tokens (a reused
one is refused, as OpenAI's is) and a Responses endpoint that answers only to a token the first one issued. Every
token is invented here; no real sign-in is read, copied or used, and nothing is sent off this machine. `shared`
starts N processes in one CODEX_HOME; `copies` starts one process in each of N homes that hold the same auth.json
(the control: the trial must see copies fail, or it cannot see anything).

Prints one JSON line per round: answered, failed, refresh calls, reuse refusals. Exit 0 = shared all answered
(and, in `both`, the control failed); 1 = shared lost a call; 2 = the instrument saw nothing.
"""
from __future__ import annotations

import argparse
import base64
import http.server
import json
import os
import pathlib
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import uuid

CALL_LIMIT_S = 120      # a hang guard: a local fake answers in under 5 s; a hung CLI must not hold the trial


def jwt(payload: dict) -> str:
    def b(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return "%s.%s.%s" % (b({"alg": "none"}), b(payload), "x")


def access(exp_in: float) -> str:
    return jwt({"exp": int(time.time() + exp_in), "jti": uuid.uuid4().hex,
                "https://api.openai.com/auth": {"chatgpt_account_id": "acct-trial", "chatgpt_plan_type": "pro",
                                                "chatgpt_user_id": "user-trial"}})


class State:
    def __init__(self, seed_refresh: str):
        self.lock = threading.Lock()
        self.live_refresh = seed_refresh
        self.good_access: set[str] = set()
        self.refresh_calls = self.reused = self.unauthorized = self.answers = 0
        self.other: dict[str, int] = {}


def serve(state: State):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            with state.lock:
                state.other["GET " + self.path.split("?")[0]] = state.other.get("GET " + self.path.split("?")[0], 0) + 1
            self._send(404, {"error": "trial"})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path.startswith("/token"):
                try:
                    tok = json.loads(raw).get("refresh_token")
                except ValueError:
                    import urllib.parse
                    tok = (urllib.parse.parse_qs(raw.decode()).get("refresh_token") or [None])[0]
                time.sleep(0.4)                          # a real round trip: widens the race window
                with state.lock:
                    state.refresh_calls += 1
                    if tok != state.live_refresh:
                        state.reused += 1
                        return self._send(400, {"error": {"code": "refresh_token_reused",
                                                          "message": "Your refresh token was already used."}})
                    state.live_refresh = "rt-" + uuid.uuid4().hex
                    acc = access(3600)
                    state.good_access.add(acc)
                    return self._send(200, {"access_token": acc, "refresh_token": state.live_refresh,
                                            "id_token": acc})
            if self.path.rstrip("/").endswith("/responses"):
                tok = (self.headers.get("Authorization") or "").replace("Bearer ", "")
                with state.lock:
                    ok = tok in state.good_access
                    if ok:
                        state.answers += 1
                    else:
                        state.unauthorized += 1
                if not ok:
                    return self._send(401, {"error": {"message": "unauthorized", "code": "token_expired"}})
                rid = "resp_" + uuid.uuid4().hex
                msg = {"type": "message", "role": "assistant", "id": "msg_1",
                       "content": [{"type": "output_text", "text": "PONG"}]}
                ev = [{"type": "response.created", "response": {"id": rid}},
                      {"type": "response.output_item.done", "output_index": 0, "item": msg},
                      {"type": "response.completed", "response": {"id": rid, "output": [msg], "usage": {
                          "input_tokens": 1, "input_tokens_details": None, "output_tokens": 1,
                          "output_tokens_details": None, "total_tokens": 2}}}]
                body = "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in ev).encode()
                return self._send(200, body, "text/event-stream")
            with state.lock:
                state.other["POST " + self.path] = state.other.get("POST " + self.path, 0) + 1
            self._send(404, {"error": "trial"})

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        request_queue_size = 64
    srv = S(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def make_home(home: pathlib.Path, port: int, refresh: str) -> None:
    home.mkdir(parents=True)
    stale = access(-600)
    (home / "auth.json").write_text(json.dumps({
        "OPENAI_API_KEY": None, "auth_mode": "chatgpt", "last_refresh": "2026-01-01T00:00:00Z",
        "tokens": {"id_token": stale, "access_token": stale, "refresh_token": refresh, "account_id": "acct-trial"}}))
    os.chmod(home / "auth.json", 0o600)
    (home / "config.toml").write_text(
        'model = "trial"\nmodel_provider = "trial"\nchatgpt_base_url = "http://127.0.0.1:%d/chatgpt/"\n'
        '[analytics]\nenabled = false\n'
        '[model_providers.trial]\nname = "trial"\nbase_url = "http://127.0.0.1:%d/v1"\nwire_api = "responses"\n'
        'requires_openai_auth = true\nsupports_websockets = false\nrequest_max_retries = 1\nstream_max_retries = 1\n'
        % (port, port))


def one_round(codex: str, n: int, mode: str) -> dict:
    root = pathlib.Path(tempfile.mkdtemp(prefix="codex-refresh-trial-"))
    seed = "rt-seed-" + uuid.uuid4().hex
    state = State(seed)
    srv = serve(state)
    port = srv.server_address[1]
    homes = []
    for i in range(n if mode == "copies" else 1):
        h = root / ("h%d" % i)
        make_home(h, port, seed)
        homes.append(h)
    procs = []
    for i in range(n):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "OPENAI_"))}
        env.update(CODEX_HOME=str(homes[i % len(homes)]),
                   CODEX_REFRESH_TOKEN_URL_OVERRIDE="http://127.0.0.1:%d/token" % port)
        wd = root / ("w%d" % i)
        wd.mkdir()
        procs.append((wd, subprocess.Popen([codex, "exec", "--skip-git-repo-check", "--sandbox", "read-only",
                                            "-o", str(wd / "a.md"), "Reply PONG"], cwd=wd, env=env,
                                           stdin=subprocess.DEVNULL, stdout=open(wd / "log", "wb"),
                                           stderr=subprocess.STDOUT)))
    ok, bad = 0, []
    end = time.time() + CALL_LIMIT_S
    for wd, p in procs:
        try:
            p.wait(timeout=max(1.0, end - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        a = wd / "a.md"
        if a.is_file() and a.read_text().strip() == "PONG":
            ok += 1
        else:
            bad.append((wd / "log").read_text(errors="replace")[-300:])
    srv.shutdown()
    final = json.loads((homes[0] / "auth.json").read_text()) if (homes[0] / "auth.json").is_file() else {}
    rec = {"mode": mode, "n": n, "answered": ok, "failed": n - ok, "refresh_calls": state.refresh_calls,
           "reuse_refusals": state.reused, "unauthorized": state.unauthorized,
           "home_holds_live_token": mode == "shared" and (final.get("tokens") or {}).get("refresh_token")
           == state.live_refresh, "failures": sorted(set(bad))[:2]}
    if not ok and not state.refresh_calls:
        rec["other_requests"] = state.other
    shutil.rmtree(root, ignore_errors=True)
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-n", type=int, default=8)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--mode", choices=("shared", "copies", "both"), default="both")
    ap.add_argument("--codex", default=shutil.which("codex"))
    a = ap.parse_args(argv)
    if not a.codex:
        print("no codex on PATH", file=sys.stderr)
        return 2
    recs = []
    for _ in range(a.rounds):
        for m in (("shared", "copies") if a.mode == "both" else (a.mode,)):
            recs.append(one_round(a.codex, a.n, m))
            print(json.dumps(recs[-1]), flush=True)
    sh = [r for r in recs if r["mode"] == "shared"]
    co = [r for r in recs if r["mode"] == "copies"]
    if sum(r["refresh_calls"] for r in recs) == 0 or (co and all(r["failed"] == 0 for r in co)):
        print("VERDICT=BLIND", file=sys.stderr)
        return 2
    good = all(r["failed"] == 0 for r in sh)
    print("VERDICT=%s" % ("SHARED_HOME_SAFE" if good and sh else "SHARED_HOME_LOSES_CALLS" if sh else "CONTROL_ONLY"),
          file=sys.stderr)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
