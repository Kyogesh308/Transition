"""Tests for the V3 foundation modules (no FFmpeg needed).  Run:  python -m unittest tests.test_v3_foundation -v"""
import os, sys, tempfile, unittest
from dataclasses import dataclass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from core.timeline import AudioMode, BoundarySpec, ClipSpec, SeqOptions
from core import presets, project_io as pio
from core.settings import Settings, DEFAULTS


@dataclass
class Info:
    path: str; name: str = ""; duration: float = 10.0; has_audio: bool = True
    def __post_init__(self): self.name = os.path.basename(self.path)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f1, self.f2 = os.path.join(self.d, "a.mp4"), os.path.join(self.d, "b.mp4")
        for f in (self.f1, self.f2): open(f, "wb").write(b"x")
        self.clips = [ClipSpec(Info(self.f1), 1.0, 8.0, 0.5), ClipSpec(Info(self.f2))]
        self.bounds = [BoundarySpec("wipe", 1.5, {"direction": "down"}, AudioMode.J_CUT, 2.0, 0.1)]

    def test_round_trip(self):
        p = os.path.join(self.d, "p.transition")
        pio.save(p, self.clips, self.bounds, SeqOptions(1.0, 0.5), {"quality": "draft"})
        r = pio.load(p, lambda path: Info(path))
        self.assertEqual(r.missing, [])
        self.assertEqual([(c.trim_in, c.trim_out, c.volume) for c in r.clips], [(1.0, 8.0, 0.5), (0.0, None, 1.0)])
        b = r.bounds[0]
        self.assertEqual((b.effect_id, b.duration, b.params, b.audio_mode, b.audio_offset, b.audio_fade),
                         ("wipe", 1.5, {"direction": "down"}, AudioMode.J_CUT, 2.0, 0.1))
        self.assertEqual((r.seq.fade_in, r.seq.fade_out, r.output), (1.0, 0.5, {"quality": "draft"}))

    def test_moved_project_uses_relative_paths_and_missing_files_are_reported(self):
        p = os.path.join(self.d, "p.transition"); pio.save(p, self.clips, self.bounds, SeqOptions(), None)
        moved = tempfile.mkdtemp()
        for f in (self.f1, self.f2): os.rename(f, os.path.join(moved, os.path.basename(f)))
        os.rename(p, os.path.join(moved, "p.transition"))
        # absolute paths are now wrong, relative ones (same folder) still work
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path))
        self.assertEqual(len(r.clips), 2)
        os.remove(os.path.join(moved, "b.mp4"))
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path))
        self.assertEqual((len(r.clips), len(r.missing)), (1, 1))
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path), relink=lambda old: os.path.join(moved, "a.mp4"))
        self.assertEqual(len(r.clips), 2)

    def test_bad_files_give_plain_errors(self):
        for content, text in (("{not json", "could not be read"), ('{"format": "other"}', "not a Transition project"),
                              ('{"format": "transition-project", "version": 99}', "newer version"),
                              ('{"format":"transition-project","version":1,"clips":[],"boundaries":[{"effect_id":"morph"}]}', "does not have"),
                              ('{"format":"transition-project","version":1,"clips":[],"boundaries":[{"audio_mode":"WARP"}]}', "Unknown audio mode")):
            p = os.path.join(self.d, "bad.transition"); open(p, "w").write(content)
            with self.assertRaises(pio.ProjectError) as cm: pio.load(p, lambda x: Info(x))
            self.assertIn(text, str(cm.exception))

    def test_presets(self):
        q = presets.QUALITIES[presets.DEFAULT_QUALITY]
        self.assertEqual((q.x264_preset, q.crf, q.audio_bitrate), ("medium", 20, "192k"))      # = V2 behaviour
        self.assertEqual(presets.target_size(1920, 1080, None), (1920, 1080))
        self.assertEqual(presets.target_size(1920, 1080, 720), (1280, 720))
        self.assertEqual(presets.target_size(1080, 1920, 720), (406, 720))                      # portrait keeps its aspect
        self.assertEqual(presets.target_size(1921, 1081, None), (1920, 1080))
        self.assertTrue(all(w % 2 == 0 and h % 2 == 0 for w in (640, 1279) for h in (360, 719) for (w, h) in [presets.target_size(w, h, 480)]))

    def test_settings_defaults_and_persistence(self):
        from PySide6.QtCore import QSettings
        ini = os.path.join(self.d, "s.ini")
        s = Settings(QSettings(ini, QSettings.IniFormat))
        self.assertEqual((s.get("output/filename"), s.get("audio/loudnorm")), ("combined.mp4", False))
        s.set("output/folder", "/tmp/out"); s.set("audio/loudnorm", True); s.set("output/quality", "draft")
        s2 = Settings(QSettings(ini, QSettings.IniFormat))
        self.assertEqual((s2.get("output/folder"), s2.get("audio/loudnorm"), s2.get("output/quality")), ("/tmp/out", True, "draft"))
        with self.assertRaises(KeyError): s.set("nope", 1)

if __name__ == "__main__":
    unittest.main(verbosity=2)
