# Measured results: summary tables

The figures quoted in the README, with the method in one line each. Per-run data and
transcripts are not published; these tables are the record. Directions matter more than
the last digit: n is small throughout and every interval is stated where one exists.

**For the local-model / harness decision, the private codegen studies come down to one
figure that governs the rest** (a frontier model in a thin harness costs ~12k tokens per trial, which
caps what any local offload can save).

## Second review pass (code review)

42 real escaped bugs, 14 snapshots, 7 repos, 3 runs per shape, scoped packets, Sonnet judge,
bootstrap intervals.

| shape | recall | judged false alarms per run |
|---|---|---|
| one Opus review | 0.42 | n/a |
| second blind Opus | 0.51 | about 0.9 |
| blind GPT | 0.53 | about 0.1 |
| Sonnet critic of the Opus review | 0.53 | n/a |

GPT minus a second Opus: +0.03 recall, 90% CI -0.03 to +0.08, a tie. Giving the reviewer the whole
repo instead of the change cut one-Opus recall from 0.42 to 0.15 (partial run, 68 of 135 calls).
Synthetic bug puzzles are not a usable benchmark here: Opus alone scored 0.97 on them.

## Harness comparison (same model, Sonnet 5.5)

| suite | Claude Code | Pi | OMP |
|---|---|---|---|
| 10 short tasks, n=3 | 30/30 | 30/30 | 29/30 |
| 5 harder tasks, pooled over two runs | 20/30 | 23/30 | 20/30 |

All three tie within 90% intervals on the harder suite. Pi sent about 12k context tokens per
task against about 93k for Claude Code, and took about 30% less wall time. Claude Code was the
only harness with no crash or stall across 120 capability runs (Pi 1, OMP 3).

## Local CPU per headless task

Pi about 0.4 CPU-s, Claude Code as configured about 3.9, Claude Code with `--bare` about the
same as Pi, OMP heaviest. Small n (3 headless reps), one busy laptop on battery.

## Gemini through Google Antigravity (2026-11-30)

Gemini 4 Neon at High effort, through the `agy` CLI, as a blind reviewer on the same 42 escaped bugs
(14 snapshots, 7 repos, 3 runs, same packets, same Sonnet judge). **It is the first second reviewer
measured here that beats a second Opus with an interval clear of zero.**

| reviewer | recall alone | as the second reviewer after one Opus | judged false alarms added per run |
|---|---|---|---|
| Opus | 0.42 | 0.51 (blind Opus) | about 0.9 |
| GPT | 0.45 | 0.53 | about 0.1 |
| Gemini | **0.55** | **0.57** | about 0.7 |
| GPT and Gemini both | | **0.61** | |

Paired, 90% CI: Gemini minus a second Opus as the second pass +0.07 recall (+0.01 to +0.13), strict
recall +0.05 (+0.01 to +0.11), utility +0.08 (+0.01 to +0.15). GPT minus a second Opus was +0.03
(-0.03 to +0.08), a tie. Gemini minus GPT as the second pass: +0.04 (-0.02 to +0.11), a tie, and
level on utility because GPT raises fewer false alarms. Both outside reviewers over GPT alone: +0.08
(+0.03 to +0.14). One Gemini call alone matched two Opus reviews (0.55 against 0.51). Bugs that first
surfaced in live use stayed hard for every reviewer (best per-call rate 0.26).

Caveats: Gemini (November 2026) was compared with the October Opus and GPT outputs, not re-run ones;
the judge is a Claude model, unchecked for bias toward Gemini's longer reviews. Speed: about 5.5
minutes and 66k tokens per review (most of it thinking), none on a Claude account.
