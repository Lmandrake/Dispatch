"""door_image.py: one picture made or changed by Codex's built-in image tool (design/specs/2026-11-23-one-codex-door).

    image("a brass astrolabe, top-down, on a fully transparent background", "a.png")             make
    image("make the arms dark bronze, keep all else", "b.png", inputs=["a.png"])                 change

The account's ChatGPT allowance pays; there is no key route. The output path gets a whole picture or is left as it was.
Any number of calls may share one sign-in folder: a call takes only its own thread's renders (image_guard)."""
from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import pathlib
import re
import shutil
import time
import uuid

import gpt_door as D
import image_guard as G

try:
    import fcntl
except ImportError:
    fcntl = None

DEFAULT_TIMEOUT_S = 900     # hang guard: a hung CLI holds its caller for ever (measured runs: 30 to 120 s)
SLOTS = 5                   # danger: an unmeasured number of image calls at once on one account
SLOT_WAIT_S = 3600          # danger: a stuck slot holder would hold every later caller for ever
HARVEST_GRACE_S = 20        # a finished picture can reach disk a few seconds after a deadline kill
SLOT_POLL_S = 1.0


@dataclasses.dataclass
class ImageResult:
    outcome: str
    exit_code: int
    path: str = ""            # the caller's output path, set only when the picture is there
    info: dict = dataclasses.field(default_factory=dict)      # width, height, colour, alpha, bytes (PNG)
    source: str = ""          # "placed" (the agent put it in its folder) or "harvested" (from its thread folder)
    notes: list = dataclasses.field(default_factory=list)
    foreign: str = ""         # where a set-aside foreign picture was copied from
    thread_id: str = ""
    job: str = ""
    home: str = ""
    model: str = ""
    effort: str = ""
    rc: int | None = None
    seconds: float = 0.0
    retried: bool = False
    detail: str = ""
    message: str = ""         # the agent's last message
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


def build_prompt(what: str, out_name: str) -> str:
    """The words that start the built-in tool. Ask for transparency in `what`: the tool draws a real alpha channel."""
    return "\n\n".join([
        "Use $imagegen to " + what.strip(),
        f"Then copy the generated image into the current working directory as "
        f"{out_name}. Report the absolute path of the file you saved.",
    ])


# ------------------------------------------------------------------ the queue
def slot_count() -> int:
    raw = os.environ.get("GPT_DOOR_IMAGE_SLOTS")
    if not raw:
        return SLOTS
    try:
        n = int(raw)
    except ValueError:
        n = 0
    if n < 1:
        raise D.EnvError("GPT_DOOR_IMAGE_SLOTS=%r is not a count of 1 or more" % raw)
    return n


def slot_dir() -> pathlib.Path:
    env = os.environ.get("GPT_DOOR_SLOT_DIR")
    return pathlib.Path(env).expanduser() if env else pathlib.Path.home() / ".cache/gpt-door/slots"


@contextlib.contextmanager
def slot(wait_s: float):
    """One of the image slots, or None when all stayed taken for `wait_s`. The kernel frees a dead holder's slot."""
    if fcntl is None:
        yield -1
        return
    n, d = slot_count(), slot_dir()
    d.mkdir(parents=True, exist_ok=True)
    end, fh, got = time.time() + wait_s, None, None
    while got is None:
        for i in range(n):
            fh = open(d / ("image-%d.lock" % i), "a")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = i
                break
            except OSError:
                fh.close()
        if got is None:
            if time.time() >= end:
                break
            time.sleep(min(SLOT_POLL_S, max(0.0, end - time.time())))
    try:
        yield got
    finally:
        if got is not None:
            fh.close()


