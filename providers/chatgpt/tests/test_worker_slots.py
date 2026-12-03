"""Codex worker slots: parallel with a healthy token, alone near renewal, alone when the token is unreadable."""
import base64, json, pathlib, sys, tempfile, time, unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "bin"))
import codex_worker as W


class Slots(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.home = pathlib.Path(self.d.name)
        p = mock.patch.object(W, "home_for", lambda profile=W.REVIEW: self.home); p.start()
        self.addCleanup(p.stop); self.addCleanup(self.d.cleanup)

    def token(self, left):
        b = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + left}).encode()).rstrip(b"=").decode()
        (self.home / "auth.json").write_text(json.dumps({"tokens": {"access_token": f"x.{b}.y"}}))

    def fits(self, n):
        held = []
        try:
            for _ in range(n):
                held.append(W.WorkerLock(0).__enter__())
            return True
        except TimeoutError:
            return False
        finally:
            for h in held: h.__exit__()

    def test_healthy_token_runs_in_parallel_up_to_slots(self):
        self.token(5 * 86400)
        self.assertTrue(self.fits(W.SLOTS)); self.assertFalse(self.fits(W.SLOTS + 1)); self.assertTrue(self.fits(1))

    def test_near_renewal_runs_alone(self):
        self.token(3600)
        self.assertTrue(self.fits(1)); self.assertFalse(self.fits(2))

    def test_unreadable_token_runs_alone(self):
        (self.home / "auth.json").write_text("not json")
        self.assertIsNone(W.token_seconds_left()); self.assertFalse(self.fits(2))

    def test_alone_waits_for_running_calls(self):
        self.token(5 * 86400); h = W.WorkerLock(0).__enter__()
        self.token(3600); self.assertFalse(self.fits(1)); h.__exit__(); self.assertTrue(self.fits(1))


if __name__ == "__main__":
    unittest.main()
