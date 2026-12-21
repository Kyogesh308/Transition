"""V2 render tests: real exports, measured on the *output*.  Run from the project root:

    python tests/test_v2_render.py            (or:  python -m unittest tests.test_v2_render -v)

Clip A / B encode their own timeline (see tests/v2_media.py), so every assertion below reads which source
second of which clip is on screen / audible at a given output time.
"""
import os
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
import v2_media as m
from core import effects as fx
from core.timeline import AudioMode as M, BoundarySpec as Bd, ClipSpec, SeqOptions
from core.transition_engine import Project
from core.video_exporter import ExportCancelled, ExportError, export, render_preview
from core.video_info import probe

MEDIA = m.ensure_media()
INFO = {k: probe(v) for k, v in MEDIA.items()}
OUT = tempfile.mkdtemp(prefix="transition_v2_")
_cache = {}
HI, HIW = "320x180", 320            # resolution used for sharpness / difference measurements
PRESENT, ABSENT = 3000, 800          # tone amplitude thresholds (a full-level tone measures ~16380)


def render(name, clips, bounds, seq=None):
    if name not in _cache:
        pr = Project(clips, bounds, seq or SeqOptions())
        path = os.path.join(OUT, name + ".mp4")
        export(pr, path, lambda p: None, threading.Event())
        _cache[name] = (path, pr.plan())
    return _cache[name]


def A(**kw): return ClipSpec(INFO["A.mp4"], **kw)
def Bc(**kw): return ClipSpec(INFO["B.mp4"], **kw)


def snd(path, t, clip):
    k, lv = m.audio_second(path, t, clip, win=0.1)
    return k if lv > PRESENT else (None if lv < ABSENT else "weak")


def region(path, t, crop):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf",
                          f"crop={crop},scale=2:2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    px = [raw[i:i + 3] for i in range(0, 12, 3)]
    r, g, b = (sum(p[c] for p in px) / 4 for c in range(3))
    return "A" if r > b + 40 else ("B" if b > r + 40 else "mix")


def luma(rgb): return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def decodes_cleanly(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    return r.returncode == 0 and not r.stderr.strip()


class TestJCut(unittest.TestCase):
    def check(self, off):
        path, pl = render(f"j{off}", [A(), Bc()], [Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=off, audio_fade=0.1)])
        c = 10.0
        self.assertAlmostEqual(m.duration(path, "v"), 20 - off, delta=0.05, msg="total video length")
        self.assertAlmostEqual(m.duration(path, "a"), 20 - off, delta=0.05, msg="total audio length")
        # 1. B's sound starts `off` seconds before B's picture; A's picture is still on screen
        t = c - off / 2
        self.assertEqual(m.picture_second(path, t)[0], "A", "A's picture still visible during the lead")
        self.assertIsNotNone(snd(path, t, "B") if snd(path, t, "B") != "weak" else 0, "B sound audible during lead")
        self.assertEqual(snd(path, t, "B"), 0, "B's sound plays from its very beginning (source second 0)")
        self.assertEqual(snd(path, c - off - 0.35, "B"), None, "B silent before the lead begins")
        # 2. A's picture runs to the cut; A's sound is still present just before it and gone just after
        self.assertEqual(snd(path, c - 0.3, "A"), 9, "A sound present up to the visual cut")
        self.assertEqual(snd(path, c + 0.3, "A"), None, "A sound ends at the visual cut by default")
        # 3. B's picture begins at source second `off`, and sound/picture are in sync thereafter
        t = c + 1.3
        pic = m.picture_second(path, t)
        self.assertEqual(pic, ("B", int(off + 1.3)), "B picture starts at source second == lead")
        self.assertEqual(snd(path, t, "B"), pic[1], "B sound in sync with picture after the cut")
        t2 = c + (8 - off) - 0.7                                  # near the end of the clip: no drift
        self.assertEqual(snd(path, t2, "B"), m.picture_second(path, t2)[1], "no sync drift at the end")

    def test_j_cut_0_5s(self): self.check(0.5)
    def test_j_cut_1s(self): self.check(1.0)
    def test_j_cut_2s(self): self.check(2.0)

    def test_j_cut_with_visual_dissolve_keeps_offsets_independent(self):
        path, pl = render("j_dis", [A(), Bc()], [Bd("cross_dissolve", 1.0, audio_mode=M.J_CUT, audio_offset=2.0, audio_fade=0.1)])
        self.assertAlmostEqual(m.duration(path, "v"), 17.0, delta=0.05)              # 10 + 8 - 1 overlap
        self.assertEqual(snd(path, 7.5, "B"), 0, "sound leads the start of B's picture (t=9) by 2 s")
        self.assertEqual(snd(path, 6.7, "B"), None)


