"""Tests for the V4 foundation modules.  Run from the project root:  python -m unittest tests.test_v4_foundation -v
(the CutList tests need nothing; the cut and frame-rate tests need FFmpeg)."""
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import clip_cut, fps_convert
from core.cutlist import MIN_FRAMES, CutList
from core.ffjob import ExportCancelled, ExportError
from core.video_info import probe

NEVER = threading.Event()


class TestCutList(unittest.TestCase):
    def test_split_and_snap(self):
        c = CutList(10.0, 30)
        self.assertEqual(c.total, 300)
        right = c.split(5.016)                                    # 5.016 s -> nearest frame boundary = frame 150 (5.000 s)
        self.assertEqual((right.start, right.end), (150, 300))
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 150), (150, 300)])
        self.assertEqual(len({s.id for s in c.segments}), 2)
        self.assertTrue(all(s.kept for s in c.segments))

    def test_split_refused_near_edges_and_ends(self):
        c = CutList(10.0, 30)
        for t in (0.0, 0.02, 9.98, 10.0, 12.0):
            self.assertIsNone(c.split(t), t)
        c.split(5.0)
        self.assertIsNone(c.split(5.03))                           # would leave a 1-frame piece
        self.assertEqual(len(c.segments), 2)

    def test_ntsc_frame_rate_and_exact_tail(self):
        c = CutList(10.0, "30000/1001") if False else CutList(10.0, __import__("fractions").Fraction(30000, 1001))
        self.assertEqual(c.total, 299)
        self.assertAlmostEqual(c.time_of(150), 5.005, places=6)
        c.split(5.0)
        self.assertEqual(c.time_range(c.segments[-1])[1], 10.0)    # the last piece keeps the true end of the file

    def test_cut_out_isolates_a_range(self):
        c = CutList(10.0, 30)
        mid = c.cut_out(2.0, 4.0)
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 60), (60, 120), (120, 300)])
        self.assertEqual((mid.start, mid.end), (60, 120))
        c.discard(mid.id)
        self.assertEqual([(s.start, s.end) for s in c.kept()], [(0, 60), (120, 300)])
        c2 = CutList(10.0, 30)
        self.assertEqual(len(c2.cut_out(0.0, 4.0) and c2.segments), 2)        # range touching the start -> two pieces
        c2.split(6.0)
        self.assertIsNone(c2.cut_out(3.0, 7.0))                                # spans two segments: refused
        self.assertIsNone(CutList(10.0, 30).cut_out(2.0, 2.03))                # too short
        self.assertIsNone(CutList(10.0, 30).cut_out(0.03, 4.0))                # would leave a 1-frame sliver

    def test_discard_restore_join(self):
        c = CutList(10.0, 30); right = c.split(5.0); left = c.segments[0]
        self.assertTrue(c.discard(right.id)); self.assertFalse(c.discard(right.id))
        self.assertFalse(c.join_with_next(left.id))                            # one kept, one discarded: not allowed
        c.restore(right.id)
        self.assertTrue(c.join_with_next(left.id))
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 300)])

    def test_undo_redo(self):
        c = CutList(10.0, 30)
        c.split(3.0); r = c.split(6.0); c.discard(r.id)
        self.assertEqual(len(c.kept()), 2)
        self.assertTrue(c.undo()); self.assertEqual(len(c.kept()), 3)
        self.assertTrue(c.undo()); self.assertTrue(c.undo()); self.assertFalse(c.undo())
        self.assertEqual(len(c.segments), 1)
        self.assertTrue(c.redo()); self.assertEqual(len(c.segments), 2)
        c.split(8.0)                                                           # a new edit clears redo
        self.assertFalse(c.redo())

    def test_fuzz_invariants(self):
        rng = random.Random(7)
        for fps in (24, 29.97, 30, 59.94):
            c = CutList(rng.choice([5.0, 12.34, 60.0]), fps)
            for _ in range(600):
                op = rng.choice(["split", "cut", "discard", "restore", "join", "undo", "redo"])
                t = rng.uniform(-1, c.duration + 1)
                seg = rng.choice(c.segments)
                if op == "split": c.split(t)
                elif op == "cut": c.cut_out(t, t + rng.uniform(0, 3))
                elif op == "discard": c.discard(seg.id)
                elif op == "restore": c.restore(seg.id)
                elif op == "join": c.join_with_next(seg.id)
                elif op == "undo": c.undo()
                else: c.redo()
                segs = c.segments
                self.assertEqual(segs[0].start, 0); self.assertEqual(segs[-1].end, c.total)
                for a, b in zip(segs, segs[1:]): self.assertEqual(a.end, b.start)         # contiguous, no gaps/overlaps
                self.assertTrue(all(s.frames >= MIN_FRAMES for s in segs))
                self.assertEqual(len({s.id for s in segs}), len(segs))


