#!/usr/bin/env python3
"""Chart 08: what it costs to get ONE task solved, model by model, on one benchmark.

    python3 tools/charts/cost_to_solve.py [eval-slug ...]   (default: the three below)

Charts 06/07 price one ATTEMPT at the whole index. This prices a SUCCESS on one task
family: AA's per-evaluation cost per task divided by its pass rate, i.e. the expected
spend if you retry until it works. A cheap model that rarely succeeds, or that burns
far more tokens per attempt, can cost more per solved task than a dearer one -- which
is the U this chart exists to show.

x is every AA row that publishes per-evaluation data, ORDERED by AA Intelligence Index
(a ranked list, not a scale); the models and effort settings we can reach are coloured
and named, the rest are grey context. The trend is a rolling median over the WHOLE
field: our fleet alone (about 40 rows, mostly two vendors) is too vendor-dominated to
show the shape. y is log dollars. Reads `costmap` only.

Assumptions, stated on the chart: retries are independent and success is checkable
for free. Neither is true in practice, so the left arm is if anything understated.
"""
from __future__ import annotations

import math
import pathlib
import statistics
import sys

HERE = pathlib.Path(__file__).resolve()
REPO = HERE.parent.parent.parent
sys.path.insert(0, str(REPO / "evals" / "harness"))
sys.path.insert(0, str(HERE.parent))

import costmap as C  # noqa: E402
import intelligence_vs_cost as V  # noqa: E402

EVAL_NAMES = {
    "terminal-bench-science": "Terminal-Bench Science (agentic scientific computing)",
    "terminalbench-4-0": "Terminal-Bench 4.0 (agentic terminal tasks)",
    "frontiercode-2-0": "FrontierCode 2.0 (coding)",
}
W, H = 1180, 760
L, R, T, B = 112, 30, 40, 250
PX0, PX1, PY0, PY1 = L, W - R, T, H - B
#: Below this pass rate the estimate rests on a handful of successes: drawn hollow.
NOISY_P = 0.05
#: Rolling-median window for the trend, in models (of the whole field).
WINDOW = 15
OTHER = "published"


def rows_for(slug: str):
    models = C._load(C.AA_COST)["models"]
    fleet = C.load_fleet()
    group = {p.aa_name: p.group for p in fleet if p.aa_name}
    for v in C.load_ladders(fleet).values():
        for q in v:
            group.setdefault(q.aa_name, q.group)
    out = []
    for name, rec in models.items():
        e = rec.get("evaluations", {}).get(slug)
        if not e or not e.get("costPerTask") or rec.get("intelligenceIndexIsEstimated"):
            continue
        p = float(e.get("score") or 0.0)
        c = float(e["costPerTask"])
        out.append(dict(name=name, group=group.get(name, OTHER),
                        ii=float(rec["intelligenceIndex"]), p=p, try_usd=c,
                        solve=(c / p if p > 0 else math.inf),
                        tok=e.get("outputTokensPerTask")))
    out.sort(key=lambda r: r["ii"])
    return out


def trend(rows):
    vals = [r["solve"] for r in rows]
    h = WINDOW // 2
    return [statistics.median(vals[max(0, i - h):i + h + 1]) for i in range(len(vals))]


