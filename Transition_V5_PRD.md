# Transition — Version 5 PRD: Colour Grading and Colour Matching

**Version:** 5.0\
**Git branch:** `feature/v5-colour`\
**Baseline:** the V4 branch (`feature/v4-clip-editor-fps`)\
**Stack:** Python 3.11+, PySide6, FFmpeg 5+ / FFprobe. No new Python packages.

---

## 0. Read first — a correction to the V3 PRD

V3 section 4.7 said every colour-look filter works in YUV and causes no colour shift. **That is wrong for `colortemperature`**
(used by the *Warm* and *Cool* looks): it is an RGB filter. At its neutral setting (6500 K), which should change nothing, it shifted a
colour test pattern by **5.8 levels on average (worst 27)**.

**Fix:** do not use `colortemperature`. Implement Warm and Cool as `Grade(temperature=+0.35)` and `Grade(temperature=-0.35)` through
this document's grading path. If V3 is already built, replace those two looks before starting V5. `eq`, `hue` and `lutyuv` work in YUV
and are unaffected.

## 1. Objective

Let the user **grade** each clip (brightness, contrast, colour, imported LUT looks) and **match** several clips to one reference clip
so that a sequence from different cameras or lighting looks consistent.

## 2. Principles

- **One colour path.** All grading is baked into a single 3D LUT per clip and applied with explicit YUV↔RGB conversions.
- **A neutral grade changes nothing:** when `Grade.is_identity` is true, no filter is added.
- Preview and export use the same code, so what the user sees is what is rendered.
- Source files are never modified; grades are stored in the project.
- Matching is a **starting point** the user can adjust, never presented as automatic colour correction that is always right.

## 3. What I tested (FFmpeg 6.1, Linux)

| Question | Result |
|---|---|
| Naive `lut3d` with an identity LUT | Shifts colours: 5.6 levels mean, 28 worst (measured for V4) |
| Explicit conversions around `lut3d` | 0.5 mean, 15 worst on a bar pattern (edges); flat patches stay within 2 levels |
| Rendered grade vs the Python maths | Within 4 levels on 5 colour patches |
| Imported `.cube` LUT | Applies correctly; strength 0 adds nothing |
| Matching a simulated colour cast (darker, warmer, flatter copy of the same footage) | Distance to reference **23.0 → 1.4 levels** |
| Speed | See the figures at the end of this section |

**Speed (measured):** building a 33³ LUT in Python took 0.16 s. A 5 s 1080p30 encode took 5.1 s ungraded and **13.0 s graded (about 2.5×)**, mostly from the colour conversions. Show this in the README.

**Important limit of the matching result:** it is a best case, because the reference and target showed the *same scene*. Statistical
matching compares overall colour, so two different scenes (a forest and a beach) will be pushed toward each other's colours even when
neither is wrong. The strength slider and before/after view exist for this reason.

Not verified: how grades look to the eye on real footage, HDR, 10-bit banding, Windows/macOS.

## 4. Features

| ID | Feature | Priority |
|---|---|---|
| G1 | Per-clip controls: exposure, contrast, saturation, temperature, tint, lift, gamma, gain; reset | Must |
| G2 | Before/after still preview at any time in the clip (split view and toggle) | Must |
| G3 | Import a `.cube` 3D LUT with a strength slider | Must |
| G4 | Copy grade / paste to selected clips / apply to all | Must |
| M1 | Choose a reference clip and match other clips to it, with strength | Must |
| M2 | Before/after per matched clip, with accept or revert | Must |
| G5 | Save and load named grade presets | Should |
| G6 | Short graded playback sample (renders a few seconds, plays in `PlayerWidget`) | Should |
| G7 | Histogram of the current preview frame | Should |
| G8 | Match from a chosen reference *frame* or still image | Later |
| G9 | Curves, colour wheels, masks, keyframed grades, HDR, skin-tone detection, AI grading | Later |

## 5. Specifications

### 5.1 Controls

| Control | Range | Neutral | Meaning |
|---|---|---|---|
| Exposure | −2 … 2 stops | 0 | Light, applied in approximately linear light |
| Contrast | 0.5 … 1.5 | 1 | Around mid-grey |
| Saturation | 0 … 2 | 1 | 0 = black and white |
| Temperature | −1 … 1 | 0 | + warmer, − cooler |
| Tint | −1 … 1 | 0 | + magenta, − green |
| Lift / Gamma / Gain | −0.2…0.2 / 0.5…2 / 0.5…1.5 | 0 / 1 / 1 | Shadows / midtones / highlights |
| LUT strength | 0 … 1 | 1 | Blend between ungraded and LUT result |

