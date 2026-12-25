"""Tests for the V5 foundation modules.  Run:  python -m unittest tests.test_v5_foundation -v   (needs FFmpeg)"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import colormatch as cm
from core.grade import Grade, GradeError, apply_pixel, filter_chain, parse_cube, sample_cube, write_cube

TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
D = tempfile.mkdtemp(prefix="transition v5 ")          # a space in the path on purpose
PATCHES = [(180, 40, 40), (40, 160, 60), (50, 70, 190), (128, 128, 128), (220, 190, 150)]


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def source(name, lavfi):
    p = os.path.join(D, name)
    ff("-f", "lavfi", "-i", lavfi, "-vf", "colorspace=all=bt709:iall=bt709:format=yuv420p:range=tv",
       *TAGS, "-c:v", "libx264", "-qp", "0", p)
    return p


def graded(src, g, name):
    cube = write_cube(g, os.path.join(D, name + ".cube"))
    out = os.path.join(D, name + ".mp4")
    ff("-i", src, "-vf", filter_chain(cube), *TAGS, "-c:v", "libx264", "-qp", "0", out)
    return out


def pixel(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-frames:v", "1", "-vf",
                          "crop=16:16,scale=1:1:flags=area:in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return tuple(raw[:3])


def patch(i):
    r, g, b = PATCHES[i]
    return source(f"p{i}.mp4", f"color=c=0x{r:02X}{g:02X}{b:02X}:s=64x64:d=1:r=1,format=rgb24")


class TestGradeMaths(unittest.TestCase):
    def test_neutral_is_identity(self):
        g = Grade()
        self.assertTrue(g.is_identity)
        for c in ((0, 0, 0), (1, 1, 1), (.2, .5, .8)):
            for a, b in zip(apply_pixel(g, c), c):
                self.assertAlmostEqual(a, b, places=6)

    def test_controls_move_the_right_way(self):
        mid = (0.4, 0.4, 0.4)
        for kw in ({"exposure": 1}, {"gain": 1.2}, {"lift": 0.1}, {"gamma": 1.5}):
            self.assertGreater(apply_pixel(Grade(**kw), mid)[0], 0.4, kw)
        r, _, b = apply_pixel(Grade(temperature=0.5), mid)
        self.assertGreater(r, b)
        grey = apply_pixel(Grade(saturation=0), (0.9, 0.2, 0.1))
        self.assertAlmostEqual(grey[0], grey[2], places=6)

    def test_out_of_range_is_refused(self):
        with self.assertRaises(GradeError):
            Grade(exposure=5).validate()

    def test_cube_round_trip_and_bad_files(self):
        g = Grade(contrast=1.2, temperature=0.3)
        size, table = parse_cube(write_cube(g, os.path.join(D, "rt.cube")))
        for a, b in zip(sample_cube(size, table, (.3, .5, .7)), apply_pixel(g, (.3, .5, .7))):
            self.assertAlmostEqual(a, b, delta=0.004)
        for text in ("LUT_1D_SIZE 4\n", "LUT_3D_SIZE 2\n0 0 0\n", "hello world x\n", "LUT_3D_SIZE 2\nDOMAIN_MAX 2 2 2\n"):
            p = os.path.join(D, "bad.cube")
            with open(p, "w") as f:
                f.write(text)
            with self.assertRaises(GradeError, msg=text):
                parse_cube(p)


class TestRender(unittest.TestCase):
    def test_identity_lut_leaves_colours_alone(self):
        for i in range(len(PATCHES)):
            src = patch(i)
            out = graded(src, Grade(), f"id{i}")
            for a, b in zip(pixel(src), pixel(out)):
                self.assertLessEqual(abs(a - b), 2, PATCHES[i])

    def test_render_matches_the_maths(self):
        g = Grade(exposure=0.4, contrast=1.15, saturation=1.3, temperature=0.4, gamma=1.1)
        for i in range(len(PATCHES)):
            src = patch(i)
            want = [255 * v for v in apply_pixel(g, tuple(v / 255 for v in pixel(src)))]
            for a, b in zip(pixel(graded(src, g, f"g{i}")), want):
                self.assertLessEqual(abs(a - b), 4, PATCHES[i])

    def test_imported_lut_and_strength(self):
        inv = os.path.join(D, "invert.cube")
        with open(inv, "w") as f:
            f.write("LUT_3D_SIZE 2\n" + "".join(f"{1-r} {1-g} {1-b}\n" for b in (0, 1) for g in (0, 1) for r in (0, 1)))
        src = patch(0)
        full = pixel(graded(src, Grade(lut_path=inv), "inv"))
        for a, b in zip(full, pixel(src)):
            self.assertLessEqual(abs(a - (255 - b)), 4)
        self.assertTrue(Grade(lut_path=inv, lut_strength=0).is_identity)

    def test_matching_recovers_a_colour_cast(self):
        ref = source("ref.mp4", "testsrc2=s=320x180:d=2:r=10,format=rgb24")
        cast = graded(ref, Grade(exposure=-0.5, temperature=0.5, contrast=0.85), "cast")
        rs, ts = cm.measure(ref, 0, 2), cm.measure(cast, 0, 2)
        fixed = graded(cast, Grade(match=cm.correction(ts, rs)), "fixed")
        before, after = cm.distance(ts, rs), cm.distance(cm.measure(fixed, 0, 2), rs)
        print(f"\n    match distance before {before:.1f} -> after {after:.1f} levels")
        self.assertLess(after, before * 0.4)

    def test_strength_zero_and_flat_clips_are_safe(self):
        a, b = cm.Stats((.5, .5, .5), (0, 0, 0)), cm.Stats((.3, .3, .3), (.2, .2, .2))
        self.assertEqual(cm.correction(a, b, 0), ((1, 0), (1, 0), (1, 0)))
        self.assertTrue(all(g == 1 for g, _ in cm.correction(a, b)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
