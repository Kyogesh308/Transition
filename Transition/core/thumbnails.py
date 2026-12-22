"""Clip thumbnail extraction and caching (V3)."""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile

from .video_info import find_tool, popen_flags


def thumbnail_cache_path(path: str, trim_in: float) -> str:
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    key = hashlib.sha1(f"{os.path.abspath(path)}|{mtime:.3f}|{trim_in:.3f}".encode("utf-8")).hexdigest()[:16]
    cache_dir = os.path.join(tempfile.gettempdir(), "transition_thumbs")
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, f"{key}.png")


def extract_thumbnail(path: str, trim_in: float = 0.0) -> str | None:
    """Extract a 96px-wide PNG thumbnail at ``trim_in``. Returns path on success, None on failure."""
    out = thumbnail_cache_path(path, trim_in)
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return None
    try:
        r = subprocess.run(
            [ffmpeg, "-y", "-ss", f"{max(0.0, trim_in):.3f}", "-i", path, "-frames:v", "1", "-vf", "scale=96:-2", out],
            capture_output=True, timeout=8, creationflags=popen_flags()
        )
        if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0:
            return out
    except Exception:
        pass
    return None
