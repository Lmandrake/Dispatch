#!/usr/bin/env python3
"""Render AA's intelligence-vs-cost plane with OUR reachable models highlighted.

    python3 tools/charts/intelligence_vs_cost.py [out.html]

Reads coordinates from `costmap` -- the one loader -- and never re-globs a corpus
itself. Three generators in this repo once did their own loading, so a change of
basis never reached them and regenerating produced byte-identical files while the
routing table moved underneath.

Every number in the prose is computed from `costmap.fleet_summary`. Two captions
here drifted into being false when they were hardcoded beside data that moved.

ENCODING, redundant on purpose so the chart does not depend on colour:

  group      colour AND shape   square = someone else's server (the gateway, or an
                                on-prem service -- the colour separates them),
                                circle = outside, triangle = local
  provenance fill               solid = AA measured, hollow = AA's own estimate,
                                hollow + dashed = ours
  uncertainty a bar             drawn on any axis we computed rather than read
  no cost     "(free)" in the label, and the mark sits on the axis origin. Not the
              cheapest: no cost position exists (see `costmap`'s on-prem comment).
"""
from __future__ import annotations

import html
import json
import math
import re
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve()
REPO = HERE.parent.parent.parent
sys.path.insert(0, str(REPO / "evals" / "harness"))

import costmap as C  # noqa: E402

OUT_DEFAULT = REPO / "charts" / "06-intelligence-vs-cost.html"
#: Flat-rate plans drawn as derived "Personal" points on the COST chart only. Data,
#: not code, so a new plan or a revised allowance is an edit to the JSON.
PLAN_PRICING = HERE.parent / "plan-pricing.json"

W, H = 1180, 960
#: The right margin only has to hold the widest label that lands on the right
#: edge, not every label -- an earlier 300 left ~450px of dead space and squeezed
#: the plot into two thirds of the width.
#: T was 92 with an HTML legend floating above the plot. The legend now lives
#: inside the grid, so that headroom is dead space.
#: R dropped 56 -> 34 on 2026-10-01, once far-right labels were forced inward (see
#: `place_labels`). While two Claude labels took OUTWARD labels the margin had to hold
#: ~140px of text past the marker; with every label in the right quarter now pointing
#: inward, the only thing living out there is the axis's `+$` annotation. Those 22px go
#: to the data. Re-check the right edge after any change that lets a far-right label
#: escape outward again — the two are coupled.
#:
#: 🔴 RE-CHECKED 2026-11-18, when `Claude Fable 5.2` was seated at $26.54/task and took
#: the cost domain from $13.25 to $27.07. It is now the rightmost mark on chart 06 at 98%
#: of the axis, which is precisely the far-right case this comment warns about -- and
#: `place_labels` placed it INWARD, as designed, so R stayed at 34 and nothing escaped.
#: What the wider domain actually did was the opposite of a squeeze: it pulled every other
#: fleet point LEFT, which emptied the right quarter that used to be crowded. Verify by
#: rendering, not by reasoning: the two are still coupled.
L, R, T, B = 104, 34, 58, 104
PX0, PX1 = L, W - R
PY0, PY1 = T, H - B

#: Colour per access group, as CSS variables so each has a light AND a dark value.
#:
#: MEASURED contrast drove every choice. Pure yellow was asked for and is
#: unusable -- #ffd700 is 1.37:1 on the light background, against the 4.5:1 floor
#: this chart already had to fix once. A dark gold (#9a6a00, 4.61:1) still reads as
#: the yellow family and is legible; its dark-mode partner #e0a33c reads 7.86:1.
#: Every one of the eight values clears 4.5:1 in its own mode.
#:
#: Legend text is kept SHORT because it is drawn inside the plot in two columns;
#: the long form overran into the second column and was clipped.
GROUP_STYLE = {
    C.GATEWAY:     ("var(--g-gw)",  "square",   "enterprise gateway only"),
    C.BOTH:    ("var(--g-both)", "diamond",  "both inside & outside"),
    C.OUTSIDE: ("var(--g-out)",  "circle",   "paid, outside only"),
    C.LOCAL:   ("var(--g-loc)",  "triangle", "local, installed"),
    C.LOCAL_CANDIDATE: ("var(--g-loc)", "triangle", "local, could install"),
    # SERVED on-prem, free to us, nobody's to buy. Its own colour (`--g-onp`) because
    # it is a fifth access route, and a square because that is what "someone else's
    # server" has meant on this chart since the gateway got one.
    #
    # Colour MEASURED, same floor as every value above: light #b82418 reads 6.19:1 on
    # #fcfcfb, dark #ff7055 reads 6.39:1 on #1a1a19. Separation was measured too, not
    # eyeballed -- a seventh hue into a six-hue palette is where "it looks different to
    # me" stops being evidence. Its nearest neighbour is dE 47.2 (light, vs --g-out)
    # and 44.0 (dark, vs --g-out), both WIDER than the worst existing pair on the chart
    # (dE 38.3 light between --g-gw and --g-loc, 34.6 dark between --g-gw and --v-ds),
    # so it does not crowd the palette it joins.
    C.ONPREM: ("var(--g-onp)", "square", "on-prem, free to us"),
    # Square for a not-yet-served server; its own colour because it is not served yet.
    C.ONPREM_SOON: ("var(--g-hpc)", "square", "Coming soon"),
}
#: The frontier group is deliberately grey and semi-transparent: it is context for
#: our fleet, not a fourth thing competing for attention. Named separately from
#: GROUP_STYLE so it cannot be picked up by the fleet-drawing loop.
FRONTIER_COLOUR = "var(--mut)"

#: Access groups whose effort-ladder rungs get a VISIBLE label rather than a
#: hover-only tooltip. Every reachable group, which is every group `load_ladders`
#: can produce — it already excludes local models — so the scope is "a ladder we
#: can actually buy a rung on". The frontier's and the watched vendors' rungs are
#: not drawn as ladders at all, so nothing grey gains a label from this.
#:
#: 🔴 WHY THIS EXISTS, measured 2026-11-18. The owner deleted a Slack post whose
#: whole claim was that Fable 5.2 "strongly depends on the effort you use", partly
#: because the chart "had only a single Fable 5.2 indicator unlike our local
#: graphs". Both halves were true: rungs were drawn as `class="rung"` dots whose
#: effort lived ONLY in a `<title>` tooltip, so 84 rungs across 18 ladders carried
#: no visible text, and a chart sent to support a claim about effort named exactly
#: one effort setting. A grep for `· low` finds the tooltip and "proves" a label
#: that no reader can see — grep inside `<text>` content instead
#: (`tests/test_rung_labels.py` does).
RUNG_LABEL_GROUPS = frozenset(GROUP_STYLE) - {C.LOCAL}

#: WHICH reachable ladders get labelled rungs, as regexes on the fleet label.
#: Empty tuple = every ladder in `RUNG_LABEL_GROUPS`.
#:
#: 🔴 NARROWED TO THE FABLE LINES, and every wider scope was rendered and counted
#: at 1180x700 before this one was chosen. The figure that decides it is COLLISIONS
#: ON A FABLE 5.2 MARK OR LABEL, which must be zero on both charts — a chart sent to
#: support a claim about Fable's effort curve may not have that curve's labels sitting
#: under someone else's text. Overlapping label pairs, chart 06 / chart 07:
#:
#:     scope          rungs   pairs 06   pairs 07   Fable-5.2 collisions
#:     (base, none)       0    53 / 32    23 / 11   0 / 0
#:     Fable only        10    35         17        0 / 0      <- chosen
#:     all Claude        30    64         49        1 / 2
#:     all reachable     81   206        190        4 / 6
#:
#: (Two columns for the base because the least-overlap fallback below improves it on
#: its own; the right-hand figure is the one this commit ships.)
#:
#: The GPT ladders are the crowd: 51 of the 81 rungs are GPT tiers whose four- and
#: five-rung ladders interleave in one mid-plot band, and their labels collide with
#: each other and then with ours. Opus 5/5.5 and Sonnet 5/5.5 add 20 more rungs in the
#: same band, which is why even the all-Claude scope cannot keep Fable clean. Those
#: rungs keep their hover tooltip, exactly as before — nothing is lost, only unlabelled.
#:
#: Fable 5.1 is in scope with 5.2 deliberately: both are reachable, both are drawn, and
#: labelling one version's rungs while the other's stay anonymous dots is the kind of
#: asymmetry a reader reads as a data gap. It also costs nothing measurable (10 rungs
#: against 5: 35 pairs against 34 on chart 06).
#:
#: 🔴 Widening this is a MEASUREMENT, not a judgement: re-run the sweep in
#: `tests/test_rung_labels.py` and read the Fable collision count. Do not reason about
#: whether a region looks sparse — the brief for this change assumed Fable's rungs sat
#: in the empty right half, and `low` at $3.10 and `medium` at $3.80 are in fact inside
#: the busiest column on the chart.
RUNG_LABEL_LINES = (r"^Claude Fable\b",)

