"""Background music and auto-ducking (V3)."""
from __future__ import annotations

from dataclasses import dataclass

DUCKING_PRESETS: dict[str, tuple[float, float, int, int] | None] = {
    "off": None,
    "light": (0.05, 4.0, 20, 400),
    "medium": (0.03, 10.0, 20, 300),
    "strong": (0.02, 20.0, 20, 500),
}


@dataclass
class MusicSpec:
    path: str = ""
    volume: float = 0.35      # 0.0 .. 2.0
    fade_in: float = 1.0      # 0 .. 10 s
    fade_out: float = 2.0     # 0 .. 10 s
    loop: bool = True
    ducking: str = "medium"   # off | light | medium | strong


def music_graph(music_input_idx: int, speech_label: str, out_label: str, spec: MusicSpec,
                total_duration: float, has_speech: bool) -> list[str]:
    """Build filtergraph fragments mixing background music (with optional ducking) into ``speech_label``."""
    parts: list[str] = []
    mu_chain = [
        f"aformat=channel_layouts=stereo",
        f"volume={spec.volume:.4f}",
        f"atrim=duration={total_duration:.6f}",
        "asetpts=PTS-STARTPTS",
    ]
    if spec.fade_in > 0:
        mu_chain.append(f"afade=t=in:st=0:d={min(spec.fade_in, total_duration):.4f}")
    if spec.fade_out > 0 and total_duration > 0.1:
        st = max(0.0, total_duration - spec.fade_out)
        mu_chain.append(f"afade=t=out:st={st:.4f}:d={min(spec.fade_out, total_duration):.4f}")
    parts.append(f"[{music_input_idx}:a:0]{','.join(mu_chain)}[mu]")

    duck = DUCKING_PRESETS.get(spec.ducking)
    if has_speech and duck is not None:
        thresh, ratio, att, rel = duck
        parts.append(f"[{speech_label}]asplit=2[sp][sc]")
        parts.append(f"[mu][sc]sidechaincompress=threshold={thresh}:ratio={ratio}:attack={att}:release={rel}[duck]")
        parts.append(f"[sp][duck]amix=inputs=2:normalize=0:duration=first[{out_label}]")
    else:
        parts.append(f"[{speech_label}][mu]amix=inputs=2:normalize=0:duration=first[{out_label}]")
    return parts
