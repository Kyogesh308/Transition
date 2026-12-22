"""Diagnostics logging (V3): writes the last FFmpeg command and error to transition.log."""
from __future__ import annotations

import os
from PySide6.QtCore import QStandardPaths


def log_path() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or os.path.expanduser("~")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "transition.log")


def write_failure_log(cmd: list[str], stderr_text: str) -> str:
    path = log_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("COMMAND:\n")
            f.write(" ".join(cmd) + "\n\n")
            f.write("STDERR:\n")
            f.write(stderr_text[-8000:] + "\n")
    except OSError:
        pass
    return path
