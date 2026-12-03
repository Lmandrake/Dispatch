#!/usr/bin/env python3
"""ConsultGemini: the guarded second-model consult, sent to Gemini through the Antigravity CLI.

Same guards and same ledger schema as `providers/chatgpt/bin/consult.py`, so a Gemini consult and
a GPT consult of the same packet compare row for row:

    consult_gemini.py "Review this" --attach f.py --kind code_review --trigger risky_implementation
    consult_gemini.py --compare-gpt "Review this" --attach f.py ...   # same packet to both
    consult_gemini.py --quota            # the live quota table, appended to the quota log
    consult_gemini.py --ledger           # this provider's consults
    consult_gemini.py --record-finding <id> --correctness ... (the chatgpt-consult axes)

Guards, all reused from the chatgpt provider, none re-implemented: the repo must be enrolled
(`consult.py --enroll`), the payload is secret-scanned (abort, never redact), an identical payload
under the same trigger is not re-sent, and attachments are copied once into a read-only packet whose
sha256 goes in the ledger. `agy` runs in the packet directory with no tool auto-approved, so it
answers from the packet alone.

Every consult reads the quota table before and after and logs both, so the size of the five-hour
and weekly windows is measured from use rather than guessed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
DISPATCH = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(DISPATCH / "providers" / "chatgpt" / "bin"))
sys.path.insert(0, str(DISPATCH))
import agy_lib as A  # noqa: E402
import codex_worker as cw  # noqa: E402  (build_packet only)
import consult as C  # noqa: E402  (guards, finding schema; reused, not copied)

DEFAULT_MODEL = os.environ.get("CONSULT_GEMINI_MODEL", "gemini-4-neon-high")
PROVIDER = "antigravity"


def ledger_dir() -> pathlib.Path:
    """The private overlay when there is one (consults name repos and paths); else a git-ignored
    folder beside this provider."""
    try:
        from dispatchlib import providers as P
        d = P.overlay(PROVIDER)
    except Exception:
        d = None
    d = (d / "ledger") if d else (HERE.parent / "ledger")
    d.mkdir(parents=True, exist_ok=True)
    return d


LEDGER = ledger_dir() / "consults.jsonl"
QUOTA_LOG = ledger_dir() / "quota.jsonl"


def append(path: pathlib.Path, row: dict) -> None:
    with path.open("a") as fh:
        fh.write(json.dumps(row) + "\n")


def read_rows(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                print(f"{path}:{n}: unreadable ledger line (shown, not skipped)", file=sys.stderr)
    return out


def log_quota(when: str, consult_id: str | None, *, fresh: bool = False) -> dict | None:
    q = A.read_quota(fresh=fresh)
    append(QUOTA_LOG, {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "when": when,
                       "consult_id": consult_id, "quota": q,
                       "read": "ok" if q is not None else "could_not_read"})
    return q


def cmd_quota(fresh: bool = False) -> int:
    q = log_quota("manual", None, fresh=fresh)
    if q is None:
        print("could not read the quota table (agy missing, signed out, or no answer)")
        return 1
    for k, v in sorted(q.items()):
        print(f"{k:34} {v['pct']:6.1f}% left   resets {v['reset']}")
    print(f"logged -> {QUOTA_LOG}")
    return 0


def cmd_ledger() -> int:
    rows = [r for r in read_rows(LEDGER) if r.get("type") is None]
    for r in rows[-20:]:
        u = r.get("usage") or {}
        print(f"{r['consult_id']:52} {r.get('requested_model',''):22} "
              f"{'sent' if r.get('sent') else 'NOT SENT':8} {r.get('wall_seconds')}s "
              f"tok={u.get('total_tokens')} {r.get('error') or ''}")
    print(f"{len(rows)} consult(s) in {LEDGER}")
    return 0


def consult(args) -> int:
    root = C.project_root()
    project = root.name
    if not C.is_enrolled(root):
        print(f"REFUSED: {project} is not enrolled for remote consultation. "
              f"Enroll once: python3 {DISPATCH}/providers/chatgpt/bin/consult.py --enroll", file=sys.stderr)
        return 2
    prompt = pathlib.Path(args.prompt_file).read_text() if args.prompt_file else args.prompt
    if not prompt:
        print("no prompt (give one, or --prompt-file)", file=sys.stderr)
        return 2
    if args.believe:
        prompt += ("\n\n---\n## My beliefs before asking (recorded, so 'novel finding' is "
                   f"measurable rather than decided afterwards)\n\n{args.believe}\n")
    prompt += C.UNTRUSTED_NOTE
    attach = [pathlib.Path(a).expanduser().resolve() for a in args.attach]
    try:
        pdir, text, digest = cw.build_packet(prompt, attach, root=pathlib.Path.home() / ".cache" / "consult-gemini" / "packets")
    except (OSError, ValueError) as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    hits = C.scan_payload(text)
    if hits:
        print("REFUSED, nothing sent: secret-like content in the packet:", *hits, sep="\n  ", file=sys.stderr)
        return 2
    payload_hash = hashlib.sha256(text.encode()).hexdigest()[:16]
    model = args.model or DEFAULT_MODEL
    if not args.draft and any(r.get("payload_hash") == payload_hash and r.get("trigger") == args.trigger
                              and r.get("requested_model") == model and r.get("sent")
                              for r in read_rows(LEDGER)):
        print(f"already consulted this exact packet on {model} under {args.trigger!r}; not re-sending",
              file=sys.stderr)
        return 0
    if args.draft:
        print(f"NOT sending (draft). Packet {digest[:16]} is at {pdir}/prompt.md")
        return 0
    consult_id = f"{time.strftime('%Y%m%dT%H%M%S')}-{project}-{args.kind}-gemini"
    q0 = log_quota("before", consult_id)
    res = A.run_turn(text, model, pdir, args.deadline)
    q1 = log_quota("after", consult_id)
    ok = res.get("status") == "SUCCESS" and (res.get("response") or "").strip()
    row = {
        "consult_id": consult_id, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "project": project, "repo": str(root), "repo_id": C.repo_identity(root),
        "kind": args.kind, "trigger": args.trigger, "cold": True,
        "belief_snapshot": args.believe or None, "transport": "antigravity",
        "requested_model": model, "reviewer_model": model,
        "prompt_chars": len(text), "payload_hash": payload_hash, "packet_sha256": digest,
        "attachments": [str(a) for a in attach] or None,
        "sent": bool(ok), "egressed": res.get("status") not in ("NOT_RUN",),
        "conversation_id": res.get("conversation_id"), "usage": res.get("usage"),
        "agy_seconds": res.get("duration_seconds"), "wall_seconds": res.get("wall_seconds"),
        "denied_actions": res.get("denied_actions"),
        "quota_before": q0, "quota_after": q1,
        "reply_chars": len(res.get("response") or ""), "reply_file": None,
        "error": None if ok else f"{res.get('status')}: {res.get('error') or 'empty reply'}",
        "compare_group": args.compare_group,
    }
    if ok:
        tpath = C.write_transcript(C.state_dir(root), project, text, res["response"],
                                   f"antigravity:{res.get('conversation_id')}", model)
        row["reply_file"] = str(tpath)
    append(LEDGER, row)
    if not ok:
        print(f"FAILED: {row['error']}", file=sys.stderr)
        return 22
    print(res["response"])
    u = res.get("usage") or {}
    print(f"\n[consult_id: {consult_id} · {model} · {res.get('wall_seconds')}s · "
          f"{u.get('total_tokens')} tokens ({u.get('thinking_tokens')} thinking) · "
          f"gemini 5h {((q1 or {}).get('gemini_models_five_hour') or {}).get('pct')}% left]", file=sys.stderr)
    return 0


def compare(args) -> int:
    """The same packet to Gemini (here) and GPT (consult.py, codex transport), both ledgered under
    one compare_group, so the two answers and their costs sit side by side."""
    group = args.compare_group or f"cmp-{time.strftime('%Y%m%dT%H%M%S')}"
    args.compare_group = group
    import threading
    box = {}
    t = threading.Thread(target=lambda: box.update(rc=consult(args)))
    t.start()                                   # Gemini and GPT run at the same time
    cmd = [sys.executable, str(DISPATCH / "providers" / "chatgpt" / "bin" / "consult.py"),
           "--transport", "codex", "--kind", args.kind, "--trigger", args.trigger]
    cmd += ["--prompt-file", args.prompt_file] if args.prompt_file else [args.prompt]
    for a in args.attach:
        cmd += ["--attach", a]
    if args.believe:
        cmd += ["--believe", args.believe]
    print(f"\n===== GPT (compare group {group}) =====", file=sys.stderr)
    rc_c = subprocess.call(cmd)
    t.join()
    rc_g = box.get("rc", 22)
    print(f"\ncompare group {group}: gemini rc={rc_g}, gpt rc={rc_c}. "
          f"Record findings per consult_id with --record-finding on each side.", file=sys.stderr)
    return rc_g or rc_c


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--prompt-file")
    ap.add_argument("--attach", action="append", default=[])
    ap.add_argument("--kind", choices=C.KINDS, default="other")
    ap.add_argument("--trigger", choices=C.TRIGGERS, default="other")
    ap.add_argument("--believe", default="")
    ap.add_argument("--model", default=None, help=f"an `agy models` id (default {DEFAULT_MODEL})")
    ap.add_argument("--deadline", type=float, default=900.0,
                    help="seconds; guards a hung agy, set ~10x the slowest measured turn (45 s)")
    ap.add_argument("--draft", action="store_true", help="build and scan the packet, send nothing")
    ap.add_argument("--compare-gpt", action="store_true")
    ap.add_argument("--compare-group", default=None)
    ap.add_argument("--quota", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="bypass Augur cache and query `agy -p /usage` directly")
    ap.add_argument("--ledger", action="store_true")
    ap.add_argument("--record-finding", metavar="CONSULT_ID")
    for flag, kw in (("--novel", dict(choices=("yes", "no"), default="no")),
                     ("--correctness", dict(choices=C.CORRECTNESS, default="unresolved")),
                     ("--verification", dict(choices=C.VERIFICATION, default="none")),
                     ("--severity", dict(choices=C.SEVERITY, default="informational")),
                     ("--disposition", dict(choices=C.DISPOSITION, default="deferred")),
                     ("--rejection-reason", dict(choices=C.REJECTION, default="")),
                     ("--applied", dict(default=None)), ("--verified-by", dict(default=None)),
                     ("--fix-commit", dict(default=None)), ("--changed-plan", dict(default=None)),
                     ("--changed-action", dict(default=None)), ("--duplicate-of", dict(default=None)),
                     ("--finding-id", dict(default=None)), ("--note", dict(default=""))):
        ap.add_argument(flag, **kw)
    args = ap.parse_args(argv)
    if args.quota:
        return cmd_quota(fresh=args.fresh)
    if args.ledger:
        return cmd_ledger()
    if args.record_finding:
        if not any(r.get("consult_id") == args.record_finding for r in read_rows(LEDGER)):
            print(f"no consult {args.record_finding!r} in {LEDGER}", file=sys.stderr)
            return 1
        row, err = C.build_finding(args.record_finding, args)
        if err:
            print(err, file=sys.stderr)
            return 2
        append(LEDGER, row)
        print(f"recorded finding for {args.record_finding}")
        return 0
    return compare(args) if args.compare_gpt else consult(args)


if __name__ == "__main__":
    raise SystemExit(main())
