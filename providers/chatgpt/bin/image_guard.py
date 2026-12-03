"""image_guard.py: is this picture really the one this call made? (design/specs/2026-11-23-one-codex-door)

Codex draws into `<home>/generated_images/<thread id>/`. A call's own renders are its own thread's folder and nothing
else, so any number of calls may share one home. When the image tool returns no path, the agent has copied "the newest
PNG" of another session into its output (2026-10-23); `foreign_source` finds such a copy, resized, cropped or mirrored.
The measured bars and their evidence are beside the constants."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import struct
import sys
import time
from pathlib import Path

GENERATED_SUBDIR = "generated_images"


def thumb_dir() -> Path:
    env = os.environ.get("GPT_DOOR_THUMB_DIR")
    return Path(env).expanduser() if env else Path.home() / ".cache/gpt-door/foreign_guard_thumbs"


# ------------------------------------------------------------------ PNG facts, no third-party dependency
_COLOR_TYPES = {0: "grey", 2: "rgb", 3: "palette", 4: "grey+alpha", 6: "rgba"}


def png_info(path: Path) -> dict:
    """Width, height, colour type and whether alpha is possible, from the IHDR."""
    with open(path, "rb") as fh:
        head = fh.read(33)
    if len(head) < 33 or head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    width, height = struct.unpack(">II", head[16:24])
    bit_depth = head[24]
    color_type = head[25]
    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "color_name": _COLOR_TYPES.get(color_type, f"?{color_type}"),
        "has_alpha_channel": color_type in (4, 6),
        "bytes": path.stat().st_size,
    }


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------ whose picture is it
THREAD_RE = re.compile(r"^[0-9A-Za-z_-]{1,80}$")


def own_dir(home: Path, thread_id: str | None) -> Path | None:
    """The folder where this call's thread draws, or None when the thread is not known (then nothing is ours)."""
    if not thread_id or not THREAD_RE.match(thread_id):
        return None
    return Path(home) / GENERATED_SUBDIR / thread_id


def own_renders(home: Path, thread_id: str | None) -> list[Path]:
    """This call's renders, newest last."""
    d = own_dir(home, thread_id)
    if d is None or not d.is_dir():
        return []
    out = []
    for p in d.rglob("*"):
        try:
            if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES:
                out.append((p.stat().st_mtime, p))
        except OSError:
            continue
    return [p for _m, p in sorted(out)]


def _cache_entries(home: Path, thread_id: str | None, extra_roots=()) -> list[tuple[Path, Path, os.stat_result]]:
    """Every cache file that is NOT this call's render, as (root, path, stat): all of this home's generated images
    outside this call's thread folder, and the generated images of each extra home. Roots are de-duplicated by
    resolved path, so an alias of this home can never make this call's render look foreign."""
    mine = own_dir(home, thread_id)
    mine = mine.resolve() if mine is not None else None
    seen, entries = set(), []
    for root in [Path(home) / GENERATED_SUBDIR, *(Path(r) / GENERATED_SUBDIR for r in extra_roots)]:
        try:
            key = root.resolve()
        except (OSError, RuntimeError):  # RuntimeError: a symlink loop on Python < 3.13
            continue
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        for p in root.rglob("*"):
            try:
                st = p.stat()
                if not stat.S_ISREG(st.st_mode) or (mine is not None and mine in p.resolve().parents):
                    continue
            except (OSError, RuntimeError):
                continue
            entries.append((root, p, st))
    return entries


def _preexisting_twin(out: Path, entries) -> Path | None:
    """A cache image that is NOT this run's render (see _cache_entries) and is byte-identical to `out`,
    else None. Size is compared first so only same-size files are hashed."""
    size, digest = out.stat().st_size, None
    for _root, p, st in entries:
        if st.st_size != size:
            continue
        try:
            digest = digest or _sha(out)
            if _sha(p) == digest:
                return p
        except OSError:
            continue
    return None