# ------------------------------------------------------------------ reading a run
def read_events(text: str) -> tuple[str, str, str, int]:
    """(thread id, last agent message, error text, items done) of a `codex exec --json` stream."""
    thread = last = ""
    errors, items = [], 0
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        t = e.get("type")
        if t == "thread.started":
            thread = thread or str(e.get("thread_id") or "")
        elif t in ("error", "turn.failed"):
            errors.append(json.dumps(e.get("error") or e.get("message") or e))
        elif t == "item.completed" and isinstance(e.get("item"), dict):
            it = e["item"]
            if it.get("type") == "agent_message":
                last = it.get("text") or last
            elif it.get("type") == "error":
                errors.append(str(it.get("message") or ""))
                continue
            items += it.get("type") != "reasoning"
    return thread, last, "\n".join(errors), items


def usable(p: pathlib.Path, suffix: str = "") -> str:
    """'' when the file holds a picture (of the kind `suffix` names, for .png), else why not."""
    try:
        head = p.read_bytes()[:16]
    except OSError as e:
        return "unreadable: %s" % e
    if not head:
        return "the file is empty"
    ok = head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff") or \
        (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    if not ok:
        return "the file is not a PNG, JPEG or WebP picture"
    if suffix.lower() == ".png" and not head.startswith(b"\x89PNG"):
        return "the file is a picture but not a PNG"
    if head.startswith(b"\x89PNG"):
        try:
            G.png_info(p)
        except (ValueError, OSError) as e:
            return "broken PNG: %s" % e
    return ""


_HEX_HASH_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
_PROMPT_NOISE_RE = re.compile(r"^\s*(use\s+)?\$imagegen\b|^\s*\[artpipe\s+job\b", re.I)
_PREFIX_STRIP_RE = re.compile(r"^(?:front_back_\d{6,8}_|xart_|(?:RM|RSW|RUT|VFEFactory|VFE)_)+")
_SUFFIX_NOISE_RE = re.compile(r"(?:_raw(?:_\d+)?|_r\d+|_v\d+|_variant|_(?:north|south|east|west))+$", re.I)
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _resolve_job_name(job_name: str | None, out: pathlib.Path, cid: str) -> str:
    """One readable `Art: ...` line for `<job>/item.txt`; never a bare hash or raw `$imagegen` prompt."""
    explicit = " ".join(str(job_name or os.environ.get("CODEX_IMAGE_JOB_NAME") or os.environ.get("RM_ART_JOB_NAME") or "").split()).strip()
    if explicit and not _HEX_HASH_RE.match(explicit) and not _PROMPT_NOISE_RE.search(explicit):
        return explicit if explicit.startswith("Art:") else f"Art: {explicit}"
    stem = out.stem
    if not stem or _HEX_HASH_RE.match(stem) or _PROMPT_NOISE_RE.search(stem):
        return f"Art: unknown thing ({cid})"
    tokens = [t.lower() for t in re.split(r"[^A-Za-z0-9]+", stem) if t]
    facing = next((t for t in reversed(tokens) if t in ("north", "south", "east", "west")), None)
    clean = _SUFFIX_NOISE_RE.sub("", _PREFIX_STRIP_RE.sub("", stem))
    words = [_CAMEL_RE.sub(" ", t) for t in clean.replace("-", "_").split("_") if t and not _HEX_HASH_RE.match(t)]
    thing = " ".join(" ".join(words).split()).strip()
    if not thing or _HEX_HASH_RE.match(thing):
        return f"Art: unknown thing ({cid})"
    return f"Art: {thing} ({facing})" if facing else f"Art: {thing}"


