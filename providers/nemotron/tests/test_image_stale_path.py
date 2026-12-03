"""A failed regeneration must not leave the previous run's image at the path.

Audit 2026-11-17. The default output path is derived from the PROMPT alone, so re-running the same
prompt with a new --seed or --steps targets the same file. `cmd_image` exited before `write_bytes`
on failure, leaving the earlier PNG in place -- and the skill tells the agent to "look at the result
(it's saved to disk)". It would open a stale image and report it as this run's output.

WATCHED FAILING on the base commit (9d2599f): the stale bytes survive there.
"""
from __future__ import annotations

import pathlib
import sys
import types
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def _stub(name, **attrs):
    if name in sys.modules:
        return
    try:
        __import__(name)
    except ModuleNotFoundError:
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        sys.modules[name] = mod


_stub("openai", OpenAI=object)
_stub("httpx", Timeout=object, HTTPStatusError=Exception, Client=object)
_stub("tenacity", retry=lambda *a, **k: (lambda f: f), retry_if_exception=lambda *a, **k: None,
      stop_after_attempt=lambda *a, **k: None, wait_exponential=lambda *a, **k: None)

import cli  # noqa: E402


class Args:
    def __init__(self, out):
        self.out, self.prompt, self.size, self.model = str(out), "a jawa", 512, "flux-schnell"
        self.steps, self.seed, self.open = 4, 1, False


class FakeResult:
    def __init__(self, ok, image=b"", error=None):
        self.ok, self.image, self.error = ok, image, error
        self.latency, self.width, self.height = 0.1, 512, 512


class ImageStalePathTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.out = self.tmp / "a-jawa.png"

    def _run(self, result):
        class FakeClient:
            def generate_image(self, *a, **k):
                return result
        orig = cli.NemotronClient
        cli.NemotronClient = lambda *a, **k: FakeClient()
        try:
            return cli.cmd_image(Args(self.out))
        finally:
            cli.NemotronClient = orig

    def test_a_failed_regeneration_removes_the_previous_image(self):
        self.out.write_bytes(b"OLD-RUN-PNG")
        with self.assertRaises(SystemExit) as e:
            self._run(FakeResult(False, error="429 rate limit"))
        self.assertFalse(self.out.exists(),
                         "the previous run's image must not survive as this run's 'result'")
        self.assertIn("429", str(e.exception))
        self.assertIn("NO image at that path", str(e.exception))

    def test_a_successful_regeneration_overwrites_it(self):
        self.out.write_bytes(b"OLD-RUN-PNG")
        self._run(FakeResult(True, image=b"NEW-RUN-PNG"))
        self.assertEqual(self.out.read_bytes(), b"NEW-RUN-PNG")

    def test_a_first_failed_generation_says_nothing_about_a_stale_file(self):
        """No pre-existing file: the error must not claim one was removed."""
        with self.assertRaises(SystemExit) as e:
            self._run(FakeResult(False, error="timeout"))
        self.assertNotIn("was removed", str(e.exception))


if __name__ == "__main__":
    unittest.main()
