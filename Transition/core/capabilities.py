"""FFmpeg capability probing (V3): version, filters, encoders, cached per process."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .video_info import find_tool, popen_flags


@dataclass(frozen=True)
class Capabilities:
    version: str = ""
    has_subtitles: bool = False
    has_drawtext: bool = False
    has_sidechain: bool = False
    has_loudnorm: bool = False


_CACHE: Capabilities | None = None


def probe_capabilities(force: bool = False) -> Capabilities:
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        _CACHE = Capabilities()
        return _CACHE
    flags = popen_flags()
    version = ""
    try:
        r = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=5, creationflags=flags)
        if r.returncode == 0 and r.stdout:
            version = r.stdout.splitlines()[0].strip()
    except Exception:
        pass
    filters_text = ""
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=5,
                           creationflags=flags)
        if r.returncode == 0:
            filters_text = r.stdout
    except Exception:
        pass
    _CACHE = Capabilities(
        version=version,
        has_subtitles=" subtitles " in filters_text,
        has_drawtext=" drawtext " in filters_text,
        has_sidechain=" sidechaincompress " in filters_text,
        has_loudnorm=" loudnorm " in filters_text,
    )
    return _CACHE
