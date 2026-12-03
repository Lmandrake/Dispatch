"""An effort rung must be READABLE, not merely present as a dot.

🔴 WHAT THIS PINS, and why it is a test and not a chart review. The owner deleted a
Slack post whose whole claim was that Claude Fable 5.2 "strongly depends on the effort
you use", partly because the image "had only a single Fable 5.2 indicator unlike our
local graphs". That was true: `intelligence_vs_cost` drew each ladder rung as
`<g class="rung"><title>…</title><circle/></g>` — the effort setting lived ONLY in a
hover tooltip, so 81 rungs across 17 ladders carried no visible text at all, and a
chart sent to support a claim about effort named exactly one effort setting.

🔴 THE TRAP THIS FILE IS BUILT AROUND: a grep for `· low` over the whole SVG finds the
TOOLTIP and "proves" a label exists in an image that shows none (LESSONS.md,
2026-11-18). Every assertion here reads `<text>` CONTENT, never the document.

And a second one, measured while this was written: an overlap count that identifies a
label by its visible characters scores the bare wording (`· low`) at ZERO collisions,
because that string contains no model name. The instrument could not see, and the
result read as clean. `rung_boxes` therefore tags every label with the model it names,
taken from the generator at placement time, not from the rendered text.
"""
import html
import itertools
import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
OMLX = REPO / "providers" / "omlx"
CHARTS = OMLX / "tools" / "charts"
COST = OMLX / "references" / "artificial-analysis-cost.json"

sys.path.insert(0, str(CHARTS))
sys.path.insert(0, str(OMLX / "evals" / "harness"))

pytestmark = pytest.mark.skipif(not COST.exists(), reason="cost corpus not present")

#: Per-class px/char, as `place_labels` measures it. Mirrored rather than imported
#: because the point is to check the SHIPPED geometry: if the generator's own width
#: table drifts from the face it draws, this copy disagrees and the test says so.
CLS_W = {"lb": 6.35, "reflbl": 7.0, "lbr": 5.45, "edgelbl": 7.0}
LABEL_CLASSES = frozenset(CLS_W) | {"lbf"}


def visible_texts(doc: str) -> list[tuple[str, str]]:
    """Every (class, text) a reader can SEE. Tooltips are structurally excluded."""
    out = []
    for attrs, body in re.findall(r"<text([^>]*)>(.*?)</text>", doc, re.S):
        m = re.search(r'class="([^"]*)"', attrs)
        cls = (m.group(1) if m else "").split()
        out.append((cls[0] if cls else "", html.unescape(re.sub(r"<[^>]+>", "", body))))
    return out


def render(tmp_path, **over):
    """Render both charts into `tmp_path`, returning {axis_key: html}.

    🔴 `REPO` is redirected BEFORE `main()` runs. A probe that imports this generator
    and calls `main()` with its module paths untouched overwrites the committed charts
    in `providers/omlx/charts/` — that is exactly what polluted a commit on 2026-11-18
    (LESSONS.md). A test that did it would corrupt the working tree on every run.
    """
    import importlib
    import intelligence_vs_cost as M
    M = importlib.reload(M)
    for k, v in over.items():
        setattr(M, k, v)
    M.REPO = pathlib.Path(tmp_path)
    assert M.main([]) == 0
    return {k: (pathlib.Path(tmp_path) / "charts" / spec["out"]).read_text()
            for k, spec in M.AXES.items()}


@pytest.fixture(scope="module")
def charts(tmp_path_factory):
    return render(tmp_path_factory.mktemp("charts"))


# ------------------------------------------------- a labelled rung is a VISIBLE label

def _expected_rungs():
    import costmap as C
    import intelligence_vs_cost as M
    fleet = C.load_fleet()
    out = {}
    for lbl, rungs in C.load_ladders(fleet).items():
        if rungs[0].group not in M.RUNG_LABEL_GROUPS:
            continue
        if M.RUNG_LABEL_LINES and not any(re.search(p, lbl) for p in M.RUNG_LABEL_LINES):
            continue
        out[lbl] = [M.rung_label(r.label) for r in rungs]
    return out


def test_every_in_scope_rung_carries_a_visible_label_on_both_charts(charts):
    """The whole point: a rung a reader cannot name is not labelled.

    Scope is read from the generator's own configuration rather than restated, so
    widening `RUNG_LABEL_LINES` extends this check instead of leaving it behind.
    """
    want = _expected_rungs()
    assert want, "no ladder is in label scope; this test cannot see its own subject"
    for key, doc in charts.items():
        seen = {t for cls, t in visible_texts(doc) if cls == "lbr"}
        for model, texts in want.items():
            missing = [t for t in texts if t not in seen]
            assert not missing, (
                f"chart {key}: {model} rungs with no visible label: {missing}")


def test_fable_5_2_has_five_individually_named_rungs(charts):
    """The owner's own complaint, as an assertion.

    FIVE, named one by one, because the deleted post's claim was that the effort
    setting moves the model — which a single `max` dot cannot support. The count is
    spelled out rather than derived so that a corpus change that silently drops a rung
    fails here instead of passing against a smaller expectation.
    """
    for key, doc in charts.items():
        rungs = sorted(t for cls, t in visible_texts(doc)
                       if cls == "lbr" and "Fable 5.2" in t)
        assert rungs == sorted(f"Claude Fable 5.2 · {e}" for e in
                               ("low", "medium", "high", "xhigh", "max")), (
            f"chart {key}: Fable 5.2's five effort rungs are not individually "
            f"named; visible rung labels were {rungs}")


