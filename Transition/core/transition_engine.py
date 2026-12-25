"""Builds the FFmpeg command for a Project (clips + per-boundary settings) from a validated Plan.

All timing comes from ``core.timeline.plan``; this module only translates segments into FFmpeg filters.
It contains no UI code and no timing decisions.
"""
from __future__ import annotations

import copy
import os
import tempfile
from dataclasses import dataclass, field

from . import effects as fx
from .fonts import default_font, escape_filter_path
from .looks import look_filter
from .music import MusicSpec, music_graph
from .presets import DEFAULT_QUALITY, DEFAULT_RESOLUTION, QUALITIES, RESOLUTIONS, target_size
from .timeline import AudioMode, BoundarySpec, ClipSpec, Plan, SeqOptions, plan as make_plan, EMPHASIS_LEN
from .titles import overlay_filter, title_filter
from .video_info import VideoInfo

AUDIO_RATE = 48000
EXPORT_QUALITY = ("medium", "20")
PREVIEW_QUALITY = ("ultrafast", "30")


@dataclass
class OutputOptions:
    quality: str = DEFAULT_QUALITY
    resolution: str = DEFAULT_RESOLUTION
    loudnorm: bool = False
    target_fps: str | None = None
    fps_method: str = "standard"


@dataclass
class Project:
    clips: list[ClipSpec]
    bounds: list[BoundarySpec]
    seq: SeqOptions = field(default_factory=SeqOptions)
    music: MusicSpec | None = None
    subtitles: str | None = None
    output: OutputOptions = field(default_factory=OutputOptions)

    def plan(self) -> Plan:
        p = make_plan(self.clips, self.bounds)
        if p.ok:
            _check_sequence_fades(self, p)
        return p


def _check_sequence_fades(project: Project, p: Plan) -> None:
    from .timeline import Note
    for name, v in (("fade-in", project.seq.fade_in), ("fade-out", project.seq.fade_out)):
        if v < 0 or v > p.total / 2:
            p.notes.append(Note("error", f"The {name} ({v:.2f}s) must be between 0 and half the video length "
                                         f"({p.total / 2:.2f}s)."))


def output_format(project: Project, max_height: int | None = None) -> tuple[int, int, str, float]:
    """Output size / frame rate follow the first clip (even dimensions, fps capped at 60; preview: <=480p, <=30fps)."""
    first: VideoInfo = project.clips[0].info
    w, h = first.width - first.width % 2, first.height - first.height % 2
    fps_str, fps = (first.fps_str, first.fps) if first.fps <= 60 else ("60", 60.0)
    if max_height:
        if h > max_height:
            w = max(2, int(round(w * max_height / h / 2)) * 2); h = max_height
        if fps > 30:
            fps_str, fps = "30", 30.0
    return max(w, 2), max(h, 2), fps_str, fps


# Source colour description for the `colorspace` filter. (`scale` cannot convert YUV matrices, so without
# this an SD/BT.601 clip would turn visibly off-colour in a BT.709 output.)
_SRC_COLOR = {
    "bt601": "ispace=smpte170m:iprimaries=smpte170m:itrc=smpte170m",
    "bt2020": "ispace=bt2020ncl:iprimaries=bt2020:itrc=bt709",
}


def _to_bt709(c: VideoInfo) -> str:
    src = _SRC_COLOR.get(c.color_matrix)
    if not src:
        return ""
    return f"colorspace=space=bt709:trc=bt709:primaries=bt709:range=tv:format=yuv420p:irange=tv:{src},"


