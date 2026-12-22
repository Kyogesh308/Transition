"""Output presets: encoding quality and output resolution (V3)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Quality:
    key: str
    label: str
    x264_preset: str
    crf: int
    audio_bitrate: str


QUALITIES: dict[str, Quality] = {q.key: q for q in (
    Quality("draft", "Draft (fast, small)", "veryfast", 28, "128k"),
    Quality("standard", "Standard", "medium", 23, "160k"),
    Quality("high", "High (default)", "medium", 20, "192k"),     # identical to V2's fixed settings
)}
DEFAULT_QUALITY = "high"

# label -> output height in pixels (None = same as the first clip, V2 behaviour)
RESOLUTIONS: dict[str, int | None] = {
    "Match first clip": None, "2160p (4K)": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480,
}
DEFAULT_RESOLUTION = "Match first clip"


def target_size(src_w: int, src_h: int, target_h: int | None) -> tuple[int, int]:
    """Even output size for a target height, keeping the first clip's aspect ratio. None keeps the source size."""
    if target_h is None:
        return max(src_w - src_w % 2, 2), max(src_h - src_h % 2, 2)
    w = int(src_w * target_h / src_h / 2 + 0.5) * 2          # round half up (Python's round() rounds halves to even)
    return max(w, 2), max(target_h - target_h % 2, 2)