def build(rows):
    n = len(rows)
    finite = [r["solve"] for r in rows if math.isfinite(r["solve"])]
    lo = 10 ** math.floor(math.log10(min(finite)))
    top = 10 ** math.ceil(math.log10(max(finite)))
    ceil_y = PY0 + 14  # where "never solved" sits

    def sx(i):
        return PX0 + (i + 0.5) / n * (PX1 - PX0)

    def sy(v):
        if not math.isfinite(v):
            return ceil_y
        span = math.log10(top) - math.log10(lo)
        return PY1 - (math.log10(v) - math.log10(lo)) / span * (PY1 - PY0 - 34)

    P = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Expected cost to solve one '
         f'task against model capability rank">']
    d = lo
    while d <= top * 1.0001:
        for m in (1, 10 ** 0.5):
            v = d * m
            if v > top * 1.0001:
                break
            y = sy(v)
            P.append(f'<line x1="{PX0}" y1="{y:.1f}" x2="{PX1}" y2="{y:.1f}" class="grid"/>')
            if m == 1:
                lab = f"${v:,.0f}" if v >= 1 else f"${v:g}"
                P.append(f'<text x="{PX0 - 10}" y="{y + 8:.1f}" class="tick" '
                         f'text-anchor="end">{lab}</text>')
        d *= 10
    P.append(f'<line x1="{PX0}" y1="{ceil_y:.1f}" x2="{PX1}" y2="{ceil_y:.1f}" '
             f'class="grid" style="stroke-dasharray:4 4;opacity:.5"/>')
    P.append(f'<text x="{PX0 + 6}" y="{ceil_y - 6:.1f}" class="kt">never solved (0% pass): '
             f'no amount of retrying gets there</text>')

    tr = trend(rows)
    pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(tr))
    P.append(f'<polyline points="{pts}" fill="none" stroke="var(--ink2)" '
             f'stroke-width="5" opacity=".28" stroke-linejoin="round"/>')

    # Context first, so our marks draw on top of it.
    for i, r in enumerate(rows):
        if r["group"] != OTHER:
            continue
        tip = f"{r['name']}: ${r['solve']:.2f}/solved task (not reachable)"
        P.append(f'<circle cx="{sx(i):.1f}" cy="{sy(r["solve"]):.1f}" r="4" '
                 f'fill="var(--mut)" opacity=".35"><title>{V.esc(tip)}</title></circle>')
    # One axis label per model family (the cheapest-per-solve effort setting): the
    # expensive end packs a dozen effort settings of the same few models into a
    # few pixels. Every mark keeps its tick and its tooltip.
    labelled = {}
    for i, r in enumerate(rows):
        if r["group"] != OTHER:
            fam = V.short_name(r["name"]).split(" \u00b7 ")[0]
            if fam not in labelled or r["solve"] < rows[labelled[fam]]["solve"]:
                labelled[fam] = i
    label_idx = set(labelled.values())
    for i, r in enumerate(rows):
        if r["group"] == OTHER:
            continue
        colour, shape, _ = V.GROUP_STYLE[r["group"]]
        x, y = sx(i), sy(r["solve"])
        tier = C.MEASURED if r["p"] >= NOISY_P else C.AA_ESTIMATED
        tok = f", {r['tok'] / 1e3:.0f}k output tokens/attempt" if r.get("tok") else ""
        tip = (f"{r['name']}: ${r['try_usd']:.2f}/attempt, pass {r['p'] * 100:.1f}%"
               f" -> ${r['solve']:.2f}/solved task{tok}; index {r['ii']:.1f}")
        P.append(f'<g><title>{V.esc(tip)}</title>{V.mark(x, y, shape, colour, tier, r=6)}</g>')
        P.append(f'<line x1="{x:.1f}" y1="{PY1}" x2="{x:.1f}" y2="{PY1 + 6}" '
                 f'stroke="{colour}"/>')
        if i in label_idx:
            P.append(f'<text transform="translate({x + 3:.1f},{PY1 + 12}) rotate(-62)" '
                     f'class="lb" text-anchor="end" fill="{colour}">'
                     f'{V.esc(V.short_name(r["name"]))}</text>')

    ours = [i for i in range(n) if rows[i]["group"] != OTHER and rows[i]["p"] >= NOISY_P]
    if ours:
        best = min(ours, key=lambda i: rows[i]["solve"])
        P.append(f'<text x="{sx(best):.1f}" y="{sy(rows[best]["solve"]) + 26:.1f}" '
                 f'class="reflbl" text-anchor="middle">cheapest of ours per solve: '
                 f'${rows[best]["solve"]:.2f}</text>')

    P.append(f'<line x1="{PX0}" y1="{PY1}" x2="{PX1}" y2="{PY1}" stroke="var(--mut)" '
             f'opacity=".5"/>')
    P.append(f'<text x="{(PX0 + PX1) / 2:.0f}" y="{H - 10}" class="axl" '
             f'text-anchor="middle">every model, ordered by AA Intelligence Index →</text>')
    P.append(f'<text transform="translate(26,{(PY0 + PY1) / 2:.0f}) rotate(-90)" '
             f'class="axl" text-anchor="middle">cost per SOLVED task</text>')

    kx, ky, dy = PX1 - 300, PY0 + 40, 15
    keys = [s for g, s in V.GROUP_STYLE.items() if any(r["group"] == g for r in rows)]
    j = 0
    for colour, shape, what in keys:
        P.append(V.mark(kx + 7, ky + j * dy, shape, colour, C.MEASURED, r=4.3))
        P.append(f'<text x="{kx + 17}" y="{ky + j * dy + 3.4:.1f}" class="kt">{V.esc(what)}</text>')
        j += 1
    P.append(f'<circle cx="{kx + 7}" cy="{ky + j * dy}" r="4" fill="var(--mut)" opacity=".5"/>')
    P.append(f'<text x="{kx + 17}" y="{ky + j * dy + 3.4:.1f}" class="kt">not reachable '
             f'(context, unlabelled)</text>')
    j += 1
    P.append(V.mark(kx + 7, ky + j * dy, "circle", "var(--mut)", C.AA_ESTIMATED, r=4.3))
    P.append(f'<text x="{kx + 17}" y="{ky + j * dy + 3.4:.1f}" class="kt">hollow: pass rate '
             f'under {NOISY_P:.0%}, few successes, noisy</text>')
    j += 1
    P.append(f'<line x1="{kx}" y1="{ky + j * dy}" x2="{kx + 14}" y2="{ky + j * dy}" '
             f'stroke="var(--ink2)" stroke-width="5" opacity=".3"/>')
    P.append(f'<text x="{kx + 17}" y="{ky + j * dy + 3.4:.1f}" class="kt">rolling median, '
             f'{WINDOW} neighbours, whole field</text>')
    P.append("</svg>")
    return "".join(P)


