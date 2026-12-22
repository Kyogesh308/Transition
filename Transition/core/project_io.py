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
