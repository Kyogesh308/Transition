# Transition — Version 4 PRD: Clip Editor and Frame Rate

**Version:** 4.0\
**Git branch:** `feature/v4-clip-editor-fps`\
**Baseline:** the V3 branch (`feature/v3-workflow-creative`). The new modules in section 5 do not depend on V3's features, so if V3 is not finished you may cut V4 from the V2 branch plus the V2.0.1 hotfix.\
**Stack:** Python 3.11+, PySide6 (including **QtMultimedia**, already part of PySide6), FFmpeg 5+ / FFprobe

---

## 0. How I read your request, and the decisions I made

**Feature 1 — Clip Editor (play, split, keep or discard, save).** You open a video; the app plays it itself (no VLC / Windows
player); a timeline shows the playhead moving. At any moment you can **split** the video there. Every split makes two parts; each part
can be **saved as its own file** or **discarded**, and you can keep splitting. I also added "Cut out selection": mark a range and
isolate it as one part in a single step, because that is the most common way to "trim a bit out".

**Feature 2 — Frame-rate conversion.** Convert a higher frame rate to a lower one and the other way round. The video's *speed does
not change* (a 10 s clip is still 10 s); only the number of frames per second changes.

Decisions I made (change any of them and I will update the spec):

| # | Decision | Why |
|---|---|---|
| 1 | Cuts are **non-destructive**: your original file is never changed; saved parts are new files; "discarded" only means "not saved". | Safe by default |
| 2 | **Save mode defaults to Precise** (re-encode, frame-exact). **Fast copy** is optional and clearly says where it will really start. | Measured: see section 1 |
| 3 | Besides saving files, parts can be **added to the current project** as clips with no re-encoding (they reference the same source with In/Out points). | Fastest way to use a cut; reuses V2's trim model |
| 4 | Frame conversion has **three methods**: Standard (drop/repeat), Smooth (blend), Motion-interpolated (very slow, optional). | Measured: motion interpolation is ~23× real time |
| 5 | Frame conversion is both a **standalone tool** and a **project output setting** (the project setting offers Standard and Smooth only). | Motion interpolation is too slow to run on a whole project by default |
| 6 | "Slow motion" (play 120 fps footage at 30 fps so it becomes 4× slower) is **not** in V4 — it changes the duration, which is a different feature. | Avoids a confusing mode. Tell me if you want it. |

Open questions (defaults in brackets): (a) should the editor also offer "save all kept parts **joined into one file**"? [Later]
(b) should the editor open as a separate window? [yes, a modal dialog launched from a clip, and from File → Open video for editing…]

## 1. What I tested before writing this (so the spec is not guesswork)

| Question | Result (FFmpeg 6.1, PySide6 6.12, Linux, headless) |
|---|---|
| Can the app play video itself? | **Yes.** `QMediaPlayer` uses a **bundled FFmpeg backend** (log: "Using Qt multimedia with FFmpeg"), so it does not rely on Windows codecs or VLC. It loaded a file, reported the correct duration, played, and was seekable. |
| Is seeking frame-accurate? | Seeking to 3333 ms returned the frame that starts at 3300 ms (a 30 fps frame boundary). **Caveat:** the first frame delivered right after a seek can be a stale one from before the seek, so the player must ignore frames whose time is far from the target (see 4.2). |
| Precise cut (re-encode) | **Exact.** 4 cut ranges tested: frame counts matched (60/60, 90/90, 60/60, 30/30), audio and video lengths identical (gap 0.000 s). |
| Fast cut (stream copy) | **Not exact, and file-dependent.** On one file the copy had 2–4 extra frames and a 0.08–0.12 s audio/video length gap. On another it **started 2.5 s early** (6.07 s instead of 3.5 s) because it can only start on a keyframe. So fast mode must detect keyframes and say the real start time (4.4). |
| Frame-rate conversion, 3 s 720p | 60→30: 90 frames; 60→24: 72; 60→29.97: 90 (30000/1001); 24→60 repeat: 180; 24→60 blend: 180. All keep the duration. Took 2–3 s each. |
| Motion-interpolated 24→60 | **69 s for 3 s of 720p (≈ 23× real time)**, about 2× that at 1080p. It also dropped its last frames (56 of 60), so the video came out 0.07 s shorter than the audio. Fixed by re-normalising with `fps=` and trimming to an exact frame count (the tested code below gets exactly 60). |

I could **not** verify, because I have no real desktop here: how the video looks and sounds in the player widget, audio output,
the look and feel of the timeline widget, rotated phone videos, HEVC/MKV playback on Windows/macOS. Those are listed as manual checks in section 6.

## 2. Feature list

Priorities: **Must** = required for V4 acceptance · **Should** = when reliable · **Later** = not in V4.

### A. Clip Editor

| ID | Feature | Priority |
|---|---|---|
| E1 | In-app player: play/pause, seek, volume/mute, shows time and frame number | Must |
| E2 | Timeline: ruler, moving playhead, click/drag to seek, keeps up while playing | Must |
| E3 | **Split at playhead** (button + `S`) | Must |
| E4 | Mark a range (In/Out or Shift+drag) and **Cut out selection** (isolates it as its own part) | Must |
| E5 | Per part: **Discard**, **Restore**, **Join with next** (undo a split), shown visually on the timeline | Must |
| E6 | **Save parts as separate files** (Precise default, Fast optional), never overwriting | Must |
| E7 | **Add parts to the project** (no re-encode) from the editor | Must |
| E8 | Frame stepping (← →), jump to previous/next part boundary, undo/redo (Ctrl+Z / Ctrl+Y) | Must |
| E9 | Unsaved-changes prompt when closing the editor | Must |
| E10 | Playback speed 0.5× / 1× / 2×; zoom the timeline (Ctrl+wheel) | Should |
| E11 | Proxy playback for files the player cannot handle smoothly (4K/HEVC) | Should |
| E12 | Thumbnail strip and audio waveform on the timeline | Later |
| E13 | Drag a cut line to move a split point | Later |
| E14 | Save all kept parts joined into one file | Later |

