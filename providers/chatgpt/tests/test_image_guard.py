"""image_guard on the measured foreign-copy cases (2026-10-24 to 11-02), carried over from the image tool it came from.
A small adapter runs each case through the door's own collect step with a planted Codex."""
import contextlib
import io
import os
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import door_image as I  # noqa: E402
import image_guard as G  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if not cond:
        FAILURES.append("%s  %s" % (name, detail))


def _siblings(home):
    return [d for d in Path(home).parent.iterdir() if d.is_dir() and d != Path(home)]


class _Adapter(types.SimpleNamespace):
    """The old tool's names over the door's parts. A call's thread is the folder its planted Codex drew into."""

    def __getattr__(self, k):
        return getattr(G, k)

    def __setattr__(self, k, v):
        if hasattr(G, k):
            setattr(G, k, v)
        else:
            object.__setattr__(self, k, v)

    def snapshot_generated(self, home):
        return None

    def _preexisting_twin(self, p, home, before):
        return G._preexisting_twin(p, G._cache_entries(home, None, _siblings(home)))

    def foreign_source(self, out, home, before, inputs=(), layout_out=None):
        return G.foreign_source(out, home, before, inputs, layout_out, _siblings(home))

    def do_image(self, a):
        home, out = Path(self.base_codex_home()), Path(a.out)
        root = home / G.GENERATED_SUBDIR
        had = {p.name for p in root.iterdir()}
        work = Path(tempfile.mkdtemp(prefix="work", dir=os.environ.get("GUARD_TMP")))
        self.run_codex("p", a.image, work, 30, False)
        new = [p.name for p in root.iterdir() if p.name not in had]
        with contextlib.redirect_stderr(io.StringIO()):
            r = I._collect(out, work, home, new[-1] if new else "", [Path(i) for i in a.image], None, _siblings(home), 0, {})
        for f in work.glob("*.foreign.*"):
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, out.parent / f.name)
        shutil.rmtree(work)
        return 0 if r.answered else 1


ci = _Adapter()
ci.__dict__.update(run_codex=None, base_codex_home=None, HARVEST_GRACE_S=0.0)


def args_for(out):
    return types.SimpleNamespace(out=str(out), image=[])


def tiny_png(path: Path, w: int = 4, h: int = 4, rgba=(255, 0, 0, 255)) -> Path:
    """A real, valid RGBA PNG — png_info() must be able to read it back."""
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return path


