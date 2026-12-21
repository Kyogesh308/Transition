"""Unit tests for the V2 timing model (no FFmpeg, no Qt).  Run:  python -m unittest tests.test_timeline -v"""
import copy
import os
import random
import sys
import unittest
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import effects as fx
from core.timeline import AudioMode as M, BoundarySpec as B, ClipSpec, plan, EPS


@dataclass
class Info:
    name: str
    duration: float
    has_audio: bool = True


def clip(name="A", d=10.0, audio=True, **kw):
    return ClipSpec(Info(name, d, audio), **kw)


def close(a, b, tol=1e-6):
    return abs(a - b) < tol


class TestJCut(unittest.TestCase):
    def test_spec_example_2s(self):
        """PRD 4.1: A then B with a 2 s J-cut."""
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0)])
        self.assertTrue(p.ok, p.notes)
        va, vb = p.video
        aa, ab = p.audio
        self.assertTrue(close(va.src_in, 0) and close(va.src_out, 10))        # A's picture plays in full
        self.assertTrue(close(vb.tl_start, 10))                               # visual cut at 10 s
        self.assertTrue(close(vb.src_in, 2.0))                                # B picture starts at source 2 s
        self.assertTrue(close(ab.src_in, 0.0))                                # B audio continues from its beginning
        self.assertTrue(close(ab.tl_start, 8.0))                              # ...2 s before B's picture appears
        self.assertTrue(close(aa.tl_end, 10.0))                               # A audio ends at the visual cut
        self.assertTrue(close(p.total, 18.0))

    def test_offsets_half_one_two(self):
        for off in (0.5, 1.0, 2.0):
            p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=off)])
            self.assertTrue(p.ok)
            vb, ab = p.video[1], p.audio[1]
            self.assertTrue(close(vb.src_in, off), off)
            self.assertTrue(close(ab.tl_start, vb.tl_start - off), off)
            self.assertTrue(close(ab.src_in, 0.0), off)

    def test_audio_stays_in_sync_after_picture_appears(self):
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0)])
        vb, ab = p.video[1], p.audio[1]
        for t in (10.0, 12.5, 17.9):               # at any timeline time both read the same source second
            self.assertTrue(close(vb.src_in + (t - vb.tl_start), ab.src_in + (t - ab.tl_start)))

    def test_with_visual_overlap_lead_is_measured_from_picture_start(self):
        p = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=1.0, audio_mode=M.J_CUT, audio_offset=2.0)])
        self.assertTrue(p.ok, p.notes)
        vb, ab = p.video[1], p.audio[1]
        self.assertTrue(close(vb.tl_start, 9.0))                  # dissolve starts 1 s before A ends
        self.assertTrue(close(ab.tl_start, 7.0))                  # sound leads the *start of B's picture* by 2 s
        self.assertTrue(close(vb.src_in, 2.0))


class TestLCut(unittest.TestCase):
    def test_spec_example_2s(self):
        """PRD 4.2: A then B with a 2 s L-cut."""
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.L_CUT, audio_offset=2.0, audio_fade=0.0)])
        self.assertTrue(p.ok, p.notes)
        va, vb = p.video
        aa, ab = p.audio
        self.assertTrue(close(va.src_out, 8.0))                   # A's picture ends at the visual cut (8 s)
        self.assertTrue(close(vb.tl_start, 8.0) and close(vb.src_in, 0.0))
        self.assertTrue(close(aa.src_out, 10.0) and close(aa.tl_end, 10.0))   # A audio continues 2 s over B
        self.assertTrue(close(ab.tl_start, 10.0))                 # B audio begins 2 s after the cut
        self.assertTrue(close(ab.src_in, 2.0))                    # ...from the matching source position (not 0!)
        self.assertTrue(close(p.total, 18.0))

    def test_sync_after_handover_and_no_wrong_source(self):
        for off in (0.5, 1.0, 2.0):
            p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.L_CUT, audio_offset=off, audio_fade=0.0)])
            vb, ab = p.video[1], p.audio[1]
            for t in (vb.tl_start + off, vb.tl_start + off + 1.3):
                self.assertTrue(close(vb.src_in + (t - vb.tl_start), ab.src_in + (t - ab.tl_start)), (off, t))
            self.assertTrue(close(ab.tl_start, vb.tl_start + off))

    def test_crossfade_handover_ends_at_configured_point(self):
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.L_CUT, audio_offset=2.0, audio_fade=0.25)])
        aa, ab = p.audio
        self.assertTrue(close(ab.tl_start + ab.fade_in, 10.0))    # B reaches full level exactly at +2 s
        self.assertTrue(close(aa.tl_end, 10.0) and close(aa.fade_out, 0.25))
        self.assertGreaterEqual(ab.src_in, 0.0)

    def test_with_visual_overlap_tail_measured_from_end_of_a_picture(self):
        p = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=1.0, audio_mode=M.L_CUT, audio_offset=2.0, audio_fade=0)])
        self.assertTrue(p.ok, p.notes)
        va, vb = p.video
        aa, ab = p.audio
        self.assertTrue(close(aa.tl_end, va.tl_end + 2.0))        # tail is 2 s after A's picture ends
        self.assertTrue(close(ab.tl_start, va.tl_end + 2.0))      # B's sound takes over at that moment
        t = ab.tl_start + 0.7
        self.assertTrue(close(vb.src_in + (t - vb.tl_start), ab.src_in + (t - ab.tl_start)))