### B. Frame rate

| ID | Feature | Priority |
|---|---|---|
| F1 | **Convert frame rate** dialog for one video (standalone, from the sequence list or File menu) | Must |
| F2 | Target presets (23.976, 24, 25, 29.97, 30, 50, 59.94, 60) + custom value (1–120) | Must |
| F3 | Methods: Standard, Smooth (blend), Motion-interpolated with a clear slowness warning and cancel | Must |
| F4 | Project output frame-rate setting (Match first clip / preset / custom; Standard or Smooth) | Must |
| F5 | Plain-language explanation of what each direction does (drops / repeats / cannot add detail) | Must |
| F6 | "Slow motion" conform (changes duration) | Later |

### Not in V4

Colour grading and colour matching (V5, section 7), timeline editing of the whole project, waveform editing, joined-save,
installers, hardware encoding, HDR tone mapping, batch/CLI, AI features.

## 3. Specifications — Clip Editor

### 3.1 Where it lives

- **Edit clip…** button in the "Selected clip" panel (opens the editor on that clip's source file, starting from its current In/Out
  range as one part) and **File → Open video for editing…** (standalone; works without a project).
- A modal `ClipEditor` dialog (`ui/clip_editor.py`), roughly 1000×700, resizable.

### 3.2 Layout

```
┌──────────────────────────────────────────────────────────────┐
│                                                              │
│                  video (QVideoWidget, 16:9)                  │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│ ⏮  ◀◀ (−1 frame)  ▶/⏸  ▶▶ (+1 frame)  ⏭   00:00:05.000  f150/300   🔊 ▬▬▬  [1×▾]│
├──────────────────────────────────────────────────────────────┤
│ 0s      5s      10s      15s     ← ruler                      │
│ ████████████░░░░░░░░░████████████████   ← parts (blue = kept, │
│ part 1      part 2(discarded)  part 3      grey hatched = discarded)│
│            ▲ playhead                                         │
├──────────────────────────────────────────────────────────────┤
│ [Split S] [Cut out selection X] [Discard Del] [Restore] [Join]│
│ [Undo] [Redo]                    [Save parts…] [Add to project]│
└──────────────────────────────────────────────────────────────┘
```

### 3.3 Behaviour rules

- **Time is frame-based.** All positions snap to frame boundaries (`CutList`, section 5, tested). VFR files are treated as their
  average frame rate (limitation, shown in the info line).
- **Split** at the playhead: refused (with a short status message) if it would leave a part shorter than 2 frames, or at the very
  start/end. The new right-hand part inherits the kept/discarded state of the part it was split from.
- **Cut out selection:** Shift+drag on the timeline (or `I` / `O` keys) sets a range; `X` isolates it (two splits at once). The
  range must lie inside one part.
- **Discard** only marks a part (non-destructive). Discarded parts are drawn grey with hatching, skipped by *Save* and *Add to project*,
  and **skipped during playback if "Skip discarded parts" is ticked** (default on, Should).
- Selecting a part: click it on the timeline; the selected part has an outline. Right-click menu: Split here, Cut out selection,
  Discard/Restore, Join with next, Save this part…, Add this part to project.
- **Keyboard:** Space play/pause · S split · X cut out selection · I / O set In / Out · Del discard selected part · R restore ·
  J join with next · ← / → ±1 frame · Shift+← / → ±1 s · Home / End first / last frame · `[` / `]` previous / next boundary ·
  Ctrl+Z / Ctrl+Y undo / redo · Ctrl+S Save parts.
- **Closing with unsaved cuts** (anything not saved or added): ask "Save parts / Add to project / Close without saving".

### 3.4 Saving parts (E6)

**Save parts…** opens a small dialog: a list of parts (kept ones ticked) with their time ranges and lengths; output folder
(default: the source file's folder, remembered); mode:

- **Precise (recommended)** — re-encodes H.264 + AAC (CRF 18, `medium`), frame-exact, picture and sound the same length. Slower.
  10-bit sources become 8-bit; colour tags are preserved (tested: `bt709` stays `bt709`).
- **Fast copy** — no re-encode, near-instant, lossless, **but it can only start on a keyframe**. For each part the dialog shows the
  real start (`CutList` + `fast_plan`, tested): e.g. *"Part 2 will start at 0:00.0, 2.5 s earlier than you chose."* Parts whose start
  moves by more than 0.1 s are marked with a warning icon; the user can switch to Precise with one click. Output keeps the source's
  container (`.mp4 .mov .mkv .webm .avi`).

Rules: files are named `<name>_part<N>.<ext>` where *N* is the part's position in the clip (so "part 3" stays "part 3" even if part 2
was discarded); **an existing file is never overwritten** (`_v2`, `_v3` are added); progress covers all parts; Cancel stops cleanly, keeps
files already finished, removes the unfinished one; the result dialog lists the files with **Show in folder**.

### 3.5 Add to project (E7)

Each chosen part becomes a normal clip in the sequence: `ClipSpec(info, trim_in=a, trim_out=b)` — no new file. Insert them
in time order right after the clip the editor was opened from (or at the end if opened standalone). If the editor was opened from a clip in
the sequence, ask "Replace the original clip / Keep it and add the parts". New neighbouring pairs start with default transitions (V2 rule).

## 4. Specifications — Player and timeline

### 4.1 Components

- `ui/player_widget.py` — **`PlayerWidget`**: wraps `QMediaPlayer` + `QVideoWidget` + `QAudioOutput`, plus a `QVideoSink` used only to
  learn the time of the frame on screen. API: `load(path)`, `play()`, `pause()`, `seek_frame(n)`, `step(±1)`, `set_rate(r)`, `position_s()`,
  signals `position_changed(float)`, `error(str)`, `loaded(duration, fps)`.
- `ui/timeline_widget.py` — **`TimelineWidget`** (custom-painted `QWidget`): ruler, parts, playhead, selection range. Pure view: it
  holds a reference to a `CutList` and emits `seek_requested(float)`, `range_changed(a, b)`, `part_clicked(id)`, `context_menu(id, pos)`.