def pattern_png(path: Path, seed: int, w: int = 96, h: int = 96) -> Path:
    """A busy, seed-unique opaque RGBA picture, so two seeds never look alike to the picture check."""
    import random
    from PIL import Image, ImageDraw
    rnd = random.Random(seed)
    im = Image.new("RGBA", (w, h), tuple(rnd.randrange(256) for _ in range(3)) + (255,))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(w), rnd.randrange(h)
        d.ellipse([x, y, x + rnd.randrange(w // 8, w // 2), y + rnd.randrange(h // 8, h // 2)],
                  fill=tuple(rnd.randrange(256) for _ in range(3)) + (255,))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def resized_copy(src: Path, dst: Path, size: tuple[int, int], pad: int = 0, palette: bool = False) -> Path:
    """What the round-3 workers did: resize a foreign image (optionally into a transparent margin, or
    re-encoded as a palette PNG) before placing it, so its bytes match nothing in the cache."""
    from PIL import Image
    with Image.open(src) as im:
        im = im.convert("RGBA").resize(size, Image.LANCZOS)
    if pad:
        canvas = Image.new("RGBA", (size[0] + 2 * pad, size[1] + 2 * pad), (0, 0, 0, 0))
        canvas.paste(im, (pad, pad))
        im = canvas
    if palette:
        im = im.convert("RGB").quantize(64).convert("RGBA")
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst)
    return dst


def case_test_resized_foreign_copy() -> None:
    """CODEX_FOREIGN_COPY_GUARD_FIX_RESIZED: a resized/padded/recompressed foreign copy is caught, both
    from the cache and from another job's output, while an edit of this call's own input is not."""
    real_run_codex, real_base = ci.run_codex, ci.base_codex_home
    real_grace = ci.HARVEST_GRACE_S
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            home = td / "codexhome"
            (home / ci.GENERATED_SUBDIR).mkdir(parents=True)
            ci.base_codex_home = lambda: home
            ci.HARVEST_GRACE_S = 0.0
            stranger = pattern_png(td / "otherhome" / ci.GENERATED_SUBDIR / "old" / "flange.png", 1, 192, 128)
            n = [0]

            def place(make):
                def fake(prompt, images, workdir, timeout, verbose, model=None, hm=None,
                         reasoning_effort=None, **_kw):
                    n[0] += 1
                    pattern_png(home / ci.GENERATED_SUBDIR / f"s{n[0]}" / f"exec-{n[0]}.png", 100 + n[0], 80, 80)
                    make(Path(workdir))
                    return 0, "", False
                ci.run_codex = fake

            for label, kw in (("resized smaller", {"size": (64, 64)}),
                              ("resized into a transparent margin", {"size": (120, 80), "pad": 20}),
                              ("resized and re-encoded as a palette PNG", {"size": (48, 48), "palette": True})):
                out = td / f"res_{n[0]}.png"
                placed = td / "probe" / out.name
                resized_copy(stranger, placed, **kw)
                check(f"[{label}] the old byte check alone misses it",
                      ci._preexisting_twin(placed, home, ci.snapshot_generated(home)) is None)
                place(lambda wd, out=out, kw=kw: resized_copy(stranger, wd / out.name, **kw))
                rc = ci.do_image(args_for(out))
                check(f"[{label}] foreign copy replaced by this run's own render",
                      rc == 0 and ci.png_info(out)["width"] == 80, f"rc={rc}")
                check(f"[{label}] foreign copy set aside", out.with_name(out.stem + ".foreign.png").is_file())

            check("the thumbnail index was written outside the repo",
                  any(G.thumb_dir().glob("*.json")))

            # A second look at the same cache decodes nothing but the placed file (the index answers).
            probe = resized_copy(stranger, td / "probe" / "again.png", (64, 64))
            ci.foreign_source(probe, home, ci.snapshot_generated(home))  # indexes this run's renders too
            calls, real_thumb, real_thumbs = [], ci._thumb, ci._thumbs
            ci._thumb = lambda p: (calls.append(Path(p)), real_thumb(p))[1]
            ci._thumbs = lambda p: (calls.append(Path(p)), real_thumbs(p))[1]
            try:
                hit = ci.foreign_source(probe, home, ci.snapshot_generated(home))
                check("indexed cache: still caught", hit is not None and hit[0] == stranger, str(hit))
                check("indexed cache: only the placed file is decoded", calls == [probe], str(calls))
            finally:
                ci._thumb, ci._thumbs = real_thumb, real_thumbs

            # Another job's output in the same run (artpipe layout <root>/<id>/<id>.png), no cache copy.
            peer = pattern_png(td / "_artsrc" / "jobA" / "jobA.png", 3, 256, 256)
            outB = td / "_artsrc" / "jobB" / "jobB.png"
            place(lambda wd: resized_copy(peer, wd / "jobB.png", (200, 200)))
            rc = ci.do_image(args_for(outB))
            check("a resized copy of another job's output is replaced by this run's render",
                  rc == 0 and ci.png_info(outB)["width"] == 80, f"rc={rc}")

            # An EDIT whose input is itself a cache file legitimately resembles it: never foreign.
            master = pattern_png(td / "otherhome" / ci.GENERATED_SUBDIR / "old" / "master.png", 4, 128, 128)
            outE = td / "edit.png"
            place(lambda wd: resized_copy(master, wd / "edit.png", (64, 64)))
            a = args_for(outE)
            a.image = [str(master)]
            rc = ci.do_image(a)
            check("an edit that resembles its own input image is kept",
                  rc == 0 and ci.png_info(outE)["width"] == 64, f"rc={rc}")

            # A placed picture that resembles nothing is kept as placed.
            outU = td / "unique.png"
            place(lambda wd: pattern_png(wd / "unique.png", 5, 50, 50))
            rc = ci.do_image(args_for(outU))
            check("a placed picture like no other image is kept",
                  rc == 0 and ci.png_info(outU)["width"] == 50, f"rc={rc}")

            # Calibration floor: two different pictures are far apart, a resize of one is near it.
            t1, t2 = ci._thumb(stranger), ci._thumb(master)
            t1r = ci._thumb(resized_copy(stranger, td / "probe" / "r.png", (96, 64)))
            check("different pictures are not near", ci._thumb_dist(t1, t2) > ci.FOREIGN_NEAR * 3,
                  f"{ci._thumb_dist(t1, t2):.2f}")
            check("a resize is near its source", ci._thumb_dist(t1, t1r) <= ci.FOREIGN_NEAR,
                  f"{ci._thumb_dist(t1, t1r):.2f}")
    finally:
        ci.run_codex, ci.base_codex_home = real_run_codex, real_base
        ci.HARVEST_GRACE_S = real_grace


def case_test_flat_coarse_match_stays_foreign() -> None:
    """FOREIGN_GUARD_PROVE_FLAT_KEPT: a flat picture has no fine detail, so _detail_corr is None and
    match() must keep the coarse verdict. A resized copy of a flat cache fill stays foreign; treating
    None as "not confirmed" would let it through."""
    from PIL import Image
    real_base = ci.base_codex_home
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            home = td / "codexhome"
            (home / ci.GENERATED_SUBDIR).mkdir(parents=True)
            ci.base_codex_home = lambda: home
            flat = td / "otherhome" / ci.GENERATED_SUBDIR / "old" / "tile.png"
            flat.parent.mkdir(parents=True)
            Image.new("RGBA", (200, 200), (140, 96, 60, 255)).save(flat)
            placed = resized_copy(flat, td / "probe" / "tile.png", (64, 64))
            check("[flat] placed bytes differ from the cache file", placed.read_bytes() != flat.read_bytes())
            mine, theirs = ci._detail(placed), ci._detail(flat)
            check("[flat] the detail correlation is undefined (the None branch is exercised)",
                  mine is None or theirs is None or ci._detail_corr(mine, theirs) is None)
            before = ci.snapshot_generated(home)
            check("[flat] the byte check alone misses it", ci._preexisting_twin(placed, home, before) is None)
            hit = ci.foreign_source(placed, home, before)
            check("[flat] a resized flat-fill copy stays foreign on the coarse verdict",
                  hit is not None and hit[0] == flat, str(hit))
    finally:
        ci.base_codex_home = real_base


def noise_texture_png(path: Path, seed: int, base=(110, 80, 50), jitter: int = 30, w: int = 128,
                      h: int = 128) -> Path:
    """An opaque full-canvas noise tile around one base colour: what two independent renders of similar
    terrain (rich soil, packed snow) look like - the same average everywhere, no shared structure."""
    import random
    from PIL import Image
    rnd = random.Random(seed)
    im = Image.new("RGBA", (w, h))
    im.putdata([tuple(max(0, min(255, c + rnd.randint(-jitter, jitter))) for c in base) + (255,)
                for _ in range(w * h)])
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def case_test_lookalike_texture_not_foreign() -> None:
    """ART_GUARD_RESIZE_VET_UNREVIEWED: two INDEPENDENT renders of look-alike terrain (measured 2026-10-24:
    dregen BankSilt_Rich vs FE_Ground SoilRich 1.81, PackedIce vs PackedSnow 3.59) sit inside the 16x16
    picture distance of a resized copy; the guard must not call this run's own post-processed render a
    foreign copy of the other one. A resized copy of the texture itself is still caught."""
    real_run_codex, real_base = ci.run_codex, ci.base_codex_home
    real_grace = ci.HARVEST_GRACE_S
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            home = td / "codexhome"
            (home / ci.GENERATED_SUBDIR).mkdir(parents=True)
            ci.base_codex_home = lambda: home
            ci.HARVEST_GRACE_S = 0.0
            other = noise_texture_png(td / "otherhome" / ci.GENERATED_SUBDIR / "old" / "soil_a.png", 11)
            mine = noise_texture_png(td / "probe" / "soil_b.png", 12)
            d = ci._thumb_dist(ci._thumb(other), ci._thumb(mine))
            check("precondition: the two independent soils are inside the coarse distance",
                  d <= ci.FOREIGN_NEAR, f"{d:.2f}")

            def own_render_resized(prompt, images, workdir, timeout, verbose, model=None, hm=None,
                                   reasoning_effort=None, **_kw):
                own = home / ci.GENERATED_SUBDIR / "s1" / "exec-1.png"
                own.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mine, own)
                resized_copy(own, Path(workdir) / "soil.png", (64, 64))   # the agent fits it to the canvas
                return 0, "", False
            ci.run_codex = own_render_resized
            out = td / "soil.png"
            rc = ci.do_image(args_for(out))
            check("this run's own resized soil is kept, not set aside as a copy of a look-alike",
                  rc == 0 and ci.png_info(out)["width"] == 64 and not (td / "soil.foreign.png").exists(),
                  f"rc={rc}")

            def copies_other(prompt, images, workdir, timeout, verbose, model=None, hm=None,
                             reasoning_effort=None, **_kw):
                own = home / ci.GENERATED_SUBDIR / "s2" / "exec-2.png"
                own.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mine, own)
                resized_copy(other, Path(workdir) / "soil2.png", (64, 64))
                return 0, "", False
            ci.run_codex = copies_other
            out2 = td / "soil2.png"
            rc = ci.do_image(args_for(out2))
            check("a resized copy of the look-alike texture itself is still caught",
                  rc == 0 and ci.png_info(out2)["width"] == 128 and (td / "soil2.foreign.png").is_file(),
                  f"rc={rc}")
    finally:
        ci.run_codex, ci.base_codex_home = real_run_codex, real_base
        ci.HARVEST_GRACE_S = real_grace