def build_filter_graph(project: Project, p: Plan, max_height: int | None = None) -> str:
    W, H, fps, fps_f = output_format(project, max_height)
    ctx = fx.RenderCtx(W, H, fps_f)
    n = len(project.clips)
    parts: list[str] = []

    visuals = [b.effect().build(b.all_params(), ctx) for b in project.bounds]

    # ---------------------------------------------------------------- picture: one normalised segment per clip
    for s in p.video:
        info: VideoInfo = project.clips[s.clip].info
        i = s.clip
        extra = ""
        if i > 0 and visuals[i - 1].in_filter:          # e.g. zoom out: the incoming clip settles over its first seconds
            extra += visuals[i - 1].in_filter(ctx, s.length, p.overlaps[i - 1]) + ","
        if i < n - 1 and visuals[i].out_filter:         # e.g. zoom in: the outgoing clip pushes in over its last seconds
            extra += visuals[i].out_filter(ctx, s.length, p.overlaps[i]) + ","
        parts.append(
            f"[{s.clip}:v:0]trim=start={s.src_in:.6f}:end={s.src_out:.6f},setpts=PTS-STARTPTS,"
            f"scale={W}:{H}:force_original_aspect_ratio=decrease:out_range=tv,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p,"
            f"{_to_bt709(info)}setpts=PTS-STARTPTS,{extra}trim=duration={s.length:.6f},setpts=PTS-STARTPTS,"
            f"settb=AVTB[v{s.clip}]")

    # ---------------------------------------------------------------- picture: join the segments
    cur = "v0"
    windows = []   # (centre, length, builder) for overlay-style effects, applied after the join
    for i in range(1, n):
        b = project.bounds[i - 1]
        vis = visuals[i - 1]
        nxt = f"cv{i}"
        if vis.kind == "cut":
            parts.append(f"[{cur}][v{i}]concat=n=2:v=1:a=0[{nxt}raw]")
            parts.append(f"[{nxt}raw]fps={fps},settb=AVTB[{nxt}]")
            centre = p.video[i].tl_start
        else:
            dv = p.overlaps[i - 1]
            parts.append(f"[{cur}][v{i}]xfade={vis.xfade}:duration={dv:.6f}:offset={p.video[i].tl_start:.6f}[{nxt}]")
            centre = p.video[i].tl_start + dv / 2
        if vis.window:
            windows.append((centre, b.duration, vis.window))
        cur = nxt

    # ---------------------------------------------------------------- picture: overlay / blur windows
    for k, (centre, length, builder) in enumerate(windows):
        w0, w1 = max(0.0, centre - length / 2), min(p.total, centre + length / 2)
        if w1 - w0 < 0.1:
            continue
        has_pre, has_post = w0 > 0.04, w1 < p.total - 0.04
        outs = ([f"w{k}pre"] if has_pre else []) + [f"w{k}mid"] + ([f"w{k}post"] if has_post else [])
        raw = [f"w{k}r{j}" for j in range(len(outs))]
        parts.append(f"[{cur}]split={len(outs)}" + "".join(f"[{r}]" for r in raw))
        idx = 0
        if has_pre:
            parts.append(f"[{raw[idx]}]trim=end={w0:.6f},setpts=PTS-STARTPTS[{outs[idx]}]"); idx += 1
        parts.append(f"[{raw[idx]}]trim=start={w0:.6f}:end={w1:.6f},setpts=PTS-STARTPTS,settb=AVTB[w{k}in]"); idx += 1
        parts += builder(f"w{k}in", f"w{k}fx", ctx, w1 - w0, f"w{k}_")
        # pad then trim so a processed window always has exactly the original number of frames (no lost frame)
        parts.append(f"[w{k}fx]fps={fps},format=yuv420p,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.5,"
                     f"trim=duration={w1 - w0:.6f},setpts=PTS-STARTPTS,settb=AVTB[{outs[idx - 1]}]")
        if has_post:
            parts.append(f"[{raw[idx]}]trim=start={w1:.6f},setpts=PTS-STARTPTS[{outs[idx]}]")
        nxt = f"ov{k}"
        parts.append("".join(f"[{o}]" for o in outs) + f"concat=n={len(outs)}:v=1:a=0[{nxt}raw]")
        parts.append(f"[{nxt}raw]fps={fps},settb=AVTB[{nxt}]")
        cur = nxt

    # ---------------------------------------------------------------- picture: sequence fades
    vchain = []
    if project.seq.fade_in > 0:
        vchain.append(f"fade=t=in:st=0:d={project.seq.fade_in:.4f}")
    if project.seq.fade_out > 0:
        vchain.append(f"fade=t=out:st={p.total - project.seq.fade_out:.4f}:d={project.seq.fade_out:.4f}")
    parts.append(f"[{cur}]{','.join(vchain) if vchain else 'null'}[vout]")

    # ---------------------------------------------------------------- sound: each segment trimmed, faded, positioned
    fmt = f"aformat=sample_fmts=fltp:sample_rates={AUDIO_RATE}:channel_layouts=stereo"
    labels = []
    for k, a in enumerate(p.audio):
        chain = [f"aresample={AUDIO_RATE}", fmt,
                 f"atrim=start={a.src_in:.6f}:end={a.src_out:.6f}", "asetpts=PTS-STARTPTS"]
        if abs(a.gain - 1.0) > 1e-9:
            chain.append(f"volume={a.gain:.4f}")
        if a.emphasis_db:
            chain.append(f"volume={a.emphasis_db:.2f}dB:enable='between(t,0,{EMPHASIS_LEN})'")
        if a.fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={a.fade_in:.5f}:curve=qsin")
        if a.fade_out > 0:
            chain.append(f"afade=t=out:st={a.length - a.fade_out:.5f}:d={a.fade_out:.5f}:curve=qsin")
        delay = int(round(a.tl_start * AUDIO_RATE))
        if delay > 0:
            chain.append(f"adelay={delay}S|{delay}S")
        parts.append(f"[{a.clip}:a:0]" + ",".join(chain) + f"[a{k}]")
        labels.append(f"[a{k}]")
    parts.append(f"anullsrc=r={AUDIO_RATE}:cl=stereo,{fmt},atrim=duration={p.total:.6f},asetpts=PTS-STARTPTS[abase]")
    achain = []
    if project.seq.fade_in > 0:
        achain.append(f"afade=t=in:st=0:d={project.seq.fade_in:.4f}")
    if project.seq.fade_out > 0:
        achain.append(f"afade=t=out:st={p.total - project.seq.fade_out:.4f}:d={project.seq.fade_out:.4f}")
    achain += ["alimiter=limit=0.95:level=0", f"atrim=duration={p.total:.6f}"]   # limiter only acts if overlaps would clip
    parts.append(f"[abase]{''.join(labels)}amix=inputs={len(labels) + 1}:normalize=0:duration=longest,"
                 + ",".join(achain) + "[aout]")
    return ";".join(parts)


