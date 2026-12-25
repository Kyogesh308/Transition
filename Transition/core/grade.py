"""Colour grading (V5). Every control is baked into one 3D LUT, so there is a single FFmpeg path to trust."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields

LUT_SIZE = 33
RANGES = {"exposure": (-2.0, 2.0, 0.0), "contrast": (0.5, 1.5, 1.0), "saturation": (0.0, 2.0, 1.0),
          "temperature": (-1.0, 1.0, 0.0), "tint": (-1.0, 1.0, 0.0), "lift": (-0.2, 0.2, 0.0),
          "gamma": (0.5, 2.0, 1.0), "gain": (0.5, 1.5, 1.0)}        # (min, max, neutral)
NO_MATCH = ((1.0, 0.0),) * 3


class GradeError(Exception):
    pass


@dataclass(frozen=True)
class Grade:
    exposure: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    temperature: float = 0.0       # + warmer, - cooler
    tint: float = 0.0              # + magenta, - green
    lift: float = 0.0
    gamma: float = 1.0
    gain: float = 1.0
    match: tuple = NO_MATCH        # (gain, offset) per R, G, B, from colour matching
    lut_path: str | None = None    # imported .cube look
    lut_strength: float = 1.0

    def validate(self) -> None:
        for name, (lo, hi, _) in RANGES.items():
            if not lo <= getattr(self, name) <= hi:
                raise GradeError(f"{name.title()} must be between {lo} and {hi}.")
        if not 0 <= self.lut_strength <= 1:
            raise GradeError("LUT strength must be between 0 and 1.")

    @property
    def is_identity(self) -> bool:
        """True when nothing would change: the engine must then add NO filter at all."""
        neutral = all(getattr(self, n) == v[2] for n, v in RANGES.items())
        return neutral and tuple(map(tuple, self.match)) == NO_MATCH and (not self.lut_path or self.lut_strength == 0)


def _clip(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def apply_pixel(g: Grade, rgb: tuple) -> tuple:
    """Order: match -> exposure -> white balance -> lift/gain -> gamma -> contrast -> saturation. Values are 0..1."""
    c = [_clip(x * m[0] + m[1]) for x, m in zip(rgb, g.match)]
    if g.exposure:
        c = [_clip((x ** 2.4 * 2 ** g.exposure) ** (1 / 2.4)) for x in c]
    c = [c[0] * (1 + 0.2 * g.temperature), c[1] * (1 - 0.2 * g.tint), c[2] * (1 - 0.2 * g.temperature)]
    c = [_clip(g.gain * (x + g.lift * (1 - x))) for x in c]
    c = [x ** (1 / g.gamma) for x in c]
    c = [(x - 0.5) * g.contrast + 0.5 for x in c]
    y = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    return tuple(_clip(y + (x - y) * g.saturation) for x in c)


def parse_cube(path: str) -> tuple[int, list]:
    """Read a 3D .cube file. Plain-language errors for anything unsupported."""
    size, table = 0, []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.split()
                if not p or p[0].startswith("#") or p[0] == "TITLE":
                    continue
                if p[0] == "LUT_3D_SIZE":
                    size = int(p[1])
                elif p[0] in ("DOMAIN_MIN", "DOMAIN_MAX"):
                    want = 0.0 if p[0] == "DOMAIN_MIN" else 1.0
                    if any(float(v) != want for v in p[1:4]):
                        raise GradeError("Only LUTs with the standard 0-1 domain are supported.")
                elif p[0] == "LUT_1D_SIZE":
                    raise GradeError("This is a 1D LUT. Choose a 3D .cube LUT.")
                else:
                    table.append((float(p[0]), float(p[1]), float(p[2])))
    except (OSError, ValueError, IndexError) as e:
        raise GradeError(f"The LUT file could not be read: {e}")
    if not 2 <= size <= 129 or len(table) != size ** 3:
        raise GradeError("The LUT file is incomplete or not a valid 3D .cube file.")
    return size, table


def sample_cube(size: int, table: list, rgb: tuple) -> tuple:
    """Trilinear lookup; .cube order has red changing fastest."""
    pos = [_clip(x) * (size - 1) for x in rgb]
    lo = [min(int(p), size - 2) for p in pos]
    fr = [p - i for p, i in zip(pos, lo)]
    out = [0.0, 0.0, 0.0]
    for corner in range(8):
        d = (corner & 1, corner >> 1 & 1, corner >> 2 & 1)
        w = 1.0
        for k in range(3):
            w *= fr[k] if d[k] else 1 - fr[k]
        if w:
            v = table[(lo[0] + d[0]) + size * (lo[1] + d[1]) + size * size * (lo[2] + d[2])]
            out = [o + w * x for o, x in zip(out, v)]
    return tuple(out)


def write_cube(g: Grade, path: str, size: int = LUT_SIZE) -> str:
    g.validate()
    look = parse_cube(g.lut_path) if g.lut_path and g.lut_strength else None
    with open(path, "w", encoding="ascii") as f:
        f.write(f"LUT_3D_SIZE {size}\n")
        for b in range(size):
            for gr in range(size):
                for r in range(size):
                    c = apply_pixel(g, (r / (size - 1), gr / (size - 1), b / (size - 1)))
                    if look:
                        t = sample_cube(*look, c)
                        c = tuple(_clip(a + (x - a) * g.lut_strength) for a, x in zip(c, t))
                    f.write("%.6f %.6f %.6f\n" % c)
    return path


def filter_chain(cube_path: str) -> str:
    """Explicit YUV<->RGB conversions around lut3d. Input and output are BT.709 limited-range yuv420p."""
    p = os.path.abspath(cube_path).replace("\\", "/").replace(":", "\\:")
    return ("scale=in_color_matrix=bt709:in_range=tv,format=gbrp,"
            f"lut3d=file='{p}':interp=tetrahedral,"
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
