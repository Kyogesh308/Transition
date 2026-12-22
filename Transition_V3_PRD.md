# Transition — Version 3 PRD

**Version:** 3.0\
**Git branch:** `feature/v3-workflow-creative`\
**Baseline:** working V2 (`feature/v2-transitions-audio-cuts`) **plus the V2.0.1 hotfix in section 0**\
**Stack:** Python 3.11+, PySide6, FFmpeg 5+ / FFprobe

---

## 0. Read first — V2.0.1 hotfix (Zoom in / Zoom out freeze)

Do this **before** starting V3. It is small, tested, and V3 depends on its rules (section 3.1).

### 0.1 What went wrong

V2 built **Zoom in, Zoom out, Colour washout and Additive dissolve** with `xfade=transition=custom:expr=…`. FFmpeg
*interprets that expression for every pixel of every frame* of the transition. The zoom expression also samples several
neighbouring pixels per pixel. My V2 tests only used ≤ 720p clips, so I under-estimated the cost; on 1080p footage it
becomes so slow that the progress bar sits on one frame and the export looks frozen. That was my miss: the V2 README
said "5–15 s extra" and that figure does not hold at 1080p.

Measured here (FFmpeg 6.1, 1920×1080, 30 fps, two 3 s clips, 1 s transition), **transition stage only**:

| Effect (V2 implementation) | Time |
|---|---|
| Zoom in (custom expression) | **> 100 s** (stopped waiting) |
| Zoom out (custom expression) | **> 100 s** (stopped waiting) |
| Colour washout (custom expression) | 32.2 s |
| Additive dissolve (custom expression) | 22.5 s |
| Native `zoomin` / `circleclose` / `fade` (for comparison) | 2.3 s / 1.9 s / 1.3 s |

### 0.2 About the fix you applied

- **Zoom in → native `zoomin`: good.** Fast and correct.
- **Zoom out → `circleclose`: fast, but it is not a zoom.** `circleclose` is the *iris*: the outgoing picture shrinks to a
  circle in the centre. I measured this earlier (Iris "close": outgoing picture stays in the centre, incoming appears at the
  corners). So **Zoom out and Iris-in now render the same thing**, which is a duplicate effect that is mislabelled.
  FFmpeg has no native "zoom out" transition, so it needs the approach below.

### 0.3 Recommended fix (tested)

