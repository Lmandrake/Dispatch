# Gemini: Google's Antigravity CLI as a daily coding harness

`Gemini` starts `agy` the way `Claude` starts Claude Code: in the current directory, Gemini 4 Neon
High, no permission prompts. Interactive local launches title the terminal window/tab
`Gemini: <Project>` (derived from the git repo root basename, else the current directory basename)
and restore it on exit; non-interactive runs (`-p`/`--print`, redirected stdio, subcommands) leave
the title alone. `Deskgemini [name]` starts the same thing on the Work Desktop from the
Laptop, in a persistent tmux session, through Machinist's `deskrun`, titled
`DESKRUN GEMINI: <Project>` (a waypoint name as `name` starts in that project, e.g.
`Deskgemini rimmandrake`; reattach with the same command).

Install on a machine (agy itself first: `curl -fsSL https://antigravity.google/cli/install.sh | bash`):

    sh ~/dev/Dispatch/harnesses/gemini/Gemini --install

That links `Gemini` and `Deskgemini` into `~/.local/bin`, writes `~/.gemini/AGENTS.md` from
`AGENTS.global.md`, and merges into agy's `~/.gemini/antigravity-cli/settings.json`:
`toolPermission: always-proceed`, `agentMode: auto`, `allowNonWorkspaceAccess: true`, and
`trustedWorkspaces` = `~/dev`, every git repo under it, `~/checkout` (agy otherwise asks "Do you
trust this folder?" once per repo). `settings.reference.json` shows the shape.

## Measured 2026-11-30 (Desktop)
- agy reads `AGENTS.md` / `GEMINI.md` (workspace and `~/.gemini/`), never `CLAUDE.md`. The global
  `AGENTS.md` tells it to read `~/.claude/CLAUDE.md` and the repo's `CLAUDE.md` files: in a session
  it opened both before its first reply and quoted the commit-message rule from the global file.
- `--dangerously-skip-permissions` plus the settings above: a turn that ran `git log` asked nothing
  and denied nothing. Interactive: no prompts after the first-run onboarding.
- First run asks for a theme, the data-sharing opt-in (left unticked) and folder trust; a fresh
  sign-in is the Google OAuth code page (the desktop app's keyring sign-in did not carry into a new
  interactive session).
- `Deskgemini`'s remote half (waypoint cd, then `Gemini` in tmux) verified on the Desktop; the
  Laptop half is `deskrun` with `DESKRUN_CMD=Gemini`, not yet run from the Laptop.

## Traps
- `Deskgemini NAME -p '...'` fails (`deskrun: unknown option -p`): Deskgemini only opens an
  interactive tmux session. A headless Desktop turn from the Laptop is
  `ssh <desktop> "zsh -lc 'Gemini -p ...'"` (Laptop, 2026-11-30: answered OK). The Laptop needs no
  agy or sign-in of its own for Deskgemini; agy runs on the Desktop.
- A tmux pane wraps agy's long OAuth URL; read it with `tmux capture-pane -p -J` (joined) or rebuild
  it from the wrapped lines, or Google answers "Required parameter is missing: response_type".
