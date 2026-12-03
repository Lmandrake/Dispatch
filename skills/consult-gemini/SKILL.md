---
name: consult-gemini
description: >-
  Consult Gemini (Gemini 4 Neon, Carbon, Argon, Hydrogen and Gemini 3.8 Flash) through Google's Antigravity CLI `agy` as an independent second model, with the same guards and ledger as chatgpt-consult so Gemini and GPT answers to one packet compare row for row. Use when the user says "ask Gemini", "consult Gemini", "ConsultGemini", "compare Gemini and GPT", or names Antigravity; and for a third blind reviewer where chatgpt-consult's triggers fire. Free science-program quota, public material only.
---

# ConsultGemini

The method (when to consult, union-don't-vote, verify every finding, record one row per finding) is
**`~/dev/Dispatch/skills/chatgpt-consult/SKILL.md`**. This skill is only what differs for Gemini.

**Tool:** `python3 ~/dev/Dispatch/providers/antigravity/bin/consult_gemini.py`
**Facts and measurements:** `~/dev/Dispatch/providers/antigravity/README.md`

```bash
G=~/dev/Dispatch/providers/antigravity/bin/consult_gemini.py
python3 $G "Review this for correctness bugs" --attach path/file.py --kind code_review --trigger risky_implementation
python3 $G --compare-gpt "same question" --attach path/file.py --kind code_review   # same packet to GPT too
python3 $G --quota      # windows left and reset times, logged
python3 $G --ledger     # recent consults: model, seconds, tokens
python3 $G --record-finding <consult_id> --correctness confirmed --verification test --severity major --disposition applied --applied <sha>
```

## What is the same as chatgpt-consult (reused, not copied)
Enrollment (`consult.py --enroll`, per repo), the secret scan (abort, never redact), no re-send of an
identical packet under the same trigger and model, the read-only packet with its sha256, the
untrusted-content note, `--believe`, the transcript in the repo's `.consult/transcript.md`, and the
FINDING row schema. `--compare-gpt` sends the identical packet through `consult.py --transport codex`
and stamps both rows with one `compare_group`.

## What differs
- **The ledger** is `<private overlay>/antigravity/ledger/consults.jsonl`; every consult also writes
  the quota table before and after to `quota.jsonl` beside it. Each row carries `usage` (input,
  output, thinking, total tokens), `agy_seconds`, `wall_seconds` and `quota_before`/`quota_after`.
- **No tools:** `agy` runs in the packet directory with nothing auto-approved, so a tool call is
  denied (listed in `denied_actions`) and Gemini answers from the packet alone, like the cold Codex
  consult. Never pass `--dangerously-skip-permissions` to a consult.
- **Default model `gemini-4-neon-high`** (owner, 2026-11-30: High only). AA v5.0.2: 59.8 against
  xhigh's 61.5, at about half the time per task. `CONSULT_GEMINI_MODEL` or `--model` with any
  `agy models` id.
- **Run turns in parallel** (owner, 2026-11-30): a turn takes ~2 min at the median and the quota is
  large, so several consults, or `--compare-gpt` (Gemini and GPT at once), never wait on each other. Effort is part of the id
  (`-low`…`-xhigh`); `--effort` conflicting with the id is refused by `agy`.
- **Exposure: external**, consumer Terms not yet read: nothing JPL-internal, sponsor-private or
  ITAR/EAR.

## Limits and resets, measured
- Two pools, each with a **five-hour** and a **weekly** window, read by `--quota`: "Gemini Models"
  and "Claude and GPT models" (agy also serves Claude Opus/Sonnet 5.5 and GPT-OSS 120B).
- **A window starts at its pool's first use and resets a fixed span later** (five hours; seven
  days). It is not a rolling window and not a calendar boundary.
- The meter is an integer percent. Window sizes: see the README's measurement table; a size quoted
  anywhere else without its date and token count is a guess.
- **Cost of one consult:** every turn carries ~10,000 tokens of agy's own system prompt. A
  ~4 KB code review on Neon xhigh took 310 s (before the High default) and 51k tokens, 39k of them thinking.

## Sign-in
`agy` shares the desktop app's sign-in (keyring, personal Gmail account). `--quota` or the probe
reporting signed out: re-login first (global rule 20): run `agy` once in a visible Terminal, or sign in
in the Antigravity app with "Sign in with Google", never the Business/Google Cloud route.