Do the zoom by **scaling the clip itself** (FFmpeg's `scale` with a per-frame expression, which is fast native code), and
keep the join as a plain native cross dissolve:

- *Zoom in*: the outgoing clip pushes in (scale 1 → 1+strength) over its **last** *duration* seconds while dissolving into
  the unscaled next clip.
- *Zoom out*: the incoming clip starts magnified (1+strength) and **settles to normal size** over its **first**
  *duration* seconds while dissolving in.
- Colour washout: fade-to-colour / fade-from-colour on the dissolve window (native `fade` filter). Additive dissolve:
  dissolve plus a brightness surge (native `eq`). Both stop using custom expressions.

Result on the same 1080p test, **full export** (H.264 + AAC, 5 s output): zoom in 7.5 s, zoom out 8.3 s, colour washout
9.5 s, additive dissolve 7.5 s, plain cross dissolve 6.6 s. I also looked at frames: zoom in magnifies the outgoing picture
as it dissolves into B; zoom out starts with B magnified and it settles. The existing 33 timing tests and all 17 visual /
mixed-sequence render tests pass with the change.

Honest trade-offs: the *Additive dissolve* is now "dissolve + brightness surge", an approximation of a true additive blend;
the zoom is centred (no off-centre zoom point); washout colours go through FFmpeg's `fade` colour conversion, so check a
non-white/non-black colour visually.

**Apply it** on a branch `hotfix/v2.0.1-fast-effects` cut from your V2 branch (replace your `circleclose` edit):

**(a) `core/effects.py` — replace the `Visual` dataclass:**

```python
@dataclass
class Visual:
    """How one boundary is rendered.

    kind "cut"   -> plain concatenation (no overlap)
    kind "xfade" -> FFmpeg xfade with ``xfade`` as its option string (overlap = effect duration)
    ``window`` (optional) post-processes the frames around the boundary: called with
    (mid_label, out_label, ctx, window_seconds, uid) and returns filter-graph fragments.
    """
    kind: str
    xfade: str = ""
    window: Callable[[str, str, RenderCtx, float, str], list[str]] | None = None
    # Per-clip filters (fragments such as "scale=...,crop=..."), called with (ctx, clip_picture_length, overlap):
    out_filter: Callable[[RenderCtx, float, float], str] | None = None   # applied to the OUTGOING clip (its last `overlap` s)
    in_filter: Callable[[RenderCtx, float, float], str] | None = None    # applied to the INCOMING clip (its first `overlap` s)
```

**(b) `core/effects.py` — delete `_yuv709`, `_sample`, `_magnified`, and replace `_washout`, `_additive`, `_zoom_in`,
`_zoom_out` with:**

```python
def _washout(p, c) -> Visual:
    """Fade through a solid colour using native fade filters on the dissolve window (fast at any resolution)."""
    col = p.get("color", "#FFFFFF").lstrip("#")

    def window(mid: str, out: str, ctx: RenderCtx, d: float, uid: str) -> list[str]:
        h = d / 2
        return [f"[{mid}]split=2[{uid}a][{uid}b]",
                f"[{uid}a]trim=end={h:.5f},setpts=PTS-STARTPTS,fade=t=out:st=0:d={h:.5f}:color=0x{col}[{uid}c]",
                f"[{uid}b]trim=start={h:.5f},setpts=PTS-STARTPTS,fade=t=in:st=0:d={h:.5f}:color=0x{col}[{uid}d]",
                f"[{uid}c][{uid}d]concat=n=2:v=1:a=0[{out}]"]
    return Visual("xfade", "transition=fade", window)


def _additive(p, c) -> Visual:
    """Dissolve with a brightness surge at the midpoint (native `eq`, evaluated per frame, not per pixel)."""
    def window(mid: str, out: str, ctx: RenderCtx, d: float, uid: str) -> list[str]:
        return [f"[{mid}]eq=brightness='0.30*sin(PI*t/{d:.5f})':eval=frame[{out}]"]
    return Visual("xfade", "transition=fade", window)


def _zoom_filter(ctx: RenderCtx, expr: str) -> str:
    """Magnify about the centre by ``expr`` (evaluated per frame, `t` = seconds into the clip), then crop back to size."""
    return (f"scale=w='trunc({ctx.width}*{expr}/2)*2':h='trunc({ctx.height}*{expr}/2)*2':eval=frame:flags=bicubic,"
            f"crop={ctx.width}:{ctx.height},setsar=1")


def _zoom_in(p, c) -> Visual:
    z = float(p.get("strength", 0.5))

    def out_filter(ctx: RenderCtx, length: float, dv: float) -> str:   # pushes in over the clip's last `dv` seconds
        return _zoom_filter(ctx, f"(1+{z}*clip((t-{length - dv:.5f})/{dv:.5f},0,1))")
    return Visual("xfade", "transition=fade", out_filter=out_filter)


def _zoom_out(p, c) -> Visual:
    z = float(p.get("strength", 0.5))

    def in_filter(ctx: RenderCtx, length: float, dv: float) -> str:    # starts zoomed in, settles over the first `dv` seconds
        return _zoom_filter(ctx, f"(1+{z}*clip(1-t/{dv:.5f},0,1))")
    return Visual("xfade", "transition=fade", in_filter=in_filter)
```

(The registry entries for `color_washout`, `additive_dissolve`, `zoom_in`, `zoom_out` keep their existing `build=` names and
parameters; no registry change is needed.)

**(c) `core/transition_engine.py` — apply the per-clip filters (diff against V2):**

```diff
--- a/core/transition_engine.py
+++ b/core/transition_engine.py
@@ -72,14 +72,22 @@ def build_filter_graph(project: Project, p: Plan, max_height: int | None = None)
     n = len(project.clips)
     parts: list[str] = []
 
+    visuals = [b.effect().build(b.all_params(), ctx) for b in project.bounds]
+
     # ---------------------------------------------------------------- picture: one normalised segment per clip
     for s in p.video:
         info: VideoInfo = project.clips[s.clip].info
+        i = s.clip
+        extra = ""
+        if i > 0 and visuals[i - 1].in_filter:          # e.g. zoom out: the incoming clip settles over its first seconds
+            extra += visuals[i - 1].in_filter(ctx, s.length, p.overlaps[i - 1]) + ","
+        if i < n - 1 and visuals[i].out_filter:         # e.g. zoom in: the outgoing clip pushes in over its last seconds
+            extra += visuals[i].out_filter(ctx, s.length, p.overlaps[i]) + ","
         parts.append(
             f"[{s.clip}:v:0]trim=start={s.src_in:.6f}:end={s.src_out:.6f},setpts=PTS-STARTPTS,"
             f"scale={W}:{H}:force_original_aspect_ratio=decrease:out_range=tv,"
             f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p,"
-            f"{_to_bt709(info)}setpts=PTS-STARTPTS,trim=duration={s.length:.6f},setpts=PTS-STARTPTS,"
+            f"{_to_bt709(info)}setpts=PTS-STARTPTS,{extra}trim=duration={s.length:.6f},setpts=PTS-STARTPTS,"
             f"settb=AVTB[v{s.clip}]")
 
     # ---------------------------------------------------------------- picture: join the segments
@@ -87,8 +95,7 @@ def build_filter_graph(project: Project, p: Plan, max_height: int | None = None)
     windows = []   # (centre, length, builder) for overlay-style effects, applied after the join
     for i in range(1, n):
         b = project.bounds[i - 1]
-        eff = b.effect()
-        vis = eff.build(b.all_params(), ctx)
+        vis = visuals[i - 1]
         nxt = f"cv{i}"
         if vis.kind == "cut":
             parts.append(f"[{cur}][v{i}]concat=n=2:v=1:a=0[{nxt}raw]")
```

---

## 1. Objective

V1 joins clips. V2 added sound-led cuts and a transition library. **V3 makes the app pleasant to use day to day and adds
a first creative toolkit**: remember my settings, save my work, pick quality/size, add title cards and background music,
and polish clips with speed and colour looks — without turning Transition into a full timeline editor.

**Decision recorded here:** my earlier roadmap listed separate "v2.1 polish" and "v2.2 projects" releases. V3 **folds those
in** (they are small), so the next releases are V3 (this document) → V4 (distribution/performance tools) → V5 (AI).

## 2. Principles (carried over, plus new ones)

- Every transition is configured at the boundary between two adjacent clips. Visual duration and audio lead/tail stay separate.
- Python orchestrates; FFmpeg processes. Source media is never modified.
- Never show a feature as working if it is a placeholder. A feature that needs a missing FFmpeg capability is **hidden or
  disabled with a one-line reason**, never broken.
- **Performance rule (new, from the zoom bug):** no effect may use `xfade=transition=custom` or any per-pixel interpreted
  expression at export resolution. Prefer native filters; per-*frame* expressions (`scale eval=frame`, `eq eval=frame`) are fine.
- **Never look frozen (new):** the user must always see progress or an explicit "still working" message.
- Timing maths stays pure Python and unit-tested before any FFmpeg graph is generated; V2's 33 timing tests must keep passing unchanged.

## 3. Feature list

Priorities: **Must** = required for V3 acceptance · **Should** = implement when reliable · **Later** = not in V3.

### A. Performance and reliability

| ID | Feature | Priority |
|---|---|---|
| A1 | V2.0.1 hotfix (section 0) | Must |
| A2 | Performance budget enforced by tests (3.1) | Must |
| A3 | "Still working…" feedback + elapsed time during long renders | Must |
| A4 | Diagnostics: *Copy details* button on errors + a log file with the last FFmpeg command and error | Should |

### B. Workflow

| ID | Feature | Priority |
|---|---|---|
| B1 | Drag and drop video files onto the window | Must |
| B2 | Remember settings between launches (folder, filename, quality, size, window) | Must |
| B3 | Output presets: **quality** (Draft / Standard / High) and **resolution** (match first clip, 2160p … 480p) | Must |
| B4 | Save / open projects (`.transition` file), relink missing files | Must |
| B5 | "Copy picture settings to all" / "Copy sound settings to all" on each boundary card | Should |
| B6 | Loudness normalisation option (single pass, −16 LUFS) | Should |
| B7 | Clip thumbnails in the sequence list | Should |
| B8 | Undo / redo | Later |

### C. Creative toolkit

| ID | Feature | Priority |
|---|---|---|
| C1 | **Title cards**: text on a solid-colour clip, inserted anywhere in the sequence | Must |
| C2 | **Background music** with volume, fades, looping, and **auto-ducking** under clip audio | Must |
| C3 | Text overlay on a clip (one caption per clip) | Should |
| C4 | Per-clip **speed** 0.25×–4× (picture and sound) | Should |
| C5 | Per-clip **colour looks** (B&W, Sepia, Warm, Cool, Vivid, Faded + brightness/contrast/saturation) | Should |
| C6 | Burn in subtitles from an `.srt` file | Should (only if FFmpeg has the `subtitles` filter) |
| C7 | In-app preview player (falls back to the system player) | Should |

### Not in V3 (moved to V4+)

Timeline view, **cutaway/insert**, crosscut, installers with bundled FFmpeg, hardware-accelerated encoding, HDR tone
mapping, batch/command-line mode, all AI features, pitch-preserving speed, keyframe animation, plugin system.

## 4. Specifications

### 4.1 Performance budget (A2, A3)

- **Budget:** on 1920×1080 test clips (two 3 s clips, one 1 s transition), the *full export* of every effect offered in the UI
  must take **≤ 2.0 × the plain cross-dissolve time + 3 s**. (Measured after the hotfix: worst case 9.5 s against 6.6 s.)
- **Static guard:** a unit test fails if any registered effect's `xfade` string contains `custom`.
- **Progress:** the progress bar already follows FFmpeg's `out_time`. Add a 1-second UI timer during a job: show
  `Processing… 42 %  ·  elapsed 0:38`. If progress has not changed for **15 s**, append `  ·  still working (complex effects can take a moment)`.
  Cancel must remain responsive at all times.

### 4.2 Workflow

**B1 Drag and drop.** `MainWindow.setAcceptDrops(True)`; `dragEnterEvent` accepts URLs that are local files; `dropEvent` passes
paths to the existing `add_paths()` (so invalid files get the same "skipped" message). Dropping a `.transition` file opens the project.
Ignore drops while a job is running. Folders are not expanded in V3.

**B2 Persisted settings.** Use `core/settings.py` (section 5, tested). Keys: `output/folder`, `output/filename`,
`output/quality`, `output/resolution`, `audio/loudnorm`, `ui/last_open_dir`, `window/geometry`. Load on start-up, save when
a value changes and on close. Every read has a default, so a missing or corrupt store never blocks start-up.
The "Add videos" dialog starts in `ui/last_open_dir`.

**B3 Output presets.** Implemented by `core/presets.py` (section 5, tested).

| Quality | x264 preset | CRF | Audio |
|---|---|---|---|
| Draft (fast, small) | veryfast | 28 | 128 k |
| Standard | medium | 23 | 160 k |
| **High (default — identical to V2)** | medium | 20 | 192 k |

Resolution: *Match first clip* (default, V2 behaviour), 2160p, 1440p, 1080p, 720p, 480p. The width follows the first clip's
aspect ratio (even numbers, rounded half up); other clips are letter-boxed exactly as in V2. The existing `max_height=480`
used by Preview stays and always wins over the user's choice.

**B4 Projects.** File → New / Open… / Save / Save As… (+ Ctrl+N/O/S). Format and loader in `core/project_io.py` (section 5, tested):
JSON, `.transition`, written atomically (temp file then rename), paths stored both absolute and relative to the project file.
Missing files are **never dropped silently**: the loader returns them in `missing`, the UI asks "Locate…" for each and lists any
that remain unresolved. A project saved by a newer version refuses to open with a plain message. **V3 extends the schema to
`version: 2`** (new keys below) and must still load version 1 files.

```json
{
  "format": "transition-project", "version": 2,
  "clips": [
    {"kind": "file",  "path": "C:/v/a.mp4", "relative_path": "a.mp4", "trim_in": 0.0, "trim_out": null,
     "volume": 1.0, "speed": 1.0, "look": {"name": "none", "brightness": 0, "contrast": 1, "saturation": 1},
     "overlay": null},
    {"kind": "title", "text": "Chapter 1", "duration": 3.0, "background": "#101820", "color": "#FFFFFF", "size": "medium"}
  ],
  "boundaries": [{"effect_id": "wipe", "duration": 1.0, "params": {"direction": "left"},
                  "audio_mode": "J_CUT", "audio_offset": 1.0, "audio_fade": 0.25}],
  "sequence": {"fade_in": 0.0, "fade_out": 0.0},
  "music": null,
  "subtitles": null,
  "output": {"folder": "", "filename": "combined.mp4", "quality": "high", "resolution": "Match first clip", "loudnorm": false}
}
```
Audio modes are stored by enum **name** (`SYNC`, `J_CUT`, `L_CUT`, `BRIDGE`, `ASYNC`) so display text can change safely.

**B5 Copy to all.** Two buttons per boundary card: *Copy picture to all* (effect, params, duration) and *Copy sound to all*
(mode, lead/tail, fade). Confirm first ("Replace the settings of the other N transitions?"), then run normal validation and show
any resulting card errors. Never silently change a boundary whose clips cannot support the value; skip it and report it.

**B6 Loudness.** Checkbox *Even out loudness (−16 LUFS)*. Final stage of the audio chain: `loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000`
(verified to run; `loudnorm` works internally at a higher sample rate, so resample back). Single pass: documented as
"dynamic normalisation", two-pass is Later. Place it **after** music is mixed and **before** the sequence fades and the limiter.

**B7 Thumbnails.** `core/thumbnails.py`: one frame at the clip's In point, `ffmpeg -ss <t> -i <file> -frames:v 1 -vf scale=96:-2`,
produced on a worker thread, cached in the temp dir by `(path, mtime, trim_in)`, shown as the list-item icon. Failure shows a
neutral placeholder; it must never block adding clips.

### 4.3 Title cards (C1)

A title card is a **clip that has no source file**: it behaves like any other clip (reorder, remove, transitions on both sides,
J/L-cut rules). Because it has no audio, a J-cut into it or an L-cut out of it falls back to Synchronized with the existing
"no audio" warning.

| Field | Range / default |
|---|---|
| Text | 1–200 characters, multi-line, any language |
| Duration | 1–10 s, step 0.5, default 3 |
| Background colour | default `#101820` |
| Text colour | default `#FFFFFF` |
| Size | Small 5 % / Medium 8 % (default) / Large 12 % of the output height |
| Fade in / out | 0.5 s each (fixed in V3) |
| Position | centred |

UI: **Add title…** button next to *Add videos…* opens `ui/title_dialog.py` (text, duration, two colour pickers, size); double-click
a title row to edit it. Title rows show "Title · 3.0 s".

Engine rules (all verified on FFmpeg 6.1 except the Windows path form, which needs a check on Windows):
- Generate the picture with `color=c=0x101820:s=<W>x<H>:r=<fps>:d=<dur>` — **no `-i` input** — then `drawtext`.
- **Never put user text into the filter string.** Write it to a temporary UTF-8 file and use `textfile=<path>:reload=0`.
- **Always add `expansion=none`.** Without it a `%` in the title ("100% done") is read as an expansion and logs "Stray %".
- Centre: `x=(w-text_w)/2:y=(h-text_h)/2`. Fade: `alpha='min(1,t/0.5)*min(1,(DUR-t)/0.5)'`.
- Font: `core/fonts.py` returns the first existing file from a per-OS list (Windows `C:\Windows\Fonts\segoeui.ttf`, `arial.ttf`;
  macOS `/System/Library/Fonts/Supplemental/Arial.ttf`, `/System/Library/Fonts/Helvetica.ttc`; Linux `fc-match -f '%{file}' sans`,
  then DejaVuSans). If none is found, disable *Add title…* with the reason. Filter-path escaping: use `/` separators and escape
  the drive colon, e.g. `fontfile='C\:/Windows/Fonts/segoeui.ttf'`; put this in one tested helper `escape_filter_path()`.
- Input indexing: titles consume **no** input number. The engine builds `input_index[clip_index]` (None for titles) and uses it
  everywhere it currently uses the clip index (`[{i}:v:0]`, `[{i}:a:0]`, the `-i` list).
- Temp text files are deleted in a `finally` after the job, and previews use their own copies.

Model: `ClipSpec.kind` (`"file"` | `"title"`) and a `TitleSpec` dataclass; a title's `info` is a small stand-in object with
`name`, `duration`, `has_audio=False`, `path=None` and the output width/height/fps, so `timeline.plan()` needs **no changes** for titles.

### 4.4 Background music with ducking (C2)

One music track for the whole video.

| Field | Range / default |
|---|---|
| File | mp3, wav, m4a, aac, flac, ogg (anything FFprobe reads as audio) |
| Volume | 0–200 %, default 35 % |
| Fade in / out | 0–10 s, defaults 1 s / 2 s |
| Loop to fit | on by default (otherwise it simply ends) |
| Ducking | Off / Light / **Medium** (default) / Strong |

Ducking preset parameters for `sidechaincompress` — Medium is the verified setting; Light and Strong must be checked by the
implementer with the same measurement:

| Preset | threshold | ratio | attack | release |
|---|---|---|---|---|
| Light | 0.05 | 4 | 20 ms | 400 ms |
| **Medium (verified)** | **0.03** | **10** | **20 ms** | **300 ms** |
| Strong | 0.02 | 20 | 20 ms | 500 ms |

Verified graph (speech = the mixed clip audio; the music file is a separate `-stream_loop -1 -i music.wav`):

```
[speech]asplit=2[sp][sc];
[music]aformat=channel_layouts=stereo,volume=0.35,atrim=duration=T,asetpts=PTS-STARTPTS,
       afade=t=in:st=0:d=1,afade=t=out:st=T-2:d=2[mu];
[mu][sc]sidechaincompress=threshold=0.03:ratio=10:attack=20:release=300[duck];
[sp][duck]amix=inputs=2:normalize=0:duration=first[mixed]
```
Measured here: music level fell to **9 %** of its normal level while speech played, returned to 100 % afterwards, looped past its
1 s source length, and faded out. (`-stream_loop` only works on real files; it fails on synthetic `lavfi` sources.)
Order of the final audio chain: clip mix → music/ducking → loudness (if on) → sequence fades → limiter. If the project has
no clip audio at all, skip ducking (nothing to duck under) and just mix the music. A music file that cannot be read is
reported before the job starts; it is never silently skipped.

### 4.5 Text overlay on a clip (C3)

One caption per clip: text (≤ 120 chars), position (3×3 grid: top/middle/bottom × left/centre/right), size (Small/Medium/Large),
colour, **start** (s from clip start) and **duration** (0.5 s – clip length), fade 0.3 s. Implemented with the same `drawtext`
rules as 4.3 plus `enable='between(t,A,B)'`, applied inside the per-clip picture chain so `t` is the clip's own time and the
caption moves with the clip when it is reordered. Validate that start + duration fit inside the clip.

### 4.6 Per-clip speed (C4)

Range 0.25×–4.0× (presets 0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4; typed values allowed), default 1.0.

- **Picture:** `setpts=PTS/S` after the trim. **Sound:** `atempo` chain of stages each between 0.5 and 2.0
  (4× = `atempo=2,atempo=2`; 0.25× = `atempo=0.5,atempo=0.5`). Pitch is **not** preserved (documented limitation).
  `atempo` is slightly inexact (measured 0.5×0.5 on 2 s → 7.94 s instead of 8 s), so always follow it with `apad,atrim=duration=<exact>`.
- **Timing model (important):** keep *source* in/out points in source seconds, but all **timeline lengths become
  `(src_out − src_in) / speed`**. The sync rule becomes `ta − tv = (ain − vin) / speed`. **J-cut lead, L-cut tail, sound-bridge
  length, jump-cut skip and visual duration are all measured in output (timeline) seconds**; the source range they borrow is
  `offset × speed`. Implement this inside `core/timeline.py`; every existing V2 unit test (speed = 1) must pass **unchanged**.
- Add a fuzz test with random speeds asserting: no negative timestamps, audio/picture lengths equal for a speed-changed clip,
  and the sync invariant above wherever picture and sound overlap.

### 4.7 Colour looks (C5)

Per clip: a look + three sliders (brightness −0.30…0.30, contrast 0.70…1.50, saturation 0…2.0). All filters are native and work
in YUV, so they do **not** cause the RGB round-trip colour shift that V1 had to fix. Do not use `colorchannelmixer`/`colorbalance` for looks.

| Look | Filter |
|---|---|
| None | (nothing) |
| Black & white | `hue=s=0` |
| Sepia | `hue=s=0,lutyuv=u=120:v=146` |
| Warm | `colortemperature=temperature=4500` |
| Cool | `colortemperature=temperature=9000` |
| Vivid | `eq=saturation=1.4:contrast=1.08` |
| Faded | `eq=saturation=0.7:contrast=0.9:brightness=0.04` |
| Manual sliders | `eq=brightness=B:contrast=C:saturation=S` (only if not at defaults) |

(Sepia, Warm and the `eq` form were executed successfully; judge the exact look on real footage and adjust numbers if needed.)
Looks apply per clip **before** the join, so a transition between two clips with different looks blends them.

### 4.8 Subtitle burn-in (C6)

One `.srt` per project; times refer to the **final video**. `subtitles=filename='<escaped path>':force_style='FontSize=<n>,Outline=1,Shadow=0'`
(verified with a simple SRT). Probe `ffmpeg -filters` at start-up (`core/capabilities.py`); if `subtitles` is missing, hide the
feature with the reason "this FFmpeg build has no subtitle support". Reuse `escape_filter_path()`. Apply **last** in the picture
chain, after overlays and sequence fades are decided, so text is not faded unless the user's fade covers it.

### 4.9 In-app preview (C7)

`ui/preview_dialog.py` with `QMediaPlayer` + `QVideoWidget` (part of PySide6) and play/pause/seek. If `QtMultimedia` cannot be
imported or reports an error, fall back to `QDesktopServices.openUrl` (V2 behaviour). Preview files stay in the temp folder and
are deleted when the app closes. *Needs a manual check on a real desktop; it cannot be tested headless.*

### 4.10 Validation additions

New plan-level notes (all in `timeline.py` / the engine, never in UI code): title shorter than 1 s; overlay outside its clip;
music file unreadable or shorter than the video with *loop* off (info); subtitle file unreadable; speed out of range;
look sliders out of range; output resolution larger than the first clip (info: "upscaling"). Errors still block the job; the
existing warning-confirmation dialog is reused.

## 5. Files to write

### 5.1 New files

| File | Purpose | Status in this document |
|---|---|---|
| `core/presets.py` | Quality + resolution presets, `target_size()` | **Full code below, tested** |
| `core/project_io.py` | Project JSON save/load, relink, errors | **Full code below, tested** (schema v1; extend to v2) |
| `core/settings.py` | Persisted preferences (`QSettings`) | **Full code below, tested** |
| `tests/test_v3_foundation.py` | Tests for the three modules above | **Full code below, passes** |
| `core/capabilities.py` | `ffmpeg -version`, `-filters`, `-encoders` probing → `Capabilities(dataclass)`: `version`, `has_subtitles`, `has_drawtext`, `has_sidechain`, `has_loudnorm`; cached | To write |
| `core/fonts.py` | `default_font() -> str | None`, `escape_filter_path(path) -> str` | To write (spec in 4.3) |
| `core/titles.py` | `TitleSpec`, `TitleInfo`, `title_filter(spec, W, H, fps, font, textfile)` | To write (spec in 4.3) |
| `core/looks.py` | `LOOKS` table, `look_filter(look) -> str` | To write (table in 4.7) |
| `core/music.py` | `MusicSpec`, `DUCKING` presets, `music_graph(spec, total, has_speech)` | To write (graph in 4.4) |
| `core/graph_video.py` | Per-clip picture chain, joins, windows, overlays, subtitles (moved out of `transition_engine.py`) | To write (refactor) |
| `core/graph_audio.py` | Clip audio segments, music, ducking, loudness, limiter, fades (moved out of `transition_engine.py`) | To write (refactor) |
| `core/thumbnails.py` | `extract_thumbnail(path, t, out_path)`, cache key | To write (spec in 4.2 B7) |
| `core/diagnostics.py` | Write `transition.log` in the user data dir (last command + stderr tail); `copy_text()` helper | To write |
| `ui/title_dialog.py` | Add/edit title card | To write |
| `ui/clip_panel.py` | The "Selected clip" panel, extracted from `main_window.py`, extended with speed, look, overlay | To write |
| `ui/output_panel.py` | Folder, filename, quality, resolution, loudness, fades | To write |
| `ui/music_panel.py` | Music file, volume, fades, loop, ducking | To write |
| `ui/preview_dialog.py` | In-app player with fallback | To write |
| `tests/test_titles.py`, `tests/test_music_render.py`, `tests/test_speed_timeline.py`, `tests/test_perf.py`, `tests/test_golden_graph.py`, `tests/test_gui_v3.py` | See section 6 | To write |

### 5.2 Modified files

| File | Change |
|---|---|
| `core/effects.py` | Hotfix (section 0): `Visual.out_filter/in_filter`, native zoom/washout/additive; remove custom expressions |
| `core/timeline.py` | `ClipSpec.kind`, `speed`, `look`, `overlay`; timeline lengths divide by speed (4.6); new validation notes (4.10) |
| `core/transition_engine.py` | Becomes a thin orchestrator: `Project` (+ `music`, `subtitles`, `output: OutputOptions`), `build_command()`, calls `graph_video` / `graph_audio`; `input_index` mapping (4.3); quality/resolution from `presets` |
| `core/video_exporter.py` | Use `Quality` from presets; write diagnostics on failure; expose progress timestamps for the "still working" message |
| `core/video_info.py` | Add `probe_audio(path)` for music files (duration, has audio stream) |
| `ui/main_window.py` | Drag and drop, menus (File: New/Open/Save/Save As), settings load/save, use `clip_panel/output_panel/music_panel`, thumbnails, elapsed-time/still-working text, Add title… button |
| `ui/boundary_card.py` | *Copy picture to all* / *Copy sound to all* buttons |
| `README.md`, `requirements.txt` | New features, limits, tests; no new Python packages are required |

### 5.3 Code to add now (tested)

**`core/presets.py`**
```python
"""Output presets: encoding quality and output resolution (V3)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Quality:
    key: str
    label: str
    x264_preset: str
    crf: int
    audio_bitrate: str


QUALITIES: dict[str, Quality] = {q.key: q for q in (
    Quality("draft", "Draft (fast, small)", "veryfast", 28, "128k"),
    Quality("standard", "Standard", "medium", 23, "160k"),
    Quality("high", "High (default)", "medium", 20, "192k"),     # identical to V2's fixed settings
)}
DEFAULT_QUALITY = "high"

# label -> output height in pixels (None = same as the first clip, V2 behaviour)
RESOLUTIONS: dict[str, int | None] = {
    "Match first clip": None, "2160p (4K)": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480,
}
DEFAULT_RESOLUTION = "Match first clip"


def target_size(src_w: int, src_h: int, target_h: int | None) -> tuple[int, int]:
    """Even output size for a target height, keeping the first clip's aspect ratio. None keeps the source size."""
    if target_h is None:
        return max(src_w - src_w % 2, 2), max(src_h - src_h % 2, 2)
    w = int(src_w * target_h / src_h / 2 + 0.5) * 2          # round half up (Python's round() rounds halves to even)
    return max(w, 2), max(target_h - target_h % 2, 2)
```

**`core/settings.py`**
```python
"""Persisted user preferences (V3) on top of QSettings. Keys are namespaced and every read has a safe default."""
from __future__ import annotations

from PySide6.QtCore import QSettings

DEFAULTS = {
    "output/folder": "", "output/filename": "combined.mp4", "output/quality": "high",
    "output/resolution": "Match first clip", "audio/loudnorm": False, "ui/last_open_dir": "",
}


class Settings:
    def __init__(self, qsettings: QSettings | None = None):
        self._q = qsettings or QSettings("Transition", "Transition")     # per-user store (registry / plist / ini)

    def get(self, key: str):
        default = DEFAULTS[key]
        value = self._q.value(key, default)
        if isinstance(default, bool):                                      # QSettings may hand back "true"/"false" strings
            return value if isinstance(value, bool) else str(value).lower() == "true"
        return value if value not in (None, "") or default == "" else default

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        self._q.setValue(key, value)

    def save_geometry(self, window) -> None:
        self._q.setValue("window/geometry", window.saveGeometry())

    def restore_geometry(self, window) -> None:
        g = self._q.value("window/geometry")
        if g is not None:
            window.restoreGeometry(g)
```

**`core/project_io.py`** (schema version 1 as shipped here; the V3 task is to extend it to version 2 with the keys in 4.2 B4
while still loading version 1)
```python
"""Save / load a Transition project as JSON (V3).  Pure Python: no Qt, no FFmpeg (probing is injected)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Callable

from . import effects as fx
from .timeline import AudioMode, BoundarySpec, ClipSpec, SeqOptions

FORMAT, VERSION = "transition-project", 1
EXTENSION = ".transition"


class ProjectError(Exception):
    """A problem with a project file, in plain language."""


@dataclass
class LoadedProject:
    clips: list[ClipSpec]
    bounds: list[BoundarySpec]
    seq: SeqOptions
    output: dict                                   # folder, filename, quality, resolution, ...
    missing: list[str] = field(default_factory=list)   # source files that could not be found / read


def to_dict(clips: list[ClipSpec], bounds: list[BoundarySpec], seq: SeqOptions, output: dict | None,
            project_path: str) -> dict:
    base = os.path.dirname(os.path.abspath(project_path))

    def rel(p: str) -> str | None:
        try:
            return os.path.relpath(p, base)
        except ValueError:        # different drive on Windows
            return None
    return {
        "format": FORMAT, "version": VERSION,
        "clips": [{"path": c.info.path, "relative_path": rel(c.info.path),
                   "trim_in": c.trim_in, "trim_out": c.trim_out, "volume": c.volume} for c in clips],
        "boundaries": [{"effect_id": b.effect_id, "duration": b.duration, "params": dict(b.params),
                        "audio_mode": AudioMode(b.audio_mode).name, "audio_offset": b.audio_offset,
                        "audio_fade": b.audio_fade} for b in bounds],
        "sequence": {"fade_in": seq.fade_in, "fade_out": seq.fade_out},
        "output": dict(output or {}),
    }


def save(path: str, clips, bounds, seq, output=None) -> None:
    data = to_dict(clips, bounds, seq, output, path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:       # write-then-rename: a crash never leaves a half-written project
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load(path: str, probe: Callable[[str], object], relink: Callable[[str], str | None] | None = None) -> LoadedProject:
    """Load a project. ``probe(path)`` returns a VideoInfo (raises on unreadable files); ``relink(old_path)`` may return a
    replacement path for a missing file (the UI asks the user). Missing files are reported, never silently dropped."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ProjectError(f"The project file could not be read: {e}")
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ProjectError("This is not a Transition project file.")
    if data.get("version", 0) > VERSION:
        raise ProjectError("This project was saved by a newer version of Transition. Please update the app.")
    base = os.path.dirname(os.path.abspath(path))
    clips, missing = [], []
    for c in data.get("clips", []):
        candidates = [c.get("path"), os.path.join(base, c["relative_path"]) if c.get("relative_path") else None]
        found = next((p for p in candidates if p and os.path.isfile(p)), None)
        if not found and relink:
            found = relink(c.get("path") or "")
        if not found:
            missing.append(c.get("path") or "(unknown)"); continue
        try:
            info = probe(found)
        except Exception as e:                       # unreadable / corrupt: report, keep going
            missing.append(f"{found} ({e})"); continue
        clips.append(ClipSpec(info, float(c.get("trim_in", 0.0)), c.get("trim_out"), float(c.get("volume", 1.0))))
    bounds = []
    for b in data.get("boundaries", []):
        eid = b.get("effect_id", fx.DEFAULT_EFFECT)
        if eid not in fx.EFFECTS or not fx.EFFECTS[eid].implemented:
            raise ProjectError(f"The project uses a transition that this version does not have: “{eid}”.")
        try:
            mode = AudioMode[b.get("audio_mode", "SYNC")]
        except KeyError:
            raise ProjectError(f"Unknown audio mode “{b.get('audio_mode')}” in the project.")
        bounds.append(BoundarySpec(eid, float(b.get("duration", fx.DEFAULT_DURATION)), dict(b.get("params", {})),
                                   mode, float(b.get("audio_offset", 1.0)), float(b.get("audio_fade", 0.25))))
    seq = data.get("sequence", {})
    return LoadedProject(clips, bounds, SeqOptions(float(seq.get("fade_in", 0)), float(seq.get("fade_out", 0))),
                         dict(data.get("output", {})), missing)
```

**`tests/test_v3_foundation.py`**
```python
"""Tests for the V3 foundation modules (no FFmpeg needed).  Run:  python -m unittest tests.test_v3_foundation -v"""
import os, sys, tempfile, unittest
from dataclasses import dataclass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from core.timeline import AudioMode, BoundarySpec, ClipSpec, SeqOptions
from core import presets, project_io as pio
from core.settings import Settings, DEFAULTS


@dataclass
class Info:
    path: str; name: str = ""; duration: float = 10.0; has_audio: bool = True
    def __post_init__(self): self.name = os.path.basename(self.path)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f1, self.f2 = os.path.join(self.d, "a.mp4"), os.path.join(self.d, "b.mp4")
        for f in (self.f1, self.f2): open(f, "wb").write(b"x")
        self.clips = [ClipSpec(Info(self.f1), 1.0, 8.0, 0.5), ClipSpec(Info(self.f2))]
        self.bounds = [BoundarySpec("wipe", 1.5, {"direction": "down"}, AudioMode.J_CUT, 2.0, 0.1)]

    def test_round_trip(self):
        p = os.path.join(self.d, "p.transition")
        pio.save(p, self.clips, self.bounds, SeqOptions(1.0, 0.5), {"quality": "draft"})
        r = pio.load(p, lambda path: Info(path))
        self.assertEqual(r.missing, [])
        self.assertEqual([(c.trim_in, c.trim_out, c.volume) for c in r.clips], [(1.0, 8.0, 0.5), (0.0, None, 1.0)])
        b = r.bounds[0]
        self.assertEqual((b.effect_id, b.duration, b.params, b.audio_mode, b.audio_offset, b.audio_fade),
                         ("wipe", 1.5, {"direction": "down"}, AudioMode.J_CUT, 2.0, 0.1))
        self.assertEqual((r.seq.fade_in, r.seq.fade_out, r.output), (1.0, 0.5, {"quality": "draft"}))

    def test_moved_project_uses_relative_paths_and_missing_files_are_reported(self):
        p = os.path.join(self.d, "p.transition"); pio.save(p, self.clips, self.bounds, SeqOptions(), None)
        moved = tempfile.mkdtemp()
        for f in (self.f1, self.f2): os.rename(f, os.path.join(moved, os.path.basename(f)))
        os.rename(p, os.path.join(moved, "p.transition"))
        # absolute paths are now wrong, relative ones (same folder) still work
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path))
        self.assertEqual(len(r.clips), 2)
        os.remove(os.path.join(moved, "b.mp4"))
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path))
        self.assertEqual((len(r.clips), len(r.missing)), (1, 1))
        r = pio.load(os.path.join(moved, "p.transition"), lambda path: Info(path), relink=lambda old: os.path.join(moved, "a.mp4"))
        self.assertEqual(len(r.clips), 2)

    def test_bad_files_give_plain_errors(self):
        for content, text in (("{not json", "could not be read"), ('{"format": "other"}', "not a Transition project"),
                              ('{"format": "transition-project", "version": 99}', "newer version"),
                              ('{"format":"transition-project","version":1,"clips":[],"boundaries":[{"effect_id":"morph"}]}', "does not have"),
                              ('{"format":"transition-project","version":1,"clips":[],"boundaries":[{"audio_mode":"WARP"}]}', "Unknown audio mode")):
            p = os.path.join(self.d, "bad.transition"); open(p, "w").write(content)
            with self.assertRaises(pio.ProjectError) as cm: pio.load(p, lambda x: Info(x))
            self.assertIn(text, str(cm.exception))

    def test_presets(self):
        q = presets.QUALITIES[presets.DEFAULT_QUALITY]
        self.assertEqual((q.x264_preset, q.crf, q.audio_bitrate), ("medium", 20, "192k"))      # = V2 behaviour
        self.assertEqual(presets.target_size(1920, 1080, None), (1920, 1080))
        self.assertEqual(presets.target_size(1920, 1080, 720), (1280, 720))
        self.assertEqual(presets.target_size(1080, 1920, 720), (406, 720))                      # portrait keeps its aspect
        self.assertEqual(presets.target_size(1921, 1081, None), (1920, 1080))
        self.assertTrue(all(w % 2 == 0 and h % 2 == 0 for w in (640, 1279) for h in (360, 719) for (w, h) in [presets.target_size(w, h, 480)]))

    def test_settings_defaults_and_persistence(self):
        from PySide6.QtCore import QSettings
        ini = os.path.join(self.d, "s.ini")
        s = Settings(QSettings(ini, QSettings.IniFormat))
        self.assertEqual((s.get("output/filename"), s.get("audio/loudnorm")), ("combined.mp4", False))
        s.set("output/folder", "/tmp/out"); s.set("audio/loudnorm", True); s.set("output/quality", "draft")
        s2 = Settings(QSettings(ini, QSettings.IniFormat))
        self.assertEqual((s2.get("output/folder"), s2.get("audio/loudnorm"), s2.get("output/quality")), ("/tmp/out", True, "draft"))
        with self.assertRaises(KeyError): s.set("nope", 1)

if __name__ == "__main__":
    unittest.main(verbosity=2)
```

## 6. Tests and acceptance

Keep all V2 suites green: `tests.test_timeline` (33), `tests/test_v2_render.py` (38), `tests/test_regression_v1.py` (4),
`tests/test_gui_v2.py` (46). New tests:

| Test | What it proves |
|---|---|
| `test_v3_foundation` (given) | presets, project round-trip, relink/missing files, bad-file messages, settings persistence |
| `test_golden_graph` | **Do this first.** Before splitting `transition_engine.py`, save the generated filter graph for ~8 representative projects as golden text files; after the refactor they must match exactly. |
| `test_perf` (A2) | 1080p budget for **every** offered effect (≤ 2× cross dissolve + 3 s); static guard: no `custom` in any `xfade` string |
| `test_titles` | Title exists in the output at the right time (frame colour/text pixels), `%`, quotes, unicode and multi-line text render; no input consumed (`-i` count); title between two clips with a transition; J-cut into a title warns and falls back |
| `test_music_render` | Music audible when no speech; music level drops to < 30 % during speech and recovers; loops when short; fades; absent when disabled; unreadable file reported before render; music + loudness + J/L-cut together; output length unchanged |
| `test_speed_timeline` | Unit + fuzz for 4.6: speed 1 identical to V2; 0.5× and 2× lengths; J/L offsets in output seconds; no negative timestamps; sync invariant |
| Render check for speed | A speed-2× clip is half as long, its sound is in sync (use the V2 self-describing clips), `atempo` + exact trim keeps audio and picture lengths equal within 50 ms |
| `test_gui_v3` | Drag-drop of files (and a bad file), settings persist across window instances, quality/resolution reach the output (probe the result), save → close → open reproduces boundaries, missing-file relink flow, copy-to-all with confirmation and skipped-boundary report, title dialog add/edit, elapsed/"still working" text, cancel still works |
| Manual (needs real desktop) | In-app preview player; Windows font path for titles; thumbnails look right; drag-drop from Explorer/Finder |

**Definition of done for V3**
- V2 suites unchanged and green; the hotfix is in; no effect uses `custom`; perf budget test passes.
- Must items B1–B4, C1, C2, A1–A3 implemented and demonstrably working; Should items implemented or explicitly listed as not done.
- Project files round-trip; a project with a title card, music and per-boundary J/L-cuts reopens identically.
- README updated: features, FFmpeg requirements per feature, limitations, tests, launch.

## 7. Git requirements

1. Inspect repository status, current branch, remotes and uncommitted work first. **Preserve uncommitted user work; never reset or clean.**
2. Create `hotfix/v2.0.1-fast-effects` from the V2 branch, apply section 0, run the V2 suites, commit.
3. Create `feature/v3-workflow-creative` from that hotfix branch (not from `main`). Commit in small steps (golden-graph test →
   refactor → each feature with its tests).
4. Do **not** merge into `main` or push without the user's authorisation; do not claim a push succeeded unless it did.
5. At completion report: branch name, changed files, tests run (with counts), limitations, launch commands.

## 8. Out of scope for V3

Timeline view and multitrack editing, cutaway/insert and crosscut, installers and bundled FFmpeg, hardware encoding,
HDR tone mapping, batch/CLI mode, AI features, pitch-preserving speed, keyframe animation, two-pass loudness, cloud/accounts/plugins.

---

# Coding Agent Prompt

You are working on the existing **Transition** Python desktop app (PySide6 + FFmpeg). Implement **Version 3** using this PRD as the
source of truth. **Deliver working code and tests, not a plan.**

1. Inspect the repo, Git state, V2 code and README first. Preserve any uncommitted changes.
2. Apply the **section 0 hotfix** on `hotfix/v2.0.1-fast-effects` (cut from the V2 branch), run the V2 suites, commit. Then create
   `feature/v3-workflow-creative` from it.
3. Write `tests/test_golden_graph.py` first and record golden filter graphs; then split `transition_engine.py` into
   `graph_video.py` / `graph_audio.py` and prove the output is unchanged.
4. Add the three tested modules and `tests/test_v3_foundation.py` from section 5.3 and make them pass in the repo.
5. Implement Must items first (B1–B4, C1, C2, A2, A3), then Should items when reliable. Keep timing maths in `core/timeline.py`,
   unit-tested before graph generation. Never put user text into filter strings (use `textfile` + `expansion=none`).
6. Enforce the performance rule: no `xfade=transition=custom`. Benchmark at 1080p, not 360p.
7. Run real exports and **measure the output** (frames, audio levels, durations) as the V2 render tests do; fix problems rather than
   stopping when the app merely launches. Do not claim a feature is tested unless it ran.
8. Hide or disable (with a reason) any feature whose FFmpeg capability is missing. Document assumptions; ask no unnecessary questions.
9. Do not modify source media, merge branches, or push to GitHub without authorisation.
