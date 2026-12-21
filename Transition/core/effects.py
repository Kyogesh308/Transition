"""Transition registry: every visual effect, its category, parameters, status and FFmpeg implementation.

Effects are described declaratively so the UI, validation and filter-graph generation all read the same
table.  Entries with ``implemented=False`` (the PRD's "Later" items and a few deferred "Should" items) are
registered so the architecture anticipates them, but they are never offered in the UI.

Sound-led transitions (J-cut, L-cut, sound bridge) are *not* visual effects: they are audio modes handled
by ``core.timeline`` and combine with any visual effect here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

MUST, SHOULD, LATER, MANUAL = "must", "should", "later", "manual"

CATEGORIES = ["Cuts", "Blends & fades", "Wipes & shapes", "Motion & camera", "Overlays & styles"]

DEFAULT_EFFECT = "cross_dissolve"
MIN_DURATION, MAX_DURATION, DEFAULT_DURATION, STEP = 0.25, 5.0, 1.0, 0.25


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    kind: str                      # "choice" | "float" | "color"
    default: object
    choices: tuple = ()            # ((label, value), ...) for kind == "choice"
    minimum: float = 0.0
    maximum: float = 1.0
    step: float = 0.25
    suffix: str = ""


@dataclass
class RenderCtx:
    """Facts about the output a visual builder may need."""
    width: int
    height: int
    fps: float


@dataclass
class Visual:
    """How one boundary is rendered.

    kind "cut"   -> plain concatenation (no overlap)
    kind "xfade" -> FFmpeg xfade with ``xfade`` as its option string (overlap = effect duration)
    ``window`` (optional) post-processes the frames around the boundary: called with
    (mid_label, out_label, ctx, window_seconds, uid) and returns filter-graph fragments.
    """
    kind: str
    xfade: str = ""
    window: Callable[[str, str, RenderCtx, float, str], list[str]] | None = None


@dataclass(frozen=True)
class Effect:
    id: str
    label: str
    category: str
    status: str                          # must / should / later / manual
    implemented: bool = True
    uses_duration: bool = False          # shows the visual-duration control
    overlaps: bool = False               # duration overlaps the clips (shortens the output)
    params: tuple = ()
    build: Callable[[dict, "RenderCtx"], Visual] | None = None
    skip_key: str | None = None          # parameter that advances the next clip's start (jump cut)
    emphasis_key: str | None = None      # parameter giving a dB boost to the next clip's opening (smash cut)
    hard_audio: bool = False             # audio edges are not softened (smash cut)
    manual_hint: str = ""                # guidance shown when the effect needs human alignment
    description: str = ""

    def defaults(self) -> dict:
        return {p.key: p.default for p in self.params}


# --------------------------------------------------------------------------------------- helpers
def _xf(name: str) -> Callable[[dict, RenderCtx], Visual]:
    return lambda p, c: Visual("xfade", f"transition={name}")


def _by_param(key: str, table: dict[str, str]) -> Callable[[dict, RenderCtx], Visual]:
    return lambda p, c: Visual("xfade", f"transition={table[p.get(key, next(iter(table)))]}")


def _cut(p, c) -> Visual:
    return Visual("cut")


def _yuv709(hexcolor: str) -> tuple[float, float, float]:
    """#RRGGBB -> limited-range BT.709 Y, Cb, Cr (the format our pipeline uses)."""
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb, cr = (b - y) / 1.8556, (r - y) / 1.5748
    return 16 + 219 * y, 128 + 224 * cb, 128 + 224 * cr


def _washout(p, c) -> Visual:
    y, u, v = _yuv709(p.get("color", "#FFFFFF"))
    col = f"if(eq(PLANE,0),{y:.2f},if(eq(PLANE,1),{u:.2f},{v:.2f}))"
    expr = f"st(0,{col});if(gte(P,0.5),A*(2*P-1)+ld(0)*(2-2*P),ld(0)*2*P+B*(1-2*P))"
    return Visual("xfade", f"transition=custom:expr='{expr}'")


def _additive(p, c) -> Visual:
    # Luma adds (relative to black=16) while both pictures are partly visible -> a bright overlap peak.
    expr = ("if(eq(PLANE,0),min(255,16+(A-16)*min(1,2*P)+(B-16)*min(1,2*(1-P))),A*P+B*(1-P))")
    return Visual("xfade", f"transition=custom:expr='{expr}'")


def _sample(prefix: str, x: str, y: str) -> str:
    return f"if(eq(PLANE,0),{prefix}0({x},{y}),if(eq(PLANE,1),{prefix}1({x},{y}),{prefix}2({x},{y})))"