#: How a rung names itself on the plot.
#:
#: MEASURED at 1180x700, every form rendered and counted. The bare effort word
#: (`· low`, 36px) is the cheapest to place and the only one that cannot be read:
#: ten anonymous `· low` fragments on a chart with 17 ladders name no model, and
#: the one ladder the reader was sent to find is the one they cannot identify.
#: Dropping the vendor (`Fable 5.2 · low`) saves 24px and buys nothing — at the
#: chosen scope it measured WORSE (2 Fable collisions on chart 07 against 0).
#: The qualified form is ~146px, reads in isolation, and at the Fable-only scope
#: places clean on both charts. Full is the default.
#:
#: 🔴 A FALSE CHEAP ANSWER TO AVOID, measured here: an overlap count that greps the
#: SVG text for "Fable 5.2" scores the BARE wording 0 collisions on both charts,
#: because `· low` contains no model name. That is the instrument failing to see,
#: recorded as a clean result — the same class of defect as the tooltip grep in
#: LESSONS.md. Count by the model each label NAMES, never by its visible characters.
RUNG_LABEL_QUALIFIED = True
#: Spotlit vendors (`C.SPOTLIGHT_PATTERNS`): not ours, but drawn in their own colour
#: with a cross, the "unreachable" glyph, so colour says WHO and shape says NOT OURS.
SPOTLIGHT_STYLE = {"DeepSeek": "var(--v-ds)"}
#: Linear dollars. Few and coarse on purpose -- at 3x font size only a handful
#: of tick labels fit without colliding.
#: Per-axis configuration. The whole renderer works off `p.x`, so a second chart is
#: produced by PROJECTING the x fields onto a different measure rather than by
#: copying the generator -- which is how the three older charts in this repo drifted
#: apart from each other.
#: \uD83D\uDD34 `vfmt` and `aria` exist because the TICK formatter alone is not enough. Both
#: charts are rendered by projecting `p.x` onto a different measure, but every tooltip
#: and the aria-label used to hardcode `${x}/task`. Chart 07 therefore printed
#: "$2,160.2513/task" for a point that sits at 36 MINUTES -- the right position with a
#: label off by 60x and in the wrong dimension, on 222 of its 223 tooltips. A projected
#: axis has to carry its own value formatter, or the projection silently lies in text.
#: `vfmt` takes (value, decimals) so a caller can keep the precision it wants.
AXES = {
    "cost": dict(
        out="06-intelligence-vs-cost.html",
        title="Performance vs. Cost (not response time)",
        axis="cost per task (USD)",
        # Extended to $26 on 2026-11-18, when seating Claude Fable 5.2 Max ($26.54/task,
        # 2.6x the next dearest thing we reach) took the domain from $13.25 to $27.07.
        # A tick list that stopped at $20 left the dearest 26% of the axis unlabelled, so
        # the reader had no gridline to read the headline point against. The $2 step is
        # KEPT rather than coarsened: at this domain the ticks sit 77px apart and the
        # widest label ("$26") measures ~43px at the 25px tick font, so they do not
        # collide. Re-measure both if the domain grows again.
        ticks=(0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26),
        fmt=lambda v: f"${v:g}",
        vfmt=lambda v, d=2: f"${v:,.{d}f}/task",
        vbare=lambda v, d=2: f"${v:,.{d}f}",
        aria="USD cost per task",
        icon="+$", icon_cls="dirn cash",
    ),
    "time": dict(
        out="07-intelligence-vs-time.html",
        title="Performance vs. Response Time (not cost)",
        axis="end-to-end time per task (minutes)",
        ticks=tuple(range(0, 14401, 1200)),
        fmt=lambda v: f"{v / 60:g}",
        # Seconds in, minutes out: the stored value is seconds, the axis is minutes,
        # so a tooltip that echoed the raw number would disagree with the gridline
        # the reader is looking at.
        #
        # Decimals are CLAMPED to 1, ignoring the caller's request. The cost sites ask
        # for up to 4 because a local model's cost is fractions of a cent, but the same
        # 4 on minutes reads "36.0042 min" -- five significant figures on a number
        # whose own uncertainty bar spans 21 to 62 minutes. Precision the measurement
        # does not have is a false claim, whatever the axis it came from.
        vfmt=lambda v, d=2: f"{v / 60:,.1f} min/task",
        vbare=lambda v, d=2: f"{v / 60:,.1f}",
        aria="end-to-end minutes per task",
        icon="+\u23F1", icon_cls="dirn clock",
    ),
}
TICKS = AXES["cost"]["ticks"]

#: Where the provenance stamp sits: the LOWER-RIGHT corner, BELOW the plot, outside the
#: axes entirely.
#:
#: 🔴 It used to live inside the plot's top-right, reserved as a 438x24 collision box.
#: Review feedback: the attribution line belongs outside the graph so it has nothing
#: to do with setting axes. It was setting them — a reserved box that large in the top-right pushes labels down
#: and left, which is how the dearest models ended up needing the space the right margin
#: was holding open. Provenance is metadata about the chart, not a mark on it, so it has
#: no business competing with the data for room. Outside the plot it reserves nothing.
STAMP_XY = (W - 6, H - 8)


def esc(s: object) -> str:
    return html.escape(str(s), quote=True)


def _base(name: str) -> str:
    """The model name with its effort/mode parenthetical removed."""
    return name.split(" (")[0]


def short_name(name: str) -> str:
    """Shorten an AA row name for display, keeping the effort setting.

    AA named a row "Claude Opus 5.5 (Adaptive Reasoning, Xhigh Effort, Default
    Fallback)" until 2026-10 and "Claude Opus 5.5 (Xhigh, Default Fallback)" since -- up to 62 characters, of which about 12 carry information here. Drawn
    in full, the frontier labels dominate the plot they are meant to give context
    to. The effort word is KEPT because it is the whole point of those rows: the
    same model at a different effort is a different point on this chart.

    The full name always survives in the tooltip, so nothing is lost.
    """
    if " (" not in name:
        return name
    base, _, rest = name.partition(" (")
    rest = rest.rstrip(")")
    m = re.search(r"(\w+)\s+Effort", rest)
    if m:
        return f"{base} · {m.group(1).lower()}"
    # AA dropped "Adaptive Reasoning" and "Effort" between 2026-09-30 and
    # 2026-10-16: "(Non-reasoning, High)" must still shorten to its effort word.
    m = re.search(r"\b(low|medium|high|xhigh|max)\b", rest, re.I)
    if m:
        return f"{base} · {m.group(1).lower()}"
    first = rest.split(",")[0].strip()
    # A bare mode or effort word ("max", "low", "Non-reasoning") is already short.
    return f"{base} · {first.lower()}" if len(first) <= 14 else base


def rung_label(name: str) -> str:
    """An effort rung's visible label: `Claude Fable 5.2 · low`, or `· low` bare.

    `short_name` already produces the qualified form; this exists to name the
    choice between the two and to guarantee the effort word is never dropped.
    A row whose effort `short_name` cannot find is a ladder bug upstream in
    `costmap._effort_rank` (which would not have returned a rank), so it raises
    rather than drawing an unnamed dot that looks labelled.
    """
    full = short_name(name)
    if " · " not in full:
        raise ValueError(f"{name!r} is on an effort ladder but carries no effort "
                         "word; costmap._effort_rank and short_name disagree")
    return full if RUNG_LABEL_QUALIFIED else "· " + full.split(" · ", 1)[1]


#: Quantisation suffixes stripped from an INSTALLED model's chart label.
#:
#: Owner, 2026-11-06: "yes you may drop postfix." The full id always survives in the
#: tooltip, so nothing is lost by it.
#:
#: WHY IT MATTERS, measured 2026-11-05: frontier rows go through `short_name` while the
#: installed fleet carried its full repo id, so OUR OWN models had the widest label
#: boxes on the chart and lost the anti-collision search to the grey context they exist
#: to stand out against. `K2-Horizon-MoVA-36B-A4B-8bit` -- the best-scoring model on
#: this machine -- needed a 177px leader line on chart 06 (the longest of anything we
#: own) and on chart 07 was placed 253px from its marker with NO leader at all. The
#: owner could not find it on either chart.
#:
#: 🔴 The suffix is DISPLAY-ONLY. Two of our rows are the same weights at different
#: quantisations (`Qwen3.8-27B-8bit` and `Qwen3.8-27B-OBLITERATED-OptiQ-4bit`), so
#: stripping the bit-width alone would collide them into one name. Order matters: the
#: longest matching suffix wins, and `-OBLITERATED-OptiQ-4bit` keeps its variant word.
QUANT_SUFFIXES = ("-OptiQ-4bit", "-MLX-4bit", "-8bit", "-4bit")


def fleet_label(label: str) -> str:
    """An installed model's label with its quantisation suffix removed.

    Collision-safe by construction: a test asserts the shortened labels of
    `costmap.LOCAL_FLEET` are still distinct, so a future install that would alias
    another row fails rather than silently drawing two models under one name.
    """
    for suf in QUANT_SUFFIXES:
        if label.endswith(suf):
            short = label[: -len(suf)]
            # "...-OBLITERATED-OptiQ" keeps the variant word; only the bit-width goes.
            return short or label
    return label


def load_plans(fleet, path=PLAN_PRICING):
    """Resolve each plan entry against its anchor's AA cost. An absent file draws none.

    Returns (plan, anchor, x, x_lo, x_hi). x = API $/task x plan price / API-equivalent
    monthly spend; a LARGER spend is a SMALLER effective cost, so the range flips.
    """
    if not path.exists():
        return []
    out = []
    by_aa = {p.aa_name: p for p in fleet if p.aa_name}
    for pl in json.loads(path.read_text())["plans"]:
        a = by_aa.get(pl["anchor_aa_name"])
        if a is None or not a.x:
            raise KeyError(f"{pl['label']!r} anchors to {pl['anchor_aa_name']!r}, "
                           "which is not in the fleet; refusing to place it by hand")
        price = float(pl["plan_usd_per_month"])
        lo, hi = sorted(a.x * price / float(v) for v in pl["api_equiv_range"])
        out.append((pl, a, a.x * price / float(pl["api_equiv_usd_per_month"]), lo, hi))
    return out


# --------------------------------------------------------------------- scales --

def make_scales(pts, fleet):
    """LINEAR cost axis, on the owner's instruction (2026-09-30).

    A log axis is legible but misrepresents the thing being decided: it makes a
    $7.60 model look about three times a $0.005 one when it is fifteen hundred
    times. Linear tells the truth about ratios and pays for it by crushing
    everything under about $0.30 against the left edge -- which is itself the
    honest picture, since on a true cost scale the cheap tiers really are almost
    indistinguishable from free.
    """
    # The maximum comes from the MARKERS only (owner, 2026-10-01). Including the
    # upper end of every uncertainty band let the single widest band set the scale
    # and squeezed everyone else; bands now run off the right edge and are clipped
    # there, with the clipped end drawn OPEN so it cannot read as a measured bound.
    #
    # 🔴 And a BACKGROUND point may not stretch the axis past our own fleet. One grey
    # dot -- `Claude Fable 5 (… Opus 4.8 Fallback)` at $8.75, unlabelled, not reachable --
    # was setting `hi` to $9.10 while every model this chart is about ends at $7.63. That
    # lone outlier was 15% of the axis, which is most of the right-hand whitespace the
    # owner objected to twice. The domain now ends just past the FLEET, and background
    # points beyond it are clamped to the edge and drawn clipped-open, the same
    # convention the uncertainty bands already use for running off the right.
    ours = [p.x for p in fleet if p.x and p.x > 0]
    bg = [p.x for p in pts if p.x and p.x > 0]
    if not ours:
        raise ValueError("no fleet point carries a cost; the x axis has nothing to scale")
    # Background still counts where it sits INSIDE our range -- it is only the tail
    # beyond us that is refused a vote. 1.02, not 1.04: the last tick plus a hair.
    lo, hi = 0.0, max(ours + [x for x in bg if x <= max(ours)]) * 1.02
    ys = [p.y for p in pts] + [p.y for p in fleet]
    # Floor of 60, not 70. The data maxes at ~57.6, so a 70 floor left 17.7% of
    # the plot height empty above every mark -- space taken straight out of the
    # local cluster, which is where the label placer was running out of room.
    ytop = max(60.0, math.ceil(max(ys) / 10.0) * 10.0)

    def sx(v: float) -> float:
        return PX0 + (max(v, 0.0) - lo) / (hi - lo) * (PX1 - PX0)

    def sy(v: float) -> float:
        return PY1 - (v / ytop) * (PY1 - PY0)

    return sx, sy, lo, hi, ytop


