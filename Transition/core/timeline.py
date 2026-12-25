"""Timing model for V2: independent picture and sound ranges, J-cuts, L-cuts and sound bridges.

This module is pure Python (no Qt, no FFmpeg).  It turns the user's clips and per-boundary settings into a
``Plan``: explicit video segments and audio segments with source in/out points and timeline positions.  The
FFmpeg filter graph is generated from the plan (core/transition_engine.py), never from UI state.

Core idea
---------
Every clip has a *content range* [tin, tout] (the user's trim).  Picture and sound are cut from it
independently:

    video segment : source [vin, vout]  placed at timeline tv
    audio segment : source [ain, aout]  placed at timeline ta

Audio always stays in sync with *its own source*:  ta - tv == ain - vin.   So a J-cut or L-cut is just
"the audio range starts earlier / ends later than the video range", with no special-case timeline code.

J-cut  (boundary A -> B, lead L)  — B's sound starts L seconds before B's picture appears
    B picture  = source [tin + L, tout]   (B's first L seconds of picture are skipped)
    B sound    = source [tin,     tout]   starts L seconds before B's picture  (ta = tv_B - L)
    A sound    = ends with A's picture (the visual cut)

L-cut  (boundary A -> B, tail L) — A's sound continues L seconds over B's picture
    A picture  = source [tin, tout - L]   (A's last L seconds of picture are used for sound only)
    A sound    = source [tin, tout]       ends L seconds after A's picture
    B picture  = source [tin, tout]       starts at the visual cut
    B sound    = starts L seconds after A's picture ends, in sync with B's picture at that point

Sound bridge (tail L) — like an L-cut, but B's own sound is present immediately; A's sound carries over the
cut and fades out across the L seconds.

Asynchronous sound (offset O) — B's picture plays normally, but its sound is taken from O seconds further
into the clip and starts with the picture (deliberately out of step; the last O seconds of the picture are silent).

With a visual overlap (e.g. a cross dissolve of dv seconds), "A's picture ends" is the end of the dissolve and
"B's picture begins" is its start, so lead/tail are always measured from where a picture is on screen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from . import effects as fx

EPS = 1e-6
MIN_CLIP = 0.25          # shortest allowed trimmed clip
MIN_PICTURE = 0.05       # picture that must remain visible on its own after overlaps / J / L borrowing
DECLICK = 0.010          # tiny fade on every joined audio edge to avoid clicks
HARD_DECLICK = 0.002     # smash cut: as abrupt as is safe
EMPHASIS_LEN = 1.0       # seconds of boosted audio after a smash cut

OFFSET_MIN, OFFSET_MAX, OFFSET_STEP, OFFSET_DEFAULT = 0.25, 5.0, 0.25, 1.0
FADE_MIN, FADE_MAX, FADE_STEP, FADE_DEFAULT = 0.0, 2.0, 0.05, 0.25


class AudioMode(str, Enum):
    SYNC = "Synchronized"
    J_CUT = "J-cut"
    L_CUT = "L-cut"
    BRIDGE = "Sound bridge"
    ASYNC = "Asynchronous"


AUDIO_MODE_HELP = {
    AudioMode.SYNC: "Sound follows the picture.",
    AudioMode.J_CUT: "Next clip's sound starts before its picture.",
    AudioMode.L_CUT: "This clip's sound continues over the next picture.",
    AudioMode.BRIDGE: "This clip's sound carries across the cut and fades out under the next clip.",
    AudioMode.ASYNC: "Next clip's picture plays normally but its sound comes from further into the clip.",
}


@dataclass
class ClipSpec:
    info: object                     # needs .name, .duration, .has_audio (core.video_info.VideoInfo or TitleInfo)
    trim_in: float = 0.0
    trim_out: float | None = None    # None = end of clip
    volume: float = 1.0              # linear gain (1.0 = unchanged)
    kind: str = "file"               # "file" | "title"
    speed: float = 1.0               # 0.25 .. 4.0
    look: object = None              # core.looks.LookSpec | None
    overlay: object = None           # core.titles.OverlaySpec | None
    title: object = None             # core.titles.TitleSpec | None
    grade: object = None             # core.grade.Grade | None

    @property
    def name(self) -> str:
        return self.info.name

    @property
    def tin(self) -> float:
        return self.trim_in

    @property
    def tout(self) -> float:
        return self.info.duration if self.trim_out is None else self.trim_out


@dataclass
class BoundarySpec:
    effect_id: str = fx.DEFAULT_EFFECT
    duration: float = fx.DEFAULT_DURATION          # visual transition duration
    params: dict = field(default_factory=dict)
    audio_mode: AudioMode = AudioMode.SYNC
    audio_offset: float = OFFSET_DEFAULT           # J-cut lead / L-cut tail / bridge length  (independent of duration)
    audio_fade: float = FADE_DEFAULT

    def effect(self) -> fx.Effect:
        return fx.get(self.effect_id)

    def all_params(self) -> dict:
        p = fx.default_params(self.effect_id)
        p.update(self.params)
        return p


@dataclass
class SeqOptions:
    fade_in: float = 0.0     # seconds, fade from black at the start (0 = off)
    fade_out: float = 0.0    # seconds, fade to black at the end (0 = off)


@dataclass
class VideoSeg:
    clip: int
    src_in: float
    src_out: float
    tl_start: float

    @property
    def length(self) -> float:
        return self.src_out - self.src_in

    @property
    def tl_end(self) -> float:
        return self.tl_start + self.length


@dataclass
class AudioSeg:
    clip: int
    src_in: float
    src_out: float
    tl_start: float
    fade_in: float = 0.0
    fade_out: float = 0.0
    gain: float = 1.0
    emphasis_db: float = 0.0      # extra gain for the first EMPHASIS_LEN seconds (smash cut)

    @property
    def length(self) -> float:
        return self.src_out - self.src_in

    @property
    def tl_end(self) -> float:
        return self.tl_start + self.length


@dataclass
class Note:
    level: str                    # "info" | "warn" | "error"
    text: str
    boundary: int | None = None   # index of the boundary (0 = between clip 1 and 2) or None
    clip: int | None = None


@dataclass
class Plan:
    video: list[VideoSeg] = field(default_factory=list)
    audio: list[AudioSeg] = field(default_factory=list)
    overlaps: list[float] = field(default_factory=list)       # visual overlap per boundary
    modes: list[AudioMode] = field(default_factory=list)      # effective audio mode per boundary
    offsets: list[float] = field(default_factory=list)        # effective lead/tail per boundary (0 for sync)
    total: float = 0.0
    notes: list[Note] = field(default_factory=list)

    @property
    def errors(self) -> list[Note]:
        return [n for n in self.notes if n.level == "error"]

    @property
    def warnings(self) -> list[Note]:
        return [n for n in self.notes if n.level == "warn"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def notes_for(self, boundary: int) -> list[Note]:
        return [n for n in self.notes if n.boundary == boundary]


def _snap_down(x: float, step: float) -> float:
    return int((x + EPS) / step) * step


def _plan(clips: list[ClipSpec], bounds: list[BoundarySpec]) -> Plan:
    """Compute the plan without suggestions (suggestions re-run this)."""
    plan = Plan()
    n = len(clips)
    add = lambda level, text, b=None, c=None: plan.notes.append(Note(level, text, b, c))
    if n < 2:
        add("error", "Add at least two videos before creating a combined video."); return plan
    if len(bounds) != n - 1:
        add("error", "Internal error: transition settings do not match the clip sequence."); return plan

    # ---- per-clip trim checks
    for i, c in enumerate(clips):
        D = c.info.duration
        if c.tin < -EPS or c.tout > D + 0.02 or c.tout - c.tin < MIN_CLIP - EPS:
            add("error", f"“{c.name}”: the trim range {c.tin:.2f}–{c.tout:.2f}s is not valid for a "
                         f"{D:.2f}s clip (it must stay inside the clip and be at least {MIN_CLIP}s long).", None, i)
        if c.volume < 0 or c.volume > 4:
            add("error", f"“{c.name}”: volume must be between 0% and 400%.", None, i)
        if not (0.25 - EPS <= c.speed <= 4.0 + EPS):
            add("error", f"“{c.name}”: speed must be between 0.25× and 4.0×.", None, i)
        if c.kind == "title" and D < 1.0 - EPS:
            add("error", f"“{c.name}”: title duration must be at least 1.0 s.", None, i)
        if c.overlay is not None:
            clip_len = (c.tout - c.tin) / max(c.speed, 0.25)
            if c.overlay.start < -EPS or c.overlay.duration < 0.5 - EPS or c.overlay.start + c.overlay.duration > clip_len + 0.02:
                add("error", f"“{c.name}”: text overlay ({c.overlay.start:.1f}–{c.overlay.start + c.overlay.duration:.1f}s) "
                             f"does not fit inside the {clip_len:.1f}s clip.", None, i)
        if c.look is not None:
            if not (-0.30 - EPS <= c.look.brightness <= 0.30 + EPS):
                add("error", f"“{c.name}”: brightness must be between -0.30 and 0.30.", None, i)
            if not (0.70 - EPS <= c.look.contrast <= 1.50 + EPS):
                add("error", f"“{c.name}”: contrast must be between 0.70 and 1.50.", None, i)
            if not (0.0 - EPS <= c.look.saturation <= 2.0 + EPS):
                add("error", f"“{c.name}”: saturation must be between 0.0 and 2.0.", None, i)
    if plan.errors:
        return plan

    # ---- per-boundary settings -> effective values
    E, dv, L, F, skip, modes = [], [], [], [], [], []
    for i, b in enumerate(bounds):
        try:
            eff = fx.get(b.effect_id)
        except KeyError:
            add("error", f"Unknown transition '{b.effect_id}'.", i); return plan
        if not eff.implemented:
            add("error", f"“{eff.label}” is not available yet.", i); return plan
        E.append(eff)
        params = b.all_params()
        if eff.uses_duration and not (fx.MIN_DURATION - EPS <= b.duration <= fx.MAX_DURATION + EPS):
            add("error", f"Transition durations must be between {fx.MIN_DURATION} and {fx.MAX_DURATION} seconds.", i)
        dv.append(b.duration if eff.overlaps else 0.0)
        skip.append(float(params[eff.skip_key]) if eff.skip_key else 0.0)

        mode = AudioMode(b.audio_mode)
        a_has, b_has = clips[i].info.has_audio, clips[i + 1].info.has_audio
        A, B = clips[i].name, clips[i + 1].name
        if mode != AudioMode.SYNC:
            if not (OFFSET_MIN - EPS <= b.audio_offset <= OFFSET_MAX + EPS):
                add("error", f"Audio lead/tail must be between {OFFSET_MIN} and {OFFSET_MAX} seconds.", i)
            if not (FADE_MIN - EPS <= b.audio_fade <= FADE_MAX + EPS):
                add("error", f"Audio fade must be between {FADE_MIN} and {FADE_MAX} seconds.", i)
        # a J-cut needs B's sound; an L-cut / bridge needs A's sound
        if mode in (AudioMode.J_CUT, AudioMode.ASYNC) and not b_has:
            add("warn", f"“{B}” has no audio, so there is no sound to "
                        f"{'lead in' if mode == AudioMode.J_CUT else 'offset'}. This boundary will use "
                        f"Synchronized audio instead.", i); mode = AudioMode.SYNC
        elif mode in (AudioMode.L_CUT, AudioMode.BRIDGE) and not a_has:
            add("warn", f"“{A}” has no audio, so there is no sound to carry over. This boundary will use "
                        f"Synchronized audio instead.", i); mode = AudioMode.SYNC
        modes.append(mode)
        L.append(b.audio_offset if mode != AudioMode.SYNC else 0.0)
        F.append(b.audio_fade)
    if plan.errors:
        return plan
    plan.overlaps, plan.modes, plan.offsets = dv, modes, L

    # ---- video ranges
    vsegs: list[VideoSeg] = []
    cs: list[float] = []
    for i, c in enumerate(clips):
        start = c.tin + (skip[i - 1] if i > 0 else 0.0)
        cs.append(start)
        j_in = L[i - 1] if i > 0 and modes[i - 1] == AudioMode.J_CUT else 0.0
        l_out = L[i] if i < n - 1 and modes[i] in (AudioMode.L_CUT, AudioMode.BRIDGE) else 0.0
        vin, vout = start + j_in, c.tout - l_out
        d_in = dv[i - 1] if i > 0 else 0.0
        d_out = dv[i] if i < n - 1 else 0.0
        vsegs.append(VideoSeg(i, vin, vout, 0.0))
        if start >= c.tout - MIN_CLIP + EPS:
            add("error", f"“{c.name}”: skipping ahead by {skip[i - 1]:.2f}s leaves less than {MIN_CLIP}s of the clip.",
                i - 1, i)
        elif vout - vin - d_in - d_out < MIN_PICTURE - EPS:
            parts = []
            if j_in: parts.append(f"{j_in:.2f}s of its start used for the J-cut lead")
            if l_out: parts.append(f"{l_out:.2f}s of its end used for the sound tail")
            if d_in + d_out: parts.append(f"{d_in + d_out:.2f}s of visual overlap")
            why = ", ".join(parts) or "its trim"
            add("error", f"“{c.name}” is only {c.tout - c.tin:.2f}s long, which is too short: {why}. "
                         f"Together the lead, tail and overlaps must total under {max(vout - vin + j_in + l_out - MIN_PICTURE, 0):.2f}s "
                         f"for this clip. Shorten them, or use a longer clip.",
                i if (i < n - 1 and (l_out or d_out)) else max(i - 1, 0), i)
    if plan.errors:
        return plan

    t = 0.0
    for i, s in enumerate(vsegs):
        s.tl_start = t
        t = s.tl_end - (dv[i] if i < n - 1 else 0.0)
    plan.video = vsegs
    plan.total = vsegs[-1].tl_end

    # ---- audio ranges (placed so that audio stays in sync with its own source)
    for i, c in enumerate(clips):
        if not c.info.has_audio:
            continue
        v = vsegs[i]
        in_mode = modes[i - 1] if i > 0 else None
        out_mode = modes[i] if i < n - 1 else None
        fi = fo = 0.0
        if in_mode == AudioMode.J_CUT:
            ain, ta = cs[i], v.tl_start - L[i - 1]
            fi = F[i - 1]
            if ta < vsegs[i - 1].tl_start - EPS:
                add("error", f"The {L[i - 1]:.2f}s J-cut lead is longer than the picture of “{clips[i - 1].name}” "
                             f"that is on screen before it. Use a shorter lead.", i - 1, i)
        elif in_mode == AudioMode.ASYNC:
            ain, ta = cs[i] + L[i - 1], v.tl_start          # sound from further into the clip, starting with the picture
            fi = F[i - 1]
        elif in_mode == AudioMode.L_CUT:
            handover = vsegs[i - 1].tl_end + L[i - 1]            # where this clip's sound takes over
            f_eff = min(F[i - 1], dv[i - 1] + L[i - 1])           # crossfade starts slightly earlier, ends at handover
            ta = handover - f_eff
            ain = v.src_in + (ta - v.tl_start)
            fi = f_eff
        else:
            ain, ta = v.src_in, v.tl_start
            if in_mode == AudioMode.BRIDGE:
                fi = F[i - 1]
            elif in_mode == AudioMode.SYNC:
                fi = dv[i - 1] if dv[i - 1] > 0 else DECLICK
        aout = c.tout
        if out_mode == AudioMode.J_CUT or out_mode == AudioMode.L_CUT:
            fo = F[i]
        elif out_mode == AudioMode.BRIDGE:
            fo = L[i]
        elif out_mode in (AudioMode.SYNC, AudioMode.ASYNC):
            fo = dv[i] if dv[i] > 0 else DECLICK
        if aout - ain < MIN_PICTURE - EPS or ain > aout:
            add("error", f"“{c.name}”: the {'sound offset' if in_mode == AudioMode.ASYNC else 'L-cut tail'} leaves no sound "
                         f"for the clip itself. Use a smaller value.", i - 1, i)
            continue
        # smash cut: abrupt audio edges + boosted opening
        emph = 0.0
        if i > 0:
            e = E[i - 1]
            if e.hard_audio and in_mode is not None:
                fi = min(fi, HARD_DECLICK) if in_mode == AudioMode.SYNC else fi
                emph = float(bounds[i - 1].all_params().get(e.emphasis_key, 0.0)) if e.emphasis_key else 0.0
        if i < n - 1 and E[i].hard_audio and out_mode == AudioMode.SYNC:
            fo = HARD_DECLICK
        length = aout - ain
        if fi + fo > length:                                       # never fade longer than the segment itself
            k = length / (fi + fo)
            fi, fo = fi * k, fo * k
        plan.audio.append(AudioSeg(i, ain, aout, ta, fi, fo, c.volume, emph))

    # ---- sound tails must stay inside the neighbouring picture (measured on the timeline, overlaps included)
    for i in range(n - 1):
        if modes[i] in (AudioMode.L_CUT, AudioMode.BRIDGE):
            room = vsegs[i + 1].tl_end - vsegs[i].tl_end
            if L[i] > room + EPS:
                add("error", f"The {L[i]:.2f}s sound tail of “{clips[i].name}” would outlast the picture of "
                             f"“{clips[i + 1].name}” ({max(room, 0):.2f}s remain after the transition). "
                             f"Use a shorter tail.", i, i + 1)

    # ---- informational notes (shown in the boundary cards; never block export)
    for i, b in enumerate(bounds):
        eff = E[i]
        if eff.status == fx.MANUAL and eff.manual_hint:
            add("info", eff.manual_hint, i)
        m = modes[i]
        if m == AudioMode.J_CUT:
            add("info", f"J-cut: “{clips[i + 1].name}” sound starts {L[i]:.2f}s before its picture; the first "
                        f"{L[i]:.2f}s of its picture is skipped.", i)
        elif m == AudioMode.L_CUT:
            add("info", f"L-cut: “{clips[i].name}” sound continues {L[i]:.2f}s over the next picture; the last "
                        f"{L[i]:.2f}s of its picture is skipped.", i)
        elif m == AudioMode.ASYNC:
            add("info", f"Asynchronous: “{clips[i + 1].name}” plays its picture normally but its sound starts "
                        f"{L[i]:.2f}s into the clip (deliberately out of step; the last {L[i]:.2f}s are silent).", i)
        elif m == AudioMode.BRIDGE:
            add("info", f"Sound bridge: “{clips[i].name}” sound carries {L[i]:.2f}s across the cut and fades out.", i)
    silent = [c.name for c in clips if not c.info.has_audio]
    if silent and len(silent) < n:
        add("info", "No audio in: " + ", ".join(f"“{s}”" for s in silent) + " (those parts will be silent).")
    elif silent:
        add("warn", "None of the clips has audio; the video will be silent.")
    return plan


def _suggest(clips, bounds, plan: Plan) -> None:
    """Append a concrete 'try X seconds' hint to errors, found by re-planning with smaller values.

    Tries the boundary the error is attached to first, then the neighbouring boundaries of the clip involved
    (a short clip can be squeezed from both sides)."""
    import copy

    def clean(trial, boundary):
        return not any(n.level == "error" and n.boundary == boundary for n in _plan(clips, trial).notes) \
            and _plan(clips, trial).ok

    for note in list(plan.errors):
        if note.boundary is None:
            continue
        candidates = [note.boundary]
        if note.clip is not None:
            candidates += [j for j in (note.clip - 1, note.clip) if 0 <= j < len(bounds) and j not in candidates]
        done = False
        for j in candidates:
            b = bounds[j]
            fields = []
            if b.audio_mode != AudioMode.SYNC:
                fields.append(("audio_offset", OFFSET_MIN, OFFSET_STEP, "audio lead/tail"))
            if b.effect().uses_duration and b.effect().overlaps:
                fields.append(("duration", fx.MIN_DURATION, fx.STEP, "transition duration"))
            for attr, lo, step, label in fields:
                v = _snap_down(getattr(b, attr) - step, step)
                while v >= lo - EPS:
                    trial = copy.deepcopy(bounds); setattr(trial[j], attr, v)
                    if clean(trial, note.boundary):
                        where = " here" if j == note.boundary else f" for transition {j + 1}"
                        note.text += f"  A safe {label}{where} is {v:.2f}s or less."
                        done = True
                        break
                    v -= step
                if done:
                    break
            if done:
                break


def plan(clips: list[ClipSpec], bounds: list[BoundarySpec]) -> Plan:
    p = _plan(clips, bounds)
    if p.errors:
        _suggest(clips, bounds, p)
    return p