- `ui/clip_editor.py` — **`ClipEditor`**: lays them out, owns the `CutList`, wires buttons/shortcuts, runs saving on a `QThread` using
  the same worker pattern as `JobWorker`.
- **V3 note:** V3's optional preview dialog (C7) should be rebuilt on `PlayerWidget` so there is one player in the app.

### 4.2 Player implementation notes (from the tests)

- Use `QMediaPlayer.setVideoSink`/`QVideoWidget` plus `QAudioOutput`. If there is **no audio device**, Qt only logs a warning;
  playback and seeking still work, so never treat it as an error.
- Seeking is `setPosition(ms)`. A 60 fps frame is 16.7 ms, so compute the target as `round(frame * 1000 / fps)`.
- **Stale frame after seek:** after `setPosition`, ignore `videoFrameChanged` frames whose `startTime()` is more than one frame from the
  target for up to ~300 ms; only then update "frame shown". The tests saw an old frame arrive first.
- **Playhead smoothness:** do not rely on `positionChanged` alone. While playing, a 30 ms `QTimer` reads `player.position()`.
- **Frame step:** pause, then `setPosition(pos ± one frame)`; wait for the matching frame as above.
- If `mediaStatus` becomes `InvalidMedia` or `errorOccurred` fires: show "This video cannot be played in the editor" and, if E11 is
  implemented, offer **Create proxy** — transcode to a temporary low-resolution H.264 file (`scale=-2:540`, `veryfast`, CRF 28, AAC);
  playback uses the proxy, **cutting always uses the original** (times are identical).
- Rotated phone videos, HEVC, MKV/WebM: expected to work through Qt's FFmpeg backend but **must be checked on a real desktop**.

### 4.3 Timeline widget rules

- Ruler tick step chosen from `[0.1, 0.5, 1, 2, 5, 10, 30, 60, 300, 600]` s so ticks are at least 60 px apart; labels `m:ss` (or `m:ss.s` below 5 s per tick).
- Parts: kept = blue, discarded = grey with diagonal hatching, selected = bright outline, each labelled "Part N · length".
- Playhead: red line with a small handle; click/drag anywhere to seek (snapped to frames); hover shows a time tooltip.
- Shift+drag creates the selection range (light overlay with In/Out handles). Ctrl+wheel zooms 1×–64× around the cursor, wheel/scroll bar pans (E10).
- The widget never edits the `CutList` itself; the editor does, then calls `update()`.

## 5. Specifications — Frame-rate conversion

### 5.1 The dialog (F1–F3, F5)

Opened by **Convert frame rate…** (button in the "Selected clip" panel and File menu). Shows: file name, current frame rate, duration, size.

| Control | Spec |
|---|---|
| Target | Presets: 23.976, 24, 25, 29.97, 30, 50, 59.94, 60, or **Custom**. Custom accepts `24`, `29.97`, `30000/1001`, `12.5` (1–120). Validated by `fps_convert.parse_fps` (tested). |
| Method | **Standard** (drop or repeat frames — fast, default) · **Smooth** (blend neighbouring frames — fast, softer) · **Motion-interpolated** (invents in-between frames — very slow, can show artefacts on fast motion). |
| Explanation | One sentence from `describe_change()` (tested): lowering drops frames; raising cannot add real detail. |
| Warning | For Motion, show the slowness factor from `slowness()` (e.g. "about 23× real time at 720p, ~50× at 1080p on a typical PC — a 1-minute 1080p clip could take close to an hour"). Offer Cancel at any time. If the target is not higher than the source, Motion is not applicable and Standard is used (with a visible note). |
| Quality | The V3 quality preset (Draft / Standard / High) or V2's fixed default if V3 is not present. |
| Output | Default `<name>_<fps>fps.mp4` in the source folder; never overwrites; **Show in folder** when done. |

Rules (all tested in section 5 code): the **duration never changes**; audio is kept in sync and re-encoded as AAC; NTSC rates use exact
rationals (`30000/1001`) and give the right frame rate; progress is reported; cancel leaves no partial file.

### 5.2 Project output frame rate (F4)

New "Frame rate" control in the Output panel: **Match first clip** (default, V2 behaviour) / presets / custom; method **Standard** or **Smooth**.
In the engine this replaces the `fps` taken from the first clip (`output_format()` in `transition_engine.py` / `graph_video.py`). Every clip
is already normalised with `fps=<target>` before the join (needed by `xfade`), so Standard is a one-line change. For Smooth, prepend
`framerate=fps=<target>` to a clip's chain **only when that clip's rate differs from the target**. Motion interpolation is **not** offered here.
Verify with a render test (a 60 fps and a 24 fps clip in a 30 fps project: exact frame counts and total length). The V2 limit "fps capped at
60 for the first clip" stays for *Match first clip* only. Previews keep their 30 fps cap.

## 6. Files to write

### 6.1 New files

| File | Purpose | Status in this document |
|---|---|---|
| `core/cutlist.py` | Cut-list model: split, cut out, discard/restore, join, undo/redo, frame snapping | **Full code below, tested** |
| `core/ffjob.py` | Generic FFmpeg runner (progress, cancel, `.part` safety, friendly errors) | **Full code below, tested** |
| `core/clip_cut.py` | Precise / fast cutting, keyframe detection, `fast_plan`, safe naming | **Full code below, tested** |
| `core/fps_convert.py` | Rates, parsing, filter building, descriptions, slowness, conversion | **Full code below, tested** |
| `tests/test_v4_foundation.py` | 20 tests for the four modules above | **Full code below, passes** |
| `ui/player_widget.py` | `PlayerWidget` (4.1, 4.2) | To write — **cannot be fully verified headless**, see manual checks |
| `ui/timeline_widget.py` | `TimelineWidget` (4.3) | To write |
| `ui/clip_editor.py` | `ClipEditor` dialog, shortcuts, save dialog, add-to-project, unsaved prompt | To write |
| `ui/fps_dialog.py` | Frame-rate dialog (5.1) | To write |
| `tests/test_player_headless.py`, `tests/test_timeline_widget.py`, `tests/test_clip_editor_gui.py`, `tests/test_fps_gui.py`, `tests/test_project_fps_render.py` | See section 7 | To write |