# --------------------------------------------------------------------- marks --

def mark(cx: float, cy: float, shape: str, colour: str, tier: str,
         r: float = 6.0) -> str:
    """One marker. Fill carries provenance; shape carries the group."""
    solid = tier == C.MEASURED
    fill = colour if solid else "var(--s)"
    dash = ' stroke-dasharray="2.6 2"' if tier == C.OUR_ESTIMATE else ""
    # Same weight for both. A heavier ring on the hollow (estimate) glyphs made
    # them read as prominently as measured ones; the empty fill already carries
    # the distinction.
    sw = 1.6
    common = (f'fill="{fill}" stroke="{colour}" stroke-width="{sw}"{dash}')
    if shape == "square":
        s = r * 1.8
        return (f'<rect x="{cx - s / 2:.1f}" y="{cy - s / 2:.1f}" '
                f'width="{s:.1f}" height="{s:.1f}" rx="1.2" {common}/>')
    if shape == "triangle":
        a = r * 1.25
        return (f'<polygon points="{cx:.1f},{cy - a:.1f} '
                f'{cx + a:.1f},{cy + a * 0.82:.1f} '
                f'{cx - a:.1f},{cy + a * 0.82:.1f}" {common}/>')
    if shape == "diamond":
        a = r * 1.15
        return (f'<polygon points="{cx:.1f},{cy - a:.1f} {cx + a:.1f},{cy:.1f} '
                f'{cx:.1f},{cy + a:.1f} {cx - a:.1f},{cy:.1f}" {common}/>')
    if shape == "star":
        # A DERIVED point: plan price over API-equivalent spend. Its own glyph so it
        # cannot be read as a model AA measured.
        pts = []
        for i in range(10):
            rr = r * 1.35 if i % 2 == 0 else r * 0.58
            a = math.pi / 2 + i * math.pi / 5
            pts.append(f"{cx + rr * math.cos(a):.1f},{cy - rr * math.sin(a):.1f}")
        return f'<polygon points="{" ".join(pts)}" {common}/>'
    if shape == "cross":
        # The frontier we cannot reach. Diamond moved to the both-ways group, and
        # an x-shape reads as "not available" rather than as another category.
        a = r * 0.85
        return (f'<path d="M{cx - a:.1f},{cy - a:.1f}L{cx + a:.1f},{cy + a:.1f}'
                f'M{cx + a:.1f},{cy - a:.1f}L{cx - a:.1f},{cy + a:.1f}" '
                f'fill="none" stroke="{colour}" stroke-width="1.9"/>')
    return f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" {common}/>'


def place_labels(items, sy_top, sy_bot, reserved=()):
    """Greedy anti-collision: keep the text off the other text AND off the bars.

    Labels are the whole reason a scatter becomes unreadable, and this repo has
    shipped two charts with colliding text by not rendering before committing.
    Candidates run right, left, then above/below, and a label that cannot be
    placed anywhere is still drawn -- silently dropping one would hide a model
    the chart exists to show.

    Each item carries the horizontal extent of its uncertainty bar, and labels
    anchor OUTSIDE that extent rather than beside the marker. Anchoring at the
    marker put the bar through the middle of the text, which rendered as a
    strikethrough on all six local models and all three Novas -- caught only by
    looking at the picture.
    """
    # Seeded with the MARKER boxes, not just other labels. Without them a label
    # can land squarely on someone else's dot -- a grey frontier label sat on the
    # Fable marker, which reads as a rendering bug rather than a tight fit.
    placed: list[tuple[float, float, float, float]] = list(reserved)
    protected: set[tuple[float, float, float, float]] = set()
    out = []

    def free(box):
        x0, y0, x1, y1 = box
        for q in placed:
            if x0 < q[2] + 9 and q[0] < x1 + 9 and y0 < q[3] + 2 and q[1] < y1 + 2:
                return False
        return True

    # Sorted by PRIORITY first, then y. Our own fleet claims its positions before
    # the frontier context does; otherwise a grey reference label can displace the
    # label of a model the chart exists to show.
    for prio, cx, cy, text, colour, bar_lo, bar_hi, cls in sorted(
            items, key=lambda t: (t[0], t[2])):
        # `lbr` (an effort rung) is 9px mono against `lb`'s 10.5, so it must not be
        # measured at the default 5.8 px/char -- 81 of them overstated by 5% each is
        # 81 boxes claiming room they do not need, which moves other labels for nothing.
        w = {"lb": 6.35, "reflbl": 7.0, "lbr": 5.45}.get(cls, 5.8) * len(text) + 6
        # 16, not 13: bar boxes are now reserved (including this point's own), and
        # 16 clears its cap given the 9px pad in free().
        rx, lx = bar_hi + 16, bar_lo - 16 - w
        # Points in the right quarter of the plot are labelled INWARD, so a cluster
        # at the dear end does not force a wide empty right gutter.
        far_right = cx > PX0 + 0.72 * (PX1 - PX0)
        # Finer steps and a longer ladder than the first version, which ran out of
        # candidates inside the local cluster -- six models sit within a narrow
        # band of both axes there, and the fallback drew them on top of each other.
        ladder = (0, -12, 12, -24, 24, -36, 36, -48, 48, -62, 62,
                  -76, 76, -92, 92, -110, 110, -130, 130, -152, 152,
                  -176, 176, -202, 202, -230, 230)
        # A rung label (`lbr`) is 9px against `lb`'s 10.5 and sits ON a ladder line
        # whose own segments are reserved, so the 12px first step steps straight over
        # every gap its smaller box would have fitted. Extra rows at 6-84px, for that
        # class only, so the other 60-odd labels keep the exact candidate order they
        # were tuned on. MEASURED: this is what takes the Fable rung labels from 2
        # collisions on chart 07 to 0; without it the denser rows are not available
        # and the least-overlap fallback below has to settle for an overlap.
        if cls == "lbr":
            ladder = tuple(sorted(set(ladder) | {-6, 6, -9, 9, -16, 16, -20, 20,
                                                 -28, 28, -32, 32, -42, 42,
                                                 -55, 55, -68, 68, -84, 84},
                                  key=lambda d: (abs(d), d)))
        inward = [(lx, cy + 3.6 + dy, "end") for dy in ladder]
        outward = [(rx, cy + 3.6 + dy, "start") for dy in ladder]
        # CENTRED slots, directly above and below the marker. Needed for a point whose
        # label is wider than the gap to the plot edge: a left-edge point has NO legal
        # inward slot (`lx` lands at negative x and every inward candidate is rejected
        # out of hand), so a blocked outward row sent it down the whole ladder.
        # Measured 2026-11-05: that is how `K2-Horizon-MoVA-36B-A4B-8bit` -- the
        # best-scoring model on this machine -- ended up 177px from its own marker with
        # the longest leader line of anything we own, which the owner read as the model
        # being absent from the chart. A label 14px above its triangle needs no leader
        # at all.
        # CLAMPED into the plot, not merely centred: a centred slot for a 152px label
        # on a marker 23px from the left edge still starts at x=51 and is rejected by
        # the same x-bound test. Clamping keeps the row and gives up only the exact
        # centring, which no reader is measuring.
        centred = [(min(max(cx - w / 2, L - 2), W - 6 - w), cy + 3.6 + dy, "start")
                   for dy in (-15, 17, -27, 29)]
        if far_right:
            # 🔴 ALL inward slots before ANY outward one. Interleaving them by `dy`
            # was the defect: an outward slot 12px up outranked an inward slot 12px
            # down, so `Claude Fable 5.1` and `Claude Sonnet 5.5` -- at 87% of the
            # axis -- both took outward labels, and the ~140px they needed past the
            # marker is what forced the wide right margin. A far-right point going
            # outward should be a last resort, not a coin toss with the next row.
            cands = inward + outward
        else:
            cands = [c for pair in zip(outward, inward) for c in pair]
        # Tried after the first few same-row slots (so an uncluttered point still
        # labels beside its marker, which reads best) but BEFORE the long descent.
        cands = cands[:6] + centred + cands[6:]
        if cls == "lbr":
            # Rows slid 30-90px along x, tried only after every on-axis row failed. A
            # rung sits ON its ladder's polyline, whose segments are reserved, so the
            # rows directly beside the dot can all be blocked while a row one label-
            # width along is clear. MEASURED 2026-11-25: without these the time chart's
            # `Claude Fable 5.2 · medium` fell back onto `Claude Fable 5.1`.
            cands += [(tx + sx_, ty, a) for sx_ in (30, -30, 60, -60, 90, -90)
                      for tx, ty, a in (inward + outward)]
            # Then outward rows up to 300px along, for the crowded top-left of the time
            # chart where every nearer row is taken; the leader line carries the link.
            cands += [(tx + sx_, ty, a) for sx_ in (120, 160, 200, 250, 300)
                      for tx, ty, a in outward[:9]]
        # 🔴 MEASURED 2026-11-17, and recorded here because it looks like the K2
        # Horizon defect above and is NOT the same thing. `Inkling 2 Small (free)`
        # is pinned at x=0 (an unpriced point, see `costmap.ONPREM_BILLED_USD_PER_TASK`)
        # and takes a 203px leader. That is not the placer giving up early: a grid
        # search over the whole plot, at four label widths from 82px to 146px, found
        # NO free slot nearer than 202px in y -- the left-edge column is solid with
        # the local cluster's markers and the frontier polyline's own reservation
        # boxes, which are deliberate. Shortening the text does not help and neither
        # does extending the centred ladder; both were tried and measured. The leader
        # line is the mechanism for exactly this case. Do not "fix" it by widening
        # these candidate lists without first re-running that search, or the cost is
        # 28 other labels moving for nothing.

        chosen = None
        # The best REJECTED candidate, by overlapped area. See the fallback below.
        least = None
        for tx, ty, anchor in cands:
            # +6, not +26: the x tick numbers sit just below the axis and are not
            # in the collision list, so the old slack was one data change from a
            # collision.
            if ty < sy_top + 8 or ty > sy_bot + 6:
                continue
            # Horizontal bounds too. The left bound is the PLOT edge, not the
            # canvas edge: a canvas-edge bound still let the longest local label
            # sit in the axis margin, on top of the rotated y-axis title and the
            # tick numbers, neither of which is in the collision list.
            if tx < L - 2 or tx + w > W - 6:
                continue
            box = (tx, ty - 12, tx + w, ty + 5) if cls == "reflbl" else (tx, ty - 9, tx + w, ty + 3)
            if free(box):
                placed.append(box)
                if cls == "lbr":
                    protected.add(box)
                chosen = (tx, ty, anchor)
                break
            # Not free — but remember how badly. Area, not a count: a 4px clip of one
            # neighbour is a tight fit, two labels sharing 900px² is unreadable, and a
            # pair count cannot tell them apart.
            # A rung label (`lbr`, the Fable effort curve) counts 1000x for any OTHER
            # class (a rung's own fallback stays unweighted, or it trades a rung for a
            # fleet label such as `Claude Fable 5.1`): a context label forced into the fallback must land on anything before it lands on
            # the curve the chart exists to carry. MEASURED 2026-11-25: unweighted, the
            # watched `DeepSeek V4.1 Flash 1017 · high` fell back 127px up onto
            # `Claude Fable 5.2 · low` (tests/test_rung_labels.py).
            area = sum(max(0.0, min(box[2], q[2]) - max(box[0], q[0]))
                       * max(0.0, min(box[3], q[3]) - max(box[1], q[1]))
                       * (1000.0 if q in protected and cls != "lbr" else 1.0)
                       for q in placed)
            if least is None or area < least[0]:
                least = (area, (tx, ty, anchor), box)
        if chosen is None:
            # 🔴 THE LEAST-OVERLAPPED LEGAL SLOT, not the marker's own row.
            #
            # The old fallback drew the label at `(bar_hi + 16, cy + 3.6)` whatever was
            # already there — the one position guaranteed to be occupied, since the
            # first candidate tried IS that position and it was rejected. MEASURED
            # 2026-11-18: 50 labels took that fallback on chart 06 and it is where
            # essentially all of the chart's label collisions came from. Choosing the
            # least-overlapped candidate instead, with no other change, took
            # overlapping label pairs from 53 to 32 on chart 06 and 23 to 11 on chart
            # 07 — a bigger improvement than any of the label-scope options that were
            # tried, and it is why adding ten rung labels still lands below the base.
            #
            # Every candidate here already passed the plot-bounds tests, so this can
            # only pick a slot inside the axes. `least` is None only when the candidate
            # list was wholly out of bounds (a point against an edge with a label wider
            # than the plot); that case keeps the old in-place behaviour, because a
            # label drawn off-canvas is worse than one drawn over a neighbour.
            if least is not None:
                chosen, box = least[1], least[2]
            else:
                chosen = (rx, cy + 3.6, "start")
                box = (chosen[0], chosen[1] - 9, chosen[0] + w, chosen[1] + 3)
            placed.append(box)
            if cls == "lbr":
                protected.add(box)
        tx, ty, anchor = chosen
        ax = tx if anchor == "start" else tx + w
        # Attach a leader to the BAR END the label sits next to, not to the
        # marker -- a leader from the marker would cross its own bar.
        attach = bar_hi if anchor == "start" else bar_lo
        out.append((ax, ty, anchor, text, colour, attach, cy, cls))
    return out


