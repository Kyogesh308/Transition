"""Per-clip colour looks and manual adjustments (V3, native YUV filters)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LookSpec:
    name: str = "none"
    brightness: float = 0.0   # -0.30 .. 0.30
    contrast: float = 1.0     # 0.70 .. 1.50
    saturation: float = 1.0   # 0.00 .. 2.00


LOOKS: dict[str, tuple[str, str]] = {
    "none": ("None", ""),
    "bw": ("Black & white", "hue=s=0"),
    "sepia": ("Sepia", "hue=s=0,lutyuv=u=120:v=146"),
    "warm": ("Warm", "colortemperature=temperature=4500"),
    "cool": ("Cool", "colortemperature=temperature=9000"),
    "vivid": ("Vivid", "eq=saturation=1.4:contrast=1.08"),
    "faded": ("Faded", "eq=saturation=0.7:contrast=0.9:brightness=0.04"),
}


def look_filter(look: LookSpec | None) -> str:
    """Return comma-separated FFmpeg YUV filter fragment (or empty string if none/default)."""
    if look is None:
        return ""
    parts: list[str] = []
    base = LOOKS.get(look.name, ("", ""))[1]
    if base:
        parts.append(base)
    if abs(look.brightness) > 1e-4 or abs(look.contrast - 1.0) > 1e-4 or abs(look.saturation - 1.0) > 1e-4:
        parts.append(f"eq=brightness={look.brightness:.3f}:contrast={look.contrast:.3f}:saturation={look.saturation:.3f}")
    return ",".join(parts)
