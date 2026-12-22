"""Video metadata extraction using FFprobe, plus FFmpeg availability checks."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from fractions import Fraction


class VideoError(Exception):
    """A user-presentable problem with a video file."""


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    fps_str: str  # rational such as "30000/1001", ready for FFmpeg
    has_audio: bool
    video_codec: str
    color_matrix: str = "bt709"  # matrix used to interpret this clip's YUV values

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def popen_flags() -> int:
    """Hide console windows on Windows."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def find_tool(name: str) -> str | None:
    return shutil.which(name)


def missing_tools() -> list[str]:
    return [t for t in ("ffmpeg", "ffprobe") if not find_tool(t)]


def _parse_rate(value: str | None) -> Fraction | None:
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        f = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def _color_matrix(tag: str | None, height: int) -> str:
    """Map an ffprobe colour-space tag to a swscale matrix name.
    Untagged video follows the convention players use: SD is BT.601, HD is BT.709."""
    tag = (tag or "").lower()
    if tag == "bt709":
        return "bt709"
    if tag in ("smpte170m", "bt470bg", "bt601"):
        return "bt601"
    if tag.startswith("bt2020"):
        return "bt2020"
    return "bt601" if height < 720 else "bt709"


def probe(path: str) -> VideoInfo:
    """Inspect a file. Raises VideoError with a plain-language message on failure."""
    if not os.path.isfile(path):
        raise VideoError("The file could not be found.")
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        raise VideoError("FFprobe is not installed.")
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=60, creationflags=popen_flags(),
        )
    except subprocess.TimeoutExpired:
        raise VideoError("Reading the file took too long.")
    if proc.returncode != 0:
        raise VideoError("The file is not a readable video (it may be corrupted or unsupported).")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise VideoError("The file could not be analysed.")

    streams = data.get("streams", [])
    video = next((s for s in streams
                  if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise VideoError("The file contains no video stream.")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)

    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    if w <= 0 or h <= 0:
        raise VideoError("The video has invalid dimensions.")
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(float(sd["rotation"]))
    if not rotation:
        try:
            rotation = int(video.get("tags", {}).get("rotate", 0))
        except (TypeError, ValueError):
            rotation = 0
    if abs(rotation) % 180 == 90:
        w, h = h, w

    rate = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate")) or Fraction(30)

    duration = 0.0
    for src in (video.get("duration"), data.get("format", {}).get("duration")):
        try:
            duration = float(src)
        except (TypeError, ValueError):
            continue
        if duration > 0:
            break
    if duration <= 0:
        raise VideoError("The video has no measurable duration (it may be an image or damaged).")

    return VideoInfo(
        path=path, color_matrix=_color_matrix(video.get("color_space"), h), duration=duration, width=w, height=h, fps=float(rate),
        fps_str=f"{rate.numerator}/{rate.denominator}", has_audio=has_audio,
        video_codec=video.get("codec_name", "unknown"),
    )


def format_duration(seconds: float) -> str:
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def probe_audio(path: str) -> float:
    """Return audio duration in seconds, or raise VideoError if unreadable or has no audio stream."""
    if not os.path.isfile(path):
        raise VideoError(f"Audio file not found: {path}")
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        raise VideoError("FFprobe is not installed or not on your PATH.")
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path],
            capture_output=True, text=True, timeout=10, creationflags=popen_flags(),
        )
    except Exception as e:
        raise VideoError(f"Could not inspect audio file: {e}")
    if r.returncode != 0:
        raise VideoError("The audio file could not be read.")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise VideoError("The audio file metadata could not be parsed.")
    streams = data.get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio is None:
        raise VideoError("The file contains no audio stream.")
    for src in (audio.get("duration"), data.get("format", {}).get("duration")):
        try:
            d = float(src)
            if d > 0:
                return d
        except (TypeError, ValueError):
            continue
    raise VideoError("The audio file has no measurable duration.")