def image(prompt: str, out, *, inputs=(), model: str | None = None, effort: str | None = None, home=None,
          timeout: int = DEFAULT_TIMEOUT_S, force: bool = False, schema=None, message_out=None, scratch=None,
          keep: bool = False, caller: str | None = None, layout_out=None, extra_roots=(), raw_prompt: bool = False,
          slot_wait: float = SLOT_WAIT_S, auth_retry_wait: float = 3.0, job_name: str | None = None) -> ImageResult:
    """Make (no `inputs`) or change (`inputs` in order) one picture. Never raises for a failed call. `layout_out` is
    the path the copy guard looks beside for other jobs' outputs (default: `out`); `extra_roots` are other sign-in
    homes whose pictures are also foreign. `message_out` gets the agent's last message when there is one."""
    t0 = time.time()
    dmodel, deffort = D.defaults("image")
    model, effort = model or dmodel, effort or deffort
    cid = "image-%s-%d-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.getpid(), uuid.uuid4().hex[:6])
    try:
        r = _image(prompt, cid, pathlib.Path(out).expanduser().resolve(), [pathlib.Path(i).resolve() for i in inputs],
                   model, effort, home, timeout, force, schema, message_out, scratch, keep, layout_out,
                   extra_roots, raw_prompt, slot_wait, auth_retry_wait, job_name)
    except D.EnvError as e:
        code, name = D.classify_failure("EnvError: %s" % e, 0)
        r = ImageResult(name, code, detail=str(e), started=False)
    r.model, r.effort, r.seconds = model, effort, round(time.time() - t0, 1)
    D._write_log({"id": cid, "t": t0, "need": "image", "kind": r.kind, "signin": r.signin, "caller": caller,
                  "side": "linux", "home": r.home, "model": model, "effort": effort, "purpose": "image",
                  "chars": len(prompt), "images": len(list(inputs)), "outcome": r.outcome, "exit": r.exit_code,
                  "rc": r.rc, "secs": r.seconds, "retried": r.retried, "job": r.job, "out": str(out),
                  "thread": r.thread_id, "source": r.source, "foreign": r.foreign})
    return r


def _bad(why, outcome="BAD_INPUT", **kw):
    return ImageResult(outcome, D.EXIT[outcome], detail=why, started=False, **kw)


def _image(prompt, cid, out, inputs, model, effort, home, timeout, force, schema, message_out, scratch, keep,
           layout_out, extra_roots, raw_prompt, slot_wait, auth_retry_wait, job_name=None) -> ImageResult:
    if not prompt or not prompt.strip():
        return _bad("the prompt is empty")
    if out.exists() and not force:
        return _bad("refusing to overwrite %s (force was not given)" % out)
    for i in inputs:
        if not i.is_file():
            return _bad("Input image does not exist: %s" % i)
    if schema and not pathlib.Path(schema).is_file():
        return _bad("schema does not exist: %s" % schema)
    side = D.resolve_side(None)
    if side != "linux":
        return _bad("images run on a native Codex CLI; this machine's side is %r. On a container machine see "
                    "providers/chatgpt/codex/README.md" % side, "TRANSPORT")
    exe = D.find_codex(side)
    with slot(slot_wait) as got:
        if got is None:
            return _bad("all %d image slots stayed taken for %.0f s" % (slot_count(), slot_wait), "QUEUE_FULL")
        home, refuse, signin = D.launch_home(side, home)
        base = dict(home=str(home), signin=signin)
        if refuse:
            return _bad(refuse, "AUTH", **base)
        job = (pathlib.Path(scratch).expanduser() if scratch else D.default_scratch(side)) / cid
        work = job / "work"
        work.mkdir(parents=True)
        (job / "item.txt").write_text(_resolve_job_name(job_name, out, cid) + "\n", encoding="utf-8")
        text = prompt if raw_prompt else build_prompt(prompt, out.name)
        (job / "prompt.md").write_text(text, encoding="utf-8")
        last_msg = job / "message.md"
        cmd = [str(exe), "exec", "--json", "--sandbox", "workspace-write", "--skip-git-repo-check",
               "-C", str(work), "-o", str(last_msg)]
        if model and model != "inherit":
            cmd += ["-m", model]
        if effort and effort != "inherit":
            cmd += ["-c", 'model_reasoning_effort="%s"' % effort]
        if schema:
            cmd += ["--output-schema", str(pathlib.Path(schema).resolve())]
        for i in inputs:
            cmd += ["-i", str(i)]
        if inputs:
            cmd.append("--")                         # -i is variadic: without this it eats the "-" below
        cmd.append("-")
        env, retried = D.child_env(side, home), False
        while True:
            events = job / ("events%s.jsonl" % ("2" if retried else ""))
            rc, clog, _t, _s = D._run_once(cmd, job, env, timeout, events, cwd=work,
                                            grace=0.0)      # the answer is a picture, not answer.md
            stream = events.read_text(errors="replace") if events.is_file() else ""
            thread, said, errs, items = read_events(stream)
            if last_msg.is_file():
                said = last_msg.read_text(errors="replace") or said
            common = dict(job=str(job), rc=rc, retried=retried, thread_id=thread, message=said, **base)
            r = _collect(out, work, home, thread, inputs, layout_out, extra_roots, rc, common)
            if r.answered:
                if message_out and said:
                    _put_text(pathlib.Path(message_out), said)
                if not keep:
                    shutil.rmtree(job, ignore_errors=True)
                return r
            if r.outcome in ("FOREIGN_IMAGE", "BAD_IMAGE"):
                return r
            code, name = D.classify_failure(errs + "\n" + clog, rc)
            if name == "AUTH" and not retried and not items:
                retried = True
                time.sleep(auth_retry_wait)
                continue
            if name == "NO_ANSWER_UNCLASSIFIED" and rc == 0:
                name = "MODEL_REFUSED" if D.refusal_in(said) else "NO_IMAGE"
                code = D.EXIT[name]
            detail = (said[-1500:] + "\n" + errs[-1500:] + "\n" + clog[-2000:]).strip()
            if name == "AUTH":
                detail += "\n[gpt_door] Renew: gpt_door.py renew --home %s" % home
            if message_out and said:
                _put_text(pathlib.Path(message_out), said)
            return ImageResult(name, code, detail=detail, **common)