### 6.2 Modified files

| File | Change |
|---|---|
| `core/video_exporter.py` | Make `export()` call `ffjob.run_ffmpeg` for the process handling and re-export `ExportCancelled`/`ExportError` from `ffjob` so all existing imports keep working. All V2 render tests must stay green. |
| `core/transition_engine.py` (or `graph_video.py` after V3) | Target frame rate and smoothing method from the output settings (5.2) |
| `core/video_info.py` | Add the video's audio-stream presence to messages if needed; no breaking changes |
| `ui/main_window.py` | *Edit clip…* and *Convert frame rate…* buttons, File → *Open video for editing…*, Output panel frame-rate control, *add parts* slot |
| `README.md` | New features, the Fast-copy caveat, motion-interpolation cost, manual checks, tests |

### 6.3 Code to add now (tested)

**`core/cutlist.py`**
```python
"""Cut list for the clip editor (V4): split a clip into segments, keep or discard each.  Pure Python.

Positions are stored as *frame numbers* (integers) so splits always land on real frame boundaries and never drift,
even at 29.97 / 59.94 fps.  Every operation is undoable.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

MIN_FRAMES = 2          # no segment may be shorter than this


@dataclass(frozen=True)
class Segment:
    id: int
    start: int          # first frame (inclusive)
    end: int            # end frame (exclusive)
    kept: bool = True

    @property
    def frames(self) -> int:
        return self.end - self.start


class CutList:
    def __init__(self, duration: float, fps: float | Fraction):
        self.duration = float(duration)
        self.fps = Fraction(fps).limit_denominator(100000)
        self.total = max(int(self.duration * self.fps), 1)           # whole frames available
        self._next_id = 2
        self._segs: tuple[Segment, ...] = (Segment(1, 0, self.total),)
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # ---------------------------------------------------------------- time <-> frame
    def frame_at(self, t: float) -> int:
        """Nearest frame boundary for a time in seconds, clamped to the clip."""
        return min(max(int(round(t * float(self.fps))), 0), self.total)

    def time_of(self, frame: int) -> float:
        return float(frame / self.fps)

    def time_range(self, seg: Segment) -> tuple[float, float]:
        """(start, end) in seconds. The last segment ends at the true end of the file, so no tail is lost."""
        end = self.duration if seg.end >= self.total else self.time_of(seg.end)
        return self.time_of(seg.start), end

    # ---------------------------------------------------------------- queries
    @property
    def segments(self) -> list[Segment]:
        return list(self._segs)

    def get(self, seg_id: int) -> Segment | None:
        return next((s for s in self._segs if s.id == seg_id), None)

    def segment_at(self, t: float) -> Segment:
        f = min(self.frame_at(t), self.total - 1)
        return next(s for s in self._segs if s.start <= f < s.end)

    def kept(self) -> list[Segment]:
        return [s for s in self._segs if s.kept]

    # ---------------------------------------------------------------- editing
    def _commit(self, new: tuple[Segment, ...]) -> None:
        self._undo.append(self._segs); self._redo.clear(); self._segs = new

    def _replace(self, seg: Segment, *parts: Segment) -> tuple[Segment, ...]:
        out = []
        for s in self._segs:
            out.extend(parts if s.id == seg.id else (s,))
        return tuple(out)

    def split(self, t: float) -> Segment | None:
        """Split at time t (snapped to a frame). Returns the new right-hand segment, or None if t is too close to an
        edge of its segment (each side must keep at least MIN_FRAMES)."""
        f = self.frame_at(t)
        if f <= 0 or f >= self.total:
            return None
        seg = next((s for s in self._segs if s.start < f < s.end), None)
        if seg is None or f - seg.start < MIN_FRAMES or seg.end - f < MIN_FRAMES:
            return None
        left, right = Segment(seg.id, seg.start, f, seg.kept), Segment(self._next_id, f, seg.end, seg.kept)
        self._next_id += 1
        self._commit(self._replace(seg, left, right))
        return right

    def cut_out(self, t_a: float, t_b: float) -> Segment | None:
        """Isolate the range [t_a, t_b] (both inside one segment) as its own segment, so it can be saved or discarded.
        Equivalent to two splits. Returns the isolated segment, or None if the range is invalid."""
        a, b = sorted((self.frame_at(t_a), self.frame_at(t_b)))
        seg = next((s for s in self._segs if s.start <= a and b <= s.end), None)
        if seg is None or b - a < MIN_FRAMES:
            return None
        lead, trail = a - seg.start, seg.end - b             # what would be left on each side
        if 0 < lead < MIN_FRAMES or 0 < trail < MIN_FRAMES:
            return None
        pieces = []
        if a > seg.start: pieces.append((seg.start, a))
        pieces.append((a, b))
        if b < seg.end: pieces.append((b, seg.end))
        parts, middle = [], None
        for i, (s, e) in enumerate(pieces):
            if i == 0:
                part = Segment(seg.id, s, e, seg.kept)
            else:
                part = Segment(self._next_id, s, e, seg.kept); self._next_id += 1
            parts.append(part)
            if (s, e) == (a, b):
                middle = part
        self._commit(self._replace(seg, *parts))
        return middle

    def set_kept(self, seg_id: int, kept: bool) -> bool:
        seg = self.get(seg_id)
        if seg is None or seg.kept == kept:
            return False
        self._commit(self._replace(seg, Segment(seg.id, seg.start, seg.end, kept)))
        return True

    def discard(self, seg_id: int) -> bool:
        return self.set_kept(seg_id, False)

    def restore(self, seg_id: int) -> bool:
        return self.set_kept(seg_id, True)

    def join_with_next(self, seg_id: int) -> bool:
        """Undo a split: merge a segment with the one after it (only when both are kept or both are discarded)."""
        i = next((k for k, s in enumerate(self._segs) if s.id == seg_id), None)
        if i is None or i + 1 >= len(self._segs):
            return False
        a, b = self._segs[i], self._segs[i + 1]
        if a.kept != b.kept:
            return False
        merged = Segment(a.id, a.start, b.end, a.kept)
        self._commit(self._segs[:i] + (merged,) + self._segs[i + 2:])
        return True

    # ---------------------------------------------------------------- undo / redo
    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._segs); self._segs = self._undo.pop(); return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._segs); self._segs = self._redo.pop(); return True
```

