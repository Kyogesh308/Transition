# Transition

A small desktop app that joins video clips into one MP4 with a **picture transition** and a **sound transition**
at every boundary. It is deliberately not a full video editor.

Built with **Python 3.11+**, **PySide6** (UI) and **FFmpeg / FFprobe** (all media processing).

> **Version 2** (branch `feature/v2-transitions-audio-cuts`) adds J-cuts, L-cuts, sound bridges, a library of 21
> picture transitions, per-clip trim and volume, fades, and a one-click preview. V1 is untouched on `main`
> (tag `v1.0`).

## What's new in V2

- **Sound-led cuts**, set independently at every boundary: **J-cut**, **L-cut**, **Sound bridge**, **Asynchronous**
  sound, or plain **Synchronized**. The audio lead/tail (0.25 – 5 s, default 1 s) is a separate setting from the
  visual transition duration; changing one never changes the other.
- **Picture transitions in 5 categories** (see the table below), with direction / colour / strength options where relevant.
- **Per-clip trim** (in/out points) and **volume**; **fade in from black** / **fade out to black** for the whole video.
- **▶ Preview** on every boundary: renders a short low-resolution sample with exactly the same settings and opens
  it in your video player.
- **Live validation**: every boundary card shows notes and errors as you change settings (clip too short, no audio,
  manual alignment needed…), with a concrete "a safe value is X s" suggestion where one exists.
- Everything from V1 still works (import, drag-and-drop reorder, per-boundary settings, progress, cancel, overwrite
  confirmation, colour-accurate mixing of SD and HD clips).

## Prerequisites

1. **Python 3.11 or newer** — <https://www.python.org/downloads/>
2. **FFmpeg** with `ffmpeg` and `ffprobe` on your `PATH`. **FFmpeg 5 or newer** is required (V2 uses `amix normalize=0`
   and several `xfade` transitions); developed and tested with 6.1.

