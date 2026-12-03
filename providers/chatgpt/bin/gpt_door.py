#!/usr/bin/env python3
"""gpt_door.py: the one door to Codex: questions, images, agent runs (design/specs/2026-11-23-one-codex-door).

    gpt_door.py ask "Review this plan for holes" -f plan.md [-i shot.png] [--lockdown]
    gpt_door.py image "a brass astrolabe, top-down" --out a.png [--input ref.png]     make or change a picture
    gpt_door.py agent --cwd DIR --task-file brief.md --result r.md [--events e.jsonl]  a Codex agent in a folder
    gpt_door.py status [--side S] [--home DIR] [--probe]     is the sign-in usable? (--probe: one real question)
    gpt_door.py renew  [--side S] [--home DIR] [--no-open]   device-code login, page opened in the browser
    gpt_door.py log [-n 20]                                  the last consults and their outcomes

Python: `ask(prompt, ...) -> Answer`, `build_prompt(question, files)`, `status()`, `renew()`.
Every path ends stderr with `[consult] VERDICT=<OUTCOME> exit=<n>`. No answer is never exit 0.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import door_signin  # noqa: E402

# ------------------------------------------------------------------ the one table of defaults
# purpose -> (model, reasoning effort). GPT_DOOR_MODEL (or the older CODEX_CONSULT_MODEL) overrides the model.
PURPOSES = {
    "consult": ("gpt-6.1-sol", "high"),
    "vision": ("gpt-6.1-sol", "high"),
    "research": ("gpt-6.1-sol", "high"),
    "agent": ("gpt-6.1-sol", "high"),
    "image": ("gpt-5.6-sol", "low"),    # the turn around the image tool; GPT_DOOR_IMAGE_MODEL overrides
}
DEFAULT_TIMEOUT_S = 1500    # a hang guard, far above a real consult (a 150 KB high-effort prompt ran ~580 s)


def defaults(purpose: str = "consult") -> tuple[str, str]:
    model, effort = PURPOSES[purpose]
    if purpose == "image":
        return os.environ.get("GPT_DOOR_IMAGE_MODEL") or model, effort
    return os.environ.get("GPT_DOOR_MODEL") or os.environ.get("CODEX_CONSULT_MODEL") or model, effort


# ------------------------------------------------------------------ outcomes: the four answers kept apart
EXIT = {"ANSWERED": 0, "AUTH": 20, "ALLOWANCE": 21, "TRANSPORT": 22, "MODEL_REFUSED": 22,
        "WINDOWS_RETIRED": 22, "DEADLINE": 23, "QUEUE_FULL": 24, "NO_IMAGE": 25, "FOREIGN_IMAGE": 26, "BAD_IMAGE": 27,
        "BAD_INPUT": 2, "NO_ANSWER_UNCLASSIFIED": 1}
KINDS = ("answered", "failed", "no_answer_in_time", "could_not_start")
EXIT_AUTH, EXIT_ALLOWANCE, EXIT_TRANSPORT, EXIT_DEADLINE, EXIT_UNCLASSIFIED = 20, 21, 22, 23, 1

AUTH_MARKERS = ("401", "unauthorized", "not logged in", "refresh token", "token expired", "please log in",
                "login again", "re-authenticate", "invalid_grant", "403 forbidden", "auth_required",
                "cannot find codex_home")
ALLOWANCE_MARKERS = ("429", "usage limit", "rate limit", "quota", "limit reached", "too many requests",
                     "usage_limit", "insufficient_quota", "purchase more credits")
TRANSPORT_MARKERS = ("model_not_found", "not supported when using codex", "invalid_request_error",
                     "not inside a trusted directory", "no such file or directory", "connection refused",
                     "cannot connect to the docker daemon", "enverror", "traceback (most recent call last)")
# An answer that only says the model could not read or comply is not an answer (a 331-byte "I'm blocked by
# the session's tool access... I haven't read them" passed a non-empty check, 2026-11-17).
REFUSAL_MARKERS = ("i cannot read", "i can't read", "unable to read", "i haven't read",
                   "i have not read", "no filesystem-reading", "please attach or paste",
                   "i'm blocked by", "i am blocked by", "cannot access the files")
REFUSAL_MAX_CHARS = 2000    # a real review is long and may quote those words; only a short text is a refusal


def classify_failure(log_text: str | None, rc: int) -> tuple[int, str]:
    """(exit code, outcome) for a call that produced no usable answer. Never 0. A deadline wins."""
    t = (log_text or "").lower()
    if rc == 124:
        return EXIT_DEADLINE, "DEADLINE"
    for markers, code, name in ((ALLOWANCE_MARKERS, EXIT_ALLOWANCE, "ALLOWANCE"),
                                (AUTH_MARKERS, EXIT_AUTH, "AUTH"),
                                (TRANSPORT_MARKERS, EXIT_TRANSPORT, "TRANSPORT")):
        if any(m in t for m in markers):
            return code, name
    return EXIT_UNCLASSIFIED, "NO_ANSWER_UNCLASSIFIED"


def refusal_in(text: str | None) -> str | None:
    t = (text or "").strip()
    if len(t) > REFUSAL_MAX_CHARS:
        return None
    low = t.lower()
    return next((m for m in REFUSAL_MARKERS if m in low), None)


def kind_of(outcome: str, started: bool) -> str:
    """The four answers kept apart. A call that never reached Codex could not start, whatever the cause."""
    if outcome == "ANSWERED":
        return "answered"
    if not started:
        return "could_not_start"
    return "no_answer_in_time" if outcome == "DEADLINE" else "failed"


def is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def verdict_line(outcome: str, code: int) -> str:
    return "[consult] VERDICT=%s exit=%d" % (outcome, code)


@dataclasses.dataclass
class Answer:
    outcome: str
    exit_code: int
    text: str = ""
    job: str = ""
    side: str = ""
    home: str = ""
    model: str = ""
    effort: str = ""
    rc: int | None = None
    seconds: float = 0.0
    tokens: int | None = None
    refused_tool_calls: int = 0
    retried: bool = False
    detail: str = ""          # why, for a non-answer: the log tail or the refusal reason
    started: bool = True      # False: nothing was launched
    signin: str = ""          # what ensure_fresh found, when it did anything

    @property
    def answered(self) -> bool:
        return self.outcome == "ANSWERED"

    @property
    def kind(self) -> str:
        return kind_of(self.outcome, self.started)

    def verdict_line(self) -> str:
        return verdict_line(self.outcome, self.exit_code)


class PromptError(ValueError):
    """The prompt could not be built (an unreadable file); nothing was sent."""


class EnvError(RuntimeError):
    """The Codex toolchain is not usable; the message says what to fix."""


class WindowsRetired(EnvError):
    """A caller asked for the Windows codex.exe route, which is retired (2026-11-24). The call is in the door's log as
    WINDOWS_RETIRED, with its caller, so a hidden caller shows itself."""


# ------------------------------------------------------------------ prompt
def build_prompt(question: str, files=(), root: pathlib.Path | None = None, inlined: list | None = None) -> str:
    """The prompt: the question, then each file's exact text between markers. `root` makes the shown names
    root-relative; `inlined` receives (shown name, exact bytes) per file, for a caller's receipt."""
    parts = [question.strip(), ""]
    if files:
        parts.append("The files below are inlined in full; do not try to open them from disk.")
    for f in files:
        p = pathlib.Path(f)
        try:
            raw = p.read_bytes()
        except OSError as e:
            raise PromptError("cannot read %s: %s" % (f, e)) from e
        shown = p
        if root is not None:
            try:
                shown = p.resolve().relative_to(pathlib.Path(root).resolve())
            except ValueError:
                shown = p
        if inlined is not None:
            inlined.append((pathlib.PurePath(shown).as_posix(), raw))
        parts += ["", "===== FILE: %s =====" % shown, raw.decode("utf-8", errors="replace").rstrip("\n"),
                  "===== END FILE: %s =====" % shown]
    return "\n".join(parts) + "\n"