def _put_text(p: pathlib.Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _put_image(src: pathlib.Path, out: pathlib.Path) -> None:
    """The whole picture at `out` by one rename."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(".%s.%s.tmp" % (out.name, uuid.uuid4().hex[:6]))
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def _collect(out, work, home, thread, inputs, layout_out, extra_roots, rc, common) -> ImageResult:
    """The picture of this call: the file the agent placed when it is not a foreign copy, else the newest render of
    this call's own thread. A deadline does not lose a finished picture."""
    notes, foreign, bad = [], "", ""
    placed = work / out.name
    if placed.is_file():
        bad = usable(placed, out.suffix)
        found = None if bad else G.foreign_source(placed, home, thread, inputs,
                                                  pathlib.Path(layout_out) if layout_out else out, extra_roots)
        if found is not None:
            foreign = str(found[0])
            os.replace(placed, placed.with_name(placed.stem + ".foreign" + placed.suffix))
            notes.append("agent placed a %s of %s, not this run's render; set aside in %s, harvesting this run's own "
                         "render instead" % (found[1], found[0], work))
        elif not bad:
            return _done(placed, out, "placed", notes, common)
        else:
            notes.append("the placed file is not a picture: %s" % bad)
    until = time.time() + (HARVEST_GRACE_S if rc == 124 else 0)
    while True:
        mine = G.own_renders(home, thread)
        if mine or time.time() >= until:
            break
        time.sleep(1)
    good = [p for p in mine if not usable(p, out.suffix)]
    if good:
        notes.append("%s; harvested %s" % ("timed out" if rc == 124 else "agent placed a foreign copy" if foreign
                                           else "agent did not place the file", good[-1].name))
        return _done(good[-1], out, "harvested", notes, common, foreign)
    if foreign:
        return ImageResult("FOREIGN_IMAGE", D.EXIT["FOREIGN_IMAGE"], notes=notes, foreign=foreign,
                           detail=notes[-1] + "; this run made no render of its own", **common)
    if bad or mine:
        return ImageResult("BAD_IMAGE", D.EXIT["BAD_IMAGE"], notes=notes,
                           detail=bad or usable(mine[-1], out.suffix), **common)
    return ImageResult("NO_IMAGE", D.EXIT["NO_IMAGE"], notes=notes, **common)


def _done(src, out, how, notes, common, foreign="") -> ImageResult:
    _put_image(src, out)
    info = G.png_info(out) if out.suffix.lower() == ".png" else {}
    return ImageResult("ANSWERED", 0, path=str(out), info=info, source=how, notes=notes, foreign=foreign, **common)

