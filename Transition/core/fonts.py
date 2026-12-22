"""Font discovery and FFmpeg filter-path escaping (V3)."""
from __future__ import annotations

import os
import subprocess
import sys

from .video_info import popen_flags


def default_font() -> str | None:
    """Return the first existing sans-serif font path for the current OS, or None."""
    if sys.platform == "win32":
        candidates = [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
        ]
    elif sys.platform == "darwin":
        candidates = [
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/Library/Fonts/Arial.ttf",
        ]
    else:
        try:
            r = subprocess.run(["fc-match", "-f", "%{file}", "sans"], capture_output=True, text=True, timeout=3,
                               creationflags=popen_flags())
            if r.returncode == 0 and r.stdout.strip() and os.path.isfile(r.stdout.strip()):
                return r.stdout.strip()
        except Exception:
            pass
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
        ]
    return next((p for p in candidates if os.path.isfile(p)), None)


def escape_filter_path(path: str) -> str:
    """Escape a file path for FFmpeg filter arguments (forward slashes, escaped drive colon and quotes)."""
    p = path.replace("\\", "/")
    p = p.replace(":", "\\:")
    p = p.replace("'", "\\'")
    return p