Order of operations (fixed, tested): **match → exposure → white balance → lift/gain → gamma → contrast → saturation → imported LUT**.

### 5.2 Grade panel

`ui/grade_panel.py`, opened by **Grade…** on the selected clip. Left: preview with a draggable before/after divider and a time slider
inside the clip's trim range. Right: sliders with numeric boxes and per-control reset, LUT picker, Copy / Paste / Apply to all.

- Preview renders **one frame** through `filter_chain()` on a worker thread, scaled to 960 px wide, debounced 200 ms; a newer request
  replaces a pending one. The player cannot apply a grade live, so the UI must not suggest real-time graded playback.
- Clips with a non-neutral grade show a small "graded" marker in the sequence list.

### 5.3 Matching

**Match colours…** (sequence toolbar): pick the reference clip, tick the clips to match, set strength (default 80 %).

1. `colormatch.measure()` samples 8 frames from each clip's **trimmed** range.
2. The reference is measured **after its own grade**: pass the graded result or run the measurement through the same filter chain.
3. `correction()` returns per-channel gain and offset (gain limited to 0.5–2.0, and left at 1 for flat clips), stored in `Grade.match`.
4. Show before/after for each clip with **Accept** / **Revert**. Manual controls still work on top.
5. If a clip's distance to the reference stays above 10 levels, or a gain hits its limit, say "These clips may be too different to match well."

### 5.4 Engine, project and validation

- Apply the grade **per clip, after the existing BT.709 normalisation and before transitions**, so a dissolve blends two graded pictures.
  SD/BT.601 clips are converted to BT.709 first (existing code), so `filter_chain()` always receives BT.709.
- Build each clip's LUT into the job's temp folder; delete it in `finally`. Identical grades may share a LUT.
- Run order with V3 looks: look first, then grade.
- Project file: bump to the next schema version; store all `Grade` fields per clip; LUT path absolute and relative, with the same relink flow
  as media. A missing LUT blocks the export with a clear message and is never silently skipped.
- LUT paths containing an apostrophe need a test on Windows; if escaping fails, copy the LUT into the temp folder under a safe name.
- The pipeline is 8-bit; strong grades can cause banding (document it).

## 6. Files to write

| File | Purpose | Status |
|---|---|---|
| `core/grade.py` | `Grade`, pixel maths, `.cube` read/write, `filter_chain()` | **Code below, tested** |
| `core/colormatch.py` | `measure()`, `correction()`, `distance()` | **Code below, tested** |
| `tests/test_v5_foundation.py` | 9 tests | **Code below, passes** |
| `ui/grade_panel.py`, `ui/match_dialog.py` | 5.2, 5.3 | To write |
| `core/grade_preview.py` | Single graded frame and short sample | To write |
| `tests/test_grade_pipeline.py`, `tests/test_gui_v5.py` | Section 7 | To write |
| `core/timeline.py` | `ClipSpec.grade` | Modify |
| `core/transition_engine.py` / `graph_video.py` | Insert `filter_chain()` per clip; LUT temp files | Modify |
| `core/project_io.py` | Save/load grade; schema version | Modify |
| `core/looks.py` | Warm/Cool through `Grade` (section 0) | Modify |
| `ui/main_window.py`, `README.md` | Buttons, marker, docs | Modify |

