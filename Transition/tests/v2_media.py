"""Sample clips + measurement helpers for the V2 render tests.

Each 10 s clip encodes its own timeline, so the *output* can be inspected to see which source second is on
screen / audible at any moment:
  picture : source second k is a flat colour whose R (clip A) or B (clip B) channel is 10 + 25*k
  sound   : source second k is a tone of 200+100k Hz (clip A) or 1500+100k Hz (clip B)
"""
import math
import os
import struct
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.join(HERE, "media_v2")
RATE = 16000
HD = "format=rgb24"
TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def _make(path, kind, size, fps, dur, audio=True, tone_base=200, sr=48000, layout="stereo"):
    rgb = {"A": "r='10+25*floor(T)':g=0:b=0", "B": "r=0:g=0:b='10+25*floor(T)'",
           "C": "r=0:g='10+25*floor(T)':b=0"}[kind]
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"nullsrc=s={size}:r={fps}:d={dur},format=gbrp,geq={rgb},format=rgb24"]
    if audio:
        cmd += ["-f", "lavfi", "-i",
                f"aevalsrc='0.5*sin(2*PI*({tone_base}+100*floor(t))*t)':s={sr}:d={dur}:c={layout}"]
    cmd += ["-vf", "colorspace=all=bt709:iall=bt709:format=yuv420p:range=tv"] + TAGS
    cmd += ["-c:v", "libx264", "-preset", "veryfast"] + (["-c:a", "aac", "-b:a", "192k"] if audio else []) + [path]
    _run(cmd)


def ensure_media():
    os.makedirs(MEDIA, exist_ok=True)
    spec = {
        "A.mp4": ("A", "640x360", 30, 10, True, 200),
        "B.mp4": ("B", "640x360", 30, 10, True, 1500),
        "C_noaudio.mp4": ("C", "640x360", 30, 10, False, 0),
        "Bsmall.mp4": ("B", "320x240", 25, 10, True, 1500),     # different size / frame rate than A
        "A_short.mp4": ("A", "640x360", 30, 3, True, 200),
    }
    for name, (kind, size, fps, dur, audio, base) in spec.items():
        p = os.path.join(MEDIA, name)
        if not os.path.exists(p):
            _make(p, kind, size, fps, dur, audio, base)
    extra = {  # textured pictures (geometry/blur effects) and continuous tones (click tests)
        "T1.mp4": ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=6"],
        "T2.mp4": ["-f", "lavfi", "-i", "smptebars=s=640x360:r=30:d=6", "-f", "lavfi", "-i", "sine=f=660:r=48000:d=6"],
    }
    for name, inputs in extra.items():
        p = os.path.join(MEDIA, name)
        if not os.path.exists(p):
            _run(["ffmpeg", "-v", "error", "-y"] + inputs + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                                                              "-b:a", "192k", "-shortest", p])
        spec[name] = None
    return {n: os.path.join(MEDIA, n) for n in spec}


# ---------------------------------------------------------------------------------- measurement
def frame_rgb(path, t):
    """Average RGB of the centre of the frame at time t."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                          "-vf", "crop=iw/4:ih/4,scale=4:4", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    px = [raw[i:i + 3] for i in range(0, len(raw), 3)]
    return tuple(sum(p[c] for p in px) / len(px) for c in range(3))


_PALETTE = {}


def _palette(clip):
    """Measured centre colour of each source second (the generator's colour ramp is not exactly linear)."""
    if clip not in _PALETTE:
        name = {"A": "A.mp4", "B": "B.mp4", "C": "C_noaudio.mp4"}[clip]
        ch = {"A": 0, "B": 2, "C": 1}[clip]
        _PALETTE[clip] = [frame_rgb(os.path.join(MEDIA, name), k + 0.5)[ch] for k in range(10)]
    return _PALETTE[clip]


def picture_second(path, t):
    """(clip, source second) shown at output time t, matched against the measured source colours.
    Returns None when the frame is not a clean frame of one clip (e.g. mid-dissolve)."""
    rgb = frame_rgb(path, t)
    best = None
    for clip, ch in (("A", 0), ("B", 2), ("C", 1)):
        others = [rgb[c] for c in range(3) if c != ch]
        if rgb[ch] < max(others) + 15:
            continue
        pal = _palette(clip)
        k = min(range(10), key=lambda i: abs(pal[i] - rgb[ch]))
        if abs(pal[k] - rgb[ch]) < 9 and (best is None or rgb[ch] > best[2]):
            best = (clip, k, rgb[ch])
    return best[:2] if best else None


def pcm(path, t0, t1):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", path,
                          "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True).stdout
    return struct.unpack(f"<{len(raw) // 2}h", raw[: len(raw) // 2 * 2])


def tone_level(samples, freq):
    """Amplitude (0..32767) of a pure tone at ``freq`` Hz (Goertzel)."""
    n = len(samples)
    if n == 0:
        return 0.0
    k = 2 * math.cos(2 * math.pi * freq / RATE)
    s1 = s2 = 0.0
    w = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]   # Hann window
    for x, wi in zip(samples, w):
        s0 = x * wi + k * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - k * s1 * s2
    return 2 * math.sqrt(max(power, 0)) / (n * 0.5)


def audio_second(path, t, clip, win=0.2):
    """Which source second of ``clip`` is audible at output time t (strongest matching tone), and its level."""
    s = pcm(path, t - win / 2, t + win / 2)
    base = 200 if clip == "A" else 1500
    best = max(range(10), key=lambda k: tone_level(s, base + 100 * k))
    return best, tone_level(s, base + 100 * best)


def level(path, t, clip, win=0.2):
    return audio_second(path, t, clip, win)[1]


def duration(path, stream="v"):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    return float(out)


def gray_vec(path, t, size="64x36"):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf",
                          f"scale={size},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    return list(raw)


def mad(a, b):
    """Mean absolute difference between two frames (0..255)."""
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def sharpness(vec, width=64):
    """Mean horizontal gradient magnitude: lower = blurrier."""
    rows = [vec[i:i + width] for i in range(0, len(vec), width)]
    return sum(abs(r[i + 1] - r[i]) for r in rows for i in range(width - 1)) / (len(rows) * (width - 1))