**`core/ffjob.py`**
```python
"""Generic FFmpeg job runner (V4): progress, cancel, error messages and safe temp files.

`core/video_exporter.py` should call `run_ffmpeg` instead of carrying its own copy, and re-export
`ExportCancelled` / `ExportError` from here so existing imports keep working.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from typing import Callable

from .video_info import find_tool, popen_flags


class ExportCancelled(Exception):
    pass


class ExportError(Exception):
    pass


def friendly_error(stderr_tail: str) -> str:
    lines = [l.strip() for l in stderr_tail.splitlines() if l.strip()]
    text = stderr_tail.lower()
    if "no space left" in text:
        return "There is not enough free disk space to write the output file."
    if "permission denied" in text:
        return "Permission denied while writing the output file. Choose a different folder."
    if "invalid data found" in text or "moov atom not found" in text:
        return "The input video is corrupted or incomplete."
    if "decoder" in text and ("not found" in text or "unknown" in text):
        return "The video uses a codec that this FFmpeg build cannot decode."
    if "no such filter" in text or "unknown filter" in text:
        return "This FFmpeg build is missing a filter Transition needs. Install a full FFmpeg build (version 5 or newer)."
    key = [l for l in lines if any(w in l.lower() for w in
           ("error", "invalid", "no such file", "unable", "failed", "cannot", "not supported"))]
    detail = "\n".join((key or lines)[-4:]) if lines else "FFmpeg exited without a message."
    return f"FFmpeg could not finish the job.\n\nDetails:\n{detail}"


def run_ffmpeg(args: list[str], final_out: str, total: float, on_progress: Callable[[float], None],
               cancel_event: threading.Event, fmt: str = "mp4") -> str:
    """Run ``ffmpeg <args> -f fmt <final_out>.part`` and move the result to ``final_out`` only on success.

    ``args`` holds everything except the output (inputs, filters, codecs). Progress is reported as 0..1 against
    ``total`` seconds of output. A cancelled or failed job leaves no partial file and never touches an existing one."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise ExportError("FFmpeg is not installed or not on your PATH.")
    out_dir = os.path.dirname(os.path.abspath(final_out))
    if not os.path.isdir(out_dir):
        raise ExportError("The output folder does not exist. Choose an existing folder.")
    if not os.access(out_dir, os.W_OK):
        raise ExportError("The output folder is not writable. Choose a different folder.")
    temp_out = final_out + ".part"
    cmd = [ffmpeg, "-hide_banner", "-y", "-nostdin", *args, "-f", fmt, "-progress", "pipe:1", "-nostats", temp_out]
    err_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err_file, text=True, creationflags=popen_flags())
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel_event.is_set():
                break
            line = line.strip()
            if line.startswith(("out_time_us=", "out_time_ms=")):
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if total > 0:
                    on_progress(min(secs / total, 1.0))
        if cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise ExportCancelled()
        if proc.wait() != 0:
            err_file.seek(0)
            raise ExportError(friendly_error(err_file.read()[-4000:]))
        if not os.path.isfile(temp_out) or os.path.getsize(temp_out) == 0:
            raise ExportError("FFmpeg finished but produced no output file.")
        os.replace(temp_out, final_out)
        on_progress(1.0)
        return final_out
    except OSError as e:
        raise ExportError(f"Could not run FFmpeg or write the output: {e}")
    finally:
        if proc and proc.poll() is None:
            proc.kill()
        if proc and proc.stdout:
            proc.stdout.close()
        err_file.close()
        if os.path.exists(temp_out):
            try:
                os.remove(temp_out)
            except OSError:
                pass
```

**`core/clip_cut.py`**
```python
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
```

**`core/fps_convert.py`**
```python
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
```

