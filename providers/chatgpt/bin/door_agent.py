"""door_agent.py: one Codex agent run on a task in a working folder (design/specs/2026-11-23-one-codex-door).

    agent("Fix the failing test in tests/", cwd="/path/clone", result="r.md", events="e.jsonl")

The result keeps answered, failed, no answer in time and could not start apart. `result` gets the last message only
for an answered run; the events file streams during the run, so a run stopped from outside leaves its usage there."""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import shutil
import time
import uuid

import door_image
import gpt_door as D

DEFAULT_TIMEOUT_S = 8 * 3600    # hang guard: a hung agent holds its folder; a working day is far above a measured run
SANDBOXES = ("read-only", "workspace-write", "danger-full-access")
# A short last message that reports a stop of Codex itself is not an answer.
STOP_RE = re.compile(r"(?:Blocked|Failed|Error|You've hit|Not logged)", re.I)
STOP_CAUSE_RE = re.compile(r"setup refresh had errors|usage_limit_reached|usage limit|authentication_failed|not logged",
                           re.I)


@dataclasses.dataclass
class AgentResult:
    outcome: str
    exit_code: int
    text: str = ""            # the last message (also of a failed run, for reading; never in `result` then)
    thread_id: str = ""
    usage: object = "UNMEASURED"
    events: str = ""
    job: str = ""
    home: str = ""
    model: str = ""
    effort: str = ""
    sandbox: str = ""
    rc: int | None = None
    seconds: float = 0.0
    retried: bool = False
    detail: str = ""
    started: bool = True
    signin: str = ""

    @property
    def answered(self) -> bool:
        return self.outcome == "ANSWERED"

    @property
    def kind(self) -> str:
        return D.kind_of(self.outcome, self.started)

    def verdict_line(self) -> str:
        return D.verdict_line(self.outcome, self.exit_code)


def usage_of(stream: str):
    """The summed usage of the completed turns. Missing or malformed usage is UNMEASURED, never zero."""
    total, seen = {"input_tokens": 0, "output_tokens": 0}, False
    cached = 0
    for line in stream.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("type") != "turn.completed":
            continue
        u = e.get("usage")
        if not isinstance(u, dict) or not all(type(u.get(k)) is int and u[k] >= 0 for k in total):
            return "UNMEASURED"
        seen = True
        for k in total:
            total[k] += u[k]
        cached += u["cached_input_tokens"] if type(u.get("cached_input_tokens")) is int else 0
    return dict(total, cached_input_tokens=cached) if seen else "UNMEASURED"


def unrecovered_errors(stream: str, errs: str) -> str:
    """The error text of the events after the last turn.completed. Codex streams its own retry notices ("Reconnecting...
    2/5 (Selected model is at capacity...)") and a refused tool call as error events, then goes on and completes its
    turn; those are recovered, not failures (2026-11-24: a finished job with rc 0 and its commit made read
    NO_ANSWER_UNCLASSIFIED and lost its result file). A stream with no completed turn keeps every error."""
    lines = stream.splitlines()
    last = max((i for i, ln in enumerate(lines) if '"turn.completed"' in ln), default=None)
    if last is None:
        return errs
    return door_image.read_events("\n".join(lines[last + 1:]))[2]


def agent(task: str, cwd, *, result=None, events=None, model: str | None = None, effort: str | None = None,
          sandbox: str | None = None, home=None, timeout: float = DEFAULT_TIMEOUT_S, schema=None, images=(),
          add_dirs=(), scratch=None, keep: bool = False, caller: str | None = None, auth_retry_wait: float = 3.0) -> AgentResult:
    """Run one agent. `sandbox` defaults to $CODEX_SANDBOX, else workspace-write. Never raises for a failed run."""
    t0 = time.time()
    dmodel, deffort = D.defaults("agent")
    model, effort = model or dmodel, effort or deffort
    sandbox = sandbox or os.environ.get("CODEX_SANDBOX") or "workspace-write"
    cid = "agent-%s-%d-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid(), uuid.uuid4().hex[:6])
    try:
        r = _agent(task, cid, pathlib.Path(cwd).expanduser(), result, events, model, effort, sandbox, home, timeout,
                   schema, images, add_dirs, scratch, keep, auth_retry_wait)
    except D.EnvError as e:
        code, name = D.classify_failure("EnvError: %s" % e, 0)
        r = AgentResult(name, code, detail=str(e), started=False)
    r.model, r.effort, r.sandbox, r.seconds = model, effort, sandbox, round(time.time() - t0, 1)
    D._write_log({"id": cid, "t": t0, "need": "agent", "kind": r.kind, "signin": r.signin, "caller": caller,
                  "side": "linux", "home": r.home, "model": model, "effort": effort, "purpose": "agent",
                  "chars": len(task), "outcome": r.outcome, "exit": r.exit_code, "rc": r.rc, "secs": r.seconds,
                  "tokens": sum(r.usage[k] for k in ("input_tokens", "output_tokens"))
                  if isinstance(r.usage, dict) else None,
                  "retried": r.retried, "job": r.job, "cwd": str(cwd), "sandbox": sandbox, "thread": r.thread_id})
    return r


