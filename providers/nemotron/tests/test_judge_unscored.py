"""A judge that could not answer scores None, never 0 — and the report says so.

Audit 2026-11-17. Before this, `judge.py` did `score = 0` on a TypeError and never read `jr.ok`:
a judge model that 429'd, 404'd or timed out returned ChatResult(ok=False, text=""), `_extract_json("")`
gave None, `parsed.get("score")` gave None, `int(None)` raised, and the task scored a hard 0. Those
zeros went into `overall` and the leaderboard demoted a HEALTHY model, with no trace anywhere —
`report._task_health` only inspects the battery, never the judge calls.

WATCHED FAILING on the base commit (9d2599f): every assertion below is red there.
"""
from __future__ import annotations

import json
import pathlib
import sys
import types
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# The scoring and reporting logic under test is pure, but judge.py imports client.py, which needs
# the `openai`, `tenacity` and `httpx` SDKs. Those are absent on machines that only ever read these
# results, so stub exactly the names client.py binds -- no network call happens in this file, and a
# real install always shadows the stub. If client.py grows a new third-party import, this list is
# where the collection error points, which is the intended signal rather than a silent skip.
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
_stub("tenacity",
      retry=lambda *a, **k: (lambda f: f),          # a passthrough decorator
      retry_if_exception=lambda *a, **k: None,
      stop_after_attempt=lambda *a, **k: None,
      wait_exponential=lambda *a, **k: None)

from nemotron_bridge import judge, report  # noqa: E402
from nemotron_bridge.client import ChatResult  # noqa: E402

GOOD = '{"score": 7, "reason": "solid"}'
TIER = '{"tier": "haiku", "confidence": "low", "rationale": "r"}'


class FakeClient:
    """Answers score prompts from a scripted list; tier prompts always succeed."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def chat(self, model, messages, **kw):
        body = json.dumps(messages)
        if "nearest-Anthropic-tier" in body:
            return ChatResult(text=TIER, model=model, ok=True)
        self.calls += 1
        r = self.replies.pop(0) if self.replies else ChatResult(text=GOOD, model=model, ok=True)
        return r


def _run_dir(tmp, tasks):
    run = tmp / "run"
    mdir = run / "vendor__model"
    (mdir / "tasks").mkdir(parents=True)
    for i, cat in enumerate(tasks):
        (mdir / "tasks" / f"t{i}.json").write_text(json.dumps(
            {"task_id": f"t{i}", "category": cat, "prompt": "p", "criteria": "c",
             "output": "o", "ok": True}))
    return run, mdir


class JudgeUnscoredTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        if not judge.RUBRIC_PATH.is_file():
            self.skipTest("rubric.md absent in this checkout")

    def _scores(self, replies, cats=("reasoning", "code")):
        run, mdir = _run_dir(self.tmp, cats)
        judge.judge_run(run, judge_model="j", client=FakeClient(replies))
        return json.loads((mdir / "scores.json").read_text())

    def test_a_failed_judge_call_scores_none_not_zero(self):
        s = self._scores([ChatResult(text="", model="j", ok=False, error="429 rate limit")])
        first = s["tasks"][0]
        self.assertIsNone(first["score"], "a dead judge must not score the model 0")
        self.assertFalse(first["judge_ok"])
        self.assertIn("429", first["unscored_why"])

    def test_overall_excludes_unscored_rather_than_averaging_them_as_zero(self):
        # One judge failure, one good 7. Averaging the failure as 0 gives 3.5; excluding gives 7.
        s = self._scores([ChatResult(text="", model="j", ok=False, error="timeout"),
                          ChatResult(text=GOOD, model="j", ok=True)])
        self.assertEqual(s["overall"], 7.0)
        self.assertEqual((s["n_scored"], s["n_unscored"]), (1, 1))

    def test_overall_is_none_not_zero_when_nothing_could_be_scored(self):
        """0.0 is a verdict ("this model is terrible"); None is the truth ("never scored")."""
        s = self._scores([ChatResult(text="", model="j", ok=False, error="404"),
                          ChatResult(text="", model="j", ok=False, error="404")])
        self.assertIsNone(s["overall"])
        self.assertEqual(s["n_scored"], 0)
        self.assertTrue(s["judge_unreachable"])

    def test_an_unparseable_answer_is_unscored_but_not_blamed_on_reachability(self):
        s = self._scores([ChatResult(text="I would rather not grade this.", model="j", ok=True),
                          ChatResult(text=GOOD, model="j", ok=True)])
        bad = s["tasks"][0]
        self.assertIsNone(bad["score"])
        self.assertTrue(bad["judge_ok"], "the judge answered; it just wasn't parseable")
        self.assertFalse(s["judge_unreachable"])

    def test_a_category_whose_only_task_was_unscored_is_absent_not_zero(self):
        s = self._scores([ChatResult(text="", model="j", ok=False, error="429"),
                          ChatResult(text=GOOD, model="j", ok=True)])
        self.assertNotIn("reasoning", s["category_avg"], "an unscored category must not read 0")
        self.assertEqual(s["category_avg"].get("code"), 7)
        self.assertEqual(s["categories_with_unscored"], ["reasoning"])

    def test_a_real_zero_from_the_judge_is_still_recorded(self):
        """The guard must not swallow a genuine 0: the judge answered and said zero."""
        s = self._scores([ChatResult(text='{"score": 0, "reason": "wrong"}', model="j", ok=True),
                          ChatResult(text=GOOD, model="j", ok=True)])
        self.assertEqual(s["tasks"][0]["score"], 0)
        self.assertEqual(s["n_unscored"], 0)
        self.assertEqual(s["overall"], 3.5)


class ReportSurfacesUnscoredTests(unittest.TestCase):
    def test_an_unjudged_model_is_not_ranked_as_zero_quality(self):
        """`c.get("overall") or 0` sorted a None last, which reads as "worst"."""
        cards = [
            {"model": "a", "status": "ok", "overall": 5.0, "tier": "haiku", "category_avg": {},
             "n_ok": 2, "n_tasks": 2, "n_truncated": 0, "n_skipped": 0, "tokens_per_sec": 1,
             "ttft_s": 1, "modality": "chat"},
            {"model": "b", "status": "ok", "overall": None, "tier": "haiku", "category_avg": {},
             "n_ok": 2, "n_tasks": 2, "n_truncated": 0, "n_skipped": 0, "tokens_per_sec": 1,
             "ttft_s": 1, "modality": "chat", "n_unscored": 2, "judge_unreachable": True},
        ]
        md = report._render_leaderboard(cards, "note")
        self.assertIn("| 1 | `a`", md)
        self.assertNotIn("| 2 |", md, "an unjudged model must not take a rank")
        self.assertIn("NOT SCORED", md)
        self.assertIn("judge was unreachable", md)


if __name__ == "__main__":
    unittest.main()
