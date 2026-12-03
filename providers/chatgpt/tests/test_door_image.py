"""door_image and image_guard (design/specs/2026-11-23-one-codex-door). A fake codex plants every fault."""
import concurrent.futures as cf
import os
import pathlib
import subprocess
import sys
import time
import unittest
from unittest import mock

import door_fake
from door_fake import FakeBase

import door_image as I
import gpt_door as D
import image_guard as G


class Image(FakeBase):
    def setUp(self):
        super().setUp()
        self.out = self.t / "o" / "out.png"

    def draw(self, mode, env=None, **kw):
        with self.mode(mode, **(env or {})):
            kw.setdefault("auth_retry_wait", 0)
            return I.image("a red bead", kw.pop("out", self.out), **kw)

    def foreign(self):
        with self.mode("place", FAKE_THREAD="thread-old-session"):
            I.image("old", self.t / "o" / "old.png")
        return G.own_renders(self.home, "thread-old-session")[-1]

    def test_generate(self):
        r = self.draw("place")
        self.assertEqual((r.outcome, r.exit_code, r.kind, r.source), ("ANSWERED", 0, "answered", "placed"))
        self.assertEqual((r.info["width"], r.info["has_alpha_channel"]), (24, True))
        self.assertTrue(self.out.is_file())
        said = (self.t / "prompt1").read_text()
        self.assertIn("Use $imagegen to a red bead", said)
        self.assertIn("into the current working directory as out.png", said)
        a = self.argv()
        self.assertEqual(a[a.index("-m") + 1], "gpt-5.6-sol")
        self.assertIn('model_reasoning_effort="low"', a)
        self.assertEqual(list((self.t / "scratch").iterdir()), [])          # an answered call leaves no job folder

    def test_edit_passes_inputs_in_order_and_ends_the_list(self):
        for n in ("b.png", "a.png"):
            (self.t / n).write_bytes(b"x")
        r = self.draw("place", inputs=[self.t / "b.png", self.t / "a.png"])
        self.assertTrue(r.answered)
        a = self.argv()
        self.assertEqual([a[i + 1] for i, x in enumerate(a) if x == "-i"], [str(self.t / "b.png"), str(self.t / "a.png")])
        self.assertEqual(a[-2:], ["--", "-"])

    def test_harvest_when_the_agent_places_nothing(self):
        r = self.draw("harvest")
        self.assertEqual((r.outcome, r.source), ("ANSWERED", "harvested"))

    def test_late_image_is_harvested(self):
        with mock.patch.object(I, "HARVEST_GRACE_S", 1):
            r = self.draw("late", timeout=2)
        self.assertEqual((r.outcome, r.rc, r.source), ("ANSWERED", 124, "harvested"))

    def test_hung_call_is_deadline_and_leaves_no_process(self):
        with mock.patch.object(I, "HARVEST_GRACE_S", 0):
            r = self.draw("sleep", timeout=2)
        self.assertEqual((r.outcome, r.exit_code, r.kind), ("DEADLINE", 23, "no_answer_in_time"))
        self.assertFalse(self.out.exists())
        time.sleep(0.3)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.t / "pid").read_text()), 0)

    def test_image_is_ours_by_thread(self):
        """Eight calls at once in one home: every caller gets its own picture and no other's."""
        outs = [self.t / "p" / ("j%d" % i) / "out.png" for i in range(8)]
        code = ("import sys;sys.path.insert(0,%r);import door_image as I;r=I.image('x',sys.argv[1]);"
                "print(r.outcome,r.source,r.thread_id)" % str(pathlib.Path(I.__file__).parent))
        with self.mode("pause", GPT_DOOR_IMAGE_SLOTS="8"), cf.ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda o: subprocess.run([sys.executable, "-c", code, str(o)], capture_output=True,
                                                       text=True).stdout.split(), outs))
        self.assertEqual({r[0] for r in res}, {"ANSWERED"}, res)
        self.assertEqual(len({o.read_bytes() for o in outs}), 8)
        for o, r in zip(outs, res):
            self.assertEqual(o.read_bytes(), G.own_renders(self.home, r[2])[-1].read_bytes())

    def test_a_siblings_new_render_is_not_ours(self):
        r = self.draw("sibling")
        self.assertEqual((r.outcome, r.kind), ("NO_IMAGE", "failed"))
        self.assertFalse(self.out.exists())

    def test_foreign_copy_is_set_aside_and_our_own_is_used(self):
        f = self.foreign()
        r = self.draw("foreign", env={"FAKE_FOREIGN": str(f)})
        self.assertEqual((r.outcome, r.source, r.foreign), ("ANSWERED", "harvested", str(f)))
        self.assertNotEqual(self.out.read_bytes(), f.read_bytes())

    def test_foreign_only_is_never_returned(self):
        f = self.foreign()
        r = self.draw("foreign_only", env={"FAKE_FOREIGN": str(f)})
        self.assertEqual((r.outcome, r.exit_code, r.kind), ("FOREIGN_IMAGE", 26, "failed"))
        self.assertFalse(self.out.exists())

    def test_empty_is_not_an_answer(self):
        for mode, name in (("empty_file", "BAD_IMAGE"), ("not_picture", "BAD_IMAGE"), ("no_image", "NO_IMAGE"),
                           ("empty", "NO_IMAGE"), ("no_thread_no_file", "NO_IMAGE")):
            r = self.draw(mode)
            self.assertEqual((mode, r.outcome, r.kind), (mode, name, "failed"))
            self.assertNotEqual(r.exit_code, 0)
            self.assertFalse(self.out.exists(), mode)

    def test_short_refusal_is_not_an_answer(self):
        r = self.draw("refusal")
        self.assertEqual((r.outcome, r.kind), ("MODEL_REFUSED", "failed"))
        self.assertIn("cannot read", r.detail)

    def test_failure_writes_no_output(self):
        self.out.parent.mkdir()
        self.out.write_bytes(b"the old picture")
        with mock.patch.object(I, "HARVEST_GRACE_S", 0):
            for mode in ("no_image", "empty_file", "auth", "allowance", "sleep", "sibling"):
                r = self.draw(mode, force=True, timeout=2)
                self.assertFalse(r.answered, mode)
                self.assertEqual(self.out.read_bytes(), b"the old picture", mode)
        self.assertEqual([p.name for p in self.out.parent.iterdir()], ["out.png"])
        self.assertTrue(self.draw("place", force=True).answered)
        self.assertNotEqual(self.out.read_bytes(), b"the old picture")

    def test_dead_signin_is_auth(self):
        r = self.draw("auth")
        self.assertEqual((r.outcome, r.exit_code, r.retried, self.n("calls")), ("AUTH", 20, True, 2))
        self.assertIn("gpt_door.py renew", r.detail)
        self.assertTrue(self.draw("auth_once", out=self.t / "z.png").outcome in ("AUTH", "NO_IMAGE"))
        (self.home / "auth.json").unlink()
        before = self.n("calls")
        r = self.draw("place", out=self.t / "y.png")
        self.assertEqual((r.outcome, r.kind, self.n("calls")), ("AUTH", "could_not_start", before))

    def test_allowance(self):
        r = self.draw("allowance")
        self.assertEqual((r.outcome, r.exit_code, r.kind), ("ALLOWANCE", 21, "failed"))

    def test_full_queue_could_not_start(self):
        with mock.patch.dict(os.environ, {"GPT_DOOR_IMAGE_SLOTS": "1"}):
            with I.slot(0) as s:
                self.assertEqual(s, 0)
                r = self.draw("place", slot_wait=1.2)
                self.assertEqual((r.outcome, r.exit_code, r.kind, self.n("calls")),
                                 ("QUEUE_FULL", 24, "could_not_start", 0))
            self.assertTrue(self.draw("place").answered)                     # the slot is free again

    def test_bad_slot_setting_fails_by_name(self):
        r = self.draw("place", env={"GPT_DOOR_IMAGE_SLOTS": "none"})
        self.assertEqual(r.kind, "could_not_start")
        self.assertIn("GPT_DOOR_IMAGE_SLOTS", r.detail)

    def test_bad_input_could_not_start(self):
        self.out.parent.mkdir()
        self.out.write_bytes(b"x")
        for kw in (dict(), dict(out=self.t / "n.png", inputs=[self.t / "no.png"]),
                   dict(out=self.t / "n.png", schema=self.t / "no.json")):
            r = self.draw("place", **kw)
            self.assertEqual((r.outcome, r.exit_code, r.kind), ("BAD_INPUT", 2, "could_not_start"))
        r = I.image("  ", self.t / "n.png")
        self.assertEqual(r.outcome, "BAD_INPUT")
        self.assertEqual(self.n("calls"), 0)

    def test_every_call_is_one_log_record(self):
        self.draw("place")
        self.draw("no_image", out=self.t / "n.png")
        self.assertEqual([(r["need"], r["kind"], r["outcome"]) for r in self.log()],
                         [("image", "answered", "ANSWERED"), ("image", "failed", "NO_IMAGE")])

    def test_last_message_is_handed_back(self):
        r = self.draw("place", message_out=self.t / "m.json")
        self.assertEqual((r.message, (self.t / "m.json").read_text()), ("saved", "saved"))

    def test_job_folder_writes_item_txt_from_job_name_env_or_out_fallback(self):
        r = self.draw("place", keep=True, job_name="Art: Heemin, front and back (128 px)")
        self.assertEqual((pathlib.Path(r.job) / "item.txt").read_text(encoding="utf-8").strip(),
                         "Art: Heemin, front and back (128 px)")
        r2 = self.draw("place", out=self.t / "o" / "smelter.png", keep=True,
                       env={"RM_ART_JOB_NAME": "Art: smelter, pristine (4 facings)"})
        self.assertEqual((pathlib.Path(r2.job) / "item.txt").read_text(encoding="utf-8").strip(),
                         "Art: smelter, pristine (4 facings)")
        r3 = self.draw("place", out=self.t / "o" / "RM_Heemin_north.png", keep=True)
        self.assertEqual((pathlib.Path(r3.job) / "item.txt").read_text(encoding="utf-8").strip(),
                         "Art: Heemin (north)")
        r4 = self.draw("place", out=self.t / "o" / "64afff17e55d4fd39426d52b7bc914ae.png", keep=True)
        item4 = (pathlib.Path(r4.job) / "item.txt").read_text(encoding="utf-8").strip()
        self.assertTrue(item4.startswith("Art: unknown thing ("), item4)
        self.assertNotIn("$imagegen", item4)

    def test_cli(self):
        with self.mode("place"):
            p = subprocess.run([sys.executable, str(pathlib.Path(D.__file__)), "image", "bead", "--out", str(self.out)],
                               capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("OK "))
        self.assertIn("VERDICT=ANSWERED exit=0", p.stderr)
        with self.mode("no_image"):
            p = subprocess.run([sys.executable, str(pathlib.Path(D.__file__)), "image", "bead", "--out",
                                str(self.t / "q.png")], capture_output=True, text=True)
        self.assertEqual(p.returncode, 25)


