# Consulting from WSL or Linux: one door, the Linux Codex CLI

Every Codex call on a machine with a native Linux CLI goes through `providers/chatgpt/bin/gpt_door.py`: `ask` (a question),
`image` (make or change a picture) and `agent` (an agent run in a folder). Page:
`design/specs/2026-11-23-one-codex-door/boundary.md`. One sign-in folder (`$CODEX_HOME`, else `~/.codex`) serves all of it,
at the same time. The Windows `codex.exe` route is retired: a call to it is refused by name and logged as
`WINDOWS_RETIRED`. A Mac with only the container uses `consult.py` (`codex/README.md`).

```bash
python3 ~/dev/Dispatch/providers/chatgpt/bin/gpt_door.py ask "Review this change" -f path/to/file.py
python3 ~/dev/Dispatch/providers/chatgpt/bin/gpt_door.py image "a brass bolt on a transparent background" --out bolt.png
python3 ~/dev/Dispatch/providers/chatgpt/bin/gpt_door.py agent --cwd DIR --task-file brief.md --result result.md
```

- **Inline every input into a question** (`-f`), between `===== FILE: <name> =====` markers; the door does it. Names
  relative to the repo let the answer cite `file:line` you can check.
- **Model `gpt-6.1-sol`, effort `high` by default** for a question; a picture has its own default model.

## Size, time, and parallelism

- **Keep a consult under about 700k characters.** A 777k-char consult had the middle of its inlined
  prompt silently dropped, and the model still answered with confidence. It said so only because it
  was asked to. Each prompt should ask for an **"Outside this slice"** list of anything it could not
  see, and you should re-run a smaller consult for whatever lands there (2026-10-10).
- **Slice large reviews with a manifest.** Write one file list per consult, put every source file in
  exactly one slice, and include the shared context (the design and its prior review) in all of them.
  The prompt then says: "Review ONLY against the code you can see; when a claim depends on code not
  in this slice, say 'outside this slice' rather than guessing."
- **Budget time for it.** At high effort, ~700k-char consults took 438–970 s each. A 1500 s timeout
  suits ordinary consults; give large slices 3000 s.
- **Run consults one at a time, or guard them.** Two consults launched at the same moment once
  crossed answers: the run about subject A got back an answer about subject B (2026-10-02). If you do
  run them in parallel, name the subject in the prompt, ask the answer to restate it, and check it.
- **No live process does not mean a dead consult.** It may have finished and written its answer while
  you waited on a monitor. Read the output file before reporting it dead. One consult was reported to
  the user as dead 50 minutes after it had finished.

## Failure modes that look like answers

- **Expired ChatGPT auth** prints a plausible session header, then repeated 401 refresh-token errors,
  then exits 1. Grade the answer body, never the header or the exit code. Re-login is the agent's
  act: `gpt_door.py renew`, finish the page in the user's signed-in Chrome (SKILL.md, Sign-in).
- **An empty or missing `answer.md`** means the consult failed. Keep the job dir and read the tail of
  codex's log; do not retry blind.

## Framing that produced findings (complements `prompt-patterns.md`)

**Code/design review.** Open with "You are an adversarial senior reviewer for <project>", give one
paragraph of context, list numbered topics to check the design against the code, then fix the output
format:

- `## Findings`: numbered, each with severity (BLOCKER / MAJOR / MINOR), a title, evidence as exact
  `file:line` from the inlined files, why it matters, and a concrete fix. "Only real, evidenced
  findings; no style nits."
- `## Design claims verified`: the claims it checked and found true.
- `## Outside this slice`: anything it could not check.

End with "Be specific and terse. Do not rewrite the design."

**Stuck bug.** The brief carries the symptom and its class, expected vs actual, the last-known-good
state and what changed since, versions, the failing result rows, the log's **first** exception, what
was ruled out and by which check, and the relevant source excerpts (GPT reads nothing it is not
given). Ask one question: **"Rank the hypotheses and give the cheapest test that tells each apart."**

## Reading the answer

- **GPT's answer is a hypothesis, never a verdict.** Test each material claim with the strongest
  instrument that fits: a script, the source, the log, a bisection. Nothing it says closes work or
  reaches the user as a finding until that test has passed.
- **Verify every line-level claim against the file.** One consult reported an extra closing brace in
  a 153-line file whose braces balanced 27/27.
- Keep the prompt and the answer next to the work while it is live. Commit only what survives: the
  tests that were confirmed, and the false theories worth knowing.