def _magnified(prefix: str, scale_expr: str) -> str:
    """Bilinear-sampled copy of picture A or B magnified about its centre by ``scale_expr``."""
    s = lambda a, b: _sample(prefix, a, b)
    return (f"st(0,{scale_expr});st(1,W/2+(X-W/2)/ld(0));st(2,H/2+(Y-H/2)/ld(0));"
            "st(3,floor(ld(1)));st(4,floor(ld(2)));st(5,ld(1)-ld(3));st(6,ld(2)-ld(4));"
            f"({s('ld(3)', 'ld(4)')}*(1-ld(5))+{s('ld(3)+1', 'ld(4)')}*ld(5))*(1-ld(6))+"
            f"({s('ld(3)', 'ld(4)+1')}*(1-ld(5))+{s('ld(3)+1', 'ld(4)+1')}*ld(5))*ld(6)")


def _zoom_in(p, c) -> Visual:
    z = float(p.get("strength", 0.5))
    # Outgoing picture pushes in while dissolving into the incoming one.
    return Visual("xfade", f"transition=custom:expr='({_magnified('a', f'1+{z}*(1-P)')})*P+B*(1-P)'")


def _zoom_out(p, c) -> Visual:
    z = float(p.get("strength", 0.5))
    # Incoming picture starts magnified and settles to normal size while it dissolves in.
    return Visual("xfade", f"transition=custom:expr='A*P+({_magnified('b', f'1+{z}*P')})*(1-P)'")


# ---- window post-processing (applied to the frames around the boundary) -------------------------
def _gradient(c: RenderCtx, d: float, colors: list[str], seed: int, speed: float) -> str:
    cols = ":".join(f"c{i}={col}" for i, col in enumerate(colors))
    return (f"gradients=s={c.width}x{c.height}:r={c.fps:.5f}:d={d:.4f}:{cols}:nb_colors={len(colors)}:"
            f"seed={seed}:speed={speed}:x0=0:y0=0:x1={c.width}:y1={c.height}")


def _screen_leak(colors: list[str], gain: float, flicker: int, seed: int, speed: float):
    def window(mid: str, out: str, c: RenderCtx, d: float, uid: str) -> list[str]:
        half = d / 2
        noise = f",noise=alls={flicker}:allf=t" if flicker else ""
        leak = (f"{_gradient(c, d, colors, seed, speed)},format=yuv420p{noise},setpts=PTS-STARTPTS,"
                f"fade=t=in:st=0:d={half:.4f},fade=t=out:st={half:.4f}:d={half:.4f},"
                f"fps={c.fps:.5f},settb=AVTB[{uid}lk]")
        # Blend in YUV without an RGB round trip: luma screens toward white, chroma shifts toward the
        # leak colour.  A black overlay (Y=16, C=128) leaves the picture exactly unchanged.
        blend = (f"[{mid}][{uid}lk]blend=shortest=1:"
                 f"c0_expr='min(235,A+max(0,235-A)*max(0,B-16)/219*{gain})':"
                 f"c1_expr='min(240,max(16,A+(B-128)*{gain}*0.6))':"
                 f"c2_expr='min(240,max(16,A+(B-128)*{gain}*0.6))'[{out}]")
        return [leak, blend]
    return window


