# Dated observations: GPT (consult) versus Anthropic models

These are **measurements, not rules**, and models, effort settings and gateways change
under them. **Every entry carries the date it was measured, the sample size, and a
re-measure-by date; an entry past its re-measure-by date is a hint to test again, not a
fact.** Add a new entry (newest first) when you measure something, and when a later
measurement contradicts an entry, mark the old one `SUPERSEDED <date>` rather than
deleting it, so the drift stays visible.

Entry shape: *date · what was compared · sample · result · caveats · re-measure by ·
raw files*.

**This file is the log, and it grows. `SKILL.md` does not.** The log lives here because
the skill has a hard line budget a test enforces, and an append-only record inside that
budget means every new measurement silently spends the room the routing rules need — the
cap was breached by this section twice before the split. A session that needs to know
how GPT and Opus actually compared reads this file; a session that needs to route does
not.

---

## 2026-10-30 · blind code review of a builder's diff: Opus 5.5 subagent versus `gpt_consult` (GPT, default effort)

- **Sample:** 4 builder diffs (85 to 118 lines each) whose real defects were found later
  by an independent tester or a review round, 9 known defects in all. Same prompt, same
  diff, both reviewers run at once. The prompt asked for confirmed defects only.
- **Recall of the known defects:** Opus 8 of 9, GPT 2 of 9. GPT answered "NONE" on one
  diff that held a real race. Opus also reported extra findings on two diffs; GPT's one
  extra (stale baseline after an offline switch) was real and Opus found it too.
- **Wall time:** Opus 33 to 59 s (mean 48 s, includes subagent startup and reading), GPT
  20 to 53 s (mean 38 s). Opus was **not** faster; the model-to-model call is not what
  made GPT slow.
- **GPT's real cost is failure, not slowness** (`gpt_calls.jsonl`, 48 logged calls,
  2026-10-29 to 10-30): median 172 s for a completed answer, p90 326 s, but 7 calls
  (15%) hit the 500 s timeout with no answer and 3 more returned almost nothing.
- **How to use it:** treat Opus as the **fallback when a GPT call times out or returns
  nothing**, and as a **second reader** on anything where a missed defect is costly. Do
  not swap GPT out wholesale on this evidence, and do not read it as "Opus is faster".
- **Caveats:** n is 4. The ground truth came from testers and from GPT's own review
  rounds, which may favour GPT in the other direction. One Opus run read git history, so
  it was not fully blind. GPT saw diffs only; on whole files with more context it did
  better.
- **Re-measure by:** 2026-11-27, or sooner if the GPT model, its effort default, or the
  Opus model changes. Raw prompts, diffs and both reviewers' answers are kept in the
  owner's private store.