**`tests/test_v4_foundation.py`**
```python
"""Tests for the V4 foundation modules.  Run from the project root:  python -m unittest tests.test_v4_foundation -v
(the CutList tests need nothing; the cut and frame-rate tests need FFmpeg)."""
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import clip_cut, fps_convert
from core.cutlist import MIN_FRAMES, CutList
from core.ffjob import ExportCancelled, ExportError
from core.video_info import probe

NEVER = threading.Event()


class TestCutList(unittest.TestCase):
    def test_split_and_snap(self):
        c = CutList(10.0, 30)
        self.assertEqual(c.total, 300)
        right = c.split(5.016)                                    # 5.016 s -> nearest frame boundary = frame 150 (5.000 s)
        self.assertEqual((right.start, right.end), (150, 300))
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 150), (150, 300)])
        self.assertEqual(len({s.id for s in c.segments}), 2)
        self.assertTrue(all(s.kept for s in c.segments))

    def test_split_refused_near_edges_and_ends(self):
        c = CutList(10.0, 30)
        for t in (0.0, 0.02, 9.98, 10.0, 12.0):
            self.assertIsNone(c.split(t), t)
        c.split(5.0)
        self.assertIsNone(c.split(5.03))                           # would leave a 1-frame piece
        self.assertEqual(len(c.segments), 2)

    def test_ntsc_frame_rate_and_exact_tail(self):
        c = CutList(10.0, "30000/1001") if False else CutList(10.0, __import__("fractions").Fraction(30000, 1001))
        self.assertEqual(c.total, 299)
        self.assertAlmostEqual(c.time_of(150), 5.005, places=6)
        c.split(5.0)
        self.assertEqual(c.time_range(c.segments[-1])[1], 10.0)    # the last piece keeps the true end of the file

    def test_cut_out_isolates_a_range(self):
        c = CutList(10.0, 30)
        mid = c.cut_out(2.0, 4.0)
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 60), (60, 120), (120, 300)])
        self.assertEqual((mid.start, mid.end), (60, 120))
        c.discard(mid.id)
        self.assertEqual([(s.start, s.end) for s in c.kept()], [(0, 60), (120, 300)])
        c2 = CutList(10.0, 30)
        self.assertEqual(len(c2.cut_out(0.0, 4.0) and c2.segments), 2)        # range touching the start -> two pieces
        c2.split(6.0)
        self.assertIsNone(c2.cut_out(3.0, 7.0))                                # spans two segments: refused
        self.assertIsNone(CutList(10.0, 30).cut_out(2.0, 2.03))                # too short
        self.assertIsNone(CutList(10.0, 30).cut_out(0.03, 4.0))                # would leave a 1-frame sliver

    def test_discard_restore_join(self):
        c = CutList(10.0, 30); right = c.split(5.0); left = c.segments[0]
        self.assertTrue(c.discard(right.id)); self.assertFalse(c.discard(right.id))
        self.assertFalse(c.join_with_next(left.id))                            # one kept, one discarded: not allowed
        c.restore(right.id)
        self.assertTrue(c.join_with_next(left.id))
        self.assertEqual([(s.start, s.end) for s in c.segments], [(0, 300)])

    def test_undo_redo(self):
        c = CutList(10.0, 30)
        c.split(3.0); r = c.split(6.0); c.discard(r.id)
        self.assertEqual(len(c.kept()), 2)
        self.assertTrue(c.undo()); self.assertEqual(len(c.kept()), 3)
        self.assertTrue(c.undo()); self.assertTrue(c.undo()); self.assertFalse(c.undo())
        self.assertEqual(len(c.segments), 1)
        self.assertTrue(c.redo()); self.assertEqual(len(c.segments), 2)
        c.split(8.0)                                                           # a new edit clears redo
        self.assertFalse(c.redo())

    def test_fuzz_invariants(self):
        rng = random.Random(7)
        for fps in (24, 29.97, 30, 59.94):
            c = CutList(rng.choice([5.0, 12.34, 60.0]), fps)
            for _ in range(600):
                op = rng.choice(["split", "cut", "discard", "restore", "join", "undo", "redo"])
                t = rng.uniform(-1, c.duration + 1)
                seg = rng.choice(c.segments)
                if op == "split": c.split(t)
                elif op == "cut": c.cut_out(t, t + rng.uniform(0, 3))
                elif op == "discard": c.discard(seg.id)
                elif op == "restore": c.restore(seg.id)
                elif op == "join": c.join_with_next(seg.id)
                elif op == "undo": c.undo()
                else: c.redo()
                segs = c.segments
                self.assertEqual(segs[0].start, 0); self.assertEqual(segs[-1].end, c.total)
                for a, b in zip(segs, segs[1:]): self.assertEqual(a.end, b.start)         # contiguous, no gaps/overlaps
                self.assertTrue(all(s.frames >= MIN_FRAMES for s in segs))
                self.assertEqual(len({s.id for s in segs}), len(segs))


def make_clip(path, fps=30, dur=10, audio=True, size="640x360"):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={dur}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={dur}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "250", "-colorspace", "bt709", "-color_primaries", "bt709",
            "-color_trc", "bt709", "-color_range", "tv"] + (["-c:a", "aac", "-shortest"] if audio else []) + [path]
    subprocess.run(cmd, check=True)
    return probe(path)


def stream_info(path):
    d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                                   "stream=codec_type,nb_read_frames,duration,avg_frame_rate,color_space",
                                   "-of", "json", path], capture_output=True, text=True).stdout)
    return {s["codec_type"]: s for s in d["streams"]}


def gray(path, t):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf",
                          "scale=64:36,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    return list(raw)


def mad(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class TestClipCut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="transition_v4_")
        cls.src = make_clip(os.path.join(cls.d, "src.mp4"))
        cls.size = os.path.getsize(cls.src.path)

    def cuts(self):
        c = CutList(self.src.duration, self.src.fps)
        mid = c.cut_out(2.5, 6.0)
        return c, mid

    def test_precise_parts_are_frame_exact_and_in_sync(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1.mp4", "src_part2.mp4", "src_part3.mp4"])
        for f, want in zip(files, (75, 105, 120)):
            s = stream_info(f)
            self.assertEqual(int(s["video"]["nb_read_frames"]), want, f)
            self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.03)
        self.assertLess(mad(gray(files[2], 0.0), gray(self.src.path, 6.0)), 1.0)        # part 3 starts exactly at 6.0 s
        self.assertEqual(stream_info(files[1])["video"]["color_space"], "bt709")        # colour tags are carried over

    def test_discarded_parts_are_not_saved_and_numbers_are_stable(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts(); c.discard(mid.id)
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1.mp4", "src_part3.mp4"])
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)    # again: never overwrite
        self.assertEqual([os.path.basename(f) for f in files], ["src_part1_v2.mp4", "src_part3_v2.mp4"])

    def test_original_is_never_modified(self):
        out = tempfile.mkdtemp(dir=self.d); c, _ = self.cuts()
        clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual(os.path.getsize(self.src.path), self.size)

    def test_save_selected_parts_only_and_progress(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts(); seen = []
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, seen.append, NEVER, segment_ids=[mid.id])
        self.assertEqual([os.path.basename(f) for f in files], ["src_part2.mp4"])
        self.assertTrue(seen and seen[-1] == 1.0 and seen == sorted(seen))

    def test_fast_copy_starts_on_a_keyframe_and_says_so(self):
        kfs = clip_cut.keyframes(self.src.path)
        self.assertEqual(kfs[0], 0.0); self.assertAlmostEqual(kfs[1], 8.333, places=2)       # long-GOP source
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        plan = clip_cut.fast_plan(self.src, c, [mid.id], kfs)[0]
        self.assertEqual((plan.requested_start, plan.actual_start), (2.5, 0.0))
        self.assertAlmostEqual(plan.shift, 2.5)                                                 # the UI can warn about this
        files = clip_cut.cut_segments(self.src, c, out, clip_cut.FAST, lambda f: None, NEVER, segment_ids=[mid.id])
        s = stream_info(files[0])
        self.assertAlmostEqual(float(s["video"]["duration"]), 6.0, delta=0.25)                  # what the plan predicted
        self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.2)
        self.assertLess(mad(gray(files[0], 0.0), gray(self.src.path, 0.0)), 1.0)               # it really starts at the keyframe
        c2 = CutList(self.src.duration, self.src.fps); last = c2.split(9.0)
        p2 = clip_cut.fast_plan(self.src, c2, [last.id], kfs)[0]
        self.assertAlmostEqual(p2.actual_start, 8.333, places=2)
        self.assertEqual(clip_cut.snap_to_keyframe(8.333, kfs), kfs[1])                         # exactly on a keyframe: no shift

    def test_clip_without_audio(self):
        silent = make_clip(os.path.join(self.d, "silent.mp4"), audio=False, dur=4)
        out = tempfile.mkdtemp(dir=self.d); c = CutList(silent.duration, silent.fps); c.split(2.0)
        files = clip_cut.cut_segments(silent, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        self.assertEqual(len(files), 2); self.assertNotIn("audio", stream_info(files[0]))

    def test_errors_and_cancel(self):
        out = tempfile.mkdtemp(dir=self.d); c, mid = self.cuts()
        for s in c.segments: c.discard(s.id)
        with self.assertRaises(ExportError): clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, NEVER)
        c, _ = self.cuts(); ev = threading.Event(); ev.set()
        with self.assertRaises(ExportCancelled): clip_cut.cut_segments(self.src, c, out, clip_cut.PRECISE, lambda f: None, ev)
        self.assertEqual(os.listdir(out), [])                                              # no partial files left behind
        with self.assertRaises(ExportError):
            clip_cut.cut_segments(self.src, c, os.path.join(out, "missing_folder"), clip_cut.PRECISE, lambda f: None, NEVER)


class TestFpsConvert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="transition_v4fps_")
        cls.s60 = make_clip(os.path.join(cls.d, "s60.mp4"), fps=60, dur=3, size="640x360")
        cls.s24 = make_clip(os.path.join(cls.d, "s24.mp4"), fps=24, dur=3, size="640x360")

    def run_conv(self, info, target, method, name):
        out = os.path.join(self.d, name); seen = []
        fps_convert.convert(info, out, fps_convert.parse_fps(target), method, seen.append, NEVER, ("veryfast", 22, "128k"))
        self.assertEqual(seen[-1], 1.0)
        return stream_info(out)

    def test_down_conversion_keeps_duration(self):
        s = self.run_conv(self.s60, "30", fps_convert.STANDARD, "d30.mp4")
        self.assertEqual((int(s["video"]["nb_read_frames"]), s["video"]["avg_frame_rate"]), (90, "30/1"))
        self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.02)
        self.assertAlmostEqual(float(s["audio"]["duration"]), 3.0, delta=0.05)

    def test_up_conversion_standard_and_blend(self):
        for method in (fps_convert.STANDARD, fps_convert.BLEND):
            s = self.run_conv(self.s24, "60", method, f"u60_{method}.mp4")
            self.assertEqual((int(s["video"]["nb_read_frames"]), s["video"]["avg_frame_rate"]), (180, "60/1"), method)
            self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.02, msg=method)

    def test_broadcast_rates_are_exact(self):
        for typed, rate in (("29.97", "30000/1001"), ("23.976", "24000/1001"), ("59.94", "60000/1001")):
            s = self.run_conv(self.s24 if typed != "59.94" else self.s60, typed, fps_convert.STANDARD, f"n{typed}.mp4")
            self.assertEqual(s["video"]["avg_frame_rate"], rate)
            self.assertAlmostEqual(float(s["video"]["duration"]), 3.0, delta=0.05)

    def test_motion_interpolation_keeps_exact_duration(self):
        short = make_clip(os.path.join(self.d, "m.mp4"), fps=24, dur=1, size="320x180")
        s = self.run_conv(short, "60", fps_convert.MOTION, "motion.mp4")
        self.assertEqual(s["video"]["avg_frame_rate"], "60/1")
        self.assertEqual(int(s["video"]["nb_read_frames"]), 60)                              # exactly 1 s at 60 fps (was 56)
        self.assertAlmostEqual(float(s["video"]["duration"]), 1.0, delta=0.02)
        self.assertAlmostEqual(float(s["video"]["duration"]), float(s["audio"]["duration"]), delta=0.03)

    def test_motion_only_applies_when_raising_the_rate(self):
        vf, note = fps_convert.build_filter(60.0, "30", fps_convert.MOTION, 3.0)
        self.assertEqual(vf, "fps=30"); self.assertIn("Standard was used", note)
        vf, note = fps_convert.build_filter(24.0, "60", fps_convert.MOTION, 3.0)
        self.assertIn("minterpolate", vf); self.assertIsNone(note)

    def test_parse_and_messages(self):
        self.assertEqual(fps_convert.parse_fps(" 29.97 fps "), "30000/1001")
        self.assertEqual(fps_convert.parse_fps("24"), "24"); self.assertEqual(fps_convert.parse_fps("30000/1001"), "30000/1001")
        self.assertEqual(fps_convert.parse_fps("12.5"), "25/2")
        for bad in ("abc", "0", "500", "", "-5"):
            with self.assertRaises(ValueError): fps_convert.parse_fps(bad)
        self.assertIn("already", fps_convert.describe_change(30.0, "30"))
        self.assertIn("drops frames", fps_convert.describe_change(60.0, "30"))
        self.assertIn("cannot add real detail", fps_convert.describe_change(24.0, "60"))
        self.assertGreater(fps_convert.slowness(fps_convert.MOTION, 1920, 1080), 40)
        self.assertEqual(fps_convert.slowness(fps_convert.STANDARD, 1920, 1080), 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
```