def _glitch(mid: str, out: str, c: RenderCtx, d: float, uid: str) -> list[str]:
    shift = max(8, c.width // 20)
    fringe = max(2, c.width // 160)
    geq = (f"geq=lum='lum(min(max(X+if(gt(mod(floor(Y/(H/18))*13+N*7,11),7),{shift},0),0),W-1),Y)':"
           f"cb='cb(min(X+{fringe},W-1),Y)':cr='cr(max(X-{fringe},0),Y)'")
    return [f"[{mid}]{geq},noise=alls=22:allf=t[{out}]"]


def _stepped_blur(peak_frac: float, horizontal: bool, steps: int = 8):
    """Blur that ramps up and back down across the window, as ``steps`` constant-blur slices."""
    def window(mid: str, out: str, c: RenderCtx, d: float, uid: str) -> list[str]:
        peak = max(2.0, peak_frac * c.width)
        parts = [f"[{mid}]split={steps}" + "".join(f"[{uid}s{j}]" for j in range(steps))]
        labels = []
        for j in range(steps):
            sigma = peak * math.sin(math.pi * (j + 0.5) / steps)
            a, b = d * j / steps, d * (j + 1) / steps
            sv = "0.01" if horizontal else f"{sigma:.3f}"
            parts.append(f"[{uid}s{j}]trim=start={a:.5f}:end={b:.5f},setpts=PTS-STARTPTS,"
                         f"gblur=sigma={sigma:.3f}:sigmaV={sv}:steps=2[{uid}b{j}]")
            labels.append(f"[{uid}b{j}]")
        parts.append("".join(labels) + f"concat=n={steps}:v=1:a=0[{out}]")
        return parts
    return window


def _with_window(xfade_name: str, window) -> Callable[[dict, RenderCtx], Visual]:
    return lambda p, c: Visual("xfade", f"transition={xfade_name}", window)


def _glitch_visual(p, c) -> Visual:
    return Visual("cut", window=_glitch)


def _whip(p, c) -> Visual:
    name = {"left": "slideleft", "right": "slideright"}[p.get("direction", "left")]
    return Visual("xfade", f"transition={name}", _stepped_blur(0.06, horizontal=True))


DIRS4 = (("◀ Left", "left"), ("▶ Right", "right"), ("▲ Up", "up"), ("▼ Down", "down"))   # direction the edge moves
LEAK = _screen_leak(["0xFF8A2B", "0xFF3D6E", "0xFFD58A"], gain=1.0, flicker=0, seed=7, speed=0.05)
BURN = _screen_leak(["0xFFB000", "0xFF3B00", "0xFFF2A0"], gain=1.5, flicker=18, seed=21, speed=0.08)

EFFECTS: dict[str, Effect] = {e.id: e for e in [
    # ------------------------------------------------------------------ A. Cuts
    Effect("hard_cut", "Hard cut", "Cuts", MUST, build=_cut,
           description="Instant switch from one clip to the next."),
    Effect("jump_cut", "Jump cut", "Cuts", SHOULD, build=_cut, skip_key="skip",
           params=(Param("skip", "Skip ahead", "float", 1.0, minimum=0.25, maximum=10.0, step=0.25, suffix=" s"),),
           description="Hard cut that skips time: the next clip starts this far into its footage."),
    Effect("smash_cut", "Smash cut", "Cuts", SHOULD, build=_cut, emphasis_key="boost", hard_audio=True,
           params=(Param("boost", "Impact boost", "float", 3.0, minimum=0.0, maximum=9.0, step=1.0, suffix=" dB"),),
           description="Abrupt cut: audio switches with no fade and the new clip's opening is boosted."),
    Effect("match_cut", "Match cut", "Cuts", MANUAL, build=_cut,
           manual_hint="Manual alignment: set clip A's Out point and clip B's In point (Selected clip → Trim) "
                       "so the shapes/composition line up across the cut.",
           description="Hard cut between shots with similar shape or framing (you choose the cut points)."),
    Effect("match_on_action", "Match on action", "Cuts", MANUAL, build=_cut,
           manual_hint="Manual alignment: trim A to end mid-action and B to start at the same moment of the action.",
           description="Hard cut that continues one action across two shots (you choose the cut points)."),
    Effect("invisible_cut", "Invisible cut", "Cuts", MANUAL, build=_cut,
           manual_hint="Manual alignment: cut on a wipe, pan or moment of occlusion, with matching motion/framing "
                       "in both clips.",
           description="Hard cut hidden by matching motion, framing or occlusion (you choose the cut points)."),
    Effect("cutaway", "Cutaway / insert", "Cuts", SHOULD, implemented=False),
    Effect("crosscut", "Crosscut", "Cuts", LATER, implemented=False),
    # ------------------------------------------------------------------ B. Blends and fades
    Effect("cross_dissolve", "Cross dissolve", "Blends & fades", MUST, uses_duration=True, overlaps=True,
           build=_xf("fade"), description="The outgoing and incoming pictures blend."),
    Effect("dip_black", "Fade through black", "Blends & fades", MUST, uses_duration=True, overlaps=True,
           build=_xf("fadeblack"), description="The clip fades out to black, then the next fades in."),
    Effect("color_washout", "Colour washout", "Blends & fades", SHOULD, uses_duration=True, overlaps=True,
           build=_washout,
           params=(Param("color", "Colour", "color", "#FFFFFF"),),
           description="Fade through a solid colour of your choice (white gives a flash)."),
    Effect("additive_dissolve", "Additive dissolve", "Blends & fades", SHOULD, uses_duration=True, overlaps=True,
           build=_additive, description="Dissolve that brightens at the midpoint as the pictures add together."),
    Effect("ripple_dissolve", "Ripple dissolve", "Blends & fades", LATER, implemented=False),
    # ------------------------------------------------------------------ C. Wipes and shapes
    Effect("wipe", "Directional wipe", "Wipes & shapes", MUST, uses_duration=True, overlaps=True,
           params=(Param("direction", "Direction", "choice", "left", DIRS4),),
           build=_by_param("direction", {"left": "wipeleft", "right": "wiperight", "up": "wipeup", "down": "wipedown"}),
           description="A hard edge moves across the frame and reveals the next clip."),
    Effect("clock_wipe", "Clock wipe", "Wipes & shapes", SHOULD, uses_duration=True, overlaps=True,
           build=_xf("radial"), description="A sweeping clock hand reveals the next clip."),
    Effect("iris", "Iris", "Wipes & shapes", SHOULD, uses_duration=True, overlaps=True,
           params=(Param("style", "Style", "choice", "open",
                         (("Iris out (circle opens)", "open"), ("Iris in (circle closes)", "close"))),),
           build=_by_param("style", {"open": "circleopen", "close": "circleclose"}),
           description="A circle grows or shrinks to reveal the next clip."),
    Effect("matte_wipe", "Custom matte wipe", "Wipes & shapes", LATER, implemented=False),
    # ------------------------------------------------------------------ D. Motion and camera
    Effect("zoom_in", "Zoom in", "Motion & camera", MUST, uses_duration=True, overlaps=True, build=_zoom_in,
           params=(Param("strength", "Strength", "choice", 0.5, (("Subtle", 0.25), ("Medium", 0.5), ("Strong", 1.0))),),
           description="The outgoing picture pushes in while dissolving into the next clip."),
    Effect("zoom_out", "Zoom out", "Motion & camera", MUST, uses_duration=True, overlaps=True, build=_zoom_out,
           params=(Param("strength", "Strength", "choice", 0.5, (("Subtle", 0.25), ("Medium", 0.5), ("Strong", 1.0))),),
           description="The incoming picture starts zoomed in and settles back while dissolving in."),
    Effect("slide", "Slide / push", "Motion & camera", SHOULD, uses_duration=True, overlaps=True,
           params=(Param("direction", "Direction", "choice", "left", DIRS4),),
           build=_by_param("direction", {"left": "slideleft", "right": "slideright", "up": "slideup", "down": "slidedown"}),
           description="The incoming clip pushes the outgoing one out of frame."),
    Effect("whip_pan", "Whip pan", "Motion & camera", SHOULD, uses_duration=True, overlaps=True, build=_whip,
           params=(Param("direction", "Direction", "choice", "left", (("◀ Left", "left"), ("▶ Right", "right"))),),
           description="A fast slide with heavy horizontal motion blur across the cut."),
    Effect("defocus", "Defocus / blur", "Motion & camera", SHOULD, uses_duration=True, overlaps=True,
           build=_with_window("fade", _stepped_blur(0.025, horizontal=False)),
           description="Blurs out the first shot and blurs in the next."),
    Effect("spin", "Spin / fast pan", "Motion & camera", LATER, implemented=False),
    Effect("rack_focus", "Rack focus", "Motion & camera", LATER, implemented=False),
    Effect("morph", "Morph", "Motion & camera", LATER, implemented=False),
    Effect("masking", "Masking / occlusion", "Motion & camera", LATER, implemented=False),
    # ------------------------------------------------------------------ F. Overlay and stylistic presets
    Effect("light_leak", "Light leak", "Overlays & styles", SHOULD, uses_duration=True, overlaps=True,
           build=_with_window("fade", LEAK), description="Warm light flares across a dissolve (generated, no asset needed)."),
    Effect("film_burn", "Film burn", "Overlays & styles", SHOULD, uses_duration=True, overlaps=True,
           build=_with_window("fade", BURN), description="Flickering film-burn flash across a dissolve (generated, no asset needed)."),
    Effect("glitch", "Glitch", "Overlays & styles", SHOULD, uses_duration=True, overlaps=False, build=_glitch_visual,
           description="Hard cut covered by a burst of digital distortion centred on the cut."),
    Effect("paper_rip", "Paper rip", "Overlays & styles", LATER, implemented=False),
]}


def get(effect_id: str) -> Effect:
    return EFFECTS[effect_id]


def available() -> list[Effect]:
    """Effects that may appear in the UI (implemented only)."""
    return [e for e in EFFECTS.values() if e.implemented]


def by_category() -> dict[str, list[Effect]]:
    out: dict[str, list[Effect]] = {c: [] for c in CATEGORIES}
    for e in available():
        out[e.category].append(e)
    return {c: es for c, es in out.items() if es}


def default_params(effect_id: str) -> dict:
    return dict(get(effect_id).defaults())
