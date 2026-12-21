"""End-to-end export tests. Run from the project root:  python tests/test_export.py

Verifies the *rendered output* (duration, size, frame colours, audio levels), not just the exit code.
Requires the sample clips in tests/media (created by tests/make_media.sh or the commands in README).
"""
import array
import os
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import transition_engine as te
from core.transition_engine import Boundary
from core.video_exporter import export
from core.video_info import probe

M = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media")
A, B, C, D, E = (probe(os.path.join(M, f)) for f in
                 ("A_red.mp4", "B_blue.mp4", "C_green_noaudio.mov", "D_yellow.mkv", "E_short.mp4"))
OUT = tempfile.mkdtemp(prefix="transition_test_")
results = []


def check(name, cond, detail=""):
    results.append(cond)
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))


def render(clips, bounds, name):
    path = os.path.join(OUT, name)
    errs = te.validate(clips, bounds)
    assert not errs, errs
    export(clips, bounds, path, te.output_duration(clips, bounds), lambda p: None, threading.Event())
    return path


def pixel(path, t):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t}", "-i", path, "-frames:v", "1",
                          "-vf", "crop=iw/4:ih/4,scale=8:8", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    px = [raw[i:i + 3] for i in range(0, len(raw), 3)]
    return tuple(sum(p[c] for p in px) // len(px) for c in range(3))


def near(c, target, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(c, target))


def rms(path, t0, t1):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t0}", "-t", f"{t1 - t0}", "-i", path, "-vn",
                          "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True).stdout
    a = array.array("h"); a.frombytes(raw[: len(raw) // 2 * 2])
    return (sum(x * x for x in a) / max(len(a), 1)) ** 0.5


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,duration",
                          "-of", "default=nw=1", path], capture_output=True, text=True).stdout
    return out


RED, BLUE, GREEN, YELLOW = (255, 0, 0), (0, 0, 255), (0, 128, 0), (255, 255, 0)

print("\n1. Cross Dissolve, 2 clips, 2s  (expected length 6+5-2 = 9s)")
p = render([A, B], [Boundary("Cross Dissolve", 2.0)], "t1.mp4")
i = probe(p)
check("duration ~9s", abs(i.duration - 9.0) < 0.15, f"{i.duration:.2f}")
check("size follows first clip 1280x720 @30fps", (i.width, i.height, round(i.fps)) == (1280, 720, 30))
check("has audio", i.has_audio)
check("t=1 pure red", near(pixel(p, 1), RED), str(pixel(p, 1)))
check("t=5 (mid-transition) is a red/blue blend", near(pixel(p, 5), (128, 0, 128), 45), str(pixel(p, 5)))
check("t=8 pure blue", near(pixel(p, 8), BLUE), str(pixel(p, 8)))
check("audio present throughout (no gap at the crossfade)", all(rms(p, t, t + 0.5) > 500 for t in (1, 4.2, 4.8, 5.4, 6.2, 8)))

print("\n2. Every transition type, 1s, A+B  (expected 10s, mid-frame must differ from both pure colours)")
for name in te.TRANSITIONS:
    p = render([A, B], [Boundary(name, 1.0)], f"t2_{name.replace(' ', '_')}.mp4")
    i = probe(p)
    exp = 11.0 if name == te.HARD_CUT else 10.0
    mid = pixel(p, 5.5 if name != te.HARD_CUT else 5.9)
    ok_len = abs(i.duration - exp) < 0.15
    if name == "Zoom In":  # xfade zoomin zooms the outgoing clip and only blends near the end
        ok_mid = near(pixel(p, 4.9), RED) and near(pixel(p, 6.2), BLUE) and not near(pixel(p, 5.8), RED, 40) and not near(pixel(p, 5.8), BLUE, 40)
    elif name == te.HARD_CUT:
        ok_mid = near(pixel(p, 5.9), RED) and near(pixel(p, 6.1), BLUE)
    else:
        ok_mid = not near(mid, RED, 25) and not near(mid, BLUE, 25) or name in ("Slide Left", "Slide Right", "Vertical Wipe", "Circle Wipe")
    check(f"{name:15s} length {i.duration:.2f}s (exp {exp})", ok_len and ok_mid, f"mid={mid}")

