"""Runs an FFmpeg export: progress reporting, cancellation, error extraction, safe temp files."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from typing import Callable

from .transition_engine import Project, build_command, preview_project
from .video_info import find_tool, popen_flags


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
    if "no such filter" in text or "unknown filter" in text:
        return ("This FFmpeg build is missing a filter Transition needs. Install a full FFmpeg build "
                "(version 5 or newer) and try again.")
    key = [l for l in lines if any(w in l.lower() for w in
           ("error", "invalid", "no such file", "unable", "failed", "cannot", "not supported"))]
    detail = "\n".join((key or lines)[-4:]) if lines else "FFmpeg exited without a message."
    return f"FFmpeg could not finish the export.\n\nDetails:\n{detail}"


def export(project: Project, output_path: str, on_progress: Callable[[float], None],
           cancel_event: threading.Event, set_process: Callable[[subprocess.Popen | None], None] | None = None,
           preview: bool = False) -> str:
    """Render the project to ``output_path`` and return it.

    Renders into ``<output>.part`` next to the destination and moves it into place only on success, so a failed
    or cancelled export never leaves a broken file (or a half-overwritten existing one) behind.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise ExportError("FFmpeg is not installed or not on your PATH.")
    plan = project.plan()
    if not plan.ok:
        raise ExportError("\n".join(n.text for n in plan.errors))
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if not os.path.isdir(out_dir):
        raise ExportError("The output folder does not exist. Choose an existing folder.")
    if not os.access(out_dir, os.W_OK):
        raise ExportError("The output folder is not writable. Choose a different folder.")
    temp_out = output_path + ".part"
    cmd = build_command(ffmpeg, project, plan, temp_out, preview=preview)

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
                if plan.total > 0:
                    on_progress(min(secs / plan.total, 1.0))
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
        if proc and proc.stdout:
            proc.stdout.close()
        if set_process:
            set_process(None)
        err_file.close()
        if os.path.exists(temp_out):
            try:
                os.remove(temp_out)
            except OSError:
                pass


def render_preview(project: Project, boundary: int, output_path: str, cancel_event: threading.Event,
                   on_progress: Callable[[float], None] = lambda p: None) -> str:
    """Render a short low-resolution sample of one boundary (same settings, same engine)."""
    return export(preview_project(project, boundary), output_path, on_progress, cancel_event, preview=True)
