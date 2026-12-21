"""V1 behaviours that must keep working in V2 (ported from the V1 suite).  Run:  python tests/test_regression_v1.py"""
import os
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
import v2_media as m
from core.timeline import BoundarySpec as Bd, ClipSpec
from core.transition_engine import Project
from core.video_exporter import export
from core.video_info import probe

OUT = tempfile.mkdtemp(prefix="transition_v1reg_")


def make(name, color, size, fps, d, matrix_tags, audio):
    path = os.path.join(OUT, name)
    hd = matrix_tags == "hd"
    vf = ("colorspace=all=bt709:iall=bt709:format=yuv420p:range=tv" if hd
          else "scale=out_color_matrix=bt601:out_range=tv,format=yuv420p")
    tags = (["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"] if hd else
            ["-colorspace", "smpte170m", "-color_primaries", "smpte170m", "-color_trc", "smpte170m", "-color_range", "tv"])
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}:r={fps}:d={d},format=rgb24"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:r=44100:d={d}"]
    cmd += ["-vf", vf] + tags + ["-c:v", "libx264"] + (["-c:a", "aac", "-shortest"] if audio else []) + [path]
    subprocess.run(cmd, check=True); return probe(path)


def centre(path, t):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf",
                          "crop=iw/4:ih/4,scale=4:4", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return tuple(sum(raw[i::3]) / 16 for i in range(3))


class V1Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.red = make("red.mp4", "0xFF0000", "1280x720", 30, 6, "hd", True)       # HD, BT.709
        cls.blue = make("blue.mp4", "0x0000FF", "640x480", 25, 5, "sd", True)       # SD, BT.601 (the bug-prone case)
        cls.green = make("green.mp4", "0x008000", "1920x1080", 24, 4, "hd", False)  # no audio

    def render(self, clips, bounds, name):
        p = os.path.join(OUT, name)
        export(Project(clips, bounds), p, lambda x: None, threading.Event()); return p

    def test_cross_dissolve_length_size_and_audio(self):
        p = self.render([ClipSpec(self.red), ClipSpec(self.blue)], [Bd("cross_dissolve", 2.0)], "x.mp4")
        i = probe(p)
        self.assertAlmostEqual(i.duration, 9.0, delta=0.15)                       # 6 + 5 - 2
        self.assertEqual((i.width, i.height, round(i.fps)), (1280, 720, 30))
        self.assertTrue(i.has_audio)

    def test_sd_clip_keeps_its_colour_in_an_hd_output(self):
        """The V1 bug: BT.601 footage went off-colour in a BT.709 output (blue read ~190 instead of ~255)."""
        p = self.render([ClipSpec(self.red), ClipSpec(self.blue)], [Bd("hard_cut")], "c.mp4")
        r, g, b = centre(p, 8.0)
        self.assertGreater(b, 235); self.assertLess(r, 25)
        r, g, b = centre(p, 3.0)
        self.assertGreater(r, 235); self.assertLess(b, 25)

    def test_clip_without_audio_does_not_break_export(self):
        p = self.render([ClipSpec(self.red), ClipSpec(self.green), ClipSpec(self.blue)],
                        [Bd("dip_black", 1.0), Bd("wipe", 1.0, {"direction": "left"})], "n.mp4")
        i = probe(p)
        self.assertAlmostEqual(i.duration, 6 + 4 + 5 - 2, delta=0.2)
        self.assertTrue(i.has_audio)

    def test_hard_cut_total_length(self):
        p = self.render([ClipSpec(self.red), ClipSpec(self.blue)], [Bd("hard_cut")], "h.mp4")
        self.assertAlmostEqual(probe(p).duration, 11.0, delta=0.1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
