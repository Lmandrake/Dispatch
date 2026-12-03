"""door_agent (design/specs/2026-11-23-one-codex-door). A fake codex plants every fault."""
import os
import pathlib
import signal
import subprocess
import sys
import time
import unittest
import unittest.mock

import door_fake
from door_fake import FakeBase

import door_agent as A
import door_image as I
import gpt_door as D


class Agent(FakeBase):
    def setUp(self):
        super().setUp()
        self.cwd = self.t / "tree"
        self.cwd.mkdir()
        self.res = self.t / "r" / "result.md"

    def run_(self, mode, **kw):
        with self.mode(mode):
            kw.setdefault("auth_retry_wait", 0)
            kw.setdefault("result", self.res)
            return A.agent(kw.pop("task", "do it"), kw.pop("cwd", self.cwd), **kw)

    def test_answer(self):
        r = self.run_("answer", events=self.t / "e.jsonl", sandbox="danger-full-access")
        self.assertEqual((r.outcome, r.exit_code, r.kind, r.text), ("ANSWERED", 0, "answered", "DONE 5"))
        self.assertEqual(self.res.read_text(), "DONE 5")
        self.assertEqual(r.usage, {"input_tokens": 10, "output_tokens": 4, "cached_input_tokens": 2})
        self.assertTrue((self.t / "e.jsonl").is_file())
        a = self.argv()
        self.assertEqual(a[a.index("-C") + 1], str(self.cwd))
        self.assertEqual(a[a.index("--sandbox") + 1], "danger-full-access")

    def test_kinds_are_four_and_disjoint(self):
        got = {m: self.run_(m, timeout=2).kind for m in ("answer", "empty", "allowance", "sleep")}
        got["no folder"] = self.run_("answer", cwd=self.t / "absent").kind
        self.assertEqual(got, {"answer": "answered", "empty": "failed", "allowance": "failed",
                               "sleep": "no_answer_in_time", "no folder": "could_not_start"})
        for cls in (D.Answer, I.ImageResult, A.AgentResult):
            for outcome in D.EXIT:
                for started in (True, False):
                    k = cls(outcome, D.EXIT[outcome], started=started).kind
                    self.assertIn(k, D.KINDS)
                    self.assertEqual(k == "answered", D.EXIT[outcome] == 0)

    def test_failure_writes_no_output(self):
        for mode in ("empty", "refusal", "auth", "allowance", "sleep", "auth_after_work"):
            r = self.run_(mode, timeout=2)
            self.assertFalse(r.answered, mode)
            self.assertNotEqual(r.exit_code, 0, mode)
            self.assertFalse(self.res.exists(), mode)

    def test_recovered_errors_before_a_completed_turn_are_an_answer(self):
        # 2026-11-24: a finished Codex job (rc 0, its commit made, its last message whole) read NO_ANSWER_UNCLASSIFIED
        # and left no result file, because two error events came before its turn.completed: a "Reconnecting... model
        # at capacity" retry notice and one refused tool call (RIMMANDRAKE_FEED_CODEX_THIRD_LANE_NINETY_SIX_LEFT_IDLE).
        r = self.run_("recovered")
        self.assertEqual((r.outcome, r.kind, r.text), ("ANSWERED", "answered", "FIXED in 8619596"))
        self.assertEqual(self.res.read_text(), "FIXED in 8619596")

    def test_an_error_with_no_completed_turn_is_no_answer(self):
        r = self.run_("error_no_turn")
        self.assertFalse(r.answered)
        self.assertFalse(self.res.exists())

    def test_short_refusal_is_not_an_answer(self):
        r = self.run_("refusal")
        self.assertEqual((r.outcome, r.kind), ("MODEL_REFUSED", "failed"))
        self.assertIn("cannot read", r.text)

    def test_empty_is_not_an_answer(self):
        self.assertEqual(self.run_("empty").outcome, "NO_ANSWER_UNCLASSIFIED")

    def test_dead_signin_is_auth(self):
        r = self.run_("auth")
        self.assertEqual((r.outcome, r.exit_code, self.n("calls")), ("AUTH", 20, 2))
        self.assertIn("gpt_door.py renew", r.detail)

    def test_auth_retried_once_then_answers(self):
        r = self.run_("auth_once")
        self.assertEqual((r.retried, self.n("calls")), (True, 2))

    def test_agent_work_is_not_repeated(self):
        r = self.run_("auth_after_work")
        self.assertEqual((r.outcome, r.retried, self.n("calls")), ("AUTH", False, 1))

    def test_hung_call_is_deadline_and_leaves_no_process(self):
        r = self.run_("sleep", timeout=2, events=self.t / "e.jsonl")
        self.assertEqual((r.outcome, r.exit_code, r.kind, r.usage), ("DEADLINE", 23, "no_answer_in_time", "UNMEASURED"))
        self.assertIn("thread.started", (self.t / "e.jsonl").read_text())    # what it did so far stays readable
        time.sleep(0.3)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.t / "pid").read_text()), 0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "setpriv is Linux")
    def test_dead_caller_takes_codex_with_it(self):
        code = ("import sys;sys.path.insert(0,%r);import door_agent as A;A.agent('x',%r)"
                % (str(pathlib.Path(A.__file__).parent), str(self.cwd)))
        with self.mode("sleep"):
            p = subprocess.Popen([sys.executable, "-c", code])
        for _ in range(100):
            if (self.t / "pid").exists():
                break
            time.sleep(0.1)
        time.sleep(0.3)
        p.send_signal(signal.SIGKILL)
        p.wait()
        time.sleep(0.7)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.t / "pid").read_text()), 0)

    def test_codex_finds_its_own_interpreter(self):
        """The npm CLI starts `node` from PATH; a service or an ssh call has a bare PATH (2026-11-24)."""
        with unittest.mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.run_("answer")
        self.assertIn(str(self.bin.parent), self.child()["PATH"].split(":"))

    def test_bad_input_could_not_start(self):
        for kw in (dict(task=" "), dict(cwd=self.t / "absent"), dict(sandbox="none"), dict(images=[self.t / "no.png"]),
                   dict(schema=self.t / "no.json")):
            r = self.run_("answer", **kw)
            self.assertEqual((r.outcome, r.exit_code, r.kind), ("BAD_INPUT", 2, "could_not_start"))
        self.assertEqual(self.n("calls"), 0)

    def test_every_call_is_one_log_record(self):
        self.run_("answer")
        with self.mode("answer"):
            D.ask("q")
        self.run_("answer", cwd=self.t / "absent")
        self.assertEqual([(r["need"], r["kind"]) for r in self.log()],
                         [("agent", "answered"), ("question", "answered"), ("agent", "could_not_start")])

    def test_cli(self):
        with self.mode("answer"):
            p = subprocess.run([sys.executable, str(pathlib.Path(D.__file__)), "agent", "hello", "--cwd", str(self.cwd),
                                "--result", str(self.res)], capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "DONE 5"), p.stderr)
        with self.mode("allowance"):
            p = subprocess.run([sys.executable, str(pathlib.Path(D.__file__)), "agent", "hello", "--cwd", str(self.cwd)],
                               capture_output=True, text=True)
        self.assertEqual(p.returncode, 21)
        self.assertIn("failed (ALLOWANCE", p.stderr)


if __name__ == "__main__":
    unittest.main()