class TestLCut(unittest.TestCase):
    def check(self, off):
        path, pl = render(f"l{off}", [A(), Bc()], [Bd("hard_cut", audio_mode=M.L_CUT, audio_offset=off, audio_fade=0.1)])
        c = 10.0 - off                                           # visual cut
        self.assertAlmostEqual(m.duration(path, "v"), 20 - off, delta=0.05)
        self.assertAlmostEqual(m.duration(path, "a"), 20 - off, delta=0.05)
        # A's picture ends at the visual cut, B's picture starts at its start; A's sound continues `off` s
        self.assertEqual(m.picture_second(path, c - 0.5), ("A", int(c - 0.5)))
        t = c + off * 0.45
        self.assertEqual(snd(path, t, "A"), int(t), "A's sound continues over B's picture")
        self.assertEqual(snd(path, t, "B"), None, "B's sound has not started yet")
        t_pic = c + 1.3
        self.assertEqual(m.picture_second(path, t_pic), ("B", 1), "B's picture plays from its start at the cut")
        # B's sound begins `off` after the cut, at the *matching* source position (not from 0)
        self.assertEqual(snd(path, c + off - 0.4, "B"), None, "B silent before the configured point")
        self.assertEqual(snd(path, c + off - 0.4, "A"), int(c + off - 0.4), "A still audible until then")
        t_b = c + off + 1.3
        self.assertEqual(snd(path, t_b, "B"), int(off + 1.3), "B sound from the right source position")
        self.assertEqual(snd(path, t_b, "B"), m.picture_second(path, t_b)[1], "synchronised thereafter")
        self.assertEqual(snd(path, c + off + 0.4, "A"), None, "A's sound has ended")

    def test_l_cut_0_5s(self): self.check(0.5)
    def test_l_cut_1s(self): self.check(1.0)
    def test_l_cut_2s(self): self.check(2.0)


class TestSoundBridgeAndSync(unittest.TestCase):
    def test_sound_bridge(self):
        path, pl = render("bridge", [A(), Bc()], [Bd("hard_cut", audio_mode=M.BRIDGE, audio_offset=1.5, audio_fade=0.1)])
        c = 8.5
        self.assertAlmostEqual(m.duration(path, "v"), 18.5, delta=0.05)
        t = c + 0.4
        self.assertEqual(snd(path, t, "A"), int(t), "A's sound carries across the cut")
        self.assertIn(snd(path, t, "B"), (0, "weak"), "B's own sound is present immediately (source second 0)")
        self.assertEqual(snd(path, c + 1.5 + 0.4, "A"), None, "A's sound has faded out after the bridge")
        self.assertEqual(snd(path, c + 2.3, "B"), 2, "B continues in sync")

    def test_synchronized_hard_cut_has_no_drift(self):
        path, pl = render("sync", [A(), Bc()], [Bd("hard_cut")])
        for t in (2.5, 7.5, 12.5, 17.5, 19.5):
            clip = "A" if t < 10 else "B"
            self.assertEqual(snd(path, t, clip), m.picture_second(path, t)[1], f"t={t}")
        self.assertAlmostEqual(m.duration(path, "a"), m.duration(path, "v"), delta=0.05)

    def test_crossfade_has_no_gap(self):
        path, pl = render("xfade_audio", [A(), Bc()], [Bd("cross_dissolve", 2.0)])
        for t in (7.5, 8.5, 9.5, 10.5):                           # through the overlap [8,10]
            lv = m.level(path, t, "A") + m.level(path, t, "B")
            self.assertGreater(lv, 8000, f"audio level dips at t={t}")

    def test_no_clicks_at_any_audio_join(self):
        """Continuous tones (no tone changes of their own), so any jump in the output is a click made by an edit."""
        T1, T2 = ClipSpec(INFO["T1.mp4"]), ClipSpec(INFO["T2.mp4"])
        cases = {"sync": (Bd("hard_cut"), [5.9, 6.1]),
                 "j": (Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=1.0, audio_fade=0.0), [4.9, 5.1, 5.9, 6.1]),
                 "l": (Bd("hard_cut", audio_mode=M.L_CUT, audio_offset=1.0, audio_fade=0.0), [4.9, 5.1, 5.9, 6.1]),
                 "bridge": (Bd("hard_cut", audio_mode=M.BRIDGE, audio_offset=1.0, audio_fade=0.0), [4.9, 5.1, 5.9, 6.1]),
                 "smash": (Bd("smash_cut"), [5.9, 6.1])}
        for name, (bd, times) in cases.items():
            path, _ = render("click_" + name, [T1, T2], [bd])
            for t in times:
                seg = m.pcm(path, t - 0.06, t + 0.06)
                step = max(abs(seg[i + 1] - seg[i]) for i in range(len(seg) - 1))
                self.assertLess(step, 9000, f"{name}: click of {step} near t={t}")   # tones step <=~7k; an unfaded cut steps >15k