def _bad(why, outcome="BAD_INPUT", **kw):
    return AgentResult(outcome, D.EXIT[outcome], detail=why, started=False, **kw)


def _agent(task, cid, cwd, result, events, model, effort, sandbox, home, timeout, schema, images, add_dirs, scratch,
           keep, auth_retry_wait) -> AgentResult:
    if not task or not task.strip():
        return _bad("the task is empty")
    if not cwd.is_dir():
        return _bad("the working folder does not exist: %s" % cwd)
    if sandbox not in SANDBOXES:
        return _bad("sandbox must be one of %s, got %r" % (", ".join(SANDBOXES), sandbox))
    for f in [*images, *([schema] if schema else [])]:
        if not pathlib.Path(f).is_file():
            return _bad("input does not exist: %s" % f)
    side = D.resolve_side(None)
    if side != "linux":
        return _bad("agent runs need a native Codex CLI; this machine's side is %r" % side, "TRANSPORT")
    exe = D.find_codex(side)
    home, refuse, signin = D.launch_home(side, home)
    base = dict(home=str(home), signin=signin)
    if refuse:
        return _bad(refuse, "AUTH", **base)
    job = (pathlib.Path(scratch).expanduser() if scratch else D.default_scratch(side)) / cid
    job.mkdir(parents=True)
    (job / "prompt.md").write_text(task, encoding="utf-8")
    answer = job / "answer.md"
    ev = pathlib.Path(events).expanduser().resolve() if events else job / "events.jsonl"
    ev.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "exec", "--json", "--sandbox", sandbox, "--skip-git-repo-check", "-C", str(cwd.resolve()),
           "-o", str(answer)]
    if effort and effort != "inherit":
        cmd += ["-c", 'model_reasoning_effort="%s"' % effort]
    if model and model != "inherit":
        cmd += ["-m", model]
    if schema:
        cmd += ["--output-schema", str(pathlib.Path(schema).resolve())]
    for d in add_dirs:
        cmd += ["--add-dir", str(pathlib.Path(d).resolve())]
    for i in images:
        cmd += ["-i", str(pathlib.Path(i).resolve())]
    if images:
        cmd.append("--")
    cmd.append("-")
    env, retried = D.child_env(side, home), False
    while True:
        answer.unlink(missing_ok=True)
        rc, clog, text, _s = D._run_once(cmd, job, env, timeout, ev, cwd=cwd)
        stream = ev.read_text(errors="replace") if ev.is_file() else ""
        thread, said, errs, items = door_image.read_events(stream)
        errs = unrecovered_errors(stream, errs)
        text = text if text.strip() else ""
        common = dict(job=str(job), rc=rc, retried=retried, thread_id=thread, usage=usage_of(stream), events=str(ev),
                      **base)
        stop = STOP_RE.match(text or said) and STOP_CAUSE_RE.search(text or said) \
            and len(text or said) <= D.REFUSAL_MAX_CHARS
        if rc == 0 and text and not errs and not stop:
            why = None if schema and D.is_json_object(text) else D.refusal_in(text)
            if why:
                return AgentResult("MODEL_REFUSED", D.EXIT["MODEL_REFUSED"], text=text, detail="matched %r" % why, **common)
            if result:
                res = pathlib.Path(result).expanduser().resolve()
                res.parent.mkdir(parents=True, exist_ok=True)
                tmp = res.with_name(".%s.%s.tmp" % (res.name, uuid.uuid4().hex[:6]))
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, res)
            if not keep:
                if ev.parent == job:
                    common["events"] = ""
                shutil.rmtree(job, ignore_errors=True)
            return AgentResult("ANSWERED", 0, text=text, **common)
        code, name = D.classify_failure(errs + "\n" + clog + ("\n" + (text or said) if stop else ""), rc)
        if name == "AUTH" and not items and not retried:     # nothing was done: a sibling may have renewed meanwhile
            retried = True
            time.sleep(auth_retry_wait)
            continue
        detail = ((text or said)[-1000:] + "\n" + errs[-1500:] + "\n" + clog[-2500:]).strip()
        if name == "AUTH":
            detail += "\n[gpt_door] Renew: gpt_door.py renew --home %s" % home
        return AgentResult(name, code, text=text or said, detail=detail, **common)
