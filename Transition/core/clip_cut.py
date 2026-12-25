"""Cut a clip into separate files from a CutList (V4).

precise : re-encodes (H.264 + AAC) -> frame-accurate, picture and sound exactly the same length.
fast    : stream copy -> near-instant and lossless, but not frame-exact: it can include a few extra frames and the
          audio/video lengths can differ by ~0.1 s (measured), and on camera footage it snaps to keyframes.
"""
from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable

from . import ffjob
from .cutlist import CutList, Segment
from .video_info import VideoInfo, find_tool, popen_flags

PRECISE, FAST = "precise", "fast"
CUT_QUALITY = ("medium", 18, "192k")                 # x264 preset, CRF, audio bitrate: visually transparent for a cut
FORMAT_BY_EXT = {".mp4": "mp4", ".m4v": "mp4", ".mov": "mov", ".mkv": "matroska", ".webm": "webm", ".avi": "avi"}


def unique_path(path: str) -> str:
    """Never overwrite: foo.mp4 -> foo_v2.mp4 -> foo_v3.mp4 ..."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}_v{n}{ext}"):
        n += 1
    return f"{stem}_v{n}{ext}"


def part_path(src: str, out_dir: str, index: int, mode: str) -> str:
    stem, ext = os.path.splitext(os.path.basename(src))
    ext = ext.lower() if mode == FAST and ext.lower() in FORMAT_BY_EXT else ".mp4"
    return unique_path(os.path.join(out_dir, f"{stem}_part{index}{ext}"))


@dataclass
class FastPart:
    seg_id: int
    requested_start: float
    actual_start: float          # the keyframe the copy really starts on (never later than requested)
    end: float

    @property
    def shift(self) -> float:
        return self.requested_start - self.actual_start


def keyframes(path: str) -> list[float]:
    """Times (s) of the video's keyframes, ascending. Decodes keyframes only, so it is quick."""
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return [0.0]
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey", "-show_entries",
                        "frame=best_effort_timestamp_time", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=300, creationflags=popen_flags())
    times = sorted({float(x.split(",")[0]) for x in r.stdout.split() if x.split(",")[0].replace(".", "", 1).lstrip("-").isdigit()})
    return times or [0.0]


def snap_to_keyframe(t: float, kfs: list[float]) -> float:
    """Stream copy can only start on a keyframe: the latest one at or before t."""
    return max([k for k in kfs if k <= t + 0.001] or [0.0])


def fast_plan(info: VideoInfo, cuts: CutList, segment_ids: list[int] | None = None,
              kfs: list[float] | None = None) -> list[FastPart]:
    """What a fast (copy) save would really produce, so the UI can show 'starts 2.5 s earlier than you chose'."""
    kfs = kfs if kfs is not None else keyframes(info.path)
    out = []
    for s in cuts.segments:
        if (s.id in segment_ids) if segment_ids is not None else s.kept:
            a, b = cuts.time_range(s)
            out.append(FastPart(s.id, a, snap_to_keyframe(a, kfs), b))
    return out


def cut_args(src: str, start: float, end: float, mode: str, has_audio: bool, quality=CUT_QUALITY) -> list[str]:
    args = ["-ss", f"{start:.6f}", "-to", f"{end:.6f}", "-i", src, "-map", "0:v:0"]
    if has_audio:
        args += ["-map", "0:a:0"]
    if mode == FAST:
        return args + ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    preset, crf, abr = quality
    args += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if has_audio:
        args += ["-c:a", "aac", "-b:a", abr]
    return args + ["-movflags", "+faststart"]


def cut_segments(info: VideoInfo, cuts: CutList, out_dir: str, mode: str, on_progress: Callable[[float], None],
                 cancel_event: threading.Event, segment_ids: list[int] | None = None, quality=CUT_QUALITY) -> list[str]:
    """Save the chosen segments (default: every kept one) as separate files. Returns the files written.
    Files already finished stay if the job is cancelled part-way; the unfinished one is removed."""
    if mode not in (PRECISE, FAST):
        raise ValueError(mode)
    wanted = [s for s in cuts.segments if (s.id in segment_ids if segment_ids is not None else s.kept)]
    if not wanted:
        raise ffjob.ExportError("There is nothing to save: every part is discarded.")
    order = {s.id: i + 1 for i, s in enumerate(cuts.segments)}      # part numbers are stable positions in the clip
    if mode == FAST:
        spans = [(p.seg_id, p.actual_start, p.end) for p in fast_plan(info, cuts, [s.id for s in wanted])]
    else:
        spans = [(s.id, *cuts.time_range(s)) for s in wanted]
    total = sum(b - a for _, a, b in spans)
    done, written = 0.0, []
    for seg_id, a, b in spans:
        out = part_path(info.path, out_dir, order[seg_id], mode)
        fmt = "mp4" if mode == PRECISE else FORMAT_BY_EXT[os.path.splitext(out)[1]]
        base = done
        ffjob.run_ffmpeg(cut_args(info.path, a, b, mode, info.has_audio, quality), out, b - a,
                         lambda f, base=base, span=b - a: on_progress(min((base + f * span) / total, 1.0)),
                         cancel_event, fmt)
        written.append(out); done += b - a
    return written