# ------------------------------------------------------------------ runtimes
SIDES = ("linux", "container")
_ALIASES = {"wsl": "linux", "linux": "linux", "container": "container"}
_RETIRED = ("win", "windows")


def in_wsl() -> bool:
    return "microsoft" in platform.release().lower()


def _linux_cli() -> pathlib.Path | None:
    local = pathlib.Path.home() / ".local/bin/codex"
    if local.is_file():
        return local
    w = shutil.which("codex")
    return pathlib.Path(w) if w and not w.lower().endswith(".exe") else None


def windows_retired(who: str | None = None) -> None:
    """Record one call of the retired Windows route, then refuse it by name."""
    who = who or os.environ.get("GPT_DOOR_CALLER") or " ".join(sys.argv)[:300]
    t = time.time()
    _write_log({"id": "retired-%s-%d-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid(), uuid.uuid4().hex[:6]), "t": t,
                "need": "windows", "kind": "could_not_start", "outcome": "WINDOWS_RETIRED",
                "exit": EXIT["WINDOWS_RETIRED"], "caller": who, "ppid": os.getppid(), "cwd": os.getcwd()})
    raise WindowsRetired("the Windows codex.exe route is retired; asked for by: %s. Use the Linux CLI: drop the side (or "
                         "unset GPT_DOOR_SIDE / RM_CODEX_SIDE)." % who)


