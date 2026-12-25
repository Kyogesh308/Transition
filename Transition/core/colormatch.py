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