def mirrored_copy(src: Path, dst: Path, size: tuple[int, int] | None = None, centre: bool = False) -> Path:
    """A foreign image flipped left-right (a peer's east placed as this job's west) and/or cut to its
    centre square (a 1536x1024 fitted to a square canvas), optionally resized, then placed."""
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        im = im.convert("RGBA")
    if centre:
        im = ci._centre_square(im)
    else:
        im = ImageOps.mirror(im)
    if size:
        im = im.resize(size, Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst)
    return dst


def creature_png(path: Path, seed: int, facing_east: bool = True) -> Path:
    """An opaque-on-transparent creature: an off-centre body blob with a head on the facing side, its
    coat per-pixel noise from `seed`. Two seeds facing opposite ways are what an independently drawn
    west/east sibling pair looks like - the same silhouette mirrored, no shared fine structure."""
    import random
    from PIL import Image, ImageDraw
    rnd = random.Random(seed)
    w = h = 128
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([20, 40, 96, 100], fill=255)          # body
    d.ellipse([88, 30, 118, 62], fill=255)          # head, east
    d.rectangle([30, 96, 40, 120], fill=255)        # legs
    d.rectangle([76, 96, 86, 120], fill=255)
    if not facing_east:
        mask = mask.transpose(Image.FLIP_LEFT_RIGHT)
    coat = Image.new("RGBA", (w, h))
    coat.putdata([tuple(max(0, min(255, c + rnd.randint(-40, 40))) for c in (150, 110, 70)) + (255,)
                  for _ in range(w * h)])
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    im.paste(coat, (0, 0), mask)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


