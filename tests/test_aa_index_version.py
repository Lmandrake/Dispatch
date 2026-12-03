"""The AA index is REDEFINED under us, and a redefinition is not a drift.

Measured 2026-11-06. `references/artificial-analysis.json` declares Intelligence
Index v4.3.2; the live pages declare v5.0.1. Of 257 rows the two snapshots share, 21
disagree by more than 1% -- and every single one moved DOWN, by 14% to 77%. `Qwen3.8
27B`, the model we actually serve, halved at every effort setting (20.15 -> 10.03
non-reasoning, 33.70 -> 20.11 xhigh). That is not noise and not an
estimate-versus-measurement artefact: AA's own `intelligenceIndexIsEstimated` flag is
False on both sides for seven of them.

The trap this pins: the cost corpus holds BOTH generations at once, because
`carry_forward` deliberately preserves a row the live payload dropped rather than
letting a model vanish silently. That is the right call -- but it means a freshly
measured v5 score and a v4 score carried from October sit in one file, under one
`intelligenceIndex` key, and the chart plotted them on one y axis with nothing
distinguishing them. `carriedFrom` does NOT answer the question: a cost-only carry
keeps the fresh score and borrows only the x axis, so a `carriedFrom` row may well be
on the current index. Only `indexVersion` says what a score means.
"""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
CHARTS = REPO / "providers" / "omlx" / "tools" / "charts"
COST = REPO / "providers" / "omlx" / "references" / "artificial-analysis-cost.json"
INDEX = REPO / "providers" / "omlx" / "references" / "artificial-analysis.json"

sys.path.insert(0, str(CHARTS))
import aa_cost_fetch as aa  # noqa: E402


# ----------------------------------------------------- reading the version off a page

def test_the_version_is_read_from_the_page_prose():
    assert aa.index_version("the Artificial Analysis Intelligence Index v5.0.1 is") == "v5.0.1"


def test_the_most_specific_version_wins():
    """AA's prose carries both `v5` and `v5.0.1`; the bare major is not the answer."""
    assert aa.index_version("Intelligence Index v5 ... Intelligence Index v5.0.1") == "v5.0.1"


def test_a_page_declaring_no_version_reads_none_rather_than_a_guess():
    assert aa.index_version("no version anywhere in this text") is None


# ------------------------------------------------- carrying a row across a redefinition

def test_a_whole_row_carry_keeps_the_version_it_was_measured_under():
    """The score comes forward unchanged, so the version must come with it."""
    models = {}
    aa.carry_forward(models, {"Old Model": {"intelligenceIndex": 20.15,
                                            "indexVersion": "v4.3.2"}}, "2026-10-24")
    assert models["Old Model"]["indexVersion"] == "v4.3.2"
    assert models["Old Model"]["carriedFrom"] == "2026-10-24"


def test_a_carried_row_from_an_unstamped_snapshot_reads_unknown_not_the_live_version():
    """Every row in the pre-fix corpus is unstamped. Inheriting the live version would
    relabel 607 v4 scores as v5 in one run -- the exact error, with a receipt."""
    models = {}
    aa.carry_forward(models, {"Old Model": {"intelligenceIndex": 20.15}}, "2026-10-24")
    assert models["Old Model"]["indexVersion"] == "unknown"


def test_a_cost_only_carry_leaves_the_fresh_score_s_version_alone():
    """Here the SCORE is current and only the x axis is borrowed, so `carriedFrom` is
    set but the version must stay the live one. This is why `carriedFrom` cannot be
    read as "this score is stale"."""
    models = {"M": {"intelligenceIndex": 10.03, "indexVersion": "v5.0.1"}}
    carried = aa.carry_forward(models, {"M": {"intelligenceIndex": 20.15,
                                              "costPerTask": 3.77,
                                              "indexVersion": "v4.3.2"}}, "2026-10-24")
    assert carried == ["M"]
    assert models["M"]["indexVersion"] == "v5.0.1"
    assert models["M"]["intelligenceIndex"] == 10.03
    assert models["M"]["costPerTask"] == 3.77


def test_the_census_counts_rows_per_generation():
    assert aa.version_census({"a": {"indexVersion": "v5.0.1"},
                              "b": {"indexVersion": "v5.0.1"},
                              "c": {"indexVersion": "unknown"}}) == {"v5.0.1": 2,
                                                                     "unknown": 1}


