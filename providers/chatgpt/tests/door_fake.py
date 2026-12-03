"""A fake `codex` for the door's tests: FAKE_MODE plans the fault, nothing reaches the network."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))

FAKE = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time, zlib, struct
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "answer")
root = pathlib.Path(os.environ["FAKE_ROOT"])
def count(name):
    with open(root / name, "a") as fh: fh.write("x")
    return len((root / name).read_text())
def png(seed, n=24):
    import random
    r = random.Random(seed)
    raw = b"".join(b"\0" + bytes(r.randrange(256) for _ in range(n * 4)) for _ in range(n))
    def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
if args[:1] == ["app-server"]:
    count("renewals")
    for line in sys.stdin:
        m = json.loads(line)
        if m.get("id") == 2:
            time.sleep(0.3)
            if mode != "renew_fails":
                f = pathlib.Path(os.environ["CODEX_HOME"]) / "auth.json"
                a = json.loads(f.read_text()); a["tokens"]["access_token"] = os.environ["FAKE_NEW_TOKEN"]
                f.write_text(json.dumps(a))
                print(json.dumps({"id": 2, "result": {}}), flush=True)
            else:
                print(json.dumps({"id": 2, "error": {"message": "refresh token revoked"}}), flush=True)
    sys.exit(0)
n = count("calls")
(root / ("argv%d" % n)).write_text("\n".join(args))
(root / ("env%d" % n)).write_text(json.dumps(dict(os.environ)))
(root / "pid").write_text(str(os.getpid()))
prompt = sys.stdin.read()
(root / ("prompt%d" % n)).write_text(prompt)
out = pathlib.Path(args[args.index("-o") + 1])
cwd = pathlib.Path(args[args.index("-C") + 1]) if "-C" in args else pathlib.Path.cwd()
home = pathlib.Path(os.environ["CODEX_HOME"])
tid = os.environ.get("FAKE_THREAD") or "thread-%d-%d" % (os.getpid(), n)
def ev(**k): print(json.dumps(k), flush=True)
def say(t):
    ev(type="item.completed", item={"type": "agent_message", "text": t}); out.write_text(t)
def draw(thread, seed, name="ig.png", data=None):
    d = home / "generated_images" / thread; d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(png(seed) if data is None else data); return d / name
if mode == "auth" or (mode == "auth_once" and n == 1):
    print("ERROR: Your access token could not be refreshed because your refresh token was already used. Please log out and sign in again.", file=sys.stderr)
    sys.exit(1)
ev(type="thread.started", thread_id=tid)
if mode == "allowance":
    ev(type="error", message="You've hit your usage limit."); sys.exit(1)
if mode == "auth_after_work":
    ev(type="item.completed", item={"type": "command_execution", "command": "rm x"})
    ev(type="turn.failed", error={"message": "401 unauthorized"}); sys.exit(1)
if mode == "sleep": time.sleep(60)
if mode == "empty": ev(type="turn.completed", usage={"input_tokens": 3, "output_tokens": 0}); out.write_text("  "); sys.exit(0)
if mode == "refusal": say("I cannot read the attached files; please attach or paste them."); sys.exit(0)
if mode in ("recovered", "error_no_turn"):        # Codex's own retry notices and a refused tool call, then its answer
    ev(type="error", message="Reconnecting... 2/5 (Selected model is at capacity. Please try a different model.)")
    ev(type="item.completed", item={"type": "error", "message": "exec_command failed: rejected: rm -f style commands"})
    say("FIXED in 8619596")
    if mode == "recovered":
        ev(type="turn.completed", usage={"input_tokens": 7, "output_tokens": 3})
    sys.exit(0)
if mode == "answer":
    say("DONE " + str(len(prompt))); ev(type="turn.completed", usage={"input_tokens": 10, "output_tokens": 4, "cached_input_tokens": 2}); sys.exit(0)
name = os.environ.get("FAKE_OUT", "out.png")
if mode == "pause": time.sleep(1.0)
if mode in ("place", "pause"):
    src = draw(tid, n if mode == "place" else os.getpid()); (cwd / name).write_bytes(src.read_bytes()); say("saved")
elif mode == "harvest": draw(tid, 7); say("made it")
elif mode == "late": draw(tid, 8); time.sleep(60)
elif mode == "foreign":                      # places another session's picture; our own render exists
    draw(tid, 9); (cwd / name).write_bytes(pathlib.Path(os.environ["FAKE_FOREIGN"]).read_bytes()); say("saved")
elif mode == "foreign_only":
    (cwd / name).write_bytes(pathlib.Path(os.environ["FAKE_FOREIGN"]).read_bytes()); say("saved")
elif mode == "sibling": draw("thread-of-another-call", 11); say("made it")     # a sibling draws while we run
elif mode == "no_image": say("I described the picture instead.")
elif mode == "empty_file": (cwd / name).write_bytes(b""); say("saved")
elif mode == "not_picture": (cwd / name).write_text("<html>"); say("saved")
elif mode == "no_thread_no_file": pass
'''


def token(left_s):
    import base64
    import time

    def b(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return "%s.%s.x" % (b({"alg": "none"}), b({"exp": int(time.time() + left_s)}))


class FakeBase(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp())
        self.bin = self.t / "codex"
        self.bin.write_text(FAKE)
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)
        self.home = self.t / "home"
        self.home.mkdir()
        self.login(9 * 86400)
        env = {"FAKE_ROOT": str(self.t), "GPT_DOOR_LOG_DIR": str(self.t / "log"), "GPT_DOOR_CODEX": str(self.bin),
               "GPT_DOOR_SCRATCH": str(self.t / "scratch"), "GPT_DOOR_SLOT_DIR": str(self.t / "slots"),
               "GPT_DOOR_THUMB_DIR": str(self.t / "thumbs"), "GPT_DOOR_SIDE": "linux", "CODEX_HOME": str(self.home),
               "FAKE_NEW_TOKEN": token(10 * 86400)}
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        self.addCleanup(self.env.stop)
        for k in ("GPT_DOOR_IMAGE_SLOTS", "GPT_DOOR_IMAGE_MODEL", "GPT_DOOR_MODEL", "CODEX_SANDBOX"):
            os.environ.pop(k, None)

    def login(self, left_s):
        (self.home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {
            "account_id": "a", "access_token": token(left_s), "refresh_token": "r"}}))

    def mode(self, m, **kw):
        return mock.patch.dict(os.environ, {"FAKE_MODE": m, **kw})

    def n(self, name):
        p = self.t / name
        return len(p.read_text()) if p.exists() else 0

    def argv(self, i=1):
        return (self.t / ("argv%d" % i)).read_text().split("\n")

    def child(self, i=1):
        return json.loads((self.t / ("env%d" % i)).read_text())

    def log(self):
        import gpt_door
        return gpt_door.read_log(self.t / "log")