def prose(rows):
    rows = [r for r in rows if r["group"] != OTHER]
    ok = [r for r in rows if r["p"] >= NOISY_P]
    best = min(ok, key=lambda r: r["solve"])
    cheap = min(rows, key=lambda r: r["try_usd"])
    never = [r for r in rows if r["p"] == 0]
    top = rows[-1]
    s = (f'<b>Cheapest per attempt is not cheapest per success.</b> Of ours, '
         f'{V.esc(V.short_name(cheap["name"]))} is cheapest per attempt '
         f'(${cheap["try_usd"]:.3f}) and solves {cheap["p"]:.1%}; '
         f'{V.esc(V.short_name(best["name"]))} costs ${best["try_usd"]:.2f} an attempt and '
         f'is the cheapest way to a solved task, at ${best["solve"]:.2f}. ')
    if never:
        s += (f'{len(never)} of ours never solve one at any price '
              f'({V.esc(", ".join(V.short_name(r["name"]) for r in never))}). ')
    s += (f'At the top, {V.esc(V.short_name(top["name"]))} pays ${top["solve"]:.2f} per '
          f'solve: capability past what the task needs is bought by the token.')
    return s


def shape(rows):
    """Left end, minimum and right end of the field-wide trend, for the subtitle."""
    tr = trend(rows)
    i = min(range(len(tr)), key=tr.__getitem__)
    return tr[0], tr[i], rows[i]["ii"], tr[-1]


def render(slug):
    rows = rows_for(slug)
    ours = sum(1 for r in rows if r["group"] != OTHER)
    if len(rows) < 2 * WINDOW or not ours:
        raise SystemExit(f"only {len(rows)} models ({ours} ours) carry {slug}; refusing")
    left, low, low_ii, right = shape(rows)
    fmt = lambda v: "never" if not math.isfinite(v) else f"${v:,.2f}"  # noqa: E731
    title = f"Cost to get one task solved: {EVAL_NAMES.get(slug, slug)}"
    out = REPO / "charts" / f"08-cost-to-solve-{slug}.html"
    doc = ("<!doctype html><meta charset=utf-8>\n"
           '<meta name=viewport content="width=device-width,initial-scale=1">\n'
           f"<title>{V.esc(title)}</title>\n<style>{V.CSS}</style>\n"
           f"<h1>{V.esc(title)}</h1>\n"
           f"<h2>Expected spend to one success = AA cost per attempt &#247; pass rate "
           f"&#183; {len(rows)} models, {ours} reachable &#183; field median "
           f"<b>{fmt(left)}</b> at the weak end, bottoms at <b>{fmt(low)}</b> near index "
           f"{low_ii:.0f}, climbs to <b>{fmt(right)}</b> at the top</h2>\n"
           f"<p class=take>{prose(rows)}</p>\n"
           f"{build(rows)}\n"
           f"<p class=note><b>Assumes</b> independent retries and a free check of success. "
           f"Real retries are correlated (a model that fails a task tends to fail it again) "
           f"and checking costs a human or a test suite, so the left arm is understated. "
           f"Axis labels name one setting per model family (its cheapest per solve); "
           f"hover any mark for the rest. "
           f"One benchmark, one task family: the bottom of the U moves with the task. "
           f"<b>Every y here is AA's hosted price</b>, including the models we reach "
           f"free &mdash; the local triangle and the on-prem square cost us electricity "
           f"and nothing respectively, so for those two this axis reads “what a "
           f"third party charges to run these weights”, not what we are billed. "
           f"Their <em>pass rates</em> are the part that transfers. "
           f"<b>Source:</b> artificialanalysis.ai per-evaluation cost and score, retrieved "
           f"{C.corpus_date()}.</p>\n")
    out.write_text(doc)
    print(f"wrote {out.name} · {len(rows)} models ({ours} ours) on {slug}")


def main(argv):
    for slug in argv[1:] or list(EVAL_NAMES):
        render(slug)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
