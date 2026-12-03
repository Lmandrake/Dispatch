"""Which second pass a review gets: Gemini, a cross-provider GPT pass, a second Opus, or a Sonnet critic.

THE MEASUREMENT (a closed study; summary in `docs/MEASURED_RESULTS.md`):
42 real escaped bugs in 14 snapshots across 7 repos, 3 runs per shape, scoped packets,
Sonnet judge, bootstrap CIs. One Opus review recalled 0.42. Any second independent
pass raised that to about 0.51-0.53. Blind GPT minus a second blind Opus: +0.03 recall,
90% CI -0.03 to +0.08, a TIE. GPT added about 0.1 judged false alarms per run against
the second Opus's 0.9, and costs no Claude tokens. A Sonnet critic of the Opus review
matched both on recall at Sonnet prices.

UPDATE 2026-11-30, same bugs, packets and judge: a blind Gemini 4 Neon (High) pass is the
first second pass to BEAT the second Opus: Xg minus S2b +0.07 recall, 90% CI +0.01 to
+0.13 (utility +0.08, +0.01 to +0.15). Gemini ties GPT (+0.04, -0.02 to +0.11) and adds
about 0.7 false alarms per run to GPT's 0.1. No Claude review tokens either.

THE RULE that follows, and nothing stronger:
  * The default second pass is Gemini when its probe is ready (it beats a second Opus);
    otherwise a second Opus, a Sonnet critic or GPT, which tie one another.
  * A second independent pass pays. Always take one on a review that matters.
  * When INDEPENDENCE is required (assurance: a different provider, account and
    training lineage must look at it), the route is GPT. It is not better at finding
    bugs; it is independent, and quieter.
  * Gemini is also independent of Claude, so it stands in when GPT is unreachable.

Every figure is parsed from the study results file at call time (absent in the public export, where it reports so), and
`tests/test_second_opinion.py` fails if a direction this rests on reverses.
"""
from __future__ import annotations

import json
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[1]
STUDY = REPO / "providers" / "chatgpt" / "research" / "multi-model-eval"
REPLAY = STUDY / "replay" / "RESULTS.md"

GPT, OPUS2, SONNET_CRITIC, GEMINI = "gpt", "opus-second-pass", "sonnet-critic", "gemini"
#: Shape ids in the study -> the route each one is.
SHAPES = {"S1": "opus-alone", "S2b": OPUS2, "Xb": GPT, "SW": SONNET_CRITIC, "Xg": GEMINI}

_NUM = r"([+-]?\d+(?:\.\d+)?)"


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def evidence(path: pathlib.Path = REPLAY) -> dict:
    """Recall (with 95% CI), lenient false positives per run and Claude tokens per run for
    each shape, plus the paired GPT-minus-second-Opus recall difference with its 90% CI."""
    if not path.is_file():
        # The study's per-run files are not published; fall back to the committed summary.
        d = json.loads((pathlib.Path(__file__).with_name("second_opinion_summary.json")).read_text())
        d["shapes"] = {k: {**v, "recall_ci95": tuple(v["recall_ci95"])} for k, v in d["shapes"].items()}
        for k in ("paired", "paired_gemini"):
            if d.get(k):
                d[k]["ci90"] = tuple(d[k]["ci90"])
        return d
    text = path.read_text()
    shapes, diff, gdiff = {}, None, None
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        c = _cells(line)
        if c[0] in SHAPES and len(c) > 11:
            m = re.match(_NUM + r" \(" + _NUM + "-" + _NUM + r"\)", c[1])
            if not m:
                continue
            fp = re.match(_NUM, c[5])
            tok = re.match(_NUM + "k", c[10])
            shapes[c[0]] = {"route": SHAPES[c[0]], "recall": float(m.group(1)),
                            "recall_ci95": (float(m.group(2)), float(m.group(3))),
                            "fp_per_run": float(fp.group(1)) if fp else None,
                            "claude_eff_tokens_k": float(tok.group(1)) if tok else None}
        elif c[0] == "Xb - S2b" and len(c) >= 3 and c[1] == "recall":
            m = re.match(_NUM + r" \(" + _NUM + ", " + _NUM + r"\)", c[2])
            if m:
                diff = {"gpt_minus_opus2_recall": float(m.group(1)),
                        "ci90": (float(m.group(2)), float(m.group(3)))}
        elif c[0] == "Xg - S2b" and len(c) >= 3 and c[1] == "recall":
            m = re.match(_NUM + r" \(" + _NUM + ", " + _NUM + r"\)", c[2])
            if m:
                gdiff = {"gemini_minus_opus2_recall": float(m.group(1)),
                         "ci90": (float(m.group(2)), float(m.group(3)))}
    n = re.search(r"\*\*(\d+) escaped bugs in (\d+) buggy snapshots across (\d+) repos\*\*", text)
    return {"source": str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path),
            "bugs": int(n.group(1)) if n else None,
            "snapshots": int(n.group(2)) if n else None,
            "repos": int(n.group(3)) if n else None,
            "shapes": shapes, "paired": diff, "paired_gemini": gdiff}