def make_clip(path, fps=30, dur=10, audio=True, size="640x360"):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={dur}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={dur}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "250", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-color_range", "tv"] + (["-c:a", "aac", "-shortest"] if audio else []) + [path]
    subprocess.run(cmd, check=True)
    return probe(path)


def stream_info(path):
    d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                                   "stream=codec_type,nb_read_frames,duration,avg_frame_rate,color_space",
                                   "-of", "json", path], capture_output=True, text=True).stdout)
    return {s["codec_type"]: s for s in d["streams"]}


def gray(path, t):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf",
                          "scale=64:36,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    return list(raw)


def mad(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class TestClipCut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="transition_v4_")
        cls.src = make_clip(os.path.join(cls.d, "src.mp4"))
        cls.size = os.path.getsize(cls.src.path)

    def cuts(self):
        c = CutList(self.src.duration, self.src.fps)
        mid = c.cut_out(2.5, 6.0)
        return c, mid

    def test_precise_parts_are_frame_exact_and_in_sync(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1.mp4", "src_part2.mp4", "src_part3.mp4"])
        for f, want in zip(files, (75, 105, 120)):
            s = stream_info(f)
            self.assertEqual(int(s["video"]["nb_read_frames"]), want, f)
            self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.03)
        self.assertLess(mad(gray(files[2], 0.0), gray(self.src.path, 6.0)), 1.0)        # part 3 starts exactly at 6.0 s
        self.assertEqual(stream_info(files[1])["video"]["color_space"], "bt709")        # colour tags are carried over

    def test_discarded_parts_are_not_saved_and_numbers_are_stable(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts(); c.discard(mid.id)
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1.mp4", "src_part3.mp4"])
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)    # again: never overwrite
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1_v2.mp4", "src_part3_v2.mp4"])

    def test_original_is_never_modified(self):
        out = tempfile.mkdtemp(dir=self.d); c, _ = self.cuts()
        clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual(os.path.getsize(self.src.path), self.size)

    def test_save_selected_parts_only_and_progress(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts(); seen = []
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, seen.append, NEVER, segment_ids=[mid.id])
        self.assertEqual([os.path.basename(f) for f in files], ["src_part2.mp4"])
        self.assertTrue(seen and seen[-1] == 1.0 and seen == sorted(seen))

    def test_fast_copy_starts_on_a_keyframe_and_says_so(self):
        kfs = clip_cut.keyframes(self.src.path)
        self.assertEqual(kfs[0], 0.0); self.assertAlmostEqual(kfs[1], 8.333, places=2)       # long-GOP source
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        plan = clip_cut.fast_plan(self.src, c, [mid.id], kfs)[0]
        self.assertEqual((plan.requested_start, plan.actual_start), (2.5, 0.0))
        self.assertAlmostEqual(plan.shift, 2.5)                                                 # the UI can warn about this
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.FAST, lambda f: None, NEVER, segment_ids=[mid.id])
        s = stream_info(files[0])
        self.assertAlmostEqual(float(s["video"]["duration"]), 6.0, delta=0.25)                  # what the plan predicted
        self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.2)
        self.assertLess(mad(gray(files[0], 0.0), gray(self.src.path, 0.0)), 1.0)               # it really starts at the keyframe
        c2 = CutList(self.src.duration, self.src.fps); last = c2.split(9.0)
        p2 = clip_cut.fast_plan(self.src, c2, [last.id], kfs)[0]
        self.assertAlmostEqual(p2.actual_start, 8.333, places=2)
        self.assertEqual(clip_cut.snap_to_keyframe(8.333, kfs), kfs[1])                         # exactly on a keyframe: no shift

    def test_clip_without_audio(self):
        silent = make_clip(os.path.join(self.d, "silent.mp4"), audio=False, dur=4)
        out = tempfile.mkdtemp(dir=self.d); c = CutList(silent.duration, silent.fps); c.split(2.0)
        files = clip_cut.cut_segments(silent, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual(len(files), 2); self.assertNotIn("audio", stream_info(files[0]))

    def test_errors_and_cancel(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        for s in c.segments: c.discard(s.id)
        with self.assertRaises(ExportError): clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        c, _ = self.cuts(); ev = threading.Event(); ev.set()
        with self.assertRaises(ExportCancelled): clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, ev)
        self.assertEqual(os.listdir(out), [])                                              # no partial files left behind
        with self.assertRaises(ExportError):
            clip_cut.cut_segments(self.src, c, os.path.join(out, "missing_folder"), clip_cut.PRECISE, lambda f: None, NEVER)


class TestFpsConvert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="transition_v4fps_")
        cls.s60 = make_clip(os.path.join(cls.d, "s60.mp4"), fps=60, dur=3, size="640x360")
        cls.s24 = make_clip(os.path.join(cls.d, "s24.mp4"), fps=24, dur=3, size="640x360")

    def run_conv(self, info, target, method, name):
        out = os.path.join(self.d, name); seen = []
        fps_convert.convert(info, out, fps_convert.parse_fps(target), method, seen.append, NEVER, ("veryfast", 22, "128k"))
        self.assertEqual(seen[-1], 1.0)
        return stream_info(out)

    def test_down_conversion_keeps_duration(self):
        s = self.run_conv(self.s60, "30", fps_convert.STANDARD, "d30.mp4")
        self.assertEqual((int(s["video"]["nb_read_frames"]), s["video"]["avg_frame_rate"]), (90, "30/1"))
        self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.02)
        self.assertAlmostEqual(float(s["audio"]["duration"]), 3.0, delta=0.05)

    def test_up_conversion_standard_and_blend(self):
        for method in (fps_convert.STANDARD, fps_convert.BLEND):
            s = self.run_conv(self.s24, "60", method, f"u60_{method}.mp4")
            self.assertEqual((int(s["video"]["nb_read_frames"]), s["video"]["avg_frame_rate"]), (180, "60/1"), method)
            self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.02, msg=method)

    def test_broadcast_rates_are_exact(self):
        for typed, rate in (("29.97", "30000/1001"), ("23.976", "24000/1001"), ("59.94", "60000/1001")):
            s = self.run_conv(self.s24 if typed != "59.94" else self.s60, typed, fps_convert.STANDARD, f"n{typed}.mp4")
            self.assertEqual(s["video"]["avg_frame_rate"], rate)
            self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.05)

    def test_motion_interpolation_keeps_exact_duration(self):
        short = make_clip(os.path.join(self.d, "m.mp4"), fps=24, dur=1, size="320x180")
        s = self.run_conv(short, "60", fps_convert.MOTION, "motion.mp4")
        self.assertEqual(s["video"]["avg_frame_rate"], "60/1")
        self.assertEqual(int(s["video"]["nb_read_frames"]), 60)                              # exactly 1 s at 60 fps (was 56)
        self.assertAlmostEqual(float(s["video"]["duration"]), 1.0, delta=0.02)
        self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.03)

    def test_motion_only_applies_when_raising_the_rate(self):
        vf, note = fps_convert.build_filter(60.0, "30", fps_convert.MOTION, 3.0)
        self.assertEqual(vf, "fps=30"); self.assertIn("Standard was used", note)
        vf, note = fps_convert.build_filter(24.0, "60", fps_convert.MOTION, 3.0)
        self.assertIn("minterpolate", vf); self.assertIsNone(note)

    def test_parse_and_messages(self):
        self.assertEqual(fps_convert.parse_fps(" 29.97 fps "), "30000/1001")
        self.assertEqual(fps_convert.parse_fps("24"), "24"); self.assertEqual(fps_convert.parse_fps("30000/1001"), "30000/1001")
        self.assertEqual(fps_convert.parse_fps("12.5"), "25/2")
        for bad in ("abc", "0", "500", "", "-5"):
            with self.assertRaises(ValueError): fps_convert.parse_fps(bad)
        self.assertIn("already", fps_convert.describe_change(30.0, "30"))
        self.assertIn("drops frames", fps_convert.describe_change(60.0, "30"))
        self.assertIn("cannot add real detail", fps_convert.describe_change(24.0, "60"))
        self.assertGreater(fps_convert.slowness(fps_convert.MOTION, 1920, 1080), 40)
        self.assertEqual(fps_convert.slowness(fps_convert.STANDARD, 1920, 1080), 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
