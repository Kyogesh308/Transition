"""Runs an FFmpeg export: progress reporting, cancellation, error extraction, safe temp files."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from typing import Callable

from .transition_engine import Boundary, build_command
from .video_info import VideoInfo, find_tool, popen_flags


class ExportCancelled(Exception):
    pass


class ExportError(Exception):
    pass


def _friendly_error(stderr_tail: str) -> str:
    lines = [l.strip() for l in stderr_tail.splitlines() if l.strip()]
    text = stderr_tail.lower()
    if "no space left" in text:
        return "There is not enough free disk space to write the output file."
    if "permission denied" in text:
        return "Permission denied while writing the output file. Choose a different folder."
    if "invalid data found" in text or "moov atom not found" in text:
        return "One of the input videos is corrupted or incomplete."
    if "decoder" in text and ("not found" in text or "unknown" in text):
        return "One of the videos uses a codec that this FFmpeg build cannot decode."
    key = [l for l in lines if any(w in l.lower() for w in
           ("error", "invalid", "no such file", "unable", "failed", "cannot", "not supported"))]
    detail = "\n".join((key or lines)[-4:]) if lines else "FFmpeg exited without a message."
    return f"FFmpeg could not finish the export.\n\nDetails:\n{detail}"


def export(clips: list[VideoInfo], boundaries: list[Boundary], output_path: str,
           total_duration: float, on_progress: Callable[[float], None],
           cancel_event: threading.Event, set_process: Callable[[subprocess.Popen | None], None] | None = None
           ) -> str:
    """Render the sequence to `output_path`. Returns the final path.

    Renders into a temporary '.part' file next to the destination and only moves it into place on
    success, so failed or cancelled exports never leave a broken or half-overwritten file behind.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise ExportError("FFmpeg is not installed or not on your PATH.")
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if not os.path.isdir(out_dir):
        raise ExportError("The output folder does not exist. Choose an existing folder.")
    if not os.access(out_dir, os.W_OK):
        raise ExportError("The output folder is not writable. Choose a different folder.")
    temp_out = output_path + ".part"
    cmd = build_command(ffmpeg, clips, boundaries, temp_out)

    err_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err_file, text=True,
                                creationflags=popen_flags())
        if set_process:
            set_process(proc)
        for line in proc.stdout:  # type: ignore[union-attr]
            if cancel_event.is_set():
                break
            line = line.strip()
            if line.startswith(("out_time_us=", "out_time_ms=")):
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                if total_duration > 0:
                    on_progress(min(secs / total_duration, 1.0))
        if cancel_event.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise ExportCancelled()
        code = proc.wait()
        if code != 0:
            err_file.seek(0)
            raise ExportError(_friendly_error(err_file.read()[-4000:]))
        if not os.path.isfile(temp_out) or os.path.getsize(temp_out) == 0:
            raise ExportError("FFmpeg finished but produced no output file.")
        os.replace(temp_out, output_path)
        on_progress(1.0)
        return output_path
    except OSError as e:
        raise ExportError(f"Could not run FFmpeg or write the output: {e}")
    finally:
        if proc and proc.poll() is None:
            proc.kill()
        if set_process:
            set_process(None)
        err_file.close()
        if os.path.exists(temp_out):
            try:
                os.remove(temp_out)
            except OSError:
                pass