# ---------------------------------------------------------------------- build --

def build(published, fleet, frontier, ladders, watch, summary, spec,
          spot=None, plans=()) -> str:
    spot = spot or {}
    sx, sy, xlo, xhi, ytop = make_scales(published, fleet)
    # Both the fleet and the named frontier come out of the background cloud, or
    # they would be drawn twice -- once faint, once solid, half a pixel apart.
    aa_shown = ({p.aa_name for p in fleet if p.aa_name}
                | {p.label for p in frontier}
                | {r.aa_name for v in ladders.values() for r in v if r.aa_name}
                | {p.label for p in watch}
                | {p.label for v in spot.values() for p in v})
    parts: list[str] = []
    # Index generations. A v4 score and a v5 score are different measurements and
    # the redefinition moved every shared row DOWN, so a carried-forward v4 point
    # sits falsely HIGH beside a v5 one. Off-generation points are kept (dropping a
    # model we can reach would be worse) but drawn faded and labelled in the tooltip.
    cur_ver = C.current_index_version(list(published) + list(fleet))
    n_off = sum(1 for p in fleet if C.off_generation(p, cur_ver))

    # The x measure is named from the axis spec, not hardcoded: this label said "USD
    # cost per task" on the TIME chart, so a screen reader was told the time chart was
    # a cost chart.
    vfmt, vbare = spec["vfmt"], spec["vbare"]
    parts.append(f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="'
                 'Artificial Analysis Intelligence Index against '
                 f'{esc(spec["aria"])}'
                 ', with the models reachable on the enterprise gateway, outside it, on an '
                 'on-prem shared service and on this machine highlighted and all other '
                 'models faded">')

    # grid + axes
    for v in range(0, int(ytop) + 1, 10):
        y = sy(v)
        parts.append(f'<line x1="{PX0}" y1="{y:.1f}" x2="{PX1}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{PX0 - 10}" y="{y + 3.6:.1f}" class="tick" '
                     f'text-anchor="end">{v}</text>')
    for t in spec['ticks']:
        if not (xlo <= t <= xhi):
            continue
        x = sx(t)
        lab = spec["fmt"](t)
        parts.append(f'<line x1="{x:.1f}" y1="{PY0}" x2="{x:.1f}" y2="{PY1}" class="grid"/>')
        parts.append(f'<text x="{x:.1f}" y="{PY1 + 20}" class="tick" '
                     f'text-anchor="middle">{lab}</text>')

    label_items = []
    # Reserved regions no label may occupy. The legend's footprint, then the
    # frontier polyline, then (in the loops below) every marker and every bar.
    # The provenance stamp is NOT reserved here any more: it sits below the plot, outside
    # the axes (see STAMP_XY), so it cannot collide with a label and must not be allowed
    # to displace one. Reserving 438x24 of the top-right corner for it was costing the
    # dearest models the room they then took out of the right margin.
    marker_boxes: list[tuple[float, float, float, float]] = [
        (PX1 - 460, PY1 - 118, PX1 - 44, PY1 - 20)]

    # the frontier, over the published field only
    front = C.pareto(published)
    if len(front) > 1:
        d = " ".join(f"{sx(p.x):.1f},{sy(p.y):.1f}" for p in front)
        parts.append(f'<polyline points="{d}" class="front"/>')
        # No annotation on the line. It was neither visible nor useful at this size
        # (owner, 2026-09-30); the legend already names the dotted curve.
        # Labels carry an opaque background halo (paint-order:stroke), so one
        # crossing the line punches a ragged gap in it. Four labels were cutting
        # the frontier's top-right terminus -- the exact segment the annotation
        # points at -- which reads as a broken line, not a tight fit.
        for a, b in zip(front, front[1:]):
            ax, ay, bx, by = sx(a.x), sy(a.y), sx(b.x), sy(b.y)
            for i in range(9):
                t = i / 8
                px, py = ax + (bx - ax) * t, ay + (by - ay) * t
                marker_boxes.append((px - 3, py - 3, px + 3, py + 3))

    # --- background: everything else, faded and unlabelled
    #
    # A point beyond the domain is CLAMPED to the right edge and marked, not dropped:
    # the axis no longer lets the background tail set the scale (see `scales`), and
    # silently deleting a model the cloud is supposed to represent would misstate how
    # far the field extends. Its tooltip carries the real figure.
    parts.append('<g class="bg">')
    offscale = 0
    for p in published:
        if p.aa_name in aa_shown:
            continue
        beyond = p.x > xhi
        if beyond:
            offscale += 1
        cx = min(sx(p.x), PX1 - 1)
        off = C.off_generation(p, cur_ver)
        cls = " ".join(c for c, on in (("offscale", beyond), ("offgen", off)) if on)
        parts.append(f'<circle cx="{cx:.1f}" cy="{sy(p.y):.1f}" r="4.2"'
                     + (f' class="{cls}"' if cls else '')
                     + f'><title>{esc(p.label)}\nindex {p.y:.1f} · {vfmt(p.x, 2)}'
                     + ('\n⟶ beyond the axis, clamped to the edge' if beyond else '')
                     + (f'\nindex {p.index_version}, not {cur_ver}: not comparable' if off else '')
                     + '</title></circle>')
    parts.append('</g>')

    # --- watched vendors: grey and transparent like the cloud they came out of,
    # but LABELLED. They are context for who is catching up, not options.
    parts.append('<g class="watch">')
    for p in watch:
        cx, cy = sx(p.x), sy(p.y)
        parts.append(
            f'<g><title>{esc(p.label)}\nindex {p.y:.1f} · {vfmt(p.x, 3)}\n'
            f'watched, not available to us</title>'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.0"/></g>')
        label_items.append((2, cx, cy, short_name(p.label), FRONTIER_COLOUR,
                            cx, cx, "lbf"))
        marker_boxes.append((cx - 5, cy - 5, cx + 5, cy + 5))
    parts.append('</g>')

    # --- spotlit vendors: their own colour, labelled like our fleet
    parts.append('<g class="spot">')
    for vendor, pts in spot.items():
        colour = SPOTLIGHT_STYLE[vendor]
        for p in pts:
            cx, cy = sx(p.x), sy(p.y)
            parts.append(
                f'<g><title>{esc(p.label)}\nindex {p.y:.1f} · {vfmt(p.x, 3)}\n'
                f'latest {esc(vendor)}, not available to us</title>'
                f'{mark(cx, cy, "cross", colour, C.MEASURED, r=5.0)}</g>')
            label_items.append((1, cx, cy, short_name(p.label), colour,
                                cx, cx, "lb"))
            marker_boxes.append((cx - 6, cy - 6, cx + 6, cy + 6))
    parts.append('</g>')

    # --- the frontier we are not on: named, but grey and recessive
    parts.append('<g class="frontier">')
    parts.append('<g class="frontier">')
    for p in frontier:
        cx, cy = sx(p.x), sy(p.y)
        parts.append(
            f'<g><title>{esc(p.label)}\nindex {p.y:.1f} · {vfmt(p.x, 4)}\n'
            f'on the frontier — the best score available at this price</title>'
            f'{mark(cx, cy, "cross", FRONTIER_COLOUR, C.MEASURED, r=4.6)}</g>')
        label_items.append((1, cx, cy, short_name(p.label), FRONTIER_COLOUR,
                            cx, cx, "lbf"))
        marker_boxes.append((cx - 5.5, cy - 5.5, cx + 5.5, cy + 5.5))
    parts.append('</g>')

    # Base names that appear in BOTH our fleet and the frontier. Only these need
    # their effort setting spelled out to stay distinguishable.
    twinned = {_base(p.label) for p in frontier} & {
        _base(p.aa_name) for p in fleet if p.aa_name}

    # --- effort ladders: the same model at settings we do not route
    parts.append('<g class="lad">')
    for lbl, rungs in ladders.items():
        colour = GROUP_STYLE[rungs[0].group][0]
        d = " ".join(f"{sx(r.x):.1f},{sy(r.y):.1f}" for r in rungs)
        parts.append(f'<polyline points="{d}" class="ladder" stroke="{colour}"/>')
        # Reserve the LADDER LINE as an obstacle, not just its rung dots. Labels
        # carry an opaque halo, so one crossing a line punches a gap in it -- the
        # green Claude ladder was being cut by "Claude Opus 5". The frontier
        # polyline was already reserved; these were not.
        for a, b in zip(rungs, rungs[1:]):
            ax, ay, bx, by = sx(a.x), sy(a.y), sx(b.x), sy(b.y)
            for i in range(7):
                t = i / 6
                marker_boxes.append((ax + (bx - ax) * t - 3, ay + (by - ay) * t - 3,
                                     ax + (bx - ax) * t + 3, ay + (by - ay) * t + 3))
        label_rungs = (rungs[0].group in RUNG_LABEL_GROUPS
                       and (not RUNG_LABEL_LINES
                            or any(re.search(pat, lbl) for pat in RUNG_LABEL_LINES)))
        for r in rungs:
            rx, ry = sx(r.x), sy(r.y)
            parts.append(
                f'<g class="rung"><title>{esc(short_name(r.label))}\n'
                f'index {r.y:.1f} · {vfmt(r.x, 3)}\n'
                f'same model as {esc(lbl)}, cheaper effort setting</title>'
                f'<circle cx="{rx:.1f}" cy="{ry:.1f}" r="2.6" fill="{colour}"/></g>')
            marker_boxes.append((rx - 3.5, ry - 3.5, rx + 3.5, ry + 3.5))
            # A VISIBLE effort label, not only the tooltip above (see
            # RUNG_LABEL_GROUPS for the deleted-Slack-post reason).
            #
            # Priority 0.8: AFTER our routed fleet and its "best local" tags, which
            # keep every position they had, and BEFORE the grey frontier and the
            # watched cloud, which are context. A rung is ours; it is just not the
            # setting we route. Adding 81 labels at fleet priority would have let an
            # unrouted rung displace the label of the model it is a rung OF.
            #
            # Anchored on the rung dot with no bar extent (a rung carries no
            # uncertainty: it is one measured AA row), so `place_labels` treats
            # bar_lo == bar_hi == rx and labels beside the dot.
            if label_rungs:
                label_items.append((0.8, rx, ry, rung_label(r.label), colour,
                                    rx, rx, "lbr"))
    parts.append('</g>')

    # --- foreground
    parts.append('<g class="fg">')
    for p in sorted(fleet, key=lambda p: p.group):
        colour, shape, _ = GROUP_STYLE[p.group]
        cx, cy = sx(p.x), sy(p.y)
        off_gen = C.off_generation(p, cur_ver)

        # `basis` is written by `costmap` for the COST axis ("x is electricity +
        # amortised hardware ..."), so on the time chart it describes a quantity this
        # tooltip is not showing. Say which axis it belongs to rather than reprinting
        # it as if it explained the number above.
        basis = p.basis
        if spec.get("aria") != AXES["cost"]["aria"] and basis.startswith("x is "):
            basis = "cost basis (see the cost chart): " + basis[5:]
        # An unpriced point has no position on THIS axis, so the tooltip must not
        # print one. `vfmt` would read "$0.0000/task", which is our invoice and not a
        # cost per task, and a reader comparing it with the dot beside it would be
        # comparing a price with the absence of one.
        tip = (f"{p.label}\nindex {p.y:.1f}"
               + (f" (range {p.y_lo:.1f}–{p.y_hi:.1f})" if p.has_y_range else "")
               + ("\nNO COST POSITION: free to us, so this mark sits on the axis "
                  "origin and is left out of every price comparison on this chart"
                  if p.x_unpriced else
                  f"\n{vfmt(p.x, 4)}"
                  + (f" (range {vbare(p.x_lo, 4)}–{vbare(p.x_hi, 4)})"
                     if p.has_x_range else ""))
               + f"\n{p.tier.replace('_', ' ')}: {basis}"
               + (f"\nINDEX {p.index_version}, not {cur_ver}: this score is on an "
                  "older scale and reads high against current-index points"
                  if off_gen else ""))
        parts.append(f'<g{" class=offgen" if off_gen else ""}>'
                     f'<title>{esc(tip)}</title>')

        if p.has_x_range:
            x0, x1 = sx(p.x_lo), sx(p.x_hi)
            clipped_hi, clipped_lo = x1 > PX1, x0 < PX0
            x0, x1 = max(x0, PX0), min(x1, PX1)
            parts.append(f'<line x1="{x0:.1f}" y1="{cy:.1f}" x2="{x1:.1f}" '
                         f'y2="{cy:.1f}" class="bar" stroke="{colour}"/>')
            # A cap asserts "the interval ends here". Omit it on an end that ran off
            # the plot, so a clipped band reads as continuing rather than as bounded.
            for xe, clip in ((x0, clipped_lo), (x1, clipped_hi)):
                if clip:
                    continue
                parts.append(f'<line x1="{xe:.1f}" y1="{cy - 3.5:.1f}" '
                             f'x2="{xe:.1f}" y2="{cy + 3.5:.1f}" class="bar" '
                             f'stroke="{colour}"/>')
        if p.y_haircut is not None:
            yh = sy(p.y_haircut)
            parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{cx:.1f}" '
                         f'y2="{yh:.1f}" class="cut" stroke="{colour}"/>')
            # A CAP, not a second marker. Drawn as a full glyph this produced eight
            # green triangles under a header that says six local models -- a stated
            # count the reader could contradict by counting. It also had to pick a
            # provenance style, and whichever it picked disagreed with either the
            # legend or the caveat text. A cap is unambiguously the end of the stub.
            parts.append(f'<line x1="{cx - 4.5:.1f}" y1="{yh:.1f}" '
                         f'x2="{cx + 4.5:.1f}" y2="{yh:.1f}" class="cut" '
                         f'stroke="{colour}"/>')
            marker_boxes.append((cx - 5, cy - 5, cx + 5, yh + 5))
        elif p.has_y_range:
            y0, y1 = sy(p.y_lo), sy(p.y_hi)
            # Capped, and thinner than the x bars. Uncapped it read as a chart
            # feature -- a long bare vertical line looks drawn, not measured.
            parts.append(f'<line x1="{cx:.1f}" y1="{y0:.1f}" x2="{cx:.1f}" '
                         f'y2="{y1:.1f}" class="ybar" stroke="{colour}"/>')
            for ye in (y0, y1):
                parts.append(f'<line x1="{cx - 3.5:.1f}" y1="{ye:.1f}" '
                             f'x2="{cx + 3.5:.1f}" y2="{ye:.1f}" class="ybar" '
                             f'stroke="{colour}"/>')
        parts.append(mark(cx, cy, shape, colour, p.tier))
        parts.append('</g>')
        bar_lo = sx(p.x_lo) if p.has_x_range else cx
        bar_hi = sx(p.x_hi) if p.has_x_range else cx
        # Qualify with the effort setting ONLY where a frontier twin of the same
        # base model is also on the chart. Three points came from Claude Opus 5.5 --
        # ours plus two frontier variants -- and only ours was unqualified, so the
        # headline "$1.82 vs $5.98 at max effort" claim pointed at the one dot that
        # did not say its effort.
        #
        # Qualifying ALL of them instead was worse: every paid pick is max effort
        # (that is what "flagship" means here, and the caveat says so), so five of
        # the six suffixes carried no information while crowding the top-right.
        # NOT applied to local models either -- both Qwen3.8 copies share one AA
        # row, so the AA name would collapse 8bit and 4bit together and lose the
        # quantisation, which is the entire distinction between them.
        # An installed model drops its quantisation suffix (`fleet_label`): the
        # full id is in the tooltip, and the long form was costing our own models
        # the collision search. The variant word stays, so the two Qwen3.8 copies
        # remain distinct names.
        text = fleet_label(p.label) if p.group == C.LOCAL else p.label
        if p.group != C.LOCAL and p.aa_name and _base(p.aa_name) in twinned:
            text = short_name(p.aa_name)
        if p.x_unpriced:
            # ON THE CHART, not only in the tooltip. This mark sits hard against the
            # axis origin, which is the one position a reader is entitled to read as
            # "cheapest on the page". The suffix says it is not on the axis at all;
            # the keyed caveat below the plot says why. Four characters, because the
            # label placer is tightest exactly where this point lands.
            text += " (free)"
        label_items.append((0, cx, cy, text, colour, bar_lo, bar_hi, "lb"))
        marker_boxes.append((cx - 7.5, cy - 7.5, cx + 7.5, cy + 7.5))
        # Reserve the BARS too. A label may not sit on another model's interval:
        # Nova Pro's bar ran straight through the "Nova Lite" label, so the two
        # read as one continuous range with a name in the middle of it. The
        # docstring above claimed this was fixed -- it was fixed for a label
        # against its OWN bar only.
        if p.has_x_range:
            marker_boxes.append((bar_lo - 4, cy - 4.5, bar_hi + 4, cy + 4.5))
        elif p.has_y_range:
            marker_boxes.append((cx - 4.5, sy(p.y_hi) - 4, cx + 4.5,
                                 sy(p.y_lo) + 4))
    parts.append('</g>')

    # --- plan-priced "Personal" points: same y as the API anchor, x scaled by the plan.
    # Derived, so drawn hollow-dashed (our estimate) as a star, with a faint connector
    # back to the API point and a bar over the full-use range.
    parts.append('<g class="plan">')
    for pl, a, x, xlo, xhi in plans:
        colour = GROUP_STYLE[a.group][0]
        ax_, cx, cy = sx(a.x), sx(x), sy(a.y)
        x0, x1 = sx(xlo), sx(xhi)
        tip = (f"{pl['label']}\nindex {a.y:.1f} (same as the API row)\n"
               f"${x:,.3f}/task (full-use range ${xlo:,.3f}–${xhi:,.3f})\n"
               f"DERIVED: API ${a.x:,.2f}/task × ${pl['plan_usd_per_month']:.0f}/mo "
               f"{pl['plan']} ÷ ${pl['api_equiv_usd_per_month']:,}/mo API-equivalent\n"
               f"{pl['evidence']}")
        parts.append(f'<g><title>{esc(tip)}</title>'
                     f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{ax_:.1f}" y2="{cy:.1f}" '
                     f'class="planlink" stroke="{colour}"/>'
                     f'<line x1="{x0:.1f}" y1="{cy:.1f}" x2="{x1:.1f}" y2="{cy:.1f}" '
                     f'class="bar" stroke="{colour}"/>'
                     + "".join(f'<line x1="{xe:.1f}" y1="{cy - 3.5:.1f}" x2="{xe:.1f}" '
                               f'y2="{cy + 3.5:.1f}" class="bar" stroke="{colour}"/>'
                               for xe in (x0, x1))
                     + mark(cx, cy, "star", colour, C.MEASURED, r=6.5) + '</g>')
        label_items.append((0, cx, cy, pl["label"], colour, x0, x1, "lb"))
        marker_boxes.append((cx - 8, cy - 8, cx + 8, cy + 8))
        marker_boxes.append((x0 - 4, cy - 4.5, x1 + 4, cy + 4.5))
    parts.append('</g>')

    # Owner, 2026-10-16: whole-width "best local" rules were too noisy. Each best model
    # gets a white tag with a leader to its marker instead, placed by the same
    # anti-collision pass as every other label (fixed offsets landed on other text).
    _best = {grp: max((p for p in fleet if p.group == grp and p.x and p.x > 0),
                      key=lambda p: p.y, default=None)
             for grp in (C.LOCAL, C.LOCAL_CANDIDATE)}
    _cur, _poss = _best[C.LOCAL], _best[C.LOCAL_CANDIDATE]
    _tags = [(_cur, "current")] if _cur else []
    if _poss and (not _cur or _poss.y > _cur.y + 1.0):
        _tags.append((_poss, "possible"))
    for p, tag in _tags:
        cx = min(max(sx(p.x), PX0), PX1 - 1)
        # Anchored on the MARKER, not the bar: on the time chart a bar spans most of
        # the axis, and a tag at its far end points at nothing.
        label_items.append((0.5, cx, sy(p.y), f"best local ({tag}) {p.y:.1f}",
                            "#fff", cx + 6, cx + 6, "reflbl"))

    # Owner, 2026-11-07: a SECOND bright-white label for the best local and best overall
    # model, flush right at the plot edge at the model's own Y. Same face as `reflbl`.
    # Drawn after placement on purpose: the existing labels must not move. Best overall
    # is taken over everything plotted; best local over installed models (the same pick
    # as the "best local (current)" tag). A model that is both gets one label.
    _allp = [p for p in list(published) + list(fleet) + list(watch) + list(frontier)
             if p.y is not None]
    _bo = max(_allp, key=lambda p: p.y, default=None)
    _bl = _best[C.LOCAL]
    _edge = []
    if _bo is not None and _bl is not None and _bl.y >= _bo.y:
        _edge.append((_bl, f"best local and best overall"))
    else:
        if _bl is not None:
            _edge.append((_bl, "best local"))
        if _bo is not None:
            _edge.append((_bo, "best overall"))
    for p, what in (_edge if spec.get("aria") == AXES["cost"]["aria"] else ()):
        gen = ("" if not C.off_generation(p, cur_ver)
               else " (index " + (p.index_version if p.index_version not in ("", "unknown", None) else "unstamped") + ")")
        nm = fleet_label(p.label) if p.group == C.LOCAL else p.label
        yy = sy(p.y)
        _txt = f"{nm} \u00b7 {what} {p.y:.1f}{gen}"
        parts.append(f'<line x1="{PX1 - 8:.1f}" y1="{yy:.1f}" x2="{PX1:.1f}" y2="{yy:.1f}" '
                     f'class="edgelead"/>')
        parts.append(f'<text x="{PX1 - 12:.1f}" y="{yy + 4:.1f}" class="edgelbl" '
                     f'text-anchor="end">{esc(_txt)}</text>')
        # RESERVED, so the placer keeps rung labels out from under it. Unreserved, the
        # 2026-11-25 AA refresh moved Fable 5.2 Max from 64.56 to 64.77 and this tag
        # landed on `Claude Fable 5.2 · xhigh` (tests/test_rung_labels.py caught it).
        # 7.0 px/char is the `edgelbl` width the test measures with.
        marker_boxes.append((PX1 - 12 - 7.0 * len(_txt) - 4, yy - 9, PX1, yy + 6))

    for ax, ty, anchor, text, colour, attach, cy, cls in place_labels(
            label_items, PY0, PY1, reserved=marker_boxes):
        # A leader only when the label had to move off its own row; on the same
        # row the marker or its bar already reaches the text.
        if cls == "reflbl":
            parts.append(f'<line x1="{attach - 6 + (3 if ax > attach else -3):.1f}" y1="{cy:.1f}" '
                         f'x2="{ax:.1f}" y2="{ty - 4:.1f}" class="reflead"/>')
        elif abs(ty - (cy + 3.6)) >= 5 or abs(ax - attach) > 40:
            lead = "lead" if cls == "lb" else "lead leadf"
            parts.append(f'<line x1="{attach:.1f}" y1="{cy:.1f}" x2="{ax:.1f}" '
                         f'y2="{ty - 3:.1f}" class="{lead}" stroke="{colour}"/>')
        fill = "" if cls == "reflbl" else f' fill="{colour}"'   # CSS sets light/dark
        parts.append(f'<text x="{ax:.1f}" y="{ty:.1f}" class="{cls}" '
                     f'text-anchor="{anchor}"{fill}>{esc(text)}</text>')

    # TWO reference lines, not one. A single "best local" rule was read as the local
    # ceiling while candidate models sat plainly above it -- the line meant
    # INSTALLED and never said so. Naming both makes the gap between what we run and
    # what we could run the readable thing it should have been.
    #
    # 🔴 And the "possible" line is DROPPED when it is not above "current". Installing
    # the best candidate on 2026-10-01 inverted the pair -- K2 Horizon at 25.3 beat the
    # best remaining candidate at 24.6 -- and two lines 0.7 index apart overprinted each
    # other's labels. A "possible" ceiling at or below what is already installed is also
    # not a fact worth a line: it says there is nothing better to install, which the
    # caption can say in words without drawing a second rule through the first.
    # Date and source ON the chart, so a screenshot carries its own provenance.
    # Its footprint is reserved in `marker_boxes` at the top of this function --
    # reserving it HERE did nothing, because place_labels has already run.
    sx0, sy0 = STAMP_XY
    parts.append(f'<text x="{sx0:.0f}" y="{sy0:.0f}" class="stamp" '
                 f'text-anchor="end">Source: artificialanalysis.ai &#183; '
                 f'retrieved {C.corpus_date()}</text>')
    parts.append(legend_svg(PX1 - 452, PY1 - 96,
                            present={p.group for p in fleet},
                            vendors=[v for v, pts in spot.items() if pts],
                            plans=bool(plans), offgen=n_off, cur_ver=cur_ver))
    # Direction-of-good markers at the far end of each axis, so which way is worse
    # needs no caption.
    parts.append(f'<text x="{PX1 + 14:.0f}" y="{PY1 + 12:.0f}" '
                 f'class="{spec["icon_cls"]}">{spec["icon"]}</text>')
    parts.append(f'<text x="{PX0:.0f}" y="{PY0 - 18:.0f}" class="dirn" '
                 f'text-anchor="middle">+\U0001F9E0</text>')
    # Axis titles SHORTENED: at 34px a full sentence does not fit the plot width.
    # The detail they carried now lives in the keyed caveats below the chart.
    parts.append(f'<text x="{(PX0 + PX1) / 2:.0f}" y="{H - 34}" class="axl" '
                 f'text-anchor="middle">{esc(spec["axis"])}</text>')
    parts.append(f'<text transform="translate(34,{(PY0 + PY1) / 2:.0f}) rotate(-90)" '
                 f'class="axl" text-anchor="middle">Intelligence Index</text>')
    parts.append("</svg>")
    return "".join(parts)