**`core/grade.py`**
```python
"""Colour grading (V5). Every control is baked into one 3D LUT, so there is a single FFmpeg path to trust."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields

LUT_SIZE = 33
RANGES = {"exposure": (-2.0, 2.0, 0.0), "contrast": (0.5, 1.5, 1.0), "saturation": (0.0, 2.0, 1.0),
          "temperature": (-1.0, 1.0, 0.0), "tint": (-1.0, 1.0, 0.0), "lift": (-0.2, 0.2, 0.0),
          "gamma": (0.5, 2.0, 1.0), "gain": (0.5, 1.5, 1.0)}        # (min, max, neutral)
NO_MATCH = ((1.0, 0.0),) * 3


class GradeError(Exception):
    pass


@dataclass(frozen=True)
class Grade:
    exposure: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    temperature: float = 0.0       # + warmer, - cooler
    tint: float = 0.0              # + magenta, - green
    lift: float = 0.0
    gamma: float = 1.0
    gain: float = 1.0
    match: tuple = NO_MATCH        # (gain, offset) per R, G, B, from colour matching
    lut_path: str | None = None    # imported .cube look
    lut_strength: float = 1.0

    def validate(self) -> None:
        for name, (lo, hi, _) in RANGES.items():
            if not lo <= getattr(self, name) <= hi:
                raise GradeError(f"{name.title()} must be between {lo} and {hi}.")
        if not 0 <= self.lut_strength <= 1:
            raise GradeError("LUT strength must be between 0 and 1.")

    @property
    def is_identity(self) -> bool:
        """True when nothing would change: the engine must then add NO filter at all."""
        neutral = all(getattr(self, n) == v[2] for n, v in RANGES.items())
        return neutral and tuple(map(tuple, self.match)) == NO_MATCH and (not self.lut_path or self.lut_strength == 0)


def _clip(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def apply_pixel(g: Grade, rgb: tuple) -> tuple:
    """Order: match -> exposure -> white balance -> lift/gain -> gamma -> contrast -> saturation. Values are 0..1."""
    c = [_clip(x * m[0] + m[1]) for x, m in zip(rgb, g.match)]
    if g.exposure:
        c = [_clip((x ** 2.4 * 2 ** g.exposure) ** (1 / 2.4)) for x in c]
    c = [c[0] * (1 + 0.2 * g.temperature), c[1] * (1 - 0.2 * g.tint), c[2] * (1 - 0.2 * g.temperature)]
    c = [_clip(g.gain * (x + g.lift * (1 - x))) for x in c]
    c = [x ** (1 / g.gamma) for x in c]
    c = [(x - 0.5) * g.contrast + 0.5 for x in c]
    y = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    return tuple(_clip(y + (x - y) * g.saturation) for x in c)


def parse_cube(path: str) -> tuple[int, list]:
    """Read a 3D .cube file. Plain-language errors for anything unsupported."""
    size, table = 0, []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.split()
                if not p or p[0].startswith("#") or p[0] == "TITLE":
                    continue
                if p[0] == "LUT_3D_SIZE":
                    size = int(p[1])
                elif p[0] in ("DOMAIN_MIN", "DOMAIN_MAX"):
                    want = 0.0 if p[0] == "DOMAIN_MIN" else 1.0
                    if any(float(v) != want for v in p[1:4]):
                        raise GradeError("Only LUTs with the standard 0-1 domain are supported.")
                elif p[0] == "LUT_1D_SIZE":
                    raise GradeError("This is a 1D LUT. Choose a 3D .cube LUT.")
                else:
                    table.append((float(p[0]), float(p[1]), float(p[2])))
    except (OSError, ValueError, IndexError) as e:
        raise GradeError(f"The LUT file could not be read: {e}")
    if not 2 <= size <= 129 or len(table) != size ** 3:
        raise GradeError("The LUT file is incomplete or not a valid 3D .cube file.")
    return size, table


def sample_cube(size: int, table: list, rgb: tuple) -> tuple:
    """Trilinear lookup; .cube order has red changing fastest."""
    pos = [_clip(x) * (size - 1) for x in rgb]
    lo = [min(int(p), size - 2) for p in pos]
    fr = [p - i for p, i in zip(pos, lo)]
    out = [0.0, 0.0, 0.0]
    for corner in range(8):
        d = (corner & 1, corner >> 1 & 1, corner >> 2 & 1)
        w = 1.0
        for k in range(3):
            w *= fr[k] if d[k] else 1 - fr[k]
        if w:
            v = table[(lo[0] + d[0]) + size * (lo[1] + d[1]) + size * size * (lo[2] + d[2])]
            out = [o + w * x for o, x in zip(out, v)]
    return tuple(out)


def write_cube(g: Grade, path: str, size: int = LUT_SIZE) -> str:
    g.validate()
    look = parse_cube(g.lut_path) if g.lut_path and g.lut_strength else None
    with open(path, "w", encoding="ascii") as f:
        f.write(f"LUT_3D_SIZE {size}\n")
        for b in range(size):
            for gr in range(size):
                for r in range(size):
                    c = apply_pixel(g, (r / (size - 1), gr / (size - 1), b / (size - 1)))
                    if look:
                        t = sample_cube(*look, c)
                        c = tuple(_clip(a + (x - a) * g.lut_strength) for a, x in zip(c, t))
                    f.write("%.6f %.6f %.6f\n" % c)
    return path


def filter_chain(cube_path: str) -> str:
    """Explicit YUV<->RGB conversions around lut3d. Input and output are BT.709 limited-range yuv420p."""
    p = os.path.abspath(cube_path).replace("\\", "/").replace(":", "\\:")
    return ("scale=in_color_matrix=bt709:in_range=tv,format=gbrp,"
            f"lut3d=file='{p}':interp=tetrahedral,"
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
```