def test_an_unstamped_corpus_censuses_empty_rather_than_inventing_a_generation():
    assert aa.version_census({"a": {"intelligenceIndex": 1.0}}) == {}


# --------------------------------------------------------------- the corpus on disk now

@pytest.mark.skipif(not COST.exists(), reason="cost corpus not present")
def test_the_corpus_declares_which_index_generation_it_is_on():
    doc = json.loads(COST.read_text())
    assert doc.get("_index_version"), "a corpus with no declared index version cannot "\
        "be compared with anything"
    assert doc.get("_index_version_census"), "the per-generation census is what reveals "\
        "a mixed file"


@pytest.mark.skipif(not COST.exists(), reason="cost corpus not present")
def test_every_row_says_which_generation_its_score_belongs_to():
    models = json.loads(COST.read_text())["models"]
    unstamped = [k for k, v in models.items() if not v.get("indexVersion")]
    assert not unstamped, f"{len(unstamped)} rows carry a score with no index "\
        f"generation, e.g. {unstamped[:3]}"


@pytest.mark.skipif(not (COST.exists() and INDEX.exists()),
                    reason="both corpora needed")
def test_the_two_corpora_are_on_different_generations_and_both_say_so():
    """Guards the diagnosis itself. If these ever agree, the disagreement below has
    some other cause and the comment in `aa_cost_fetch` is wrong."""
    old = json.loads(INDEX.read_text()).get("_index_version", "")
    new = json.loads(COST.read_text()).get("_index_version", "")
    assert "v4" in old, f"the per-skill corpus no longer declares v4: {old!r}"
    assert new.startswith("v5"), f"the cost corpus no longer declares v5: {new!r}"


@pytest.mark.skipif(not (COST.exists() and INDEX.exists()),
                    reason="both corpora needed")
def test_a_v5_score_is_never_higher_than_its_v4_score_on_the_shared_rows():
    """The redefinition has a DIRECTION, and that is what makes it a redefinition
    rather than noise: v5 is a harder suite. One row moving up would mean the two
    numbers differ for some other reason, and this whole account is suspect.

    Compared case-insensitively on purpose: the per-skill corpus spells the effort
    suffix lowercase (`Qwen3.8 27B (xhigh)`) and the cost corpus title-cases it
    (`(Xhigh)`), so a case-sensitive join silently drops exactly the four rows for the
    model we serve -- which is how the original audit put the disagreement at 17 rows
    instead of 21 and missed that xhigh had halved too.
    """
    a = json.loads(INDEX.read_text())["models"]
    c = json.loads(COST.read_text())["models"]
    la = {k.lower(): k for k in a}
    lc = {k.lower(): k for k in c}
    rose = []
    for lk in set(la) & set(lc):
        x, y = a[la[lk]].get("intelligenceIndex"), c[lc[lk]].get("intelligenceIndex")
        if x is None or y is None or not x:
            continue
        if y / x > 1.01:
            rose.append((la[lk], x, y))
    assert not rose, f"a v5 score came in ABOVE its v4 score: {rose[:5]}"


@pytest.mark.skipif(not (COST.exists() and INDEX.exists()),
                    reason="both corpora needed")
def test_the_model_we_serve_halved_and_the_lower_number_is_the_current_one():
    """`skills/omlx-delegate/SKILL.md` argues from this model's effort ladder, so the
    figures behind that argument are pinned here rather than left to prose."""
    c = json.loads(COST.read_text())["models"]
    non, xhigh = c["Qwen3.8 27B (Non-reasoning)"], c["Qwen3.8 27B (Xhigh)"]
    assert non["indexVersion"] == xhigh["indexVersion"] == "v5.0.1", \
        "both ends of the ladder must be on one generation or the ratio is meaningless"
    assert 9.5 < non["intelligenceIndex"] < 10.5
    assert 19.5 < xhigh["intelligenceIndex"] < 20.5
    # The LEVER survives the redefinition and in fact grows: 1.67x on v4, 2.00x on v5.
    assert xhigh["intelligenceIndex"] / non["intelligenceIndex"] > 1.9


# ------------------------------------------------ the chart reads the version too

