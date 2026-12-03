"""door_signin: one sign-in for any number of processes (design/specs/2026-11-23-one-codex-door, promises 5, 10, 11, 14)."""
import concurrent.futures as cf
import json
import os
import pathlib
import re
import subprocess
import sys
import unittest
from unittest import mock

import door_fake
from door_fake import FakeBase

import door_agent as A
import door_signin as S
import gpt_door as D

BIN = pathlib.Path(S.__file__).parent


class Signin(FakeBase):
    def test_renews_once_under_the_lock(self):
        self.login(3600)
        code = ("import sys;sys.path.insert(0,%r);import door_signin as S;"
                "print(S.ensure_fresh(%r,%r)[0])" % (str(BIN), str(self.home), str(self.bin)))
        with self.mode("answer"), cf.ThreadPoolExecutor(6) as ex:
            got = list(ex.map(lambda _: subprocess.run([sys.executable, "-c", code], capture_output=True,
                                                       text=True).stdout.strip(), range(6)))
        self.assertEqual(sorted(got), ["FRESH"] * 5 + ["RENEWED"])
        self.assertEqual(self.n("renewals"), 1)
        self.assertGreater(S.token_left(self.home), 9 * 86400)

    def test_fresh_token_is_never_touched(self):
        before = (self.home / "auth.json").read_bytes()
        self.assertEqual(S.ensure_fresh(self.home, self.bin)[0], "FRESH")
        self.assertEqual(self.n("renewals"), 0)
        self.assertEqual((self.home / "auth.json").read_bytes(), before)
        self.assertFalse((self.home / ".door_renew.lock").exists())

    def test_failed_renewal_never_costs_a_live_token(self):
        self.login(3600)
        with self.mode("renew_fails"):
            st, why = S.ensure_fresh(self.home, self.bin)
            self.assertEqual(st, "FAILED")
            self.assertIn("revoked", why)
            self.assertEqual(S.ensure_fresh(self.home, self.bin)[0], "FAILED")
        self.assertEqual(self.n("renewals"), 1)                  # the pause: a dead login is not tried on every call
        with self.mode("answer"):
            r = A.agent("t", self.t)
        self.assertEqual((r.outcome, r.signin[:6]), ("ANSWERED", "FAILED"))

    def test_unreadable_token_end_is_not_fresh_and_tries_nothing(self):
        (self.home / "auth.json").write_text("{")
        self.assertEqual(S.ensure_fresh(self.home, self.bin)[0], "UNREADABLE")
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"access_token": "opaque"}}))
        self.assertEqual(S.ensure_fresh(self.home, self.bin)[0], "UNREADABLE")
        self.assertEqual(self.n("renewals"), 0)

    def test_ask_renews_ahead_and_says_so(self):
        self.login(3600)
        with self.mode("answer"):
            a = D.ask("q")
        self.assertEqual((a.outcome, a.signin), ("ANSWERED", "RENEWED"))

    def test_no_signin_is_copied(self):
        for f in ("gpt_door.py", "door_signin.py", "door_image.py", "door_agent.py", "image_guard.py"):
            src = (BIN / f).read_text()
            for m in re.finditer(r"(copy\w*|write_\w+|replace|open)\([^\n]*auth\.json", src):
                self.fail("%s writes or copies a sign-in: %s" % (f, m.group(0)))

    def test_no_key_reaches_codex(self):
        with self.mode("answer", OPENAI_API_KEY="sk-x", CODEX_API_KEY="k", CODEX_ACCESS_TOKEN="t"):
            A.agent("t", self.t)
            D.ask("q")
        for i in (1, 2):
            self.assertFalse({"OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"} & set(self.child(i)))

    def test_codex_home_that_is_not_a_folder_fails_by_name(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.t / "absent")}):
            a = D.ask("q")
        self.assertEqual(a.kind, "could_not_start")
        self.assertIn("CODEX_HOME", a.detail)
        self.assertEqual(self.n("calls"), 0)


if __name__ == "__main__":
    unittest.main()