def project_to_time(points):
    """Return points with the x fields carrying SECONDS instead of dollars.

    The renderer reads `p.x` everywhere, so projecting is how the second chart is
    built -- not by copying the generator. Points with no published time are
    DROPPED rather than placed at zero, which would plant a model at "instant".
    """
    import dataclasses as _dc
    out = []
    for p in points:
        if not p.has_secs:
            continue
        out.append(_dc.replace(p, x=p.secs, x_lo=p.secs_lo or p.secs,
                               x_hi=p.secs_hi or p.secs))
    return out


def prose(summary, published, frontier, fleet, ladders, watch,
          spot=None) -> tuple[str, str]:
    s = summary
    gap = s["best_paid_y"] - s["best_local_y"]
    # Telegraphic on purpose. An earlier version ran five prose lines and took as
    # much vertical space as the plot while saying less than this does.
    lede = (
        f'<b>{s["n_fleet"]} reachable</b> of {len(published)} billed &nbsp;·&nbsp; '
        # Zero-count groups are OMITTED, not printed as "0 gateway": Nova's
        # removal emptied that group, and a zero reads as a data gap rather than as
        # "nothing here is gateway-exclusive", which is the actual finding.
        + " &nbsp;·&nbsp; ".join(
            f'{s["n_by_group"][g]} {lbl}' for g, lbl in (
                (C.GATEWAY, "gateway-only"), (C.BOTH, "both"),
                (C.OUTSIDE, "paid outside"), (C.LOCAL, "local installed"),
                (C.LOCAL_CANDIDATE, "could install"),
                (C.ONPREM, "on-prem (free, unpriced)"),
                (C.ONPREM_SOON, "Coming soon"))
            if s["n_by_group"].get(g))
        + f' &nbsp;·&nbsp; {len(frontier)} unreachable'
        + f' &nbsp;·&nbsp; {len(watch)} watched (Gemini)'
        + "".join(f' &nbsp;·&nbsp; {len(v)} latest {k}'
                  for k, v in (spot or {}).items() if v)
        + f' &nbsp;·&nbsp; {sum(len(v) for v in ladders.values())} effort settings'
        + f' &nbsp;·&nbsp; AA corpus {C.corpus_date()}<br>'
        # "Hollow = estimate. Bar = computed axis." was cut: the legend says
        # exactly that, 60px below and inside the plot.
        + f'Provenance: {s["n_by_tier"][C.MEASURED]} measured, '
        + f'{s["n_by_tier"][C.AA_ESTIMATED]} their estimate, '
        + f'{s["n_by_tier"][C.OUR_ESTIMATE]} ours. &nbsp;'
        # The most expensive thing that was missing. Without it a reader takes
        # "20.2 local vs 57.6 Opus" as "local is a third as good at MY tasks",
        # which is exactly the error this repo's own percentile-is-not-a-bar rule
        # exists to prevent.
        + f'<b>Y = AA\'s general benchmark, not our jobs.</b>')
    # THE HEADLINE, and it is computed, not asserted -- it also reversed the one
    # this chart carried an hour ago. Adding the GPT-6 ladder put purchasable rungs
    # BELOW our local electricity cost, so "local is the cheap option" stopped being
    # true. Any claim about local's cost advantage has to be derived against every
    # purchasable rung, not just each model's flagship.
    best_local = max((p for p in fleet if p.group == C.LOCAL),
                     key=lambda p: p.y, default=None)
    # `x_unpriced` is the gate, not the group list. An on-prem model is REACHABLE (so
    # `C.NOT_YET` does not exclude it, correctly) and MEASURED on y, so it would have
    # entered this comparison at $0.00 and won the "cheaper AND better" claim outright
    # against our best local model -- a sentence about a price nobody was ever quoted.
    # Nothing can be "1.5x cheaper" than something that was never priced.
    buyable = [p for p in fleet if p.group not in (C.LOCAL, *C.NOT_YET)
               and p.tier == C.MEASURED and not p.x_unpriced]
    buyable += [r for v in ladders.values() for r in v if not r.x_unpriced]
    # DOMINATING option: meaningfully cheaper AND better, picked for the largest
    # score advantage rather than the lowest price.
    #
    # Picking the CHEAPEST qualifying rung instead gave "98x less" off GPT-6 Luna
    # at low effort -- arithmetically true and rhetorically hollow, because that
    # rung answers in about 2,000 tokens against our 30,000 and only matches us on
    # score. The 1.5x floor keeps the cost half of the claim from being marginal.
    take = ""
    if best_local:
        dominating = [p for p in buyable
                      if p.x < best_local.x / 1.5 and p.y > best_local.y]
        if dominating:
            d = max(dominating, key=lambda p: p.y)
            take = (f'<b>Local is not the cheap option.</b> '
                    f'{short_name(d.label)} costs ${d.x:.2f} against '
                    f'${best_local.x:.2f} to run {best_local.label} here — '
                    f'{best_local.x / d.x:.1f}× cheaper and '
                    f'<b>{d.y - best_local.y:+.0f} index points</b>. ')
    take += (f'Best reachable is <b>{gap:.0f} points</b> above best local. '
             f'Gap decides delegation, not price.')

    # Computed, not asserted: a frontier point that is the SAME base model as one
    # of ours at a cheaper effort setting. This is the one actionable thing on the
    # chart, so it must be derived or it will go stale like the two captions this
    # repo already had to correct.
    def base(name: str) -> str:
        return name.split(" (")[0]
    owned = {base(p.aa_name): p for p in fleet if p.aa_name}
    deals = [(o, f) for f in frontier
             if (o := owned.get(base(f.label))) and f.x < o.x * 0.9]
    if deals:
        o, f = min(deals, key=lambda d: d[1].x / d[0].x)
        take += (f' <b>Left on the table:</b> {short_name(f.label)} = '
                 f'${f.x:,.2f} for {f.y:.1f}, vs ${o.x:,.2f} for {o.y:.1f} at max '
                 f'effort — {o.x / f.x:.1f}× cheaper, same model.')
    return lede, take