# CODEX_FOREIGN_COPY_GUARD_FIX_RESIZED: the byte check above is beaten by one extra step. Three round-3
# art-eval workers (Zisska r3 south, Surrik r3 south, SparkleechGrub r3 east, 2026-10-24) each RESIZED one
# unrelated pipe-flange render from the shared ~/.codex cache to 256x256 and placed it; the bytes matched
# nothing in the cache, so all three shipped as "ok". A placed file is therefore also compared by picture:
# both images are cropped to their alpha bounding box (undoing transparent padding) and box-filtered to a
# 16x16 RGB-over-grey + alpha thumbnail (undoing resize, recompression and aspect squash); the distance is
# the mean absolute byte difference. MEASURED 2026-10-24 over the 311 newest artpipe outputs and 1,362
# cache renders: the resized flange sits 1.12 from its cache source, a second resized copy 1.61 from its
# twin; the nearest LEGITIMATE pair (two facings of one creature) is 7.05. Center-cropping a non-square
# source to a square is undone too (FOREIGN_GUARD_WIDEN_MIRROR_CROP, below).
FOREIGN_THUMB_N = 16
FOREIGN_NEAR = 4.0
# ART_GUARD_RESIZE_VET_UNREVIEWED: the 16x16 distance alone is NOT proof. Two independent renders of
# look-alike full-canvas terrain average to the same colour per cell: MEASURED 2026-10-24 over 5,205 artpipe
# outputs, independent codex dregen tiles sit 1.81 (BankSilt_Rich vs FE_Ground SoilRich), 2.73, 3.59
# (PackedIce vs PackedSnow) - inside FOREIGN_NEAR. A coarse match is therefore CONFIRMED on shared detail:
# both pictures alpha-bbox cropped to 32x32 grey, minus a radius-2 box blur, Pearson-correlated. Copies
# (resized, padded, recompressed) measured 0.96-1.00, and a 2x downscale of pure per-pixel noise (the worst
# case: all its detail is at the finest scale) 0.90; independent look-alike codex terrain -0.03..0.05. The
# bar sits between them. Wing frames of one flyer (0.66, 0.83; provenance unknown) were already inside
# FOREIGN_NEAR before this check and stay so. Pictures with no detail at all (flat fills) cannot be
# confirmed either way and keep the coarse verdict. Evidence: /mnt/d/ClaudeWork/rimmandrake/guard_vet/.
FOREIGN_DETAIL_N = 32
FOREIGN_DETAIL_CORR = 0.5
# FOREIGN_GUARD_WIDEN_MIRROR_CROP: a MIRRORED copy (a west placed as a flipped peer east) and a
# CENTRE-SQUARE crop of a non-square render (a 1536x1024 fitted to a square canvas) were not undone:
# MEASURED 2026-10-24, Dustflutter r2 east mirrored sat 17.82 from its source. So the placed file is also
# compared MIRRORED (its own thumbnail and detail flipped: nothing new indexed), and every non-square
# image also carries the thumbnail of its centre square (the second field of an index entry). Same bars,
# same detail confirmation on the same transform; an input reference still excludes a candidate near it
# plain, mirrored or centre-cropped, so a west drawn from its own east reference is kept. MEASURED
# 2026-11-02 over 2,204 artpipe outputs and 11,321 cache renders: the transforms add 30 coarse pairs, none
# between two independent codex generations; 26 are art-tool mirrors/copies that never pass through this
# guard, 2 are real centre-cropped foreign copies the old guard passed (ARTEVAL_CROPPED_COPIES_AUDIT_TWO_STOWAWAYS).
# Evidence: /mnt/d/ClaudeWork/rimmandrake/guard_vet/mirrorcrop/calib.out.
# Decoding one cache render on /mnt/c costs ~50 ms and the worker caches hold ~11k of them, so thumbnails
# are kept in a per-root index (keyed on size + mtime) and only new files are decoded. A cold index is
# filled newest-first - an agent that goes looking takes "the newest PNG" - within this budget.
FOREIGN_THUMB_BUDGET_S = 90.0