class TestBridgeAndIndependence(unittest.TestCase):
    def test_bridge(self):
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.BRIDGE, audio_offset=1.5)])
        aa, ab = p.audio
        self.assertTrue(close(aa.tl_end, p.video[0].tl_end + 1.5))
        self.assertTrue(close(aa.fade_out, 1.5))                  # A's sound fades out across the whole bridge
        self.assertTrue(close(ab.tl_start, p.video[1].tl_start) and close(ab.src_in, 0))   # B's sound is in sync from the cut

    def test_visual_duration_and_audio_offset_are_independent(self):
        base = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=1.0, audio_mode=M.J_CUT, audio_offset=2.0)])
        longer = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=2.5, audio_mode=M.J_CUT, audio_offset=2.0)])
        self.assertTrue(close(base.video[1].src_in, longer.video[1].src_in))       # J-cut offset unchanged
        self.assertTrue(close(base.video[1].tl_start, 9.0) and close(longer.video[1].tl_start, 7.5))
        off = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=1.0, audio_mode=M.J_CUT, audio_offset=1.0)])
        self.assertTrue(close(off.overlaps[0], 1.0))                               # visual overlap unchanged

    def test_each_boundary_independent(self):
        p = plan([clip("A"), clip("B"), clip("C")],
                 [B("hard_cut", audio_mode=M.J_CUT, audio_offset=1.0), B("hard_cut", audio_mode=M.L_CUT, audio_offset=2.0)])
        self.assertTrue(p.ok, p.notes)
        self.assertEqual(p.modes, [M.J_CUT, M.L_CUT])
        self.assertTrue(close(p.video[1].src_in, 1.0) and close(p.video[1].src_out, 8.0))   # B borrows from both sides

    def test_sync_crossfade_follows_overlap(self):
        p = plan([clip("A"), clip("B")], [B("cross_dissolve", duration=2.0)])
        self.assertTrue(close(p.total, 18.0))
        self.assertTrue(close(p.audio[0].fade_out, 2.0) and close(p.audio[1].fade_in, 2.0))
        self.assertTrue(close(p.audio[1].tl_start, 8.0))


class TestAsyncSound(unittest.TestCase):
    def test_async_sound_comes_from_further_into_the_clip(self):
        p = plan([clip("A"), clip("B")], [B("hard_cut", audio_mode=M.ASYNC, audio_offset=2.0)])
        self.assertTrue(p.ok, p.notes)
        vb, ab = p.video[1], p.audio[1]
        self.assertTrue(close(vb.src_in, 0) and close(vb.tl_start, 10) and close(p.total, 20))   # picture unchanged
        self.assertTrue(close(ab.src_in, 2.0) and close(ab.tl_start, 10.0))                      # sound from 2 s in, at the cut
        self.assertTrue(close(ab.tl_end, 18.0))                                                  # last 2 s of picture silent

    def test_async_without_audio_falls_back_and_too_large_offset_is_an_error(self):
        p = plan([clip("A"), clip("B", audio=False)], [B("hard_cut", audio_mode=M.ASYNC)])
        self.assertEqual(p.modes, [M.SYNC]); self.assertTrue(p.warnings)
        p = plan([clip("A"), clip("B", 1.0)], [B("hard_cut", audio_mode=M.ASYNC, audio_offset=2.0)])
        self.assertFalse(p.ok)