CSS = """
:root{--s:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--mut:#898781;--mut2:#6f6d68;--line:rgba(137,135,129,.32);
  --g-gw:#1f6fb4;--g-both:#1b7837;--g-out:#9a6a00;--g-loc:#6a3d9a;--g-hpc:#b0306a;--g-onp:#b82418;--v-ds:#00838f}
@media(prefers-color-scheme:dark){:root{--s:#1a1a19;--ink:#fff;--ink2:#c3c2b7;--mut:#8f8d86;--mut2:#a9a7a0;--line:rgba(160,158,150,.3);
  --g-gw:#5fa8e8;--g-both:#4caf6d;--g-out:#e0a33c;--g-loc:#b088e0;--g-hpc:#f07aa8;--g-onp:#ff7055;--v-ds:#4dd0e1}}
*{box-sizing:border-box}
body{background:var(--s);color:var(--ink);font:13px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0;padding:12px 18px 16px;max-width:1320px}
h1{font:700 32px/1.15 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0 0 2px;letter-spacing:-.02em}
h2{font:400 17px/1.3 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink2);margin:0 0 8px}
p.lede{color:var(--ink2);font-size:12px;line-height:1.45;margin:0 0 5px}
p.take{margin:0 0 6px;font-size:12.5px;line-height:1.45}
p.note{color:var(--mut2);font-size:11px;line-height:1.4;margin:4px 0 0;max-width:160ch}
svg{width:100%;height:auto;overflow:visible;display:block;margin:0}
.grid{stroke:var(--mut);stroke-width:.5;opacity:.18}
/* --mut2 rather than --mut plus opacity. Measured: --mut is 3.5:1 on the light
   background and the frontier labels were 2.0:1 -- the least legible text on the
   page, and WORSE in light than dark. Recede by size and weight, not contrast. */
/* 3x, on the owner's instruction. The axis titles were shortened to suit: a
   full sentence at 34px does not fit the plot width. */
.tick{font:25px sans-serif;fill:var(--mut2)}
.axl{font:600 27px sans-serif;fill:var(--ink2)}
/* Direction-of-good markers at the ends of each axis. */
.dirn{font:600 24px sans-serif;fill:var(--ink2)}
/* Money-green, and a shade lighter in dark mode to hold contrast. */
.dirn.cash{fill:#1d7a3d}
/* Yellow for the clock. #ffd700 measures 1.37:1 on the light background, so the
   light value is a dark gold that still reads yellow; dark mode gets the bright one. */
.dirn.clock{fill:#9a6a00}
@media(prefers-color-scheme:dark){.dirn.clock{fill:#ffd24a}}
@media(prefers-color-scheme:dark){.dirn.cash{fill:#4fc47a}}
.bg circle{fill:var(--mut);opacity:.16}
.bg circle:hover{opacity:.55}
.bg circle.offscale{opacity:.30;stroke:var(--mut);stroke-width:.8;stroke-dasharray:1.5 1.5}
.front{fill:none;stroke:var(--mut);stroke-width:1.5;stroke-dasharray:5 4;opacity:.5}
.frontlbl{font:italic 15px sans-serif;fill:var(--mut2)}
.reflbl{font:600 12px sans-serif;fill:#fff}
.reflead{stroke:#fff;stroke-width:1;opacity:.8}
.edgelbl{font:600 12px sans-serif;fill:#fff;paint-order:stroke;stroke:#111;stroke-width:3px}
.edgelead{stroke:#fff;stroke-width:1.5}
@media(prefers-color-scheme:light){.reflbl{fill:#111}.reflead{stroke:#111}}
.bar{stroke-width:1.5;opacity:.6;stroke-linecap:round}
.ybar{stroke-width:1.2;opacity:.6;stroke-linecap:round}
.cut{stroke-width:1.5;opacity:.75;stroke-dasharray:3 2.5}
/* Effort ladders: the same model at a cheaper setting. Thin and low-opacity so
   the routed pick still dominates, but present, because this is where the
   largest saving on the chart lives. */
.ladder{fill:none;stroke-width:1.1;opacity:.45}
.rung{opacity:.5}
.offgen{opacity:.35}
.lead{stroke-width:.8;opacity:.42}
.planlink{stroke-width:1;opacity:.35;stroke-dasharray:2 3}
.leadf{opacity:.26}
.lb{font:600 10.5px ui-monospace,Menlo,monospace;paint-order:stroke;stroke:var(--s);stroke-width:3.6px}
/* An effort rung's own name. Same hue as its ladder (set inline, per group) so a
   rung label reads as belonging to its polyline, but one step down in size and
   weight from `.lb`: the rung is a setting we can buy, not the one we route, and
   at full weight they would shout over the models the chart is actually about.
   Opacity is .78, not the rung dot's .5 -- a dot may recede, text that cannot be
   read is not a label. */
.lbr{font:400 9px ui-monospace,Menlo,monospace;paint-order:stroke;stroke:var(--s);stroke-width:3px;opacity:.78}
/* The frontier we are not on: named so it can be read, recessive so it never
   competes with our own fleet. Lighter weight, smaller, and semi-transparent. */
.lbf{font:400 9.5px ui-monospace,Menlo,monospace;paint-order:stroke;stroke:var(--s);stroke-width:3.2px;fill:var(--mut2)}
.frontier polygon{opacity:.5}
/* Watched vendors: a shade clearer than the anonymous cloud so a labelled dot
   is findable, still plainly background. */
.watch circle{fill:var(--mut);opacity:.34}
.watch circle:hover{opacity:.7}
.kt{font:10px sans-serif;fill:var(--ink2)}
.kh{font:600 9px sans-serif;fill:var(--mut2);letter-spacing:.04em}
.stamp{font:600 14px sans-serif;fill:var(--ink2)}
.stamp2{font:12px sans-serif;fill:var(--mut2)}
"""