| OS | Install FFmpeg |
|---|---|
| **Windows** | `winget install Gyan.FFmpeg` (then reopen the terminal), or a "full" build from <https://www.gyan.dev/ffmpeg/builds/> with its `bin` folder added to `PATH` |
| **macOS** | `brew install ffmpeg` |
| **Ubuntu / Debian** | `sudo apt update && sudo apt install ffmpeg` (check `ffmpeg -version` is 5+; otherwise use a static build from <https://johnvansickle.com/ffmpeg/>) |
| **Fedora** | `sudo dnf install ffmpeg` (enable RPM Fusion first if needed) |

Check: `ffmpeg -version` and `ffprobe -version`. If FFmpeg is missing, Transition says so on start-up and disables Create.

## Setup and launch

```bash
cd Transition
python -m venv .venv
#   Windows PowerShell: .venv\Scripts\Activate.ps1      macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Using the app

1. **Add videos…** (several at once) and arrange them: drag in the list or use **▲ Up / ▼ Down**; **Remove** deletes.
2. *(Optional)* Select a clip and set **In / Out** (the part of the clip to use) and **Volume**.
3. Each **boundary card** (right) is one pair of neighbouring clips and has two parts:
   - **PICTURE** — category + effect, effect options (direction, colour, strength…) and **Duration**.
   - **SOUND** — **Synchronized / J-cut / L-cut / Sound bridge / Asynchronous**, with its own **Lead/Tail** length and **Fade**.
4. *(Optional)* **▶ Preview** a boundary. Tick **Fade in / Fade out** for the whole video.
5. Choose the output folder and filename, then **Create**. **Cancel** stops cleanly and removes the partial file.

Settings belong to a *pair* of clips. If you reorder or remove clips, pairs that stay together keep their settings; **a
new pair always starts from defaults** (Cross dissolve, 1 s, Synchronized) and you are told when that happens — settings
are never silently attached to an unrelated pair.

## Sound-led transitions: exact rules

Picture and sound are cut from the same original file, independently, during export (no separate audio files, source
files are never modified). With *lead/tail* = L (default 1 s, 0.25 – 5 s):

| Mode | What happens |
|---|---|
| **Synchronized** | Sound follows the picture. Where pictures overlap (e.g. a dissolve) the sound crossfades over the same time; at a hard cut a 10 ms fade prevents clicks. |
| **J-cut** | B's **sound starts L seconds before B's picture appears**, while A's picture is still on screen. B's picture then starts at **source second L** (its first L seconds of picture are skipped), and B's sound/picture are in sync from there. A's sound ends with A's picture (optional fade). |
| **L-cut** | A's **picture ends L seconds early** and A's **sound continues L seconds over B's picture**. B's picture starts at its beginning; **B's sound takes over L seconds after the cut, from the matching source position** (never from the wrong timestamp), in sync from then on. |
| **Sound bridge** | Like an L-cut, but B's own sound is present immediately; A's sound carries across the cut and fades out over L seconds. |
| **Asynchronous** | B's picture plays normally, but its sound comes from L seconds further into the clip, starting with the picture. Deliberately out of step; the last L seconds of picture are silent. |

**Fade** (0 – 2 s, default 0.25 s) shapes the audio handover (equal-power crossfade). For an L-cut the crossfade is
placed so it *finishes* at the configured point.

### Worked example — 10 s clips A and B, 2 s J-cut (hard cut)

```
timeline  0 ─────────────── 8 ─ 10 ───────────────── 18
A picture ████████████████████████                         (source 0–10)
A sound   ████████████████████████                         (ends at the visual cut)
B sound                      ██████████████████████████    (source 0–10, starts at 8)
B picture                          ██████████████████████  (source 2–10, starts at 10)
```
Total length 18 s. The 2 s L-cut is the mirror image: A's picture ends at 8 s, A's sound runs to 10 s, B's picture
starts at 8 s and B's sound takes over at 10 s from source second 2.

### Assumptions (documented choices)

- J/L-cuts borrow from **inside the clip's selected In/Out range**: a J-cut skips B's first L seconds of *picture*, an
  L-cut uses A's last L seconds for *sound only*. This is exactly the PRD's rule, and it means no extra footage beyond
  the trim points is needed.
- With a visual overlap (e.g. a 1 s dissolve), the J-cut lead is measured from where **B's picture first appears** and the
  L-cut tail from where **A's picture is completely gone**.
- If the clip that must provide the sound has **no audio**, the boundary falls back to Synchronized with a warning
  (the picture is *not* shortened for a lead that has no sound).
- Overlapping loud audio is protected by a limiter at 0.95 full scale (it only acts if a sum would clip).

## Picture transitions

| Category | Effects | Status |
|---|---|---|
| **Cuts** | Hard cut · Jump cut (skip ahead *n* s) · Smash cut (no audio fade + impact boost) | implemented |
| | Match cut · Match on action · Invisible cut | **manual**: render as hard cuts; the card tells you to align the shots with each clip's In/Out. The app does not try to understand footage |
| **Blends & fades** | Cross dissolve · Fade through black · Colour washout (any colour) · Additive dissolve | implemented |
| **Wipes & shapes** | Directional wipe (◀ ▶ ▲ ▼) · Clock wipe · Iris (out/in) | implemented |
| **Motion & camera** | Zoom in · Zoom out · Slide / push (4 directions) · Whip pan · Defocus / blur | implemented |
| **Overlays & styles** | Light leak · Film burn · Glitch | implemented, generated by FFmpeg (no overlay files needed) |

Plus **Fade in from black / Fade out to black** for the whole video. "Later" items from the PRD (ripple dissolve, custom
matte wipe, spin, rack focus, morph, masking, paper rip, crosscut) are registered in `core/effects.py` for the future but
are **not shown** in the UI. **Cutaway / insert** is also not offered yet (see limitations).

Duration (where applicable): 0.25 – 5 s in 0.25 s steps, default 1 s. Effects that overlap the clips (everything except
cuts and Glitch) shorten the output: 15 s + 20 s with a 2 s dissolve = 33 s.

## Output

H.264 (CRF 20, `medium`, yuv420p, BT.709) + AAC 192 kbps stereo 48 kHz in an MP4 (`+faststart`). Frame size and rate
follow the first clip; other clips are letter-boxed (never stretched) and SD/BT.601 footage is colour-converted.
Previews are ≤ 480p, ultrafast, and saved in a temporary folder that is deleted when you close the app.

## Project layout

```
Transition/
├── main.py                      entry point (application icon)
├── core/
│   ├── video_info.py            FFprobe metadata, FFmpeg availability
│   ├── effects.py               transition registry: category, parameters, status, FFmpeg implementation
│   ├── timeline.py              timing model: picture/sound ranges, J/L-cut maths, validation  (pure Python)
│   ├── transition_engine.py     filter-graph + command generation from a validated Plan
│   └── video_exporter.py        subprocess lifecycle, progress, cancel, cleanup, preview
├── ui/                          main_window.py · boundary_card.py · widgets.py
├── assets/transition.ico        application icon (used unchanged)
└── tests/                       unit, render, GUI and V1-regression tests
```
The PRD suggested putting the registry, timing and graph generation in `transition_engine.py`; they are split into three
modules so that timing can be unit-tested without FFmpeg and the filter graph is generated only from a validated `Plan`.

## Tests

```bash
python -m unittest tests.test_timeline                        # 33 timing-model tests incl. a 4000-case fuzz run (seconds, no FFmpeg)
python tests/test_v2_render.py                                # 38 real exports measured on the output (~4–5 min)
python tests/test_regression_v1.py                            # V1 behaviours, incl. the colour-matrix fix
QT_QPA_PLATFORM=offscreen python tests/test_gui_v2.py         # 46 checks driving the real window  (PowerShell: $env:QT_QPA_PLATFORM="offscreen")
```
Sample clips are generated by FFmpeg on first run (`tests/v2_media.py`). Each clip encodes its own timeline — picture
colour and sound frequency identify the *source second* — so the render tests measure which second of which clip is
visible/audible at any output time. They check: J-cut/L-cut at 0.5/1/2 s, A's sound ending at the cut, B's picture
starting at its source point, sync thereafter (including near the end of the clip), no clicks (continuous-tone
clips), no clipping, no unintended silence, missing audio, short clips, invalid ranges, cancel, every visual effect,
three-plus mixed-format clips, and preview.

## Building an executable (optional)

```bash
pip install pyinstaller
pyinstaller --noconsole --onefile --name Transition --icon assets/transition.ico --add-data "assets;assets" main.py   # Windows
pyinstaller --noconsole --onefile --name Transition --add-data "assets:assets" main.py                                  # macOS / Linux
```
FFmpeg must still be installed on the user's machine.

## Git workflow

V2 lives on `feature/v2-transitions-audio-cuts`, created from the V1 baseline (`main`, tag `v1.0`). Nothing has been
merged into `main` and nothing has been pushed anywhere.

## Limitations

- **Cutaway / insert** and **crosscut** are not available yet (they need clip splitting / richer timeline control).
- **Match cut, match on action, invisible cut** are manual tools: you choose the cut points; there is no automatic shot matching.
- **Zoom in / out and Colour washout / Additive dissolve** use per-pixel FFmpeg expressions and render slower
  (roughly 5 – 15 s of extra time per second of transition at 720p). Everything else is fast.
- Trimming decodes (and discards) the skipped footage, so very large In points on long clips add render time.
- Output size/frame rate come from the first clip; HDR (HLG/PQ) is not tone-mapped; variable-frame-rate clips become constant.
- The Preview opens in your system's default video player (it is not an in-app player).
- Light leak / film burn / glitch are procedural looks, not film scans; asset-based overlays are future work.
- Tested on Linux (offscreen GUI and real FFmpeg 6.1). Windows/macOS use the same code but were not run.

## Troubleshooting

- **"FFmpeg not found"** — install it and restart the terminal/app so `PATH` refreshes.
- **"missing a filter"** — your FFmpeg is too old or minimal; install a full build, version 5 or newer.
- **A card is outlined in red** — read its note; it names the clip and suggests a safe value.
- **Export failed** — the message includes FFmpeg's reason (usually disk space or a read-only folder).