# Other jobs' outputs in the same run: artpipe places job <id> at <root>/<id>/<id>.png. Only that layout is
# searched, only files newer than the window, newest first, at most this many.
FOREIGN_PEER_WINDOW_S = 24 * 3600
FOREIGN_PEER_MAX = 400
IMAGE_SUFFIXES = {".png", ".webp", ".jpg"}


def _pil_image():
    """PIL.Image, or None when Pillow is not importable (the guard then degrades to the byte check)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def _open_rgba(p: Path):
    """The decoded RGBA image, or None if Pillow is missing or the file cannot be decoded."""
    Image = _pil_image()
    if Image is None:
        return None
    try:
        with Image.open(p) as im:
            return im.convert("RGBA")
    except Exception:  # noqa: BLE001 - any undecodable cache file (truncated, bomb, unknown format) is skipped
        return None


def _centre_square(im):
    """The centre square of a non-square image (what fitting it to a square canvas by cropping keeps),
    or None for a square one (its centre square is itself)."""
    w, h = im.size
    if w == h:
        return None
    s = min(w, h)
    x, y = (w - s) // 2, (h - s) // 2
    return im.crop((x, y, x + s, y + s))


def _thumb_of(im) -> bytes | None:
    if im is None:
        return None
    Image = _pil_image()
    bbox = im.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    if bbox is None:
        return None
    im = im.crop(bbox).resize((FOREIGN_THUMB_N, FOREIGN_THUMB_N), Image.BOX)
    flat = Image.alpha_composite(Image.new("RGBA", im.size, (128, 128, 128, 255)), im).convert("RGB")
    return flat.tobytes() + im.getchannel("A").tobytes()


def _thumb(p: Path) -> bytes | None:
    """The 16x16 comparison thumbnail of an image file, or None if it cannot be decoded or is fully
    transparent (nothing to compare)."""
    return _thumb_of(_open_rgba(p))


def _thumbs(p: Path) -> tuple[bytes | None, bytes | None]:
    """(thumbnail, centre-square thumbnail or None) of an image file, from one decode."""
    im = _open_rgba(p)
    if im is None:
        return None, None
    c = _centre_square(im)
    return _thumb_of(im), (_thumb_of(c) if c is not None else None)


def _mirror_grid(seq, n: int, planes: int):
    """`seq` (bytes or list) holding `planes` row-major n x n planes, each flipped left-right."""
    out = []
    for k in range(planes):
        plane = seq[k * n * n:(k + 1) * n * n]
        for r in range(n):
            out.extend(reversed(plane[r * n:(r + 1) * n]))
    return bytes(out) if isinstance(seq, (bytes, bytearray)) else out


def _mirror_thumb(t: bytes) -> bytes:
    """The thumbnail of the left-right mirror of the picture `t` was made from (RGB plane is interleaved,
    so it is flipped per pixel triple; the alpha plane per byte)."""
    n = FOREIGN_THUMB_N
    rgb, a = t[:3 * n * n], t[3 * n * n:]
    px = [rgb[i:i + 3] for i in range(0, len(rgb), 3)]
    flipped = b"".join(b"".join(reversed(px[r * n:(r + 1) * n])) for r in range(n))
    return flipped + _mirror_grid(a, n, 1)


def _thumb_dist(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _detail(p: Path, centre: bool = False) -> list[int] | None:
    """The fine-structure signature of an image file for confirming a coarse match (see
    FOREIGN_DETAIL_CORR): alpha-bbox crop, FOREIGN_DETAIL_N square grey over mid-grey, minus its own box
    blur. `centre`: of its centre square instead. None if it cannot be decoded or is fully transparent."""
    im = _open_rgba(p)
    if im is None:
        return None
    from PIL import ImageFilter
    Image = _pil_image()
    if centre:
        im = _centre_square(im)
        if im is None:
            return None
    bbox = im.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    if bbox is None:
        return None
    n = FOREIGN_DETAIL_N
    im = im.crop(bbox).resize((n, n), Image.BOX)
    grey = Image.alpha_composite(Image.new("RGBA", im.size, (128, 128, 128, 255)), im).convert("L")
    return [a - b for a, b in zip(grey.tobytes(), grey.filter(ImageFilter.BoxBlur(2)).tobytes())]


def _detail_corr(a: list[int], b: list[int]) -> float | None:
    """Pearson correlation of two _detail signatures; None when either has no detail to compare."""
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va = [x - ma for x in a]
    vb = [y - mb for y in b]
    na, nb = sum(x * x for x in va) ** 0.5, sum(y * y for y in vb) ** 0.5
    if na < n ** 0.5 or nb < n ** 0.5:      # under one grey level of detail per pixel: a flat fill
        return None
    return sum(x * y for x, y in zip(va, vb)) / (na * nb)


class _ThumbIndex:
    """Persistent thumbnails for one cache root: {relative path: [size, mtime_ns, base64 thumb | None,
    base64 centre-square thumb | None]}. A 3-field entry (written before the centre-square field existed)
    still answers for the plain thumbnail and is re-decoded within the budget.
    Written atomically; concurrent workers may overwrite each other's additions, which only costs a
    re-decode. On save, entries for files not in `live` (deleted since) are dropped."""

    def __init__(self, root: Path):
        key = hashlib.sha1(str(root.resolve()).encode()).hexdigest()[:16]
        self.root, self.path = root, thumb_dir() / f"{key}.json"
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        self.data = data if isinstance(data, dict) else {}
        self.changed = False

    def get(self, p: Path, st: os.stat_result):
        """(state, thumb, centre thumb): state "full" for a current entry, "old" for a current 3-field
        entry (no centre-square field yet), "none" when the file has no current entry."""
        e = self.data.get(str(p.relative_to(self.root)))
        if isinstance(e, list) and len(e) in (3, 4) and e[0] == st.st_size and e[1] == st.st_mtime_ns:
            try:
                dec = [base64.b64decode(x) if x else None for x in e[2:]]
            except (TypeError, ValueError):
                return "none", None, None
            return ("full", dec[0], dec[1]) if len(e) == 4 else ("old", dec[0], None)
        return "none", None, None

    def put(self, p: Path, st: os.stat_result, thumb: bytes | None, centre: bytes | None = None) -> None:
        self.data[str(p.relative_to(self.root))] = [
            st.st_size, st.st_mtime_ns, *(base64.b64encode(t).decode() if t else None for t in (thumb, centre))]
        self.changed = True

    def save(self, live: set[str]) -> None:
        kept = {k: v for k, v in self.data.items() if k in live}
        if not self.changed and len(kept) == len(self.data):
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(kept, separators=(",", ":")))
            os.replace(tmp, self.path)
        except OSError as exc:
            print(f"note: foreign-copy thumbnail index not saved ({exc})", file=sys.stderr)


def _peer_outputs(layout_out: Path) -> list[Path]:
    """Other jobs' outputs beside this one, when `layout_out` is <root>/<id>/<id>.<ext>: every
    <root>/<other>/<other>.<ext> newer than FOREIGN_PEER_WINDOW_S, newest first, capped."""
    job_dir = layout_out.parent
    if layout_out.stem != job_dir.name:
        return []
    cutoff, found = time.time() - FOREIGN_PEER_WINDOW_S, []
    try:
        dirs = [d for d in job_dir.parent.iterdir() if d.name != job_dir.name]
    except OSError:
        return []
    for d in dirs:
        p = d / (d.name + layout_out.suffix)
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if mtime >= cutoff:
            found.append((mtime, p))
    found.sort(reverse=True)
    return [p for _m, p in found[:FOREIGN_PEER_MAX]]


def _near_copy(out: Path, entries, inputs, layout_out: Path) -> tuple[Path, float, str] | None:
    """A cache render (from `entries`) or another job's output that `out` is a resized/recompressed copy
    of - whole or its centre square, plain or mirrored - with its distance and which transform ("" for
    none); else None. A candidate that is itself near one of this call's input images is
    never a match: an edit of a reference legitimately looks like that reference."""
    if _pil_image() is None:
        print("note: Pillow is not importable; the foreign-copy guard is byte-identity only",
              file=sys.stderr)
        return None
    mine = _thumb(out)
    if mine is None:
        return None
    mines = ((mine, False), (_mirror_thumb(mine), True))      # FOREIGN_GUARD_WIDEN_MIRROR_CROP
    refs = []
    for t in (_thumbs(Path(i)) for i in inputs):
        refs.extend(r for r in t if r is not None)
    refs += [_mirror_thumb(r) for r in refs]
    mine_detail: list = []

    def match(p: Path, t: bytes | None, centre_t: bytes | None = None) -> tuple[float, str] | None:
        """(distance, how) when `out` is a copy of `p` (whole, or its centre square), plain or mirrored."""
        variants = [(v, c) for v, c in ((t, False), (centre_t, True)) if v is not None]
        near = sorted((_thumb_dist(m, v), mirrored, centre) for v, centre in variants for m, mirrored in mines)
        near = [n for n in near if n[0] <= FOREIGN_NEAR]
        if not near or any(_thumb_dist(v, r) <= FOREIGN_NEAR for v, _c in variants for r in refs):
            return None     # nothing near; or an edit of this call's own reference legitimately resembles it
        for d, mirrored, centre in near:
            # Coarse look-alike: confirm on shared fine detail (FOREIGN_DETAIL_CORR) on the same
            # transform before calling it a copy.
            if not mine_detail:
                mine_detail.append(_detail(out))
            ours = mine_detail[0]
            if ours is not None and mirrored:
                ours = _mirror_grid(ours, FOREIGN_DETAIL_N, 1)
            theirs = _detail(p, centre=centre)
            if ours is not None and theirs is not None:
                c = _detail_corr(ours, theirs)
                if c is not None and c < FOREIGN_DETAIL_CORR:
                    continue
            how = " + ".join(x for x, on in (("mirrored", mirrored), ("centre-square crop", centre)) if on)
            return d, how
        return None

    indexes: dict[Path, _ThumbIndex] = {}
    deadline, unread = time.monotonic() + FOREIGN_THUMB_BUDGET_S, 0
    try:
        for root, p, st in sorted(entries, key=lambda e: e[2].st_mtime_ns, reverse=True):
            if p.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            idx = indexes.get(root) or indexes.setdefault(root, _ThumbIndex(root))
            state, t, ct = idx.get(p, st)
            if state != "full":
                if time.monotonic() > deadline:
                    if state == "none":
                        unread += 1
                        continue
                else:
                    t, ct = _thumbs(p)
                    idx.put(p, st, t, ct)
            hit = match(p, t, ct)
            if hit is not None:
                return (p, *hit)
    finally:
        live: dict[Path, set[str]] = {}
        for root, p, _st in entries:
            if root in indexes:
                live.setdefault(root, set()).add(str(p.relative_to(root)))
        for root, idx in indexes.items():
            idx.save(live.get(root, set()))
        if unread:
            print(f"note: foreign-copy guard ran out of its {FOREIGN_THUMB_BUDGET_S:.0f}s budget; "
                  f"{unread} older cache image(s) were not compared by picture", file=sys.stderr)
    for p in _peer_outputs(layout_out):
        hit = match(p, *_thumbs(p))
        if hit is not None:
            return (p, *hit)
    return None


def foreign_source(out: Path, home: Path, thread_id: str | None, inputs=(), layout_out: Path | None = None,
                   extra_roots=()) -> tuple[Path, str] | None:
    """Where a placed `out` was copied from, if it is not this call's render: (source, how), else None.
    Byte-identical cache file first, then a resized/recompressed copy of a cache render or of another
    job's output (see FOREIGN_NEAR). "Source not found" is not proof, and the file is left alone."""
    entries = _cache_entries(home, thread_id, extra_roots)
    twin = _preexisting_twin(out, entries)
    if twin is not None:
        return twin, "byte-identical copy"
    near = _near_copy(out, entries, inputs, layout_out or out)
    if near is not None:
        how = f"{near[2]}, " if near[2] else ""
        return near[0], f"resized/recompressed copy ({how}picture distance {near[1]:.2f} <= {FOREIGN_NEAR})"
    return None
