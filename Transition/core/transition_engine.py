"""Builds the FFmpeg filter graph and command for a sequence of clips + transitions."""
from __future__ import annotations

from dataclasses import dataclass

from .video_info import VideoInfo, format_duration

HARD_CUT = "Hard Cut"

# UI name -> FFmpeg xfade transition name (None = plain concatenation)
TRANSITIONS: dict[str, str | None] = {
    "Cross Dissolve": "fade",
    "Fade to Black": "fadeblack",
    "Flash to White": "fadewhite",
    "Slide Left": "slideleft",
    "Slide Right": "slideright",
    "Vertical Wipe": "wipeup",
    "Zoom In": "zoomin",
    "Circle Wipe": "circleopen",
    "Blur": "hblur",
    HARD_CUT: None,
}

DEFAULT_TRANSITION = "Cross Dissolve"
MIN_DURATION, MAX_DURATION, DEFAULT_DURATION, STEP = 0.25, 5.0, 1.0, 0.25
AUDIO_RATE = 48000


@dataclass
class Boundary:
    name: str = DEFAULT_TRANSITION
    duration: float = DEFAULT_DURATION

    @property
    def effective(self) -> float:
        """Overlap in seconds (0 for a hard cut)."""
        return 0.0 if self.name == HARD_CUT else self.duration


def validate(clips: list[VideoInfo], boundaries: list[Boundary]) -> list[str]:
    """Return plain-language problems; empty list means the sequence can be exported."""
    errors: list[str] = []
    if len(clips) < 2:
        return ["Add at least two videos before creating a combined video."]
    if len(boundaries) != len(clips) - 1:
        return ["Internal error: transition settings do not match the clip sequence."]
    for b in boundaries:
        if b.name not in TRANSITIONS:
            errors.append(f"Unknown transition '{b.name}'.")
        elif b.effective and not (MIN_DURATION - 1e-9 <= b.duration <= MAX_DURATION + 1e-9):
            errors.append(f"Transition durations must be between {MIN_DURATION} and {MAX_DURATION} seconds.")
    if errors:
        return errors
    for i, clip in enumerate(clips):
        d_in = boundaries[i - 1].effective if i > 0 else 0.0
        d_out = boundaries[i].effective if i < len(boundaries) else 0.0
        if d_in + d_out > 0 and d_in + d_out >= clip.duration - 0.05:
            errors.append(
                f"“{clip.name}” is only {clip.duration:.2f}s long, which is too short for its "
                f"transitions ({d_in + d_out:.2f}s of overlap in total). Shorten the transition "
                f"duration or choose Hard Cut."
            )
    return errors


def output_duration(clips: list[VideoInfo], boundaries: list[Boundary]) -> float:
    return sum(c.duration for c in clips) - sum(b.effective for b in boundaries)


def _target_format(clips: list[VideoInfo]) -> tuple[int, int, str]:
    """Output size/frame rate follow the first clip (even dimensions, fps capped at 60)."""
    first = clips[0]
    w, h = first.width - first.width % 2, first.height - first.height % 2
    fps = first.fps_str if first.fps <= 60 else "60"
    return max(w, 2), max(h, 2), fps


# Source colour description for the `colorspace` filter. (The `scale` filter cannot convert YUV
# matrices, so without this an SD/BT.601 clip would turn visibly off-colour in a BT.709 output.)
_SRC_COLOR = {
    "bt601": "ispace=smpte170m:iprimaries=smpte170m:itrc=smpte170m",
    "bt2020": "ispace=bt2020ncl:iprimaries=bt2020:itrc=bt709",
}


def _to_bt709(c: VideoInfo) -> str:
    src = _SRC_COLOR.get(c.color_matrix)
    if not src:
        return ""  # already BT.709 (or HD without a tag, which players treat as BT.709)
    return f"colorspace=space=bt709:trc=bt709:primaries=bt709:range=tv:format=yuv420p:irange=tv:{src},"


def build_filter_graph(clips: list[VideoInfo], boundaries: list[Boundary]) -> str:
    W, H, fps = _target_format(clips)
    parts: list[str] = []
    for i, c in enumerate(clips):
        d = f"{c.duration:.6f}"
        parts.append(
            f"[{i}:v:0]scale={W}:{H}:force_original_aspect_ratio=decrease:out_range=tv,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p,"
            f"{_to_bt709(c)}setpts=PTS-STARTPTS,trim=duration={d},setpts=PTS-STARTPTS,settb=AVTB[v{i}]"
        )
        fmt = f"aformat=sample_fmts=fltp:sample_rates={AUDIO_RATE}:channel_layouts=stereo"
        if c.has_audio:
            parts.append(
                f"[{i}:a:0]aresample={AUDIO_RATE},{fmt},asetpts=PTS-STARTPTS,"
                f"apad,atrim=duration={d},asetpts=PTS-STARTPTS[a{i}]"
            )
        else:  # silent clip: synthesise silence of the same length so sync is preserved
            parts.append(
                f"anullsrc=r={AUDIO_RATE}:cl=stereo,{fmt},atrim=duration={d},asetpts=PTS-STARTPTS[a{i}]"
            )

    cur_v, cur_a, total = "v0", "a0", clips[0].duration
    for i in range(1, len(clips)):
        b = boundaries[i - 1]
        nv, na = f"cv{i}", f"ca{i}"
        xname = TRANSITIONS[b.name]
        if xname is None:
            parts.append(f"[{cur_v}][{cur_a}][v{i}][a{i}]concat=n=2:v=1:a=1[{nv}raw][{na}]")
            parts.append(f"[{nv}raw]fps={fps},settb=AVTB[{nv}]")
            total += clips[i].duration
        else:
            offset = total - b.duration
            parts.append(
                f"[{cur_v}][v{i}]xfade=transition={xname}:duration={b.duration:.6f}:offset={offset:.6f}[{nv}]"
            )
            parts.append(f"[{cur_a}][a{i}]acrossfade=d={b.duration:.6f}:c1=tri:c2=tri[{na}]")
            total += clips[i].duration - b.duration
        cur_v, cur_a = nv, na
    parts.append(f"[{cur_v}]null[vout]")
    parts.append(f"[{cur_a}]anull[aout]")
    return ";".join(parts)


def build_command(ffmpeg: str, clips: list[VideoInfo], boundaries: list[Boundary],
                  temp_output: str) -> list[str]:
    cmd = [ffmpeg, "-hide_banner", "-y", "-nostdin"]
    for c in clips:
        cmd += ["-i", c.path]
    cmd += [
        "-filter_complex", build_filter_graph(clips, boundaries),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE),
        "-movflags", "+faststart",
        "-f", "mp4", "-progress", "pipe:1", "-nostats", temp_output,
    ]
    return cmd


def summary(clips: list[VideoInfo], boundaries: list[Boundary]) -> str:
    return format_duration(output_duration(clips, boundaries))