class Guard(FakeBase):
    """The picture comparison, carried over with its measured bars (selftest_codex_image.py holds the older cases)."""

    def setUp(self):
        super().setUp()
        try:
            from PIL import Image as P
        except ImportError:
            self.skipTest("Pillow is not importable: the picture comparison is off, the byte check remains")
        import random
        r = random.Random(3)
        self.im = P.new("RGBA", (96, 64))
        self.im.putdata([(r.randrange(256), r.randrange(256), r.randrange(256), 255) for _ in range(96 * 64)])
        self.im = self.im.resize((384, 256), P.NEAREST)
        d = self.home / "generated_images" / "thread-old-session"
        d.mkdir(parents=True)
        self.src = d / "ig.png"
        self.im.save(self.src)
        self.P = P

    def check(self, im, thread="thread-mine-0001", inputs=()):
        p = self.t / "x.png"
        im.save(p)
        return G.foreign_source(p, self.home, thread, inputs)

    def test_resized_mirrored_and_cropped_copies_are_found(self):
        P = self.P
        self.assertIsNotNone(self.check(self.im))
        self.assertIsNotNone(self.check(self.im.resize((192, 128), P.BOX)))
        self.assertIsNotNone(self.check(self.im.transpose(P.FLIP_LEFT_RIGHT)))
        self.assertIsNotNone(self.check(self.im.crop((64, 0, 320, 256))))

    def test_our_own_thread_and_a_different_picture_are_not_foreign(self):
        self.assertIsNone(self.check(self.im, thread="thread-old-session"))
        other = self.P.linear_gradient("L").convert("RGBA").resize((384, 256))
        self.assertIsNone(self.check(other))

    def test_an_edit_of_our_own_input_is_not_foreign(self):
        ref = self.t / "ref.png"
        self.im.save(ref)
        edited = self.im.copy()
        edited.putpixel((5, 5), (1, 2, 3, 255))
        self.assertIsNone(self.check(edited, inputs=[ref]))

    def test_extra_roots_are_searched(self):
        other = self.t / "home2"
        (other / "generated_images" / "t-zzzzzzzz").mkdir(parents=True)
        self.src.rename(other / "generated_images" / "t-zzzzzzzz" / "ig.png")
        p = self.t / "x.png"
        self.im.save(p)
        self.assertIsNone(G.foreign_source(p, self.home, "thread-mine-0001"))
        self.assertIsNotNone(G.foreign_source(p, self.home, "thread-mine-0001", extra_roots=[other]))

    def test_a_thread_id_cannot_leave_the_home(self):
        self.assertIsNone(G.own_dir(self.home, "../../../../etc"))
        self.assertEqual(G.own_renders(self.home, ""), [])


if __name__ == "__main__":
    unittest.main()
