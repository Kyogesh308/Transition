# Transition

A small desktop app that joins two or more video clips into one MP4, with a separate transition
(and duration) between each pair of clips. It is deliberately not a video editor.

Built with **Python 3.11+**, **PySide6** (UI) and **FFmpeg / FFprobe** (all video and audio processing).

## Features

- Add several videos at once (MP4, MOV, MKV, AVI, WebM, M4V — anything your FFmpeg can decode).
- See each clip's duration, resolution, frame rate and whether it has audio.
- Reorder (drag and drop, or ▲ / ▼) and remove clips.
- One transition per pair of clips, each with its own type and duration (0.25 – 5.0 s, 0.25 s steps).
- Transitions: **Cross Dissolve, Fade to Black, Flash to White, Slide Left, Slide Right, Vertical Wipe,
  Zoom In, Circle Wipe, Blur**, or a plain **Hard Cut**.
- Mixed resolutions, frame rates, audio layouts and colour spaces are normalised automatically
  (output size and frame rate follow the first clip; other clips are letterboxed, never stretched).
- Audio stays in sync and is cross-faded where clips overlap. Clips without audio become silence.
- Progress bar, plain-language errors, cancel button, overwrite confirmation, no half-written files.
- Works offline. Rendering runs in a background thread, so the window stays responsive.

## Prerequisites

1. **Python 3.11 or newer** — <https://www.python.org/downloads/>
2. **FFmpeg** (the `ffmpeg` and `ffprobe` commands must be on your `PATH`). FFmpeg 5 or newer is recommended
   (the app was developed and tested with 6.1).

### Installing FFmpeg

| OS | Command |
|---|---|
| **Windows** | `winget install Gyan.FFmpeg` (then reopen the terminal). Or download a build from <https://www.gyan.dev/ffmpeg/builds/>, unzip it and add its `bin` folder to your `PATH`. |
| **macOS** | `brew install ffmpeg` (install Homebrew from <https://brew.sh> first if needed) |
| **Ubuntu / Debian** | `sudo apt update && sudo apt install ffmpeg` |
| **Fedora** | `sudo dnf install ffmpeg` (enable RPM Fusion first if it is not found) |

Check it worked: `ffmpeg -version` and `ffprobe -version` should both print a version.
If FFmpeg is missing, Transition tells you when it starts and disables the Create button.

## Setup

```bash
cd Transition
python -m venv .venv

# activate the environment
#   Windows (PowerShell):  .venv\Scripts\Activate.ps1
#   Windows (cmd):         .venv\Scripts\activate.bat
#   macOS / Linux:         source .venv/bin/activate

pip install -r requirements.txt
```

## Run

```bash
python main.py
```

## Using the app

1. Click **Add videos…** and select two or more clips (you can add more later).
2. Arrange them: drag clips in the list, or select one and use **▲ Up / ▼ Down**. **Remove** deletes the selected clip.
3. In the **Transitions** panel, each row is one pair of neighbouring clips ("1  Clip A → Clip B").
   Choose the effect and set its duration with the box or the **−** / **+** buttons.
   Rows are independent. Settings belong to a *pair* of clips, so a pair that stays next to each other keeps its settings if you
   reorder others.
4. Choose the output **Folder** and **Filename** (`.mp4` is added if missing).
5. Click **Create**. Watch the progress bar; **Cancel** stops the export and removes the partial file.
6. When it finishes you see the output path and a **Show in folder** button.

### How transitions affect length

Effects other than Hard Cut *overlap* the end of one clip with the start of the next, so the output is shorter than the
sum of the clips: 15 s + 20 s with a 2 s transition = 33 s. The estimated length is shown under the clip list.
If a clip is too short for its transitions, Transition refuses to export and tells you which clip and why. It never
silently shortens or stretches anything.

### Output

H.264 video (CRF 20, `medium` preset, yuv420p, BT.709) + AAC 192 kbps stereo audio at 48 kHz, in an MP4 with the
index at the front (`+faststart`). The frame size and rate of the first clip are used for the whole video.

## Project layout

```
Transition/
├── main.py                  entry point (sets the application icon)
├── ui/main_window.py        window, sequence list, transition rows, export thread
├── core/video_info.py       FFprobe metadata + FFmpeg availability check
├── core/transition_engine.py  validation + FFmpeg filter-graph/command builder
├── core/video_exporter.py   runs FFmpeg, progress, cancel, error messages, temp-file safety
├── assets/transition.ico    the application icon (used unchanged)
├── tests/                   end-to-end tests + sample-media generator
├── output/                  (optional) default place for your results
└── requirements.txt
```

All transitions are done by FFmpeg's own filters (`xfade` for video, `acrossfade` for audio, `concat` for hard cuts)
in a single `filter_complex` pass, so there are no intermediate files to clean up. While rendering, output goes to
`<name>.mp4.part` and is renamed only on success.

## Tests

```bash
bash tests/make_media.sh                          # creates small sample clips in tests/media (needs ffmpeg)
python tests/test_export.py                       # renders real files and checks length, size, colours and audio
QT_QPA_PLATFORM=offscreen python tests/test_gui.py   # drives the real window (Windows PowerShell: $env:QT_QPA_PLATFORM="offscreen")
```

The export tests inspect the *rendered* video (frame colours during and after each transition, audio loudness in
each segment, silence for a clip with no audio, audio/video length match) rather than just checking FFmpeg's exit code.

## Building a standalone executable (optional)

```bash
pip install pyinstaller
# Windows
pyinstaller --noconsole --onefile --name Transition --icon assets/transition.ico --add-data "assets;assets" main.py
# macOS / Linux (use ':' as the --add-data separator; macOS app icons must be .icns, so --icon is Windows-only here)
pyinstaller --noconsole --onefile --name Transition --add-data "assets:assets" main.py
```

The executable still needs FFmpeg installed on the user's machine (or placed on their `PATH`).

## Known limitations

- Output size/frame rate come from the first clip; reorder if you want a different one.
- HDR (HLG/PQ) footage is not tone-mapped and will look flat. Convert to SDR first.
- Variable-frame-rate clips are converted to constant frame rate.
- Zoom In zooms the *outgoing* clip and blends to the next near the end (that is how FFmpeg's effect is defined).
- No preview player, trimming, text, filters or audio editing (out of scope for V1).

## Troubleshooting

- **"FFmpeg not found"** — install it (above) and restart the app/terminal so `PATH` is refreshed.
- **A file is rejected** — it is corrupted, not a video, or uses a codec your FFmpeg build lacks.
- **Export failed** — the message includes FFmpeg's reason; the most common ones are no disk space or a read-only folder.