def test_an_out_of_scope_ladder_keeps_its_dots_unlabelled(charts):
    """The scope is a real boundary, not a comment.

    If every rung were labelled the chart would be unreadable (measured: 206
    overlapping label pairs against 35), so the fact that the GPT ladders are NOT
    labelled is part of the design and is pinned.
    """
    for key, doc in charts.items():
        gpt = [t for cls, t in visible_texts(doc) if cls == "lbr" and "GPT" in t]
        assert not gpt, f"chart {key}: out-of-scope GPT rungs were labelled: {gpt[:5]}"


def test_a_rung_label_is_never_read_from_a_tooltip(charts):
    """Guard on the instrument, not the chart.

    `visible_texts` must not be satisfiable by a `<title>`: if it ever is, every
    assertion above becomes a tautology over the hover text, which is the exact
    failure LESSONS.md records. Checked by feeding it a document whose ONLY rung
    wording is in a tooltip.
    """
    only_tip = ('<svg><g class="rung"><title>Claude Fable 5.2 · low</title>'
                '<circle/></g></svg>')
    assert visible_texts(only_tip) == []
    # And the real charts do still carry the tooltip, so nothing was traded away.
    assert "<title>Claude Fable 5.2 · low\n" in charts["cost"]


# --------------------------------------------------------------- it has to stay legible

def rung_boxes(doc: str):
    """Every visible label as (text, class, box), using the placer's own geometry."""
    out = []
    for attrs, body in re.findall(r"<text([^>]*)>(.*?)</text>", doc, re.S):
        m = re.search(r'class="([^"]*)"', attrs)
        cls = (m.group(1) if m else "").split()
        cls = cls[0] if cls else ""
        if cls not in LABEL_CLASSES:
            continue
        x = float(re.search(r'\bx="([-\d.]+)"', attrs).group(1))
        y = float(re.search(r'\by="([-\d.]+)"', attrs).group(1))
        anch = re.search(r'text-anchor="(\w+)"', attrs)
        text = html.unescape(re.sub(r"<[^>]+>", "", body))
        w = CLS_W.get(cls, 5.8) * len(text) + 6
        x0 = x if (anch.group(1) if anch else "start") == "start" else x - w
        out.append((text, cls, (x0, y - 9, x0 + w, y + 3)))
    return out


def overlapping(boxes):
    return [(a, b) for a, b in itertools.combinations(boxes, 2)
            if a[2][0] < b[2][2] and b[2][0] < a[2][2]
            and a[2][1] < b[2][3] and b[2][1] < a[2][3]]


#: Overlapping visible-label pairs, MEASURED on the shipped charts 2026-11-18, with
#: ten Fable rung labels added. The base before this change was 53 and 23: adding
#: labels lowered both, because the least-overlap fallback in `place_labels` replaced
#: a fallback that drew on top of whatever was already there.
#:
#: A CEILING, not an expected value — it may fall freely. It exists so a later layout
#: change cannot quietly make the chart unreadable again, which is how this repo
#: shipped two charts with colliding text.
#: 2026-11-30: canvas height 700 -> 960 (owner's yes) took them from 30/19 to 12/9,
#: so the ceiling drops with it rather than leaving the gain unguarded.
OVERLAP_CEILING = {"cost": 16, "time": 12}


def test_the_charts_do_not_get_materially_more_crowded(charts):
    for key, doc in charts.items():
        n = len(overlapping(rung_boxes(doc)))
        assert n <= OVERLAP_CEILING[key], (
            f"chart {key}: {n} overlapping label pairs, over the "
            f"{OVERLAP_CEILING[key]} ceiling")


def test_nothing_collides_with_a_fable_5_2_mark_or_label(charts):
    """🔴 ZERO, on both charts, and this is the figure that chose the scope.

    A chart whose job is to carry the Fable effort curve may not have that curve's
    labels sitting under other text. Every wider scope was rendered and counted and
    every one of them collided here; `RUNG_LABEL_LINES` records the table.
    """
    for key, doc in charts.items():
        bad = [(a[0], b[0]) for a, b in overlapping(rung_boxes(doc))
               if "Fable 5.2" in a[0] or "Fable 5.2" in b[0]]
        assert not bad, f"chart {key}: text collides with a Fable 5.2 label: {bad}"


def test_the_provenance_stamp_survives_on_both_charts(charts):
    """A screenshot of a chart must carry its own retrieval date."""
    import costmap as C
    for key, doc in charts.items():
        stamp = [t for cls, t in visible_texts(doc) if cls == "stamp"]
        assert stamp and all(C.corpus_date() in s for s in stamp), (
            f"chart {key}: no retrieval date on the chart itself: {stamp}")


# ----------------------------------------------------------------- the label's wording

def test_a_rung_whose_effort_cannot_be_named_raises_rather_than_drawing_a_blank():
    """`unknown` is a complete answer; a label that merely looks like one is not.

    A rung only exists because `costmap._effort_rank` found an effort word in its
    name, so `short_name` failing to find one means the two disagree — a bug that
    would otherwise ship as a dot with a model name and no setting.
    """
    import intelligence_vs_cost as M
    assert M.rung_label("Claude Fable 5.2 (Low, Default Fallback)") == \
        "Claude Fable 5.2 · low"
    with pytest.raises(ValueError, match="no effort word"):
        M.rung_label("Claude Fable 5.2")
