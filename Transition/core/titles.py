"""Title cards and text overlays (V3)."""
from __future__ import annotations

from dataclasses import dataclass

from .fonts import escape_filter_path

SIZE_FRACTIONS = {"small": 0.05, "medium": 0.08, "large": 0.12}


@dataclass
class TitleSpec:
    text: str = "Title"
    duration: float = 3.0
    background: str = "#101820"
    color: str = "#FFFFFF"
    size: str = "medium"


@dataclass
class OverlaySpec:
    text: str = ""
    position: str = "bottom-center"   # top/middle/bottom + left/center/right
    size: str = "medium"
    color: str = "#FFFFFF"
    start: float = 0.0
    duration: float = 2.0


@dataclass
class TitleInfo:
    """Stand-in for VideoInfo so timeline.plan() treats title cards like silent video clips."""
    name: str
    duration: float
    width: int = 1920
    height: int = 1080
    fps: str = "30"
    fps_float: float = 30.0
    has_audio: bool = False
    path: str | None = None
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""


def title_filter(spec: TitleSpec, w: int, h: int, fps: str, font_path: str, textfile: str) -> str:
    """Build the lavfi color + drawtext chain for a title card."""
    bg = spec.background.lstrip("#")
    fg = spec.color.lstrip("#")
    px = max(12, int(round(h * SIZE_FRACTIONS.get(spec.size, 0.08))))
    dur = max(0.1, spec.duration)
    f_esc = escape_filter_path(font_path)
    t_esc = escape_filter_path(textfile)
    return (
        f"color=c=0x{bg}:s={w}x{h}:r={fps}:d={dur:.6f},format=yuv420p,setsar=1,"
        f"drawtext=fontfile='{f_esc}':textfile='{t_esc}':reload=0:expansion=none:"
        f"fontsize={px}:fontcolor=0x{fg}:x=(w-text_w)/2:y=(h-text_h)/2:"
        f"alpha='min(1,t/0.5)*min(1,({dur:.6f}-t)/0.5)'"
    )


def overlay_filter(ov: OverlaySpec, h: int, font_path: str, textfile: str) -> str:
    """Build a drawtext filter for a per-clip text overlay."""
    fg = ov.color.lstrip("#")
    px = max(12, int(round(h * SIZE_FRACTIONS.get(ov.size, 0.08))))
    vpos, hpos = (ov.position.split("-") + ["center"])[:2]
    x_map = {"left": "w*0.05", "center": "(w-text_w)/2", "right": "w*0.95-text_w"}
    y_map = {"top": "h*0.08", "middle": "(h-text_h)/2", "bottom": "h*0.92-text_h"}
    x = x_map.get(hpos, "(w-text_w)/2")
    y = y_map.get(vpos, "h*0.92-text_h")
    a, b = ov.start, ov.start + ov.duration
    f_esc = escape_filter_path(font_path)
    t_esc = escape_filter_path(textfile)
    return (
        f"drawtext=fontfile='{f_esc}':textfile='{t_esc}':reload=0:expansion=none:"
        f"fontsize={px}:fontcolor=0x{fg}:x={x}:y={y}:"
        f"enable='between(t,{a:.6f},{b:.6f})':"
        f"alpha='min(1,(t-{a:.6f})/0.3)*min(1,({b:.6f}-t)/0.3)'"
    )