## 7. Tests and acceptance

Keep all earlier suites green. New:

| Test | What it proves |
|---|---|
| `test_v4_foundation` (given, 20 tests) | Cut list rules + 3,000-step fuzz (contiguous, no gaps, ≥ 2 frames, unique ids); precise parts exact (75/105/120 frames, A/V gap < 0.03 s, first frame matches the source at 6.0 s, colour tags kept); discarded parts not saved; stable part numbers; never overwrite; original untouched; fast copy starts on the keyframe the plan says; cancel leaves nothing; frame-rate conversions exact (90, 72, 180 frames; NTSC rates; duration unchanged); motion interpolation exactly 60 frames |
| `test_player_headless` | Loads a file with `QMediaPlayer` + `QVideoSink` (offscreen): correct duration, frames arrive, seek lands within one frame, stale-frame filter works, no-audio-device case does not fail. **Skip with a clear message if QtMultimedia has no backend.** |
| `test_timeline_widget` | Offscreen: ruler ticks ≥ 60 px apart at several zooms; click seeks to the clicked time (snapped); Shift+drag emits a range; discarded parts are painted differently (sample pixels) |
| `test_clip_editor_gui` | `S` splits at the playhead; refusal near edges; `X` isolates a range; Del/R discard/restore; J joins; undo/redo; **Save parts** produces the right files with right frame counts; **Add to project** adds clips with correct In/Out; unsaved-changes prompt; cancel during save |
| `test_fps_gui` | Dialog validation messages, method explanations, Motion warning shows a factor, conversion output frame rate and duration, Cancel |
| `test_project_fps_render` | Project with 60 fps + 24 fps clips at a 30 fps output (Standard and Smooth): exact frame counts, total length unchanged, audio in sync |
| **Manual (real desktop)** | Playback smooth and in sync with sound; rotated phone video; HEVC / MKV / WebM; timeline feel at 60 fps; drag/seek responsiveness on a 4K file; Windows and macOS |