class TestAsyncAndSilence(unittest.TestCase):
    def test_asynchronous_sound_is_deliberately_out_of_step(self):
        path, pl = render("async", [A(), Bc()], [Bd("hard_cut", audio_mode=M.ASYNC, audio_offset=2.0, audio_fade=0.1)])
        self.assertAlmostEqual(m.duration(path, "v"), 20.0, delta=0.05)               # picture length unchanged
        t = 10 + 1.3
        self.assertEqual(m.picture_second(path, t), ("B", 1))                        # picture plays from its start
        self.assertEqual(snd(path, t, "B"), 3, "sound is taken from 2 s further into the clip")
        self.assertEqual(snd(path, 19.5, "B"), None, "the last 2 s of picture have no sound")

    def test_no_unintended_silence_at_j_and_l_cut_handovers(self):
        for name, mode in (("sil_j", M.J_CUT), ("sil_l", M.L_CUT), ("sil_b", M.BRIDGE)):
            path, pl = render(name, [A(), Bc()], [Bd("hard_cut", audio_mode=mode, audio_offset=1.0, audio_fade=0.25)])
            t = 0.4
            while t < pl.total - 0.5:                                                   # probe the whole programme, 0.1 s apart
                lv = m.level(path, t, "A", 0.08) + m.level(path, t, "B", 0.08)
                self.assertGreater(lv, 2500, f"{name}: silence at t={t:.1f}")
                t += 0.1 if abs(t - 9.0) < 2.5 else 1.7                                 # dense around the join, sparse elsewhere


class TestMissingAudioAndErrors(unittest.TestCase):
    def test_j_cut_with_silent_incoming_clip_warns_and_continues(self):
        C = ClipSpec(INFO["C_noaudio.mp4"])
        path, pl = render("j_silent", [A(), C], [Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0)])
        self.assertTrue(any(n.level == "warn" for n in pl.notes))
        self.assertAlmostEqual(m.duration(path, "v"), 20.0, delta=0.05)     # picture not shortened for a lead with no sound
        self.assertEqual(snd(path, 5.5, "A"), 5)
        self.assertEqual(snd(path, 12.5, "A"), None)                        # silence over the silent clip
        self.assertTrue(decodes_cleanly(path))

    def test_l_cut_with_silent_outgoing_clip_warns_and_continues(self):
        C = ClipSpec(INFO["C_noaudio.mp4"])
        path, pl = render("l_silent", [C, Bc()], [Bd("hard_cut", audio_mode=M.L_CUT, audio_offset=2.0)])
        self.assertTrue(pl.warnings)
        self.assertEqual(snd(path, 14.5, "B"), 4)

    def test_short_clip_gives_clear_error_with_safe_suggestion(self):
        short = ClipSpec(INFO["A_short.mp4"])
        pr = Project([Bc(), short], [Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=5.0)])
        pl = pr.plan()
        self.assertFalse(pl.ok)
        self.assertIn("safe", " ".join(n.text for n in pl.errors))
        with self.assertRaises(ExportError):
            export(pr, os.path.join(OUT, "never.mp4"), lambda p: None, threading.Event())
        self.assertFalse(os.path.exists(os.path.join(OUT, "never.mp4")))

    def test_invalid_source_range_rejected(self):
        pr = Project([A(trim_in=2, trim_out=40), Bc()], [Bd("hard_cut")])
        self.assertFalse(pr.plan().ok)
        with self.assertRaises(ExportError):
            export(pr, os.path.join(OUT, "never2.mp4"), lambda p: None, threading.Event())

    def test_cancel_leaves_nothing_behind(self):
        ev = threading.Event(); ev.set()
        target = os.path.join(OUT, "cancelled.mp4")
        with self.assertRaises(ExportCancelled):
            export(Project([A(), Bc()], [Bd("cross_dissolve")]), target, lambda p: None, ev)
        self.assertFalse(os.path.exists(target) or os.path.exists(target + ".part"))