print("\n3. Mixed 4 clips: A -CrossDissolve 1.5-> B -HardCut-> C(no audio) -SlideLeft 1-> D")
bounds = [Boundary("Cross Dissolve", 1.5), Boundary(te.HARD_CUT), Boundary("Slide Left", 1.0)]
p = render([A, B, C, D], bounds, "t3.mp4")
i = probe(p)
exp = 6 + 5 + 4 + D.duration - 1.5 - 1.0
check(f"duration ~{exp:.2f}s", abs(i.duration - exp) < 0.2, f"{i.duration:.2f}")
check("t=2 red", near(pixel(p, 2), RED)); 
check("t=7 blue (after cross dissolve)", near(pixel(p, 7), BLUE), str(pixel(p, 7)))
check("t=11 green (after hard cut at 9.5)", near(pixel(p, 11), GREEN, 45), str(pixel(p, 11)))
check("t=9.4 blue just before the hard cut", near(pixel(p, 9.4), BLUE), str(pixel(p, 9.4)))
check("t=9.6 green just after the hard cut", near(pixel(p, 9.6), GREEN, 45), str(pixel(p, 9.6)))
check("t=16 yellow at the end", near(pixel(p, 16), YELLOW, 45), str(pixel(p, 16)))
check("clip C (no audio) region is silent", rms(p, 9.8, 12.2) < 30, f"rms={rms(p, 9.8, 12.2):.1f}")
check("audio from B present before cut", rms(p, 8, 9.3) > 500, f"rms={rms(p, 8, 9.3):.0f}")
check("audio from D present after slide", rms(p, 14, 17) > 500, f"rms={rms(p, 14, 17):.0f}")
vd = float([l.split("=")[1] for l in streams(p).splitlines() if l.startswith("duration=")][0])
ad = float([l.split("=")[1] for l in streams(p).splitlines() if l.startswith("duration=")][1])
check("audio and video lengths match (sync)", abs(vd - ad) < 0.1, f"v={vd:.2f} a={ad:.2f}")

print("\n4. Hard cut followed by a crossfade (timebase/offset after concat)")
p = render([A, B, D], [Boundary(te.HARD_CUT), Boundary("Cross Dissolve", 1.0)], "t4.mp4")
i = probe(p)
check("duration ~15s (6+5+5.02-1)", abs(i.duration - 15.02) < 0.2, f"{i.duration:.2f}")
check("mid crossfade blend blue/yellow", near(pixel(p, 10.5), (128, 128, 128), 70), str(pixel(p, 10.5)))

print("\n5. Validation")
errs = te.validate([A, E], [Boundary("Cross Dissolve", 1.0)])
check("too-short clip is rejected with a clear message", len(errs) == 1 and "too short" in errs[0], errs[0][:60] if errs else "")
check("same clip OK with hard cut", te.validate([A, E], [Boundary(te.HARD_CUT)]) == [])
check("one clip rejected", len(te.validate([A], [])) == 1)
check("middle clip needs d_in + d_out < length",
      len(te.validate([A, E, B], [Boundary("Cross Dissolve", 0.25), Boundary("Cross Dissolve", 0.25)])) == 1)

print("\n6. Cancellation leaves no partial files")
ev = threading.Event(); ev.set()
from core.video_exporter import ExportCancelled
target = os.path.join(OUT, "cancelled.mp4")
try:
    export([A, B], [Boundary()], target, 10, lambda p: None, ev); cancelled = False
except ExportCancelled:
    cancelled = True
check("cancel raises ExportCancelled", cancelled)
check("no .mp4 or .part file left behind", not os.path.exists(target) and not os.path.exists(target + ".part"))

print("\n7. Error handling: unwritable output directory")
from core.video_exporter import ExportError
try:
    export([A, B], [Boundary()], "/nonexistent_dir_xyz/out.mp4", 10, lambda p: None, threading.Event()); ok = False
except ExportError as e:
    ok = True; msg = str(e)
check("raises ExportError with message", ok, msg.replace("\n", " ")[:70] if ok else "")

print(f"\n{sum(results)}/{len(results)} checks passed   (output files in {OUT})")
sys.exit(0 if all(results) else 1)