def legend_svg(x: float, y: float, present=frozenset(GROUP_STYLE),
               vendors=(), plans=False, offgen=0, cur_ver=None) -> str:
    """The key, drawn INSIDE the plot in its empty upper-left corner.

    That corner is structurally empty -- nothing is both cheap and clever, so no
    model can ever land there -- which makes it free space rather than borrowed
    space. Previously this was a flex box floating above the chart that consumed
    almost as much height as the plot itself.

    Three columns, 13px rows, no border box: the surrounding whitespace is the
    separation, so a frame would only add weight.

    The two columns MULTIPLY -- a hollow blue square is column 1 composed with
    column 2 -- so they carry headers saying which channel each one reads. Without
    them the provenance column read as a fourth group, especially while its
    swatches were grey circles, a glyph column 1 had already spent twice.
    """
    rows = [(shape, colour, what) for g, (colour, shape, what)
            in GROUP_STYLE.items() if g in present]
    rows += [("cross", SPOTLIGHT_STYLE[v], f"{v}, latest (not ours)")
             for v in vendors]
    rows.append(("cross", FRONTIER_COLOUR, "frontier, unreachable"))
    out = [f'<g class="key" transform="translate({x:.0f},{y:.0f})">']
    dy = 13.0
    out.append('<text x="0" y="-13" class="kh">shape = where</text>')
    for i, (shape, colour, what) in enumerate(rows):
        yy = i * dy
        out.append(mark(7, yy, shape, colour, C.MEASURED, r=4.3))
        out.append(f'<text x="17" y="{yy + 3.4:.1f}" class="kt">{esc(what)}</text>')
    # The watched set gets its own row for the same reason the ladder does: a
    # labelled grey dot that the key does not mention is a question waiting to be
    # asked.
    yy = len(rows) * dy
    out.append(f'<circle cx="7" cy="{yy:.1f}" r="4.0" fill="{FRONTIER_COLOUR}" '
               f'opacity=".34"/>')
    out.append(f'<text x="17" y="{yy + 3.4:.1f}" class="kt">watched only</text>')
    # Second column: provenance, which is about FILL rather than shape, and NOTHING
    # else. Stroked in --ink2 on purpose so it is not mistaken for the frontier's
    # grey. The bar / haircut / ladder glyphs used to live here too, which made the
    # header a lie -- none of them is evidence.
    cx2 = 124.0
    out.append(f'<text x="{cx2 - 7:.0f}" y="-13" class="kh">fill = evidence</text>')
    prov = ((C.MEASURED, "measured"), (C.AA_ESTIMATED, "their estimate"),
            (C.OUR_ESTIMATE, "our estimate"))
    for i, (tier, what) in enumerate(prov):
        yy = i * dy
        out.append(mark(cx2, yy, "circle", "var(--ink2)", tier, r=4.3))
        out.append(f'<text x="{cx2 + 10:.0f}" y="{yy + 3.4:.1f}" class="kt">'
                   f'{esc(what)}</text>')

    # Third column: line-and-stub glyphs, each of which the owner has now had to
    # ask about. The effort ladder in particular was UNEXPLAINED -- small dots
    # trailing left of a flagship with nothing saying what they were.
    cx3 = 252.0
    out.append(f'<text x="{cx3 - 8:.0f}" y="-13" class="kh">other marks</text>')
    out.append(f'<line x1="{cx3 - 5:.0f}" y1="0" x2="{cx3 + 5:.0f}" y2="0" '
               f'class="bar" stroke="var(--ink2)"/>')
    out.append(f'<text x="{cx3 + 11:.0f}" y="3.4" class="kt">'
               f'computed, not read</text>')
    # The effort ladder: a line with rungs, drawn the way it appears on the plot.
    yy = dy
    out.append(f'<polyline points="{cx3 - 6:.0f},{yy + 2:.1f} {cx3:.0f},'
               f'{yy:.1f} {cx3 + 6:.0f},{yy - 2:.1f}" class="ladder" '
               f'stroke="var(--ink2)"/>')
    for ox in (-6, 0, 6):
        out.append(f'<circle cx="{cx3 + ox:.0f}" cy="{yy - ox / 3:.1f}" r="2.1" '
                   f'fill="var(--ink2)" class="rung"/>')
    out.append(f'<text x="{cx3 + 11:.0f}" y="{yy + 3.4:.1f}" class="kt">'
               f'same model, lower effort</text>')
    # The 4-bit pair: the other glyph nobody can guess.
    yy = 2 * dy
    out.append(f'<line x1="{cx3:.0f}" y1="{yy - 4:.1f}" x2="{cx3:.0f}" '
               f'y2="{yy + 3:.1f}" class="cut" stroke="var(--ink2)"/>')
    out.append(f'<line x1="{cx3 - 4:.0f}" y1="{yy + 3:.1f}" x2="{cx3 + 4:.0f}" '
               f'y2="{yy + 3:.1f}" class="cut" stroke="var(--ink2)"/>')
    out.append(f'<text x="{cx3 + 11:.0f}" y="{yy + 3.4:.1f}" class="kt">'
               f'4-bit haircut</text>')
    if plans:
        yy = 3 * dy
        out.append(mark(cx3, yy, "star", "var(--ink2)", C.MEASURED, r=4.0))
        out.append(f'<text x="{cx3 + 11:.0f}" y="{yy + 3.4:.1f}" class="kt">'
                   f'plan-priced (Personal)</text>')
    if offgen:
        yy = (4 if plans else 3) * dy
        out.append(f'<circle cx="{cx3:.0f}" cy="{yy:.1f}" r="4.0" fill="none" '
                   f'stroke="var(--ink2)" stroke-width="1.6" opacity=".35"/>')
        out.append(f'<text x="{cx3 + 11:.0f}" y="{yy + 3.4:.1f}" class="kt">'
                   f'faded = not index {esc(cur_ver)}</text>')
    out.append('</g>')
    return "".join(out)