def added_fp(ev: dict, shape: str) -> float:
    """False alarms a union shape ADDS over one Opus review (both are per-run means)."""
    return ev["shapes"][shape]["fp_per_run"] - ev["shapes"]["S1"]["fp_per_run"]


def recommend(*, independence: bool = False, gpt_ready: bool | None = None,
              gpt_why: str = "", gemini_ready: bool | None = None, gemini_why: str = "",
              path: pathlib.Path = REPLAY) -> dict:
    """The second pass for a review. `independence=True` means assurance needs a
    different provider/account/lineage. `gpt_ready` / `gemini_ready` come from the chatgpt
    and antigravity probes: False means not reachable now, None means unknown (never
    blocks). With neither outside route ready, independence cannot be met here and that
    is said, never silently swapped for a same-provider pass. Gemini leads the default
    only while the study's Gemini-minus-second-Opus interval stays above zero."""
    ev = evidence(path)
    s, d, g = ev["shapes"], ev["paired"], ev.get("paired_gemini")
    tie = d is not None and d["ci90"][0] <= 0 <= d["ci90"][1]
    gemini_wins = g is not None and g["ci90"][0] > 0
    base = (f"one Opus {s['S1']['recall']:.2f} recall; second Opus {s['S2b']['recall']:.2f}, "
            f"GPT {s['Xb']['recall']:.2f}, Sonnet critic {s['SW']['recall']:.2f}"
            + (f", Gemini {s['Xg']['recall']:.2f}" if "Xg" in s else "")
            + f" ({ev['bugs']} escaped bugs, {ev['snapshots']} snapshots, 3 runs)")
    vs = (f"GPT minus second Opus {d['gpt_minus_opus2_recall']:+.2f} recall "
          f"(90% CI {d['ci90'][0]:+.2f} to {d['ci90'][1]:+.2f}): "
          f"{'a tie' if tie else 'not a tie'}; judged false alarms added per run GPT "
          f"{added_fp(ev, 'Xb'):.1f} vs second Opus {added_fp(ev, 'S2b'):.1f}")
    gvs = "" if g is None else (
        f"Gemini minus second Opus {g['gemini_minus_opus2_recall']:+.2f} recall "
        f"(90% CI {g['ci90'][0]:+.2f} to {g['ci90'][1]:+.2f}); Gemini adds "
        f"{added_fp(ev, 'Xg'):.1f} false alarms per run, so verify each finding. Gemini is the "
        "`antigravity` destination: public or owner-cleared material only")
    gemini_ok = gemini_ready is not False and "Xg" in s
    if independence:
        if gpt_ready is not False:
            return {"route": GPT, "alternatives": [GEMINI] if gemini_ok else [], "unmet": None,
                    "reason": "independence required: only a cross-provider pass is independent. "
                              f"GPT ties on recall and is the quietest. {vs}. {base}",
                    "evidence": ev}
        if gemini_ok:
            return {"route": GEMINI, "alternatives": [], "unmet": None,
                    "reason": f"independence required and GPT is not ready ({gpt_why or 'probe said no'}); "
                              f"Gemini is also a different provider. {gvs}. {base}",
                    "evidence": ev}
        return {"route": None, "alternatives": [OPUS2, SONNET_CRITIC], "unmet": "independence",
                "reason": "independence requires a different provider and neither GPT "
                          f"({gpt_why or 'probe said no'}) nor Gemini ({gemini_why or 'probe said no'}) "
                          "is ready; a same-provider pass does not meet it. " + base,
                "evidence": ev}
    if gemini_ok and gemini_wins:
        return {"route": GEMINI, "alternatives": [OPUS2, SONNET_CRITIC, GPT], "unmet": None,
                "reason": f"Gemini is the one second pass that beats a second Opus. {gvs}. "
                          f"The other three tie: {vs}. {base}",
                "evidence": ev}
    why_not = "" if gemini_ok or "Xg" not in s else f"Gemini not ready ({gemini_why or 'probe said no'}); "
    return {"route": OPUS2, "alternatives": [SONNET_CRITIC, GPT], "unmet": None,
            "reason": f"{why_not}a second independent pass pays; the three tie on recall, so take the "
                      f"cheapest you have. {base}. {vs}",
            "evidence": ev}
