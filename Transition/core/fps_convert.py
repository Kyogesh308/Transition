"""Frame-rate conversion (V4). The speed of the video never changes: only the number of frames per second does."""
from __future__ import annotations

import os
import threading
from fractions import Fraction
from typing import Callable

from . import ffjob
from .video_info import VideoInfo

STANDARD, BLEND, MOTION = "standard", "blend", "motion"
METHODS = {STANDARD: "Standard (drop or repeat frames)", BLEND: "Smooth (blend neighbouring frames)",
           MOTION: "Motion-interpolated (very slow)"}
PRESETS = {"23.976": "24000/1001", "24": "24", "25": "25", "29.97": "30000/1001", "30": "30",
           "50": "50", "59.94": "60000/1001", "60": "60"}
MIN_FPS, MAX_FPS = 1.0, 120.0
MOTION_COST_720P = 23.0        # measured: 3 s of 720p took ~69 s (about 23x real time) on the development machine


def parse_fps(text: str) -> str:
    """'29.97', '24', '30000/1001' -> a rational string FFmpeg accepts. Raises ValueError with a plain message."""
    t = text.strip().lower().replace("fps", "").strip()
    if t in PRESETS:
        return PRESETS[t]
    try:
        f = Fraction(t)
    except (ValueError, ZeroDivisionError):
        raise ValueError("Enter a frame rate such as 24, 29.97 or 30000/1001.")
    if not (MIN_FPS <= float(f) <= MAX_FPS):
        raise ValueError(f"The frame rate must be between {MIN_FPS:g} and {MAX_FPS:g} fps.")
    f = f.limit_denominator(1001)
    return f"{f.numerator}/{f.denominator}" if f.denominator != 1 else str(f.numerator)


def fps_value(rate: str) -> float:
    return float(Fraction(rate))


def describe_change(src_fps: float, target: str) -> str:
    t = fps_value(target)
    if abs(t - src_fps) < 0.01:
        return "The video is already at this frame rate."
    if t < src_fps:
        return "Lowering the frame rate drops frames: smaller files, slightly less smooth motion."
    return "Raising the frame rate cannot add real detail. Standard repeats frames, Smooth blends them, Motion-interpolated invents new ones."


def build_filter(src_fps: float, target: str, method: str, duration: float) -> tuple[str, str | None]:
    """The -vf expression for a conversion, plus an optional note for the user."""
    if method == STANDARD:
        return f"fps={target}", None
    if method == BLEND:
        return f"framerate=fps={target}", None
    if method == MOTION:
        if fps_value(target) <= src_fps * 1.01:
            return f"fps={target}", "Motion interpolation only applies when raising the frame rate; Standard was used."
        # minterpolate loses its last frames (measured: 56 of 60) and its timestamps are irregular, so a time-based trim
        # keeps the wrong number of frames. Re-normalise with fps=, pad, then cut to the exact frame count.
        frames = int(round(duration * fps_value(target)))
        return (f"minterpolate=fps={target}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,fps={target},"
                f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames},setpts=PTS-STARTPTS"), None
    raise ValueError(method)


def slowness(method: str, width: int, height: int) -> float:
    """Rough 'x real time' for a warning dialog. Only Motion is slow; scale the measured figure by picture size."""
    return MOTION_COST_720P * (width * height) / (1280 * 720) if method == MOTION else 1.0


def convert(info: VideoInfo, out_path: str, target: str, method: str, on_progress: Callable[[float], None],
            cancel_event: threading.Event, quality=("medium", 18, "192k")) -> str:
    vf, _ = build_filter(info.fps, target, method, info.duration)
    preset, crf, abr = quality
    args = ["-i", info.path, "-map", "0:v:0"] + (["-map", "0:a:0"] if info.has_audio else []) + [
        "-vf", vf, "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if info.has_audio:
        args += ["-c:a", "aac", "-b:a", abr]
    args += ["-movflags", "+faststart"]
    return ffjob.run_ffmpeg(args, out_path, info.duration, on_progress, cancel_event, "mp4")