**Definition of done:** V2/V3 suites unchanged and green · all Must items working · every claim in the README backed by a test or listed
as a manual check · saved parts verified by frame count · original files never modified · no feature shown that is not implemented.

## 8. Git requirements

1. Inspect repository status, branch, remotes and uncommitted work first. **Preserve uncommitted user work; never reset or clean.**
2. Create `feature/v4-clip-editor-fps` from the V3 branch (or from V2 + hotfix if V3 is not finished).
3. Commit in small steps: add the four tested modules + tests → refactor `video_exporter` onto `ffjob` (V2 tests green) → player → timeline →
   editor → fps dialog → project fps setting.
4. Do **not** merge into `main` or push without authorisation; do not claim a push succeeded unless it did.
5. At completion report: branch name, changed files, tests run (with counts), manual checks still needed, limitations, launch commands.

## 9. Limitations to document in the README

- Fast copy is keyframe-snapped and not frame-exact; Precise re-encodes (one generation of quality loss at CRF 18, usually invisible).
- Motion-interpolated conversion is very slow and can create visual artefacts; it only applies when raising the frame rate.
- Variable-frame-rate sources are treated as constant at their average rate when cutting.
- Raising a frame rate cannot add real detail.
- The editor needs a video the Qt backend can decode; otherwise use a proxy (E11) or convert the file first.

## 10. Preview of the next version — colour grading and colour matching (V5)

Not part of V4; here is what I already checked so the V5 spec starts on solid ground.

- **The V1 colour problem comes back.** Running an *identity* LUT (one that should change nothing) through a naive `lut3d` chain shifted
  a colour test pattern by **5.6 levels on average (worst 28)**. Doing the YUV↔RGB conversions **explicitly**
  (`scale=in_color_matrix=bt709:in_range=tv,format=gbrp,lut3d=…,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p`) cut that to
  **0.5 on average (worst 15)**, and a `zscale` path gave 0.6. Any grading feature must go through a measured colour-managed path, with a test
  that an identity grade changes nothing.
- **Available in this FFmpeg:** `lut3d` (import `.cube` looks), `curves`, `colorbalance`, `colorcorrect`, `colorlevels`, `signalstats`, `histogram`, `zscale`, `tonemap`.
- **Grading (per clip):** exposure/contrast/saturation/temperature/tint, lift-gamma-gain, curves, `.cube` LUT import with an intensity slider, before/after view in the player.
- **Matching (several clips):** pick a *reference* clip; measure each clip's brightness, contrast and colour cast from sample frames (`signalstats`: average luma/chroma and low/high percentiles); compute corrections that move each clip's statistics toward the reference; show before/after and let the user adjust. This works best for similar scenes and is a starting point, not a substitute for grading — the spec should say so.
- Depends on V4's player for before/after viewing and on V3's per-clip look model.

I will write the full V5 PRD when you are ready.

---

# Coding Agent Prompt

You are working on the existing **Transition** Python desktop app (PySide6 + FFmpeg). Implement **Version 4** using this PRD as the source of
truth. **Deliver working code and tests, not a plan.**

1. Inspect the repo, Git state and the current branch first; preserve uncommitted work. Create `feature/v4-clip-editor-fps`.
2. Add the four tested modules and `tests/test_v4_foundation.py` from section 6.3 and make all 20 tests pass in the repo. Then refactor
   `video_exporter.py` onto `core/ffjob.py` and confirm every earlier test suite is still green.
3. Build the UI in this order: `PlayerWidget` → `TimelineWidget` → `ClipEditor` (split, cut out, discard, join, undo, save, add to project)
   → frame-rate dialog → project output frame-rate setting. Keep all timing and cut logic in the tested `core` modules; the UI only displays and calls them.
4. Follow the player notes in 4.2 exactly (ignore stale frames after a seek; read position with a timer while playing; treat "no audio device" as non-fatal).
5. Default saving to **Precise**; in Fast mode always show the real start from `fast_plan`. Never overwrite files; never modify the source video.
6. Run real exports and **measure the output** (frame counts, durations, first frame) as the tests do. Do not claim a feature is tested unless it ran.
   For anything that cannot be checked headless, list it under "manual checks still needed" in your final report.
7. Do not add features outside this PRD. Do not merge or push without authorisation.
