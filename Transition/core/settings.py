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
