"""The GPT door (design/specs/2026-11-22-gpt-door.md). No network, no real Codex: a fake `codex` script
stands in, driven by FAKE_MODE, so every outcome is planted and watched."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import gpt_door as D  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import os, sys, time, pathlib
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "answer")
calls = pathlib.Path(os.environ["FAKE_CALLS"])
n = int(calls.read_text()) + 1 if calls.exists() else 1
calls.write_text(str(n))
pathlib.Path(os.environ["FAKE_ARGV"]).write_text("\n".join(args))
if args[:1] == ["login"]:
    print("Follow these steps to sign in:\n  1. Open https://auth.openai.com/codex/device\n  2. Enter this one-time code ABCD-12345")
    sys.exit(0)
prompt = sys.stdin.read()
out = args[args.index("-o") + 1] if "-o" in args else None
if mode == "auth_once" and n == 1 or mode == "auth":
    print("ERROR: Your access token could not be refreshed because your refresh token was already used.")
    sys.exit(1)
if mode == "sleep":
    time.sleep(30)
if mode in ("late", "orphan") and out:
    import subprocess
    subprocess.Popen([sys.executable, "-c", "import time,sys; time.sleep(float(sys.argv[2])); open(sys.argv[1],'w').write('LATE')",
                      out, "1" if mode == "late" else "2"])
    if mode == "late":
        sys.exit(0)
    time.sleep(30)
if mode == "allowance":
    print("ERROR: You've hit your usage limit.")
    sys.exit(1)
text = {"answer": "PONG " + str(len(prompt)), "auth_once": "PONG", "empty": "   ",
        "refusal": "I cannot read the attached files; please attach or paste them.",
        "json": '{"verdict": "fail", "reason": "I cannot read the label"}'}.get(mode, "x")
if out:
    pathlib.Path(out).write_text(text)
print("tokens used\n1,234")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp())
        self.bin = self.t / "codex"
        self.bin.write_text(FAKE)
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)
        self.home = self.t / "home"
        self.home.mkdir()
        (self.home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2026-11-22T23:01:00Z",
                                                         "tokens": {"account_id": "abcdef1234567890"}}))
        self.env = mock.patch.dict(os.environ, {"FAKE_CALLS": str(self.t / "calls"), "FAKE_ARGV": str(self.t / "argv"),
                                                "GPT_DOOR_LOG_DIR": str(self.t / "log"), "GPT_DOOR_CODEX": str(self.bin)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def ask(self, mode, **kw):
        with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
            kw.setdefault("side", "linux")
            kw.setdefault("home", self.home)
            kw.setdefault("scratch", self.t / "scratch")
            kw.setdefault("auth_retry_wait", 0)
            return D.ask("Say PONG", **kw)

    def argv(self):
        return (self.t / "argv").read_text().split("\n")

    def calls(self):
        return int((self.t / "calls").read_text())


class Classify(unittest.TestCase):
    CASES = [
        ("ERROR: You've hit your usage limit. Visit ... or try again at Nov 18th.", 0, 21, "ALLOWANCE"),
        ('ERROR: {"status":429,"message":"rate limit"}', 0, 21, "ALLOWANCE"),
        ("EnvError: Cannot find CODEX_HOME. Looked at $CODEX_HOME, ~/.codex.", 0, 20, "AUTH"),
        ("ERROR: 401 unauthorized", 0, 20, "AUTH"),
        ("your refresh token was already used", 0, 20, "AUTH"),
        ('{"code":"model_not_found"}', 0, 22, "TRANSPORT"),
        ("Not inside a trusted directory and --skip-git-repo-check was not specified.", 0, 22, "TRANSPORT"),
        ("Cannot connect to the Docker daemon", 0, 22, "TRANSPORT"),
        ("", 124, 23, "DEADLINE"),
        ("usage limit reached", 124, 23, "DEADLINE"),
        ("something nobody has seen before", 0, 1, "NO_ANSWER_UNCLASSIFIED"),
    ]

    def test_every_cause_has_its_code_and_none_is_zero(self):
        for log, rc, code, name in self.CASES:
            self.assertEqual(D.classify_failure(log, rc), (code, name), log)

    def test_refusal_needs_a_marker_and_a_short_text(self):
        self.assertTrue(D.refusal_in("I'm blocked by the session's tool access, I haven't read them."))
        self.assertIsNone(D.refusal_in(""))
        self.assertIsNone(D.refusal_in("## Finding\nI cannot read it either.\n" + "Lorem ipsum. " * 300))


class Prompt(unittest.TestCase):
    def test_files_inline_with_root_relative_names_and_exact_bytes(self):
        root = pathlib.Path(tempfile.mkdtemp())
        f = root / "a" / "x.py"
        f.parent.mkdir()
        f.write_bytes(b"print(1)\n")
        inlined = []
        p = D.build_prompt("Review", [str(f)], root=root, inlined=inlined)
        self.assertIn("===== FILE: a/x.py =====\nprint(1)\n===== END FILE: a/x.py =====", p)
        self.assertEqual(inlined, [("a/x.py", b"print(1)\n")])

    def test_unreadable_file_refuses_before_sending(self):
        with self.assertRaises(D.PromptError):
            D.build_prompt("q", ["/nonexistent/file"])


class Sides(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(D.resolve_side("wsl"), "linux")
        with self.assertRaises(ValueError):
            D.resolve_side("mars")

    def test_purpose_table_is_the_one_default(self):
        self.assertEqual(D.defaults("consult"), D.PURPOSES["consult"])
        with mock.patch.dict(os.environ, {"GPT_DOOR_MODEL": "m-x"}):
            self.assertEqual(D.defaults("consult")[0], "m-x")


class Ask(Base):
    def test_answer(self):
        a = self.ask("answer")
        self.assertEqual((a.outcome, a.exit_code), ("ANSWERED", 0))
        self.assertTrue(a.text.startswith("PONG"))
        self.assertEqual(a.tokens, 1234)
        self.assertIn("--skip-git-repo-check", self.argv())
        self.assertFalse(pathlib.Path(a.job).exists(), "an answered job folder is removed unless keep")
        self.assertEqual(a.verdict_line(), "[consult] VERDICT=ANSWERED exit=0")

    def test_empty_answer_is_not_an_answer(self):
        a = self.ask("empty")
        self.assertNotEqual(a.exit_code, 0)
        self.assertNotEqual(a.outcome, "ANSWERED")
        self.assertTrue(pathlib.Path(a.job).is_dir(), "a failed job folder is kept")

    def test_short_refusal_is_not_an_answer(self):
        a = self.ask("refusal")
        self.assertEqual((a.outcome, a.exit_code), ("MODEL_REFUSED", 22))
        self.assertIn("cannot read", a.text)

    def test_schema_reaches_codex_and_a_json_answer_may_quote_a_refusal_word(self):
        sch = self.t / "s.json"
        sch.write_text("{}")
        self.assertEqual(self.ask("json", schema=sch, keep=True).outcome, "ANSWERED")
        self.assertIn("--output-schema", self.argv())
        self.assertEqual(self.ask("json").outcome, "MODEL_REFUSED")
        self.assertEqual(self.ask("refusal", schema=sch).outcome, "MODEL_REFUSED")

    def test_inherit_names_no_model_and_no_effort(self):
        self.ask("answer", model="inherit", effort="inherit")
        self.assertNotIn("-m", self.argv())
        self.assertNotIn("inherit", " ".join(self.argv()))

    def test_timeout_is_deadline(self):
        a = self.ask("sleep", timeout=1)
        self.assertEqual((a.outcome, a.exit_code), ("DEADLINE", 23))

    def test_answer_written_just_after_exit_is_still_read(self):
        # 109 Windows-side consults in Oct-Nov 2026 exited 0, were recorded as no answer, and hold an answer now.
        a = self.ask("late")
        self.assertEqual((a.outcome, a.text), ("ANSWERED", "LATE"))

    def test_deadline_kills_the_whole_process_group(self):
        # 9 Linux consults killed at their deadline wrote an answer afterwards: codex outlived the kill.
        a = self.ask("orphan", timeout=1, keep=True)
        self.assertEqual(a.outcome, "DEADLINE")
        import time
        time.sleep(3)
        self.assertFalse((pathlib.Path(a.job) / "answer.md").exists(), "a child of codex survived the deadline")

    def test_allowance(self):
        self.assertEqual(self.ask("allowance").outcome, "ALLOWANCE")

    def test_auth_retried_once_then_answers(self):
        a = self.ask("auth_once")
        self.assertEqual(a.outcome, "ANSWERED")
        self.assertTrue(a.retried)
        self.assertEqual(self.calls(), 2)

    def test_auth_twice_is_auth_with_the_renew_command(self):
        a = self.ask("auth")
        self.assertEqual((a.outcome, a.exit_code), ("AUTH", 20))
        self.assertEqual(self.calls(), 2, "exactly one retry")
        self.assertIn("renew", a.detail)

    def test_home_without_login_is_auth_and_launches_nothing(self):
        (self.home / "auth.json").unlink()
        a = self.ask("answer")
        self.assertEqual(a.outcome, "AUTH")
        self.assertFalse((self.t / "calls").exists())

    def test_lockdown_and_images(self):
        img = self.t / "p.png"
        img.write_bytes(b"\x89PNG")
        self.ask("answer", lockdown=True, images=[img], keep=True)
        argv = self.argv()
        self.assertIn("--ephemeral", argv)
        self.assertIn("shell_tool", argv)
        i = argv.index("-i")
        self.assertTrue(argv[i + 1].endswith("img00_p.png"))
        self.assertEqual(argv[-2:], ["--", "-"], "-i is variadic: the list must end before the stdin '-'")

    def test_every_consult_is_logged(self):
        self.ask("answer", caller="test")
        self.ask("allowance", caller="test")
        recs = D.read_log(self.t / "log")
        self.assertEqual(sorted(r["outcome"] for r in recs), ["ALLOWANCE", "ANSWERED"])
        self.assertEqual({r["caller"] for r in recs}, {"test"})
        self.assertNotIn("text", recs[0], "the log holds no answer text")

    def test_unwritable_log_never_costs_the_answer(self):
        with mock.patch.dict(os.environ, {"GPT_DOOR_LOG_DIR": "/proc/forbidden/log"}):
            self.assertEqual(self.ask("answer").outcome, "ANSWERED")

    def test_events_stream(self):
        ev = self.t / "ev.jsonl"
        self.ask("answer", events_path=ev)
        self.assertIn("--json", self.argv())
        self.assertTrue(ev.is_file())


class WindowsIsRetired(Base):
    def test_every_spelling_is_refused_by_name_logged_once_and_launches_nothing(self):
        for how in ({"side": "win"}, {"side": "windows"}, {"env": "windows"}):
            with mock.patch.dict(os.environ, {"GPT_DOOR_SIDE": how.get("env", ""), "GPT_DOOR_CALLER": "a-hidden-caller"}):
                a = self.ask("answer", side=how.get("side"))
            self.assertEqual((a.outcome, a.exit_code, a.kind), ("WINDOWS_RETIRED", 22, "could_not_start"))
            self.assertIn("retired", a.detail)
        self.assertFalse((self.t / "calls").exists())
        log = D.read_log(self.t / "log")
        self.assertEqual([(r["outcome"], r["caller"]) for r in log], [("WINDOWS_RETIRED", "a-hidden-caller")] * 3)

    def test_the_command_line_is_refused_too(self):
        import subprocess
        p = subprocess.run([sys.executable, D.__file__, "status", "--side", "win"], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("retired", p.stderr)

    def test_nothing_in_the_door_names_the_windows_binary(self):
        src = pathlib.Path(D.__file__).read_text()
        for word in ("codex.exe'", 'codex.exe"', "AppData", "/mnt/c/Users", "net.exe"):
            self.assertNotIn(word, src)


class SignIn(Base):
    def test_status_reads_no_token(self):
        s = D.status(side="linux", home=self.home)
        self.assertEqual(s["state"], "SIGNED_IN")
        self.assertEqual(s["account"], "abcdef12")
        self.assertNotIn("refresh_token", json.dumps(s))

    def test_status_signed_out_and_unreadable_differ(self):
        (self.home / "auth.json").unlink()
        self.assertEqual(D.status(side="linux", home=self.home)["state"], "SIGNED_OUT")
        (self.home / "auth.json").write_text("{not json")
        self.assertEqual(D.status(side="linux", home=self.home)["state"], "UNREADABLE")

    def test_renew_finds_url_and_code(self):
        opened = []
        r = D.renew(side="linux", home=self.home, opener=opened.append, wait=False)
        self.assertEqual(r["url"], "https://auth.openai.com/codex/device")
        self.assertEqual(r["code"], "ABCD-12345")
        self.assertEqual(opened, ["https://auth.openai.com/codex/device"])
        self.assertEqual(self.argv()[:2], ["login", "--device-auth"])


class Container(unittest.TestCase):
    """The container side maps codex_worker's outcomes onto the door's; a stand-in codex_worker, no Docker."""
    def fake(self, outcome, answer=""):
        import types
        cw = types.SimpleNamespace(COMPLETED="completed", AUTH_REQUIRED="auth_required", ALLOWANCE_EXHAUSTED="allowance",
                                   TRANSPORT_ERROR="transport", DEADLINE="deadline", REFUSED="refused", REVIEW="review",
                                   home_for=lambda p: pathlib.Path("/codex"),
                                   run=lambda *a, **k: types.SimpleNamespace(outcome=outcome, answer=answer, model="m",
                                                                             message="msg", usage={"total_tokens": 7}))
        return mock.patch.dict(sys.modules, {"codex_worker": cw})

    def test_outcomes_map(self):
        with mock.patch.dict(os.environ, {"GPT_DOOR_LOG_DIR": tempfile.mkdtemp()}):
            for outcome, answer, want in (("completed", "a real answer", "ANSWERED"), ("completed", "  ", "NO_ANSWER_UNCLASSIFIED"),
                                          ("completed", "I cannot read the files.", "MODEL_REFUSED"),
                                          ("auth_required", "", "AUTH"), ("deadline", "", "DEADLINE")):
                with self.fake(outcome, answer):
                    a = D.ask("q", side="container")
                self.assertEqual(a.outcome, want, (outcome, answer))
                self.assertEqual(a.exit_code, D.EXIT[want])

    def test_images_refused_on_container(self):
        with self.fake("completed", "x"), mock.patch.dict(os.environ, {"GPT_DOOR_LOG_DIR": tempfile.mkdtemp()}):
            self.assertEqual(D.ask("q", side="container", images=["/x.png"]).outcome, "TRANSPORT")


if __name__ == "__main__":
    unittest.main()