class TestVolumeAndClipping(unittest.TestCase):
    def test_volume_scales_level(self):
        path, _ = render("vol", [A(volume=0.5), Bc()], [Bd("hard_cut")])
        self.assertAlmostEqual(m.level(path, 3.5, "A") / 16380, 0.5, delta=0.06)

    def test_overlapping_loud_audio_does_not_clip(self):
        path, _ = render("loud", [A(volume=4.0), Bc(volume=4.0)],
                         [Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0, audio_fade=0.1)])
        seg = m.pcm(path, 8.5, 9.5)                                           # lead: both clips at +12 dB
        self.assertLess(max(abs(x) for x in seg), 32500, "limiter keeps the overlap below full scale")
        self.assertGreater(max(abs(x) for x in seg), 12000)


class TestVisualEffects(unittest.TestCase):
    """Bright halves of each clip (seconds 5-10) are used so colours are unambiguous."""
    def fx(self, eff, params=None, dur=2.0, **kw):
        name = f"v_{eff}_{sorted((params or {}).items())}_{dur}"
        return render(name, [A(trim_in=5), Bc(trim_in=5)], [Bd(eff, dur, params or {}, **kw)])

    def mid(self, pl, dur=2.0, frac=0.5): return pl.video[1].tl_start + dur * frac

    def test_hard_cut(self):
        path, pl = self.fx("hard_cut")
        self.assertAlmostEqual(m.duration(path, "v"), 10.0, delta=0.05)
        self.assertEqual(m.picture_second(path, 4.9)[0], "A"); self.assertEqual(m.picture_second(path, 5.1)[0], "B")

    def test_cross_dissolve_length_and_blend(self):
        path, pl = self.fx("cross_dissolve")
        self.assertAlmostEqual(m.duration(path, "v"), 8.0, delta=0.05)
        r, g, b = m.frame_rgb(path, self.mid(pl))
        self.assertTrue(r > 60 and b > 60, (r, g, b))

    def test_fade_through_black(self):
        path, pl = self.fx("dip_black")
        self.assertLess(max(m.frame_rgb(path, self.mid(pl))), 45)

    def test_colour_washout_uses_chosen_colour(self):
        path, pl = self.fx("color_washout", {"color": "#00FF00"})
        r, g, b = m.frame_rgb(path, self.mid(pl))
        self.assertTrue(g > 200 and r < 60 and b < 60, (r, g, b))
        path, pl = self.fx("color_washout", {"color": "#FFFFFF"})
        self.assertGreater(min(m.frame_rgb(path, self.mid(pl))), 200)

    def test_additive_dissolve_is_brighter_than_cross_dissolve(self):
        pa, pla = self.fx("additive_dissolve"); pc, plc = self.fx("cross_dissolve")
        self.assertGreater(luma(m.frame_rgb(pa, self.mid(pla))), luma(m.frame_rgb(pc, self.mid(plc))) + 15)

    def test_directional_wipes(self):
        want = {"left": ("left", "A", "right", "B"), "right": ("left", "B", "right", "A"),
                "up": ("top", "A", "bottom", "B"), "down": ("top", "B", "bottom", "A")}
        crops = dict(left="100:100:40:130", right="100:100:500:130", top="100:60:270:20", bottom="100:60:270:280")
        for d, (r1, v1, r2, v2) in want.items():
            path, pl = self.fx("wipe", {"direction": d})
            t = self.mid(pl)
            self.assertEqual((region(path, t, crops[r1]), region(path, t, crops[r2])), (v1, v2), d)

    def test_iris_styles(self):
        for style, centre, corner in (("open", "B", "A"), ("close", "A", "B")):
            path, pl = self.fx("iris", {"style": style})
            t = self.mid(pl)
            self.assertEqual((region(path, t, "60:60:290:150"), region(path, t, "40:40:10:10")), (centre, corner), style)

    def test_clock_wipe_shows_both_pictures(self):
        path, pl = self.fx("clock_wipe"); t = self.mid(pl)
        seen = {region(path, t, c) for c in ("100:100:40:130", "100:100:500:130", "100:60:270:20", "100:60:270:280")}
        self.assertTrue({"A", "B"} <= seen, seen)

    def test_geometry_and_style_effects_change_the_picture(self):
        """Textured footage: each effect must visibly differ from a plain dissolve at the same moment."""
        T = [ClipSpec(INFO["T1.mp4"]), ClipSpec(INFO["T2.mp4"])]
        base, bpl = render("tex_dissolve", T, [Bd("cross_dissolve", 2.0)])
        t = bpl.video[1].tl_start + 1.0
        ref = m.gray_vec(base, t, HI)
        for eff in ("zoom_in", "zoom_out", "additive_dissolve", "light_leak", "film_burn", "defocus", "whip_pan", "slide"):
            path, pl = render("tex_" + eff, T, [Bd(eff, 2.0)])
            self.assertGreater(m.mad(ref, m.gray_vec(path, t, HI)), 3.0, eff)

    def test_defocus_blurs_the_picture(self):
        T = [ClipSpec(INFO["T1.mp4"]), ClipSpec(INFO["T2.mp4"])]
        base, pl = render("tex_dissolve", T, [Bd("cross_dissolve", 2.0)])
        blur, _ = render("tex_defocus", T, [Bd("defocus", 2.0)])
        t = pl.video[1].tl_start + 1.0
        self.assertLess(m.sharpness(m.gray_vec(blur, t, HI), HIW), m.sharpness(m.gray_vec(base, t, HI), HIW) * 0.7)

    def test_whip_pan_is_smeared_horizontally(self):
        T = [ClipSpec(INFO["T1.mp4"]), ClipSpec(INFO["T2.mp4"])]
        pan, pl = render("tex_whip", T, [Bd("whip_pan", 1.0)])
        slide, _ = render("tex_slide", T, [Bd("slide", 1.0)])
        t = pl.video[1].tl_start + 0.5
        self.assertLess(m.sharpness(m.gray_vec(pan, t, HI), HIW), m.sharpness(m.gray_vec(slide, t, HI), HIW) * 0.7)

    def test_glitch_only_affects_its_window(self):
        T = [ClipSpec(INFO["T1.mp4"]), ClipSpec(INFO["T2.mp4"])]
        gl, pl = render("tex_glitch", T, [Bd("glitch", 0.5)])
        cut, _ = render("tex_cut", T, [Bd("hard_cut")])
        self.assertAlmostEqual(m.duration(gl, "v"), 12.0, delta=0.05)                       # no overlap -> same length
        for t in (3.0, 5.6, 6.4, 9.0):                                                     # outside the 5.75-6.25 window: identical
            self.assertLess(m.mad(m.gray_vec(gl, t, HI), m.gray_vec(cut, t, HI)), 1.0, t)
        for t in (5.9, 6.1, 6.2):                                                          # inside: visibly distorted
            self.assertGreater(m.mad(m.gray_vec(gl, t, HI), m.gray_vec(cut, t, HI)), 5.0, t)

    def test_light_leak_adds_light_and_leaves_edges_untouched(self):
        path, pl = self.fx("light_leak"); base, bpl = self.fx("cross_dissolve")
        self.assertGreater(luma(m.frame_rgb(path, self.mid(pl))), luma(m.frame_rgb(base, self.mid(bpl))) + 25)
        self.assertEqual(m.picture_second(path, 3.5)[0], "A")                    # before the leak window: untouched
        self.assertEqual(m.picture_second(path, 7.5)[0], "B")                    # after it: untouched

    def test_smash_cut_and_jump_cut(self):
        path, pl = render("smash", [A(), Bc()], [Bd("smash_cut", params={"boost": 6.0})])
        self.assertAlmostEqual(m.duration(path, "v"), 20.0, delta=0.05)
        self.assertGreater(m.level(path, 10.5, "B"), m.level(path, 12.5, "B") * 1.5, "opening is boosted")
        path, pl = render("jump", [A(), Bc()], [Bd("jump_cut", params={"skip": 3.0})])
        self.assertAlmostEqual(m.duration(path, "v"), 17.0, delta=0.05)
        self.assertEqual(m.picture_second(path, 10.5), ("B", 3))

    def test_sequence_fades(self):
        path, pl = render("seqfade", [A(trim_in=5), Bc(trim_in=5)], [Bd("hard_cut")], SeqOptions(1.0, 1.0))
        self.assertLess(max(m.frame_rgb(path, 0.0)), 25)
        self.assertLess(max(m.frame_rgb(path, 9.95)), 60)
        self.assertGreater(max(m.frame_rgb(path, 4.0)), 100)
        self.assertGreater(m.level(path, 2.5, "A"), 8000)