**`core/colormatch.py`**
```python
"""Statistical colour matching (V5): move each clip's colour statistics toward a reference clip."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .video_info import find_tool, popen_flags


class MatchError(Exception):
    pass


@dataclass(frozen=True)
class Stats:
    mean: tuple          # R, G, B in 0..1
    std: tuple


def measure(path: str, start: float, end: float, matrix: str = "bt709", samples: int = 8) -> Stats:
    """Sample frames evenly between start and end (use the clip's trim range)."""
    pixels = bytearray()
    for i in range(samples):
        t = start + (end - start) * (i + 0.5) / samples
        r = subprocess.run([find_tool("ffmpeg"), "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf",
                            f"scale=160:90:in_color_matrix={matrix},format=rgb24", "-f", "rawvideo", "-"],
                           capture_output=True, timeout=120, creationflags=popen_flags())
        pixels += r.stdout
    if not pixels:
        raise MatchError("No frames could be read from this clip.")
    mean, std = [], []
    for c in range(3):
        v = pixels[c::3]
        m = sum(v) / len(v)
        mean.append(m / 255)
        std.append((sum((x - m) ** 2 for x in v) / len(v)) ** 0.5 / 255)
    return Stats(tuple(mean), tuple(std))


def correction(target: Stats, reference: Stats, strength: float = 1.0) -> tuple:
    """(gain, offset) per channel for Grade.match. Gain is clamped so a flat or odd clip cannot be wrecked."""
    out = []
    for c in range(3):
        gain = reference.std[c] / target.std[c] if target.std[c] > 0.02 else 1.0
        gain = min(max(gain, 0.5), 2.0)
        offset = reference.mean[c] - gain * target.mean[c]
        out.append((1 + (gain - 1) * strength, offset * strength))
    return tuple(out)


def distance(a: Stats, b: Stats) -> float:
    """Mean absolute difference of the statistics, in 8-bit levels (0 = identical)."""
    return 255 * sum(abs(x - y) for x, y in zip(a.mean + a.std, b.mean + b.std)) / 6
```

**`tests/test_v5_foundation.py`**
```python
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
```

## 7. Tests and acceptance

- Keep every earlier suite green; add the 9 foundation tests.
- **Pipeline:** neutral grade gives a filter graph identical to V4; graded clips export with measured colours matching `apply_pixel` within
  4 levels; an SD clip and an HD clip with the same grade match; a transition between graded clips renders; J/L-cut timing unchanged.
- **Matching:** distance falls on a simulated cast; strength 0 changes nothing; a black clip does not crash or blow out.
- **Performance:** 1080p export with every clip graded takes no more than 3× the ungraded time (measured 2.5× for a single filter pass).
- **GUI:** sliders update the preview; reset; copy/apply to all; accept/revert; save and reopen a project with grades; missing LUT message.
- **Manual:** look at real footage on a calibrated or at least good display; phone and camera clips; skin tones.

**Done** when all Must items work, neutral grades leave output unchanged, and limitations are in the README.

## 8. Git

Inspect status first and preserve uncommitted work. Branch `feature/v5-colour` from V4. Commit the tested modules first, then engine,
preview, grade panel, matching. Do not merge or push without authorisation. Report branch, changed files, test counts, manual checks
still needed and launch commands.

---

# Coding Agent Prompt

Implement **Version 5** of the existing **Transition** app using this PRD. Deliver working code and tests, not a plan.

1. Inspect the repo and Git state; create `feature/v5-colour` from the V4 branch.
2. Apply the section 0 correction. Add the three files from section 6 and make the 9 tests pass.
3. Wire grading into the engine and prove that neutral grades leave the filter graph unchanged.
4. Build preview, grade panel, then matching. Keep colour maths in `core`; the UI only calls it.
5. Never apply an RGB filter to YUV video without the explicit conversions in `filter_chain()`.
6. Verify on real exports by measuring pixels, and benchmark at 1080p. State what you could not check.