class TestMissingAudioAndValidation(unittest.TestCase):
    def test_j_cut_without_incoming_audio_falls_back_with_warning(self):
        p = plan([clip("A"), clip("B", audio=False)], [B("hard_cut", audio_mode=M.J_CUT)])
        self.assertTrue(p.ok)
        self.assertEqual(p.modes, [M.SYNC])
        self.assertTrue(close(p.video[1].src_in, 0))              # picture is NOT shortened for a lead that has no sound
        self.assertTrue(any(n.level == "warn" and "no audio" in n.text for n in p.notes))

    def test_l_cut_without_outgoing_audio_falls_back(self):
        p = plan([clip("A", audio=False), clip("B")], [B("hard_cut", audio_mode=M.L_CUT)])
        self.assertEqual(p.modes, [M.SYNC]); self.assertTrue(p.warnings)

    def test_l_cut_when_only_next_clip_is_silent_still_works(self):
        p = plan([clip("A"), clip("B", audio=False)], [B("hard_cut", audio_mode=M.L_CUT, audio_offset=1.0)])
        self.assertEqual(p.modes, [M.L_CUT]); self.assertEqual(len(p.audio), 1)

    def test_all_silent_warns(self):
        p = plan([clip("A", audio=False), clip("B", audio=False)], [B("hard_cut")])
        self.assertTrue(p.ok and p.warnings and not p.audio)

    def test_short_clip_error_with_safe_suggestion(self):
        p = plan([clip("A"), clip("B", 3.0)], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=5.0)])
        self.assertFalse(p.ok)
        text = " ".join(n.text for n in p.errors)
        self.assertIn("too short", text); self.assertIn("safe", text)
        import re
        safe = float(re.search(r"A safe audio lead/tail here is ([\d.]+)s", text).group(1))
        self.assertTrue(plan([clip("A"), clip("B", 3.0)], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=safe)]).ok)

    def test_lead_longer_than_outgoing_picture(self):
        p = plan([clip("A", 1.0), clip("B")], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=2.0)])
        self.assertFalse(p.ok)

    def test_tail_longer_than_next_picture(self):
        p = plan([clip("A"), clip("B", 1.0)], [B("hard_cut", audio_mode=M.L_CUT, audio_offset=2.0)])
        self.assertFalse(p.ok)

    def test_invalid_trims(self):
        for kw in ({"trim_in": -1}, {"trim_in": 5, "trim_out": 5.1}, {"trim_out": 99}, {"trim_in": 6, "trim_out": 4}):
            self.assertFalse(plan([clip("A", **kw), clip("B")], [B("hard_cut")]).ok, kw)

    def test_visual_overlap_too_long_for_clip(self):
        self.assertFalse(plan([clip("A"), clip("B", 0.5)], [B("cross_dissolve", duration=1.0)]).ok)

    def test_middle_clip_must_fit_both_overlaps(self):
        c = [clip("A"), clip("B", 1.5), clip("C")]
        self.assertFalse(plan(c, [B("cross_dissolve", duration=1.0)] * 2).ok)
        self.assertTrue(plan(c, [B("cross_dissolve", duration=0.5)] * 2).ok)

    def test_one_clip_rejected(self):
        self.assertFalse(plan([clip("A")], []).ok)

    def test_jump_cut_skips_into_next_clip(self):
        p = plan([clip("A"), clip("B")], [B("jump_cut", params={"skip": 2.5})])
        self.assertTrue(close(p.video[1].src_in, 2.5) and close(p.audio[1].src_in, 2.5) and close(p.total, 17.5))

    def test_trims_define_content_range(self):
        p = plan([clip("A", trim_in=1, trim_out=9), clip("B", trim_in=2)], [B("hard_cut", audio_mode=M.J_CUT, audio_offset=1.0)])
        self.assertTrue(close(p.video[0].src_in, 1) and close(p.video[0].src_out, 9))
        self.assertTrue(close(p.video[1].src_in, 3) and close(p.audio[1].src_in, 2))
        self.assertTrue(close(p.audio[1].tl_start, p.video[0].tl_end - 1.0))

    def test_manual_effects_carry_guidance(self):
        p = plan([clip("A"), clip("B")], [B("match_on_action")])
        self.assertTrue(any("Manual alignment" in n.text for n in p.notes_for(0)))