class TestComplexSequence(unittest.TestCase):
    def test_three_plus_clips_mixed_sizes_rates_effects_and_audio_modes(self):
        small = ClipSpec(INFO["Bsmall.mp4"])                   # 320x240 @ 25 fps
        silent = ClipSpec(INFO["C_noaudio.mp4"])
        clips = [A(trim_out=8), small, silent, Bc(trim_in=2)]
        bounds = [Bd("wipe", 1.0, {"direction": "right"}, M.J_CUT, 1.0, 0.1),
                  Bd("iris", 1.5, {"style": "close"}, M.L_CUT, 1.0, 0.1),
                  Bd("color_washout", 0.75, {"color": "#FF8800"}, M.SYNC)]
        path, pl = render("complex", clips, bounds)
        self.assertTrue(pl.ok, pl.notes)
        self.assertAlmostEqual(m.duration(path, "v"), pl.total, delta=0.1)
        self.assertAlmostEqual(m.duration(path, "a"), pl.total, delta=0.1)
        i = probe(path)
        self.assertEqual((i.width, i.height, round(i.fps)), (640, 360, 30))      # follows the first clip
        self.assertTrue(i.has_audio and i.video_codec == "h264")
        self.assertTrue(decodes_cleanly(path), "output decodes without errors")

    def test_every_offered_effect_exports_a_playable_file(self):
        for e in fx.available():
            path, pl = render(f"all_{e.id}", [A(), ClipSpec(INFO["Bsmall.mp4"])], [Bd(e.id, 0.5)])
            self.assertTrue(decodes_cleanly(path), e.id)
            self.assertAlmostEqual(m.duration(path, "v"), pl.total, delta=0.1, msg=e.id)
            self.assertAlmostEqual(m.duration(path, "a"), pl.total, delta=0.1, msg=e.id)


class TestPreview(unittest.TestCase):
    def test_preview_is_short_low_res_and_uses_the_same_settings(self):
        pr = Project([A(), Bc()], [Bd("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0, audio_fade=0.1)])
        out = os.path.join(OUT, "preview.mp4")
        render_preview(pr, 0, out, threading.Event())
        i = probe(out)
        self.assertLessEqual(i.height, 480)
        self.assertLess(i.duration, 12)
        self.assertTrue(decodes_cleanly(out))
        # the J-cut is present in the preview: B's sound leads its picture
        self.assertEqual(snd(out, 4.0, "B"), 0)
        self.assertEqual(m.picture_second(out, 4.0)[0], "A")


if __name__ == "__main__":
    unittest.main(verbosity=2)