def case_test_mirrored_and_cropped_foreign_copy() -> None:
    """FOREIGN_GUARD_WIDEN_MIRROR_CROP: a MIRRORED copy (measured 2026-10-24: Dustflutter r2 east mirrored
    sat 17.82 from its source, bar 4.0) and a CENTRE-SQUARE crop of a non-square render are caught, from
    the cache and from another job's output; a west drawn from its own east reference, and an
    independently drawn sibling west beside a peer's east, are kept."""
    real_run_codex, real_base = ci.run_codex, ci.base_codex_home
    real_grace = ci.HARVEST_GRACE_S
    try:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            home = td / "codexhome"
            (home / ci.GENERATED_SUBDIR).mkdir(parents=True)
            ci.base_codex_home = lambda: home
            ci.HARVEST_GRACE_S = 0.0
            cache = td / "otherhome" / ci.GENERATED_SUBDIR / "old"
            square = pattern_png(cache / "east.png", 21, 128, 128)
            wide = pattern_png(cache / "wide.png", 22, 192, 128)      # a 1536x1024-shaped render
            n = [0]

            def place(make):
                def fake(prompt, images, workdir, timeout, verbose, model=None, hm=None,
                         reasoning_effort=None, **_kw):
                    n[0] += 1
                    pattern_png(home / ci.GENERATED_SUBDIR / f"m{n[0]}" / f"exec-{n[0]}.png", 300 + n[0], 80, 80)
                    make(Path(workdir))
                    return 0, "", False
                ci.run_codex = fake

            # Preconditions: without the new transforms each copy is far from its source.
            probe = mirrored_copy(square, td / "probe" / "m.png", (64, 64))
            check("precondition: a mirrored copy is far from its source unmirrored",
                  ci._thumb_dist(ci._thumb(probe), ci._thumb(square)) > ci.FOREIGN_NEAR,
                  f"{ci._thumb_dist(ci._thumb(probe), ci._thumb(square)):.2f}")
            probe = mirrored_copy(wide, td / "probe" / "c.png", (64, 64), centre=True)
            check("precondition: a centre-square crop is far from its whole source",
                  ci._thumb_dist(ci._thumb(probe), ci._thumb(wide)) > ci.FOREIGN_NEAR,
                  f"{ci._thumb_dist(ci._thumb(probe), ci._thumb(wide)):.2f}")
            check("a square picture has no separate centre square", ci._thumbs(square)[1] is None)
            check("a mirrored thumbnail is the thumbnail of the mirror",
                  ci._thumb_dist(ci._mirror_thumb(ci._thumb(square)),
                                 ci._thumb(mirrored_copy(square, td / "probe" / "m2.png"))) < 0.5)

            for label, src, kw in (("mirrored copy of a cache render", square, {"size": (64, 64)}),
                                   ("centre-square crop of a non-square cache render", wide,
                                    {"size": (64, 64), "centre": True})):
                out = td / f"mc_{n[0]}.png"
                place(lambda wd, out=out, src=src, kw=kw: mirrored_copy(src, wd / out.name, **kw))
                rc = ci.do_image(args_for(out))
                check(f"[{label}] replaced by this run's own render",
                      rc == 0 and ci.png_info(out)["width"] == 80, f"rc={rc}")
                check(f"[{label}] set aside", out.with_name(out.stem + ".foreign.png").is_file())

            # A peer job's east, flipped and placed as this job's west (artpipe layout).
            peer = pattern_png(td / "_artsrc" / "jobE" / "jobE.png", 23, 256, 256)
            outW = td / "_artsrc" / "jobW" / "jobW.png"
            place(lambda wd: mirrored_copy(peer, wd / "jobW.png", (200, 200)))
            rc = ci.do_image(args_for(outW))
            check("a mirrored copy of another job's output is replaced by this run's render",
                  rc == 0 and ci.png_info(outW)["width"] == 80, f"rc={rc}")

            # A west drawn by mirroring this call's own east reference (a cache file) is legitimate.
            outR = td / "west_from_ref.png"
            place(lambda wd: mirrored_copy(square, wd / "west_from_ref.png", (64, 64)))
            a = args_for(outR)
            a.image = [str(square)]
            rc = ci.do_image(a)
            check("a west mirrored from its own east reference is kept",
                  rc == 0 and ci.png_info(outR)["width"] == 64 and not outR.with_name(
                      outR.stem + ".foreign.png").exists(), f"rc={rc}")

            # Independently drawn sibling pair: a peer's east and this job's own west, same silhouette
            # mirrored, no shared detail. The mirrored coarse distance is inside the bar; detail refuses.
            sib_e = creature_png(td / "_artsrc" / "sibE" / "sibE.png", 31, facing_east=True)
            sib_w = creature_png(td / "probe" / "sibW_src.png", 32, facing_east=False)
            dm = ci._thumb_dist(ci._mirror_thumb(ci._thumb(sib_w)), ci._thumb(sib_e))
            check("precondition: the independent sibling west is inside the bar when mirrored",
                  dm <= ci.FOREIGN_NEAR, f"{dm:.2f}")

            def own_west(prompt, images, workdir, timeout, verbose, model=None, hm=None,
                         reasoning_effort=None, **_kw):
                own = home / ci.GENERATED_SUBDIR / "sib" / "exec-sib.png"
                own.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sib_w, own)
                shutil.copy2(own, Path(workdir) / "sibW.png")     # placed as rendered
                return 0, "", False
            ci.run_codex = own_west
            outS = td / "_artsrc" / "sibW" / "sibW.png"
            rc = ci.do_image(args_for(outS))
            check("an independently drawn sibling west beside a peer's east is kept",
                  rc == 0 and ci.png_info(outS)["width"] == 128 and not outS.with_name(
                      outS.stem + ".foreign.png").exists(), f"rc={rc}")

            # The how-string names the transform.
            hit = ci.foreign_source(mirrored_copy(square, td / "probe" / "m3.png", (64, 64)), home,
                                    ci.snapshot_generated(home))
            check("the verdict names the mirror", hit is not None and "mirrored" in hit[1], str(hit))

            # Direct pins (blind check at b4db048e): do_image above may keep the sibling west by another
            # path (its own render harvested), so ask the guard itself. Our own exec-sib.png is left out of
            # the pre-run set, as do_image's own snapshot would; the peer sibE east stays a candidate.
            own_sib = home / ci.GENERATED_SUBDIR / "sib" / "exec-sib.png"
            hit = ci.foreign_source(outS, home, own_sib.parent.name, (), outS)
            check("the guard itself keeps an independently drawn sibling west beside a peer's east "
                  "(detail refuses the mirrored coarse match)", hit is None, str(hit))

            # A west mirrored from this call's own east reference, when a PRIOR mirror of that reference
            # already sits in the cache: the prior mirror is near our output unmirrored, and only the
            # mirrored input thumbnail recognises it as an edit of our own reference.
            mirrored_copy(square, cache / "prior_west.png")
            outR2 = mirrored_copy(square, td / "probe" / "west_again.png", (64, 64))
            hit = ci.foreign_source(outR2, home, ci.snapshot_generated(home), (str(square),))
            check("a west from its own east reference is kept beside a prior mirror of that reference",
                  hit is None, str(hit))
            hit = ci.foreign_source(outR2, home, ci.snapshot_generated(home))
            check("precondition: without the reference that prior mirror is caught", hit is not None,
                  str(hit))
    finally:
        ci.run_codex, ci.base_codex_home = real_run_codex, real_base
        ci.HARVEST_GRACE_S = real_grace


class Cases(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not importable: the picture comparison is off, the byte check remains")
        FAILURES.clear()
        self.thumbs = tempfile.mkdtemp()
        os.environ["GPT_DOOR_THUMB_DIR"] = self.thumbs
        self.addCleanup(os.environ.pop, "GPT_DOOR_THUMB_DIR", None)

    def test_resized_foreign_copy(self):
        case_test_resized_foreign_copy()
        self.assertEqual(FAILURES, [])

    def test_flat_coarse_match_stays_foreign(self):
        case_test_flat_coarse_match_stays_foreign()
        self.assertEqual(FAILURES, [])

    def test_lookalike_texture_not_foreign(self):
        case_test_lookalike_texture_not_foreign()
        self.assertEqual(FAILURES, [])

    def test_mirrored_and_cropped_foreign_copy(self):
        case_test_mirrored_and_cropped_foreign_copy()
        self.assertEqual(FAILURES, [])


if __name__ == "__main__":
    unittest.main()