def test_fleet_points_carry_index_version_and_off_generation_is_flagged():
    sys.path.insert(0, str(REPO / "providers" / "omlx" / "evals" / "harness"))
    import costmap as C
    fleet = C.load_fleet()
    cur = C.current_index_version(fleet)
    assert cur and cur.startswith("v")
    off = [p for p in fleet if C.off_generation(p, cur)]
    assert off and all(p.index_version != cur for p in off)
    assert not C.off_generation(C.Point("x", "g", "t", 1, 1, 1, 1, 1, 1, ""), cur)


# ------------------------------------- a seated model must not be a superseded version

def _costmap():
    sys.path.insert(0, str(REPO / "providers" / "omlx" / "evals" / "harness"))
    import costmap as C
    return C


def _newest_release_of(models: dict, line: str) -> tuple[str, str]:
    """(releaseDate, base name) of the newest release whose base name starts with `line`.

    Rows are per-EFFORT, so this answers at base-name granularity: which VERSION of a
    product line AA's corpus most recently carries, independent of which effort rung the
    fleet seats. Rows with no release date are skipped rather than sorted as empty.
    """
    dated = {(v.get("releaseDate") or ""): k.split(" (")[0]
             for k, v in models.items() if k.startswith(line) and v.get("releaseDate")}
    assert dated, f"no dated row in the corpus for the {line!r} line"
    d = max(dated)
    return d, dated[d]


@pytest.mark.skipif(not COST.exists(), reason="cost corpus not present")
def test_each_seated_claude_line_seats_its_NEWEST_version_not_a_superseded_one():
    """🔴 The gap this was written for, measured 2026-11-18: `OUTSIDE_FLEET` seated
    `Claude Fable 5.1 (Max)` at index 49.16 while the corpus carried `Claude Fable 5.2
    (Max)` at 64.56 -- the HIGHEST measured v5.0.1 score in the whole file, and the model
    the owner's ladder now spawns for the orchestrator seat. A chart whose question is
    "what can we reach" was answering it with a version we had stopped reaching.

    Seating a superseded version is invisible in every other check: both rows are
    v5.0.1, both measured, both carry a cost, so `test_every_row_says_which_generation`
    and the off-generation fade both pass while the chart names the wrong model.

    Checked per LINE, not globally: a line may legitimately seat several versions at once
    (Opus 5 on the gateway and Opus 5.5 outside are two real routes), so the rule is only
    that the newest version is seated SOMEWHERE, never that older ones are absent.
    """
    C = _costmap()
    models = json.loads(COST.read_text())["models"]
    seated = {n.split(" (")[0] for _l, n in
              C.GATEWAY_FLEET + C.BOTH_FLEET + C.OUTSIDE_FLEET if n}
    lines = sorted({" ".join(b.split()[:2]) for b in seated if b.startswith("Claude")})
    stale = []
    for line in lines:
        _d, newest = _newest_release_of(models, line)
        if newest not in seated:
            stale.append((line, newest, sorted(b for b in seated if b.startswith(line))))
    assert not stale, ("a seated Claude line is missing its newest version: "
                       + "; ".join(f"{ln}: corpus has {new!r}, fleet seats {have}"
                                   for ln, new, have in stale))


@pytest.mark.skipif(not COST.exists(), reason="cost corpus not present")
def test_the_highest_scoring_row_on_the_CURRENT_index_is_not_drawn_as_unreachable():
    """The best model in the field is either ours or a named gap -- never both.

    `frontier_not_ours` paints a row grey and crosses it as "we cannot reach this". While
    Fable 5.2 was unseated, FOUR of the seven frontier crosses were Fable rows, so the
    chart asserted the owner could not reach the model he spawns subagents with. Pinned at
    the top of the CURRENT generation only: a v4 score reads falsely high (see the module
    docstring) and must not be allowed to claim this slot.
    """
    C = _costmap()
    published = C.load_published()
    cur = C.current_index_version(published)
    assert cur, "nothing in the corpus is stamped; this test cannot see its own subject"
    on_gen = [p for p in published if p.index_version == cur]
    best = max(on_gen, key=lambda p: p.y)
    fleet = C.load_fleet()
    ladders = C.load_ladders(fleet)
    unreachable = {p.label for p in
                   C.frontier_not_ours(published, fleet + C.local_candidates(), ladders)}
    assert best.label not in unreachable, (
        f"{best.label!r} (index {best.y:.2f}, {cur}) is the best row on the current "
        "index and the chart draws it as a model we cannot reach")