class TestRegistry(unittest.TestCase):
    def test_later_items_never_offered(self):
        offered = {e.id for e in fx.available()}
        for e in fx.EFFECTS.values():
            if e.status == fx.LATER:
                self.assertNotIn(e.id, offered, e.id)
        self.assertFalse(fx.get("morph").implemented)

    def test_every_offered_effect_builds(self):
        ctx = fx.RenderCtx(1280, 720, 30)
        for e in fx.available():
            v = e.build(e.defaults(), ctx)
            self.assertIn(v.kind, ("cut", "xfade"))
            if v.kind == "xfade":
                self.assertTrue(v.xfade.startswith("transition="))

    def test_must_items_present(self):
        ids = {e.id for e in fx.available()}
        for need in ("hard_cut", "dip_black", "cross_dissolve", "wipe", "zoom_in", "zoom_out"):
            self.assertIn(need, ids)

    def test_unimplemented_effect_rejected_by_planner(self):
        self.assertFalse(plan([clip("A"), clip("B")], [B("morph")]).ok)


class TestFuzz(unittest.TestCase):
    def test_never_negative_or_invalid_timestamps(self):
        rng = random.Random(1234)
        effs = [e.id for e in fx.available()]
        ok_plans = 0
        for _ in range(4000):
            n = rng.randint(2, 5)
            clips = []
            for k in range(n):
                d = rng.choice([0.3, 0.5, 1, 2, 3, 5, 10])
                tin = rng.choice([0, 0, 0.1, 0.5]) if d > 1 else 0
                clips.append(clip(f"C{k}", d, rng.random() > 0.2, trim_in=tin))
            bounds = [B(rng.choice(effs), rng.choice([0.25, 0.5, 1, 2, 5]), {}, rng.choice(list(M)),
                        rng.choice([0.25, 0.5, 1, 2, 5]), rng.choice([0, 0.25, 1, 2])) for _ in range(n - 1)]
            p = plan(clips, bounds)
            if not p.ok:
                continue
            ok_plans += 1
            for s in p.video:
                c = clips[s.clip]
                self.assertGreater(s.length, 0)
                self.assertGreaterEqual(s.src_in, c.tin - EPS)
                self.assertLessEqual(s.src_out, c.tout + EPS)
                self.assertGreaterEqual(s.tl_start, -EPS)
            for s in p.audio:
                c = clips[s.clip]
                self.assertGreater(s.length, 0)
                self.assertGreaterEqual(s.src_in, c.tin - EPS, (s, bounds))
                self.assertLessEqual(s.src_out, c.tout + EPS)
                self.assertGreaterEqual(s.tl_start, -EPS, (s, bounds))
                self.assertLessEqual(s.tl_end, p.total + 1e-3, (s, bounds))
                self.assertGreaterEqual(s.fade_in, 0); self.assertGreaterEqual(s.fade_out, 0)
                self.assertLessEqual(s.fade_in + s.fade_out, s.length + EPS)
                v = p.video[s.clip]                    # audio stays in sync with its own source whenever picture shows
                lo, hi = max(v.tl_start, s.tl_start), min(v.tl_end, s.tl_end)
                async_in = s.clip > 0 and p.modes[s.clip - 1] == M.ASYNC     # deliberately out of step
                if hi > lo and not async_in:
                    t = (lo + hi) / 2
                    self.assertTrue(close(v.src_in + (t - v.tl_start), s.src_in + (t - s.tl_start), 1e-6))
        self.assertGreater(ok_plans, 300)          # the fuzzer must actually exercise valid plans


if __name__ == "__main__":
    unittest.main(verbosity=2)