def resolve_side(side: str | None = None) -> str:
    s = side or os.environ.get("GPT_DOOR_SIDE")
    if s:
        if s.lower() in _RETIRED:
            windows_retired()
        if s.lower() not in _ALIASES:
            raise ValueError("side must be one of %s (or wsl), got %r" % (", ".join(SIDES), s))
        return _ALIASES[s.lower()]
    if _linux_cli() is not None or sys.platform.startswith("linux"):
        return "linux"
    return "container" if sys.platform == "darwin" else "linux"


def default_home(side: str) -> pathlib.Path:
    env = os.environ.get("CODEX_HOME")
    if env:
        if not pathlib.Path(env).is_dir():
            raise EnvError("CODEX_HOME=%s is not a folder: unset it or point it at the sign-in folder" % env)
        return pathlib.Path(env)
    return pathlib.Path.home() / ".codex"


def find_codex(side: str = "linux") -> pathlib.Path:
    """The Codex binary. GPT_DOOR_CODEX pins one (tests, unusual installs)."""
    pinned = os.environ.get("GPT_DOOR_CODEX")
    if pinned:
        return pathlib.Path(pinned)
    cli = _linux_cli()
    if cli is None:
        raise EnvError("Cannot find Linux codex. Checked ~/.local/bin/codex and $PATH.")
    return cli


def codex_path(side: str, p: pathlib.Path) -> str:
    return str(pathlib.Path(p).resolve())


def child_env(side: str, home: pathlib.Path) -> dict:
    """The environment of a Codex child: CODEX_HOME set, no API key, and Codex's own folder on PATH."""
    env = {k: v for k, v in os.environ.items() if k not in door_signin.KEY_VARS}   # his account, never a paid key
    env["CODEX_HOME"] = codex_path(side, home)
    if side == "linux":
        try:                                # the npm CLI starts `node` from PATH; a service has a bare PATH
            own = str(pathlib.Path(find_codex(side)).parent)
        except EnvError:
            own = ""
        if own and own not in env.get("PATH", "").split(os.pathsep):
            env["PATH"] = os.pathsep.join([own] + [env["PATH"]] * bool(env.get("PATH")))
    return env