def notes(summary, plans=(), axis="cost") -> str:
    """The caveats, KEYED to the element each one explains.

    Kept visible rather than folded into a <details>: making the honesty opt-in is
    the wrong trade for this project. But as one 197-word block it was
    unnavigable -- a reader looking at the little dashed stub could not find the
    sentence about it. Same content, keyed and about a third the length.
    """
    s = summary
    items = [
        ("Local cost",
         f'electricity <em>plus</em> amortised hardware — and the hardware is '
         f'~18× the power, at ${C.MACHINE_USD_PER_HOUR:.2f}/h '
         f'(${C.MACHINE_PRICE_USD:,.0f} over {C.MACHINE_LIFE_YEARS:.0f} yr at '
         f'{C.MACHINE_DUTY_HOURS_PER_DAY:.0f} h/day). The duty cycle is the '
         f'load-bearing guess: 24 h/day would cut this threefold. Power itself is '
         f'an <em>assumed</em> {C.POWER_DELTA_W[0]:.0f}–'
         f'{C.POWER_DELTA_W[1]:.0f} W — <code>powermetrics</code> needs a '
         f'password, and Apple\'s 480 W is a supply ceiling, not a draw.'),
        ("Cost axis",
         f'AA\'s cost is mostly <em>input</em> tokens, while our throughput '
         f'measures generation on short prompts — prefill is missing, so these '
         f'understate. Bars span '
         f'{C.PREFILL_MULTIPLIER[0]:.0f}–{C.PREFILL_MULTIPLIER[1]:.0f}× to admit '
         f'it.'),
        ("Nova", "priced from a list, never billed."),
    ]
    if s.get("n_unpriced"):
        items.append((
            "On-prem (free)",
            f'{s["n_unpriced"]} mark(s) sit at the axis origin because they have '
            f'<em>no</em> cost position, not because they are the cheapest. The '
            f'service is free to us, and its real cost — someone else\'s capital '
            f'spend on shared GPUs, at a price, lifetime and duty cycle we cannot '
            f'see — is not estimable from here, so nothing was invented. They are '
            f'excluded from every price comparison on this page.'))
    items += [
        ("Sonnet 4.5",
         "absent from AA; placed by mapping its human-preference score onto this "
         "index. The two sources disagree on ordering there — hence the wide bars."),
        ("Second lower mark",
         f'{s["n_haircut_pairs"]} four-bit models carry a 4-bit accuracy haircut: '
         f'published degradation figures, applied by us. Eight-bit\'s published '
         f'figure is under 1%, so those four draw no pair.'),
        ("&ldquo;Flagship&rdquo;", "highest published effort per model."),
    ]
    if plans:
        by_plan = {}
        for pl, a, x, xlo, xhi in plans:
            by_plan.setdefault((pl["plan"], pl["plan_usd_per_month"],
                                pl["api_equiv_usd_per_month"], tuple(pl["api_equiv_range"])),
                               []).append(pl)
        txt = "; ".join(
            f'{k[0]} ${k[1]:.0f}/mo against ${k[2]:,}/mo API-equivalent at full use '
            f'(bar ${k[3][0]:,}–${k[3][1]:,})' for k in by_plan)
        if axis == "cost":
            items.append(("&#9733; Personal",
                          f'<em>derived</em>, not measured: API $/task × plan price ÷ '
                          f'API-equivalent spend. {esc(txt)}. Claude figures are community '
                          f'measurements taken mostly on Opus, so Sonnet may stretch further; '
                          f'the OpenAI figure is our derivation from pre-doubling community '
                          f'logs plus OpenAI\'s 2026-10-29 "allowance doubled" notice, weaker '
                          f'evidence than the Claude one. Light use costs more per task.'))
        else:
            items.append(("Personal plans",
                          "a flat-rate plan changes cost per task, not time per task, so "
                          "chart 07 carries no Personal points."))
    body = " &nbsp;".join(f"<b>{k}</b> — {v}" for k, v in items)
    return f'<p class=note><b>Weak spots, keyed to the chart.</b> {body}</p>'


SUBTITLE = ("Every model we can reach \u2014 a managed gateway, paid accounts, an "
            "on-prem shared service, and local hardware \u2014 against the whole "
            "published field")


def main(argv: list[str]) -> int:
    published = C.load_published()
    fleet = C.load_fleet()
    ladders = C.load_ladders(fleet)
    fleet = fleet + C.local_candidates()
    spot = C.spotlit(published, fleet)
    spot_names = {p.label for v in spot.values() for p in v}
    # A spotlit row is drawn once, in its vendor's colour, never also as grey frontier.
    frontier = [p for p in C.frontier_not_ours(published, fleet, ladders)
                if p.label not in spot_names]
    watch = C.watched(published, fleet, ladders)
    summary = C.fleet_summary(fleet)
    lede, take = prose(summary, published, frontier, fleet, ladders, watch, spot)
    plans = load_plans(fleet)

    for key, spec in AXES.items():
        pub, flt, fro, wat, lad, sub, spt = (published, fleet, frontier, watch,
                                             ladders, SUBTITLE, spot)
        if key == "time":
            # Projected onto seconds. Models with no published time are DROPPED, so
            # this chart is a subset -- said out loud rather than left to be noticed.
            pub, flt = project_to_time(published), project_to_time(fleet)
            fro, wat = project_to_time(frontier), project_to_time(watch)
            spt = {k: project_to_time(v) for k, v in spot.items()}
            lad = {k: v for k, v in
                   ((k, project_to_time(v)) for k, v in ladders.items())
                   if len(v) > 1}
            dropped = len(fleet) - len(flt)
            sub = (f"{SUBTITLE} &#183; <b>{len(pub)} of {len(published)}</b> billed "
                   f"models publish an end-to-end time"
                   + (f"; {dropped} of ours do not and are absent" if dropped else ""))
        out = REPO / "charts" / spec["out"]
        doc = (
            "<!doctype html><meta charset=utf-8>\n"
            '<meta name=viewport content="width=device-width,initial-scale=1">\n'
            f"<title>{esc(spec['title'])}</title>\n"
            f"<style>{CSS}</style>\n"
            f"<h1>{esc(spec['title'])}</h1>\n<h2>{sub}</h2>\n"
            f"<p class=lede>{lede}</p>\n"
            f"<p class=take>{take}</p>\n"
            f"{build(pub, flt, fro, lad, wat, summary, spec, spt, plans if key == 'cost' else ())}\n"
            f"{notes(summary, plans, key)}\n")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(doc)
        print(f"wrote {out.name} \u00b7 {len(pub)} published, {len(flt)} highlighted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
