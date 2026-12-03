#!/usr/bin/env python3
"""Measure the size of agy's quota windows: run real turns IN PARALLEL, read /usage after each one
finishes, and log tokens spent against percent moved until the pool's five-hour meter falls by --drop.

    measure_window.py --model gemini-4-neon-high --workers 6 --drop 5 --out <jsonl>

Each row: the turn's usage and the full quota table read right after it. Tokens-per-percent is read
from the rows afterwards. Stops at --drop, at --max-turns, on a failed turn, or on an unreadable quota.
Other agy use on the same account moves the same meter: subtract it from its own ledgers.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import pathlib
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import agy_lib as A  # noqa: E402

TASK = ("Write a careful, complete technical essay (about 1500 words) on topic {i}: {t}. "
        "Use concrete examples and end with a short list of open questions.")
TOPICS = ["race conditions in file-based job queues", "idempotent retries over flaky APIs",
          "calibrating a binary classifier's probabilities", "designing a resumable batch crawler",
          "detecting silent data loss in ETL", "testing a test oracle", "cache invalidation strategies",
          "measuring LLM review recall honestly", "schema migration without downtime",
          "denominator collapse in metrics"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gemini-4-neon-high")
    ap.add_argument("--pool", default="gemini_models")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--drop", type=float, default=5.0)
    ap.add_argument("--max-turns", type=int, default=120)
    ap.add_argument("--deadline", type=float, default=900.0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    key = f"{a.pool}_five_hour"
    q0 = A.read_quota(fresh=True)
    if q0 is None or key not in q0:
        print(f"could not read {key} before starting: {q0}")
        return 1
    start_pct = q0[key]["pct"]
    lock = threading.Lock()
    state = {"cum": 0, "done": 0, "stop": None}
    with out.open("a") as fh:
        fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "turn": 0, "run": "parallel",
                             "workers": a.workers, "model": a.model, "quota": q0}) + "\n")

    def one(i: int) -> None:
        if state["stop"]:
            return
        work = pathlib.Path(tempfile.mkdtemp(prefix="agy-measure-"))
        r = A.run_turn(TASK.format(i=i, t=TOPICS[i % len(TOPICS)]), a.model, work, a.deadline)
        q = A.read_quota(fresh=True)
        tot = (r.get("usage") or {}).get("total_tokens") or 0
        with lock:
            state["cum"] += tot
            state["done"] += 1
            row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "turn": i, "run": "parallel",
                   "model": a.model, "status": r.get("status"), "usage": r.get("usage"),
                   "wall_seconds": r.get("wall_seconds"), "cum_total_tokens": state["cum"], "quota": q}
            with out.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
            pct = (q or {}).get(key, {}).get("pct")
            print(f"turn {i}: {r.get('status')} tok={tot} cum={state['cum']} {key}={pct}", flush=True)
            if r.get("status") != "SUCCESS":
                state["stop"] = f"stopping: turn failed ({r.get('status')}: {r.get('error')})"
            elif pct is None:
                state["stop"] = "stopping: quota unreadable after the turn"
            elif start_pct - pct >= a.drop:
                state["stop"] = f"done: {key} fell {start_pct - pct:g} points over {state['cum']} tokens in {state['done']} turns"

    with cf.ThreadPoolExecutor(a.workers) as ex:
        futs = [ex.submit(one, i) for i in range(1, a.max_turns + 1)]
        for f in cf.as_completed(futs):
            f.result()
            if state["stop"]:
                for g in futs:
                    g.cancel()
    print(state["stop"] or f"stopping at max turns ({a.max_turns}) after {state['cum']} tokens")
    return 0 if (state["stop"] or "").startswith("done") or not state["stop"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
