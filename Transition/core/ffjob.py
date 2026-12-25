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