def build_command(ffmpeg: str, project: Project, p: Plan, temp_output: str, *, preview: bool = False) -> list[str]:
    if preview:
        preset, crf, audio_br = PREVIEW_QUALITY[0], PREVIEW_QUALITY[1], "128k"
    else:
        q = QUALITIES.get(project.output.quality, QUALITIES[DEFAULT_QUALITY])
        preset, crf, audio_br = q.x264_preset, str(q.crf), q.audio_bitrate
    cmd = [ffmpeg, "-hide_banner", "-y", "-nostdin"]
    for c in project.clips:
        if c.kind != "title":
            cmd += ["-i", c.info.path]
    if project.music and project.music.path:
        if project.music.loop:
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", project.music.path]
    cmd += [
        "-filter_complex", build_filter_graph(project, p, 480 if preview else None),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-c:a", "aac", "-b:a", audio_br, "-ar", str(AUDIO_RATE),
        "-movflags", "+faststart",
        "-f", "mp4", "-progress", "pipe:1", "-nostats", temp_output,
    ]
    return cmd


def preview_project(project: Project, i: int, context: float = 3.0) -> Project:
    """A short two-clip project around boundary ``i`` using the same settings (for a quick low-res sample)."""
    A, B = project.clips[i], project.clips[i + 1]
    b = copy.deepcopy(project.bounds[i])
    params = b.all_params()
    eff = b.effect()
    skip = float(params[eff.skip_key]) if eff.skip_key else 0.0
    reach = context + (b.audio_offset if b.audio_mode != AudioMode.SYNC else 0.0) + (b.duration if eff.uses_duration else 0.0)
    a2 = ClipSpec(A.info, max(A.tin, A.tout - reach), A.tout, A.volume)
    b2 = ClipSpec(B.info, B.tin, min(B.tout, B.tin + skip + reach), B.volume)
    return Project([a2, b2], [b], SeqOptions())