def _agent_storage() -> pathlib.Path | None:
    helper = pathlib.Path.home() / "dev/Lodestar/bin/lib/agent_storage.py"
    if not helper.is_file():
        return None
    try:
        out = subprocess.run([sys.executable, str(helper)], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return pathlib.Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def default_scratch(side: str) -> pathlib.Path:
    """Job folders, on the local disk."""
    env = os.environ.get("GPT_DOOR_SCRATCH")
    if env:
        return pathlib.Path(env).expanduser()
    return pathlib.Path.home() / ".cache" / "gpt-door" / "jobs"


# ------------------------------------------------------------------ lockdown, tokens
LOCKDOWN_FEATURES = ("shell_tool", "unified_exec", "code_mode_host", "browser_use", "browser_use_external",
                     "in_app_browser", "computer_use", "apps", "plugins", "multi_agent", "image_generation",
                     "view_image", "hooks", "skill_search", "tool_suggest", "memories")
LOCKDOWN_ARGS = ["--ephemeral", "--ignore-rules", "--strict-config", "-c", 'web_search="disabled"'] + \
    [x for f in LOCKDOWN_FEATURES for x in ("--disable", f)]
REFUSED_TOOL_RE = re.compile(r"tools::router: error=")
TOKENS_RE = re.compile(r"tokens used\s*[:\n]\s*([0-9][0-9,]*)", re.I)


def real_tokens(log_text: str | None) -> int | None:
    m = TOKENS_RE.findall(log_text or "")
    return int(m[-1].replace(",", "")) if m else None


def events_tokens(events_text: str | None) -> int | None:
    tok = None
    for line in (events_text or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
            u = ev["usage"]
            tok = int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0)
    return tok


# ------------------------------------------------------------------ log
def log_dir() -> pathlib.Path | None:
    env = os.environ.get("GPT_DOOR_LOG_DIR")
    if env:
        return pathlib.Path(env)
    root = _agent_storage()
    return root / "logs" / "gpt-door" if root else None


def _write_log(rec: dict) -> str | None:
    d = log_dir()
    if d is None:
        print("[gpt_door] WARN: consult not logged: set GPT_DOOR_LOG_DIR (agent_storage.py unavailable)",
              file=sys.stderr)
        return None
    try:
        day = d / time.strftime("%Y-%m-%d", time.gmtime(rec["t"]))
        day.mkdir(parents=True, exist_ok=True)
        p = day / ("%s.json" % rec["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, p)                           # one file per consult: no shared append on a slow drive
        return str(p)
    except OSError as e:
        print("[gpt_door] WARN: consult not logged: %s" % e, file=sys.stderr)
        return None


def read_log(d: pathlib.Path | None = None) -> list[dict]:
    d = pathlib.Path(d) if d else log_dir()
    out = []
    if d and d.is_dir():
        for p in sorted(d.glob("*/*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda r: r.get("t", 0))


# ------------------------------------------------------------------ ask
# A clean exit can precede the answer file's visibility: 109 Windows-side consults (2026-10-30..11-03) exited 0, were
# recorded as no answer, and hold an answer file now. Re-read for a few seconds before calling it empty.
ANSWER_GRACE_S = 5.0
# Tests (and nothing else) may set RUNNER to a subprocess.run-shaped callable: (cmd, cwd=, stdin=, stdout=, stderr=,
# timeout=, env=) -> object with .returncode, raising subprocess.TimeoutExpired on a deadline.
RUNNER = None


def _tied(cmd):
    """`cmd`, set to get SIGTERM when the process that started it dies: a killed caller leaves no Codex behind."""
    sp = shutil.which("setpriv") if sys.platform.startswith("linux") else None
    return [sp, "--pdeathsig", "TERM", "--", *cmd] if sp else cmd


def _run_once(cmd, job, env, timeout, events_path, cwd=None, grace=None):
    """One codex run in its own process group, so a deadline kills codex and every child it started (9 Linux
    consults killed at their deadline wrote an answer afterwards: codex had outlived the kill)."""
    import signal
    started = time.time()
    cwd = str(cwd or job)
    with open(job / "prompt.md", "rb") as fin, open(job / "codex.log", "wb") as log, \
            (open(events_path, "wb") if events_path else open(os.devnull, "wb")) as evf:
        if RUNNER is not None:
            try:
                rc = RUNNER(cmd, cwd=cwd, stdin=fin, stdout=evf if events_path else log,
                            stderr=log if events_path else subprocess.STDOUT, timeout=timeout, env=env).returncode
            except subprocess.TimeoutExpired:
                rc = 124
            proc = None
        else:
            proc = subprocess.Popen(_tied(cmd), cwd=cwd, stdin=fin, stdout=evf if events_path else log,
                                    stderr=log if events_path else subprocess.STDOUT, env=env, start_new_session=True)
        if proc is not None:
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
                proc.wait()
                rc = 124
    ans = job / "answer.md"

    def read():
        return ans.read_text(encoding="utf-8", errors="replace") if ans.is_file() else ""
    text = read()
    until = time.time() + (ANSWER_GRACE_S if grace is None else grace)
    while rc == 0 and not text.strip() and time.time() < until:
        time.sleep(0.5)
        text = read()
    try:
        clog = (job / "codex.log").read_text(errors="replace")
    except OSError:
        clog = ""
    return rc, clog, text, time.time() - started


def _auth_fingerprint(home: pathlib.Path) -> bytes | None:
    try:
        return (home / "auth.json").read_bytes()
    except OSError:
        return None


def ask(prompt: str, *, images=(), side: str | None = None, home=None, model: str | None = None,
        effort: str | None = None, purpose: str = "consult", lockdown: bool = False,
        timeout: int = DEFAULT_TIMEOUT_S, events_path=None, scratch=None, keep: bool = False,
        caller: str | None = None, auth_retry_wait: float = 3.0, schema=None) -> Answer:
    """Ask GPT one question. `prompt` is the whole text (use build_prompt to inline files). Never raises for a
    failed consult: every failure is an Answer with its outcome."""
    t0 = time.time()
    dmodel, deffort = defaults(purpose)
    model, effort = model or dmodel, effort or deffort
    cid = "consult-%s-%d-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid(), uuid.uuid4().hex[:6])
    ans = Answer("NO_ANSWER_UNCLASSIFIED", 1, model=model, effort=effort)
    try:
        ans = _ask(prompt, cid, images, side, home, model, effort, lockdown, timeout, events_path, scratch,
                   keep, auth_retry_wait, schema)
    except WindowsRetired as e:                     # already in the log, once
        return Answer("WINDOWS_RETIRED", EXIT["WINDOWS_RETIRED"], model=model, effort=effort, detail=str(e), started=False)
    except EnvError as e:
        code, name = classify_failure("EnvError: %s" % e, 0)
        ans = Answer(name, code, model=model, effort=effort, detail=str(e), started=False)
    ans.seconds = round(time.time() - t0, 1)
    _write_log({"id": cid, "t": t0, "need": "question", "kind": ans.kind, "signin": ans.signin, "caller": caller, "side": ans.side, "home": ans.home, "model": model,
                "effort": effort, "purpose": purpose, "lockdown": bool(lockdown), "chars": len(prompt),
                "images": len(images), "outcome": ans.outcome, "exit": ans.exit_code, "rc": ans.rc,
                "secs": ans.seconds, "tokens": ans.tokens, "retried": ans.retried, "job": ans.job})
    return ans


def launch_home(side, home):
    """The sign-in folder for a call, renewed ahead when it is due. -> (home, refusal detail or '', signin note).
    The caller launches nothing on a refusal."""
    home = pathlib.Path(home).expanduser().resolve() if home else default_home(side)
    if not (home / "auth.json").is_file():
        return home, "%s has no auth.json: run `gpt_door.py renew --side %s --home %s`" % (home, side, home), ""
    note = ""
    if side == "linux" and RUNNER is None:
        state, why = door_signin.ensure_fresh(home, find_codex(side), child_env(side, home))
        note = "" if state == "FRESH" else (state + (": " + why if why else ""))
    return home, "", note


def _ask(prompt, cid, images, side, home, model, effort, lockdown, timeout, events_path, scratch, keep,
         auth_retry_wait, schema=None) -> Answer:
    side = resolve_side(side)
    if side == "container":
        return _ask_container(prompt, images, model, effort, timeout)
    home, refuse, signin = launch_home(side, home)
    base = dict(side=side, home=str(home), model=model, effort=effort, signin=signin)
    if refuse:
        return Answer("AUTH", EXIT_AUTH, detail=refuse, started=False, **base)
    exe = find_codex(side)
    job = pathlib.Path(scratch).expanduser() if scratch else default_scratch(side)
    job = job / cid
    job.mkdir(parents=True, exist_ok=False)
    (job / "prompt.md").write_text(prompt, encoding="utf-8")
    answer = job / "answer.md"
    cmd = [str(exe), "exec", "--sandbox", "read-only", "--skip-git-repo-check", "-o", codex_path(side, answer)]
    if effort and effort != "inherit":
        cmd += ["-c", 'model_reasoning_effort="%s"' % effort]
    if model and model != "inherit":
        cmd += ["-m", model]
    if lockdown:
        cmd += LOCKDOWN_ARGS + ["-C", codex_path(side, job)]
    if schema:
        dst = job / "schema.json"
        shutil.copyfile(schema, dst)
        cmd += ["--output-schema", codex_path(side, dst)]
    if events_path:
        events_path = pathlib.Path(events_path)
        events_path.parent.mkdir(parents=True, exist_ok=True)
        cmd.append("--json")
    for i, img in enumerate(images):
        src = pathlib.Path(img)
        if not src.is_file():
            raise PromptError("cannot read image %s" % img)
        dst = job / ("img%02d_%s" % (i, src.name))
        shutil.copyfile(src, dst)
        cmd += ["-i", codex_path(side, dst)]
    if images:
        cmd.append("--")                             # -i is variadic: without this it eats the "-" below
    cmd.append("-")
    env = child_env(side, home)
    retried = False
    before = _auth_fingerprint(home)
    while True:
        answer.unlink(missing_ok=True)
        rc, clog, text, _secs = _run_once(cmd, job, env, timeout, events_path)
        tokens = events_tokens(events_path.read_text(errors="replace")) if events_path and events_path.is_file() \
            else real_tokens(clog)
        common = dict(job=str(job), rc=rc, tokens=tokens, retried=retried,
                      refused_tool_calls=len(REFUSED_TOOL_RE.findall(clog)), **base)
        if text.strip():
            # an answer in the asked-for schema may quote a refusal word inside a field; it is still the answer
            why = None if schema and is_json_object(text) else refusal_in(text)
            if why:
                return Answer("MODEL_REFUSED", EXIT_TRANSPORT, text=text, detail="matched %r" % why, **common)
            if not keep:
                shutil.rmtree(job, ignore_errors=True)
            return Answer("ANSWERED", 0, text=text, **common)
        code, name = classify_failure(clog, rc)
        if name == "AUTH" and not retried:
            # A sibling sharing this home may have rotated the single-use refresh token mid-call; the next
            # run reads the new auth.json. One retry only.
            retried = True
            time.sleep(auth_retry_wait)
            continue
        detail = clog[-4000:]
        if name == "AUTH":
            changed = _auth_fingerprint(home) != before
            detail += ("\n[gpt_door] auth.json %s during the call. Renew: gpt_door.py renew --side %s --home %s"
                       % ("changed" if changed else "did not change", side, home))
        return Answer(name, code, detail=detail, **common)


def _ask_container(prompt, images, model, effort, timeout) -> Answer:
    if images:
        return Answer("TRANSPORT", EXIT_TRANSPORT, side="container", model=model, effort=effort,
                      detail="the container side has no image viewing; use a native side for images")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import codex_worker as cw
    res = cw.run(prompt, [], model=model, deadline=float(timeout))
    mapping = {cw.COMPLETED: "ANSWERED", cw.AUTH_REQUIRED: "AUTH", cw.ALLOWANCE_EXHAUSTED: "ALLOWANCE",
               cw.TRANSPORT_ERROR: "TRANSPORT", cw.DEADLINE: "DEADLINE", cw.REFUSED: "TRANSPORT"}
    name = mapping.get(res.outcome, "NO_ANSWER_UNCLASSIFIED")
    if name == "ANSWERED" and not res.answer.strip():
        name = "NO_ANSWER_UNCLASSIFIED"
    if name == "ANSWERED" and refusal_in(res.answer):
        name = "MODEL_REFUSED"
    return Answer(name, EXIT[name], text=res.answer, side="container", home=str(cw.home_for(cw.REVIEW)),
                  model=res.model or model, effort=effort, detail=res.message,
                  tokens=(res.usage or {}).get("total_tokens"))


# ------------------------------------------------------------------ sign-in
_jwt_exp = door_signin.jwt_exp


def status(side: str | None = None, home=None, probe: bool = False) -> dict:
    """The sign-in state of one home, without a token in the result. States: SIGNED_IN, EXPIRED, SIGNED_OUT,
    UNREADABLE. `probe` adds one real locked-down question: the only proof the login works."""
    side = resolve_side(side)
    try:
        home = pathlib.Path(home).expanduser() if home else default_home(side)
    except EnvError as e:
        return {"side": side, "home": None, "state": "UNREADABLE", "why": str(e)}
    out = {"side": side, "home": str(home)}
    f = home / "auth.json"
    if not f.exists():
        out["state"] = "SIGNED_OUT"
    else:
        try:
            a = json.loads(f.read_text())
            t = a.get("tokens") or {}
            exp = _jwt_exp(t.get("access_token"))
            out.update(state="EXPIRED" if exp and exp < time.time() else "SIGNED_IN",
                       account=(t.get("account_id") or "")[:8] or None, auth_mode=a.get("auth_mode"),
                       last_refresh=a.get("last_refresh"),
                       access_expires=dt.datetime.fromtimestamp(exp, dt.timezone.utc).isoformat() if exp else None)
        except (OSError, ValueError, AttributeError) as e:
            out.update(state="UNREADABLE", why="%s: %s" % (type(e).__name__, e))
    if probe:
        a = ask("Reply with exactly the word PONG and nothing else.", side=side, home=home, lockdown=True,
                effort="low", timeout=300, caller="gpt_door.status")
        out["probe"] = a.outcome
    return out


DEVICE_URL_RE = re.compile(r"https://auth\.openai\.com/\S*device\S*")
DEVICE_CODE_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4,6})\b")


def open_in_browser(url: str) -> None:
    """The user's own browser (already signed in to ChatGPT): Windows Chrome from WSL, `open` on macOS."""
    if in_wsl():
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", "Start-Process chrome '%s'" % url],
                       timeout=30, capture_output=True)
    elif sys.platform == "darwin":
        subprocess.run(["open", url], timeout=30)
    else:
        subprocess.run(["xdg-open", url], timeout=30)


def renew(side: str | None = None, home=None, opener=open_in_browser, wait: bool = False,
          wait_s: float = 900) -> dict:
    """Start `codex login --device-auth` for a home, detached, and open the device page. The login process keeps
    polling until the page is completed, then writes auth.json and exits. An agent finishes the page itself
    (pick the account, type the code, Continue); only a password or second factor is the user's. Then run
    `status --probe`. Never prints a token."""
    side = resolve_side(side)
    if side == "container":
        raise EnvError("the container side renews inside its image: see providers/chatgpt/codex/README.md")
    home = pathlib.Path(home).expanduser() if home else default_home(side)
    home.mkdir(parents=True, exist_ok=True)
    d = log_dir() or pathlib.Path(home)
    d.mkdir(parents=True, exist_ok=True)
    out_file = d / ("renew-%s-%s.log" % (side, time.strftime("%Y%m%d-%H%M%S")))
    with open(out_file, "wb") as fh:
        proc = subprocess.Popen([str(find_codex(side)), "login", "--device-auth"], stdout=fh,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=child_env(side, home),
                                start_new_session=True)
    url = code = None
    deadline = time.time() + 60
    while time.time() < deadline and not (url and code):
        text = out_file.read_text(errors="replace")
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        url = url or (DEVICE_URL_RE.search(text).group(0) if DEVICE_URL_RE.search(text) else None)
        code = code or (DEVICE_CODE_RE.search(text).group(1) if DEVICE_CODE_RE.search(text) else None)
        if proc.poll() is not None and not (url and code):
            break
        time.sleep(0.3)
    res = {"side": side, "home": str(home), "url": url, "code": code, "pid": proc.pid, "log": str(out_file)}
    if url and opener:
        opener(url)
    if wait:
        try:
            res["rc"] = proc.wait(timeout=wait_s)
        except subprocess.TimeoutExpired:
            res["rc"] = None
        res["status"] = status(side, home)["state"]
    return res


# ------------------------------------------------------------------ CLI
def _cli_ask(a) -> int:
    question = pathlib.Path(a.prompt_file).read_text(encoding="utf-8") if a.prompt_file else a.question
    if not question:
        print("give a question or --prompt-file", file=sys.stderr)
        print(verdict_line("REFUSED_BEFORE_SENDING", 2), file=sys.stderr)
        return 2
    try:
        prompt = build_prompt(question, a.file)
        ans = ask(prompt, images=a.image, side=a.side, home=a.home, model=a.model, effort=a.effort,
                  purpose=a.purpose, lockdown=a.lockdown, timeout=a.timeout, events_path=a.events, keep=a.keep,
                  caller=os.environ.get("GPT_DOOR_CALLER") or "gpt_door.cli")
    except PromptError as e:
        print(e, file=sys.stderr)
        print(verdict_line("REFUSED_BEFORE_SENDING", 2), file=sys.stderr)
        return 2
    if ans.text:
        if a.out:
            pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(a.out).write_text(ans.text, encoding="utf-8")
        print(ans.text)
    if not ans.answered:
        print("ERROR: no answer (%s, rc %s, %.0fs). Job: %s\n%s" % (ans.outcome, ans.rc, ans.seconds, ans.job,
                                                                    ans.detail), file=sys.stderr)
    print(ans.verdict_line(), file=sys.stderr)
    return ans.exit_code


def _cli_report(r, line: str) -> int:
    print(line)
    for n in getattr(r, "notes", []):
        print("note: " + n, file=sys.stderr)
    if not r.answered:
        print("ERROR: %s (%s, rc %s, %.0fs). Job: %s\n%s" % (r.kind, r.outcome, r.rc, r.seconds, r.job, r.detail),
              file=sys.stderr)
    print(r.verdict_line(), file=sys.stderr)
    return r.exit_code


def _words(text, file):
    return pathlib.Path(file).read_text(encoding="utf-8") if file else (text or "")


def _cli_image(a) -> int:
    import door_image
    r = door_image.image(_words(a.prompt, a.prompt_file), a.out, inputs=a.input, model=a.model, effort=a.effort,
                         home=a.home, timeout=a.timeout or door_image.DEFAULT_TIMEOUT_S, force=a.force, keep=a.keep,
                         caller=os.environ.get("GPT_DOOR_CALLER") or "gpt_door.cli")
    return _cli_report(r, "OK %s %s" % (r.path, json.dumps(r.info)) if r.answered else "NO IMAGE")


def _cli_agent(a) -> int:
    import door_agent
    r = door_agent.agent(_words(a.task, a.task_file), a.cwd, result=a.result, events=a.events, model=a.model,
                         effort=a.effort, sandbox=a.sandbox, home=a.home, images=a.image, add_dirs=a.add_dir,
                         schema=a.schema, timeout=a.timeout or door_agent.DEFAULT_TIMEOUT_S, keep=a.keep,
                         caller=os.environ.get("GPT_DOOR_CALLER") or "gpt_door.cli")
    return _cli_report(r, r.text if r.answered else "NO RESULT")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("ask")
    q.add_argument("question", nargs="?")
    q.add_argument("--prompt-file")
    q.add_argument("-f", "--file", action="append", default=[])
    q.add_argument("-i", "--image", action="append", default=[])
    q.add_argument("--out")
    q.add_argument("--purpose", choices=sorted(PURPOSES), default="consult")
    q.add_argument("-m", "--model")
    q.add_argument("--effort")
    q.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S)
    q.add_argument("--keep", action="store_true")
    q.add_argument("--lockdown", action="store_true")
    q.add_argument("--events")
    for p in (q, sub.add_parser("status"), sub.add_parser("renew")):
        p.add_argument("--side")
        p.add_argument("--home")
    im = sub.add_parser("image", help="make or change one picture")
    im.add_argument("prompt", nargs="?")
    im.add_argument("--prompt-file")
    im.add_argument("--input", action="append", default=[], help="an input picture; repeat, order counts")
    im.add_argument("--out", required=True)
    im.add_argument("--force", action="store_true", help="replace an existing output (only by a whole new picture)")
    ag = sub.add_parser("agent", help="run one Codex agent on a task in a folder")
    ag.add_argument("task", nargs="?")
    ag.add_argument("--task-file")
    ag.add_argument("--cwd", required=True)
    ag.add_argument("--result")
    ag.add_argument("--events")
    ag.add_argument("--sandbox", choices=("read-only", "workspace-write", "danger-full-access"))
    ag.add_argument("--schema")
    ag.add_argument("-i", "--image", action="append", default=[])
    ag.add_argument("--add-dir", action="append", default=[])
    for p in (im, ag):
        p.add_argument("-m", "--model")
        p.add_argument("--effort")
        p.add_argument("--home")
        p.add_argument("--timeout", type=int)
        p.add_argument("--keep", action="store_true")
    sub.choices["status"].add_argument("--probe", action="store_true")
    sub.choices["renew"].add_argument("--no-open", action="store_true")
    sub.choices["renew"].add_argument("--wait", action="store_true")
    lg = sub.add_parser("log")
    lg.add_argument("-n", type=int, default=20)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "ask":
            return _cli_ask(a)
        if a.cmd == "image":
            return _cli_image(a)
        if a.cmd == "agent":
            return _cli_agent(a)
        if a.cmd == "status":
            s = status(a.side, a.home, a.probe)
            print(json.dumps(s, indent=1))
            ok = s["state"] == "SIGNED_IN" and s.get("probe", "ANSWERED") == "ANSWERED"
            print("[gpt_door] STATUS=%s%s" % (s["state"], " probe=%s" % s["probe"] if "probe" in s else ""),
                  file=sys.stderr)
            return 0 if ok else (EXIT_AUTH if s["state"] in ("SIGNED_OUT", "EXPIRED") else 1)
        if a.cmd == "renew":
            r = renew(a.side, a.home, opener=None if a.no_open else open_in_browser, wait=a.wait)
            print(json.dumps(r, indent=1))
            if not (r["url"] and r["code"]):
                print("[gpt_door] RENEW=NO_CODE: read %s" % r["log"], file=sys.stderr)
                return 1
            print("[gpt_door] RENEW=STARTED: finish %s with code %s, then `status --probe`" % (r["url"], r["code"]),
                  file=sys.stderr)
            return 0
        if a.cmd == "log":
            recs = read_log()[-a.n:]
            for r in recs:
                print("%s %-24s %-8s %-22s exit=%-3s %6.1fs %s" % (
                    time.strftime("%m-%d %H:%M", time.localtime(r["t"])), (r.get("caller") or "-")[:24],
                    r.get("side") or "-", r["outcome"], r["exit"], r.get("secs") or 0, r.get("model")))
            print("[gpt_door] LOG=%d record(s) in %s" % (len(recs), log_dir()), file=sys.stderr)
            return 0 if recs else 1
    except (EnvError, ValueError, OSError) as e:
        code, name = classify_failure("EnvError: %s" % e, 0)
        print(e, file=sys.stderr)
        print(verdict_line(name, code), file=sys.stderr)
        return code
    return 1


if __name__ == "__main__":
    sys.modules["gpt_door"] = sys.modules["__main__"]   # door_image and door_agent import this same module
    sys.exit(main())
