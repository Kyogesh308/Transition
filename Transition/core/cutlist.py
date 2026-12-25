"""Cut list for the clip editor (V4): split a clip into segments, keep or discard each.  Pure Python.

Positions are stored as *frame numbers* (integers) so splits always land on real frame boundaries and never drift,
even at 29.97 / 59.94 fps.  Every operation is undoable.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

MIN_FRAMES = 2          # no segment may be shorter than this


@dataclass(frozen=True)
class Segment:
    id: int
    start: int          # first frame (inclusive)
    end: int            # end frame (exclusive)
    kept: bool = True

    @property
    def frames(self) -> int:
        return self.end - self.start


class CutList:
    def __init__(self, duration: float, fps: float | Fraction):
        self.duration = float(duration)
        self.fps = Fraction(fps).limit_denominator(100000)
        self.total = max(int(self.duration * self.fps), 1)           # whole frames available
        self._next_id = 2
        self._segs: tuple[Segment, ...] = (Segment(1, 0, self.total),)
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # ---------------------------------------------------------------- time <-> frame
    def frame_at(self, t: float) -> int:
        """Nearest frame boundary for a time in seconds, clamped to the clip."""
        return min(max(int(round(t * float(self.fps))), 0), self.total)

    def time_of(self, frame: int) -> float:
        return float(frame / self.fps)

    def time_range(self, seg: Segment) -> tuple[float, float]:
        """(start, end) in seconds. The last segment ends at the true end of the file, so no tail is lost."""
        end = self.duration if seg.end >= self.total else self.time_of(seg.end)
        return self.time_of(seg.start), end

    # ---------------------------------------------------------------- queries
    @property
    def segments(self) -> list[Segment]:
        return list(self._segs)

    def get(self, seg_id: int) -> Segment | None:
        return next((s for s in self._segs if s.id == seg_id), None)

    def segment_at(self, t: float) -> Segment:
        f = min(self.frame_at(t), self.total - 1)
        return next(s for s in self._segs if s.start <= f < s.end)

    def kept(self) -> list[Segment]:
        return [s for s in self._segs if s.kept]

    # ---------------------------------------------------------------- editing
    def _commit(self, new: tuple[Segment, ...]) -> None:
        self._undo.append(self._segs); self._redo.clear(); self._segs = new

    def _replace(self, seg: Segment, *parts: Segment) -> tuple[Segment, ...]:
        out = []
        for s in self._segs:
            out.extend(parts if s.id == seg.id else (s,))
        return tuple(out)

    def split(self, t: float) -> Segment | None:
        """Split at time t (snapped to a frame). Returns the new right-hand segment, or None if t is too close to an
        edge of its segment (each side must keep at least MIN_FRAMES)."""
        f = self.frame_at(t)
        if f <= 0 or f >= self.total:
            return None
        seg = next((s for s in self._segs if s.start < f < s.end), None)
        if seg is None or f - seg.start < MIN_FRAMES or seg.end - f < MIN_FRAMES:
            return None
        left, right = Segment(seg.id, seg.start, f, seg.kept), Segment(self._next_id, f, seg.end, seg.kept)
        self._next_id += 1
        self._commit(self._replace(seg, left, right))
        return right

    def cut_out(self, t_a: float, t_b: float) -> Segment | None:
        """Isolate the range [t_a, t_b] (both inside one segment) as its own segment, so it can be saved or discarded.
        Equivalent to two splits. Returns the isolated segment, or None if the range is invalid."""
        a, b = sorted((self.frame_at(t_a), self.frame_at(t_b)))
        seg = next((s for s in self._segs if s.start <= a and b <= s.end), None)
        if seg is None or b - a < MIN_FRAMES:
            return None
        lead, trail = a - seg.start, seg.end - b             # what would be left on each side
        if 0 < lead < MIN_FRAMES or 0 < trail < MIN_FRAMES:
            return None
        pieces = []
        if a > seg.start: pieces.append((seg.start, a))
        pieces.append((a, b))
        if b < seg.end: pieces.append((b, seg.end))
        parts, middle = [], None
        for i, (s, e) in enumerate(pieces):
            if i == 0:
                part = Segment(seg.id, s, e, seg.kept)
            else:
                part = Segment(self._next_id, s, e, seg.kept); self._next_id += 1
            parts.append(part)
            if (s, e) == (a, b):
                middle = part
        self._commit(self._replace(seg, *parts))
        return middle

    def set_kept(self, seg_id: int, kept: bool) -> bool:
        seg = self.get(seg_id)
        if seg is None or seg.kept == kept:
            return False
        self._commit(self._replace(seg, Segment(seg.id, seg.start, seg.end, kept)))
        return True

    def discard(self, seg_id: int) -> bool:
        return self.set_kept(seg_id, False)

    def restore(self, seg_id: int) -> bool:
        return self.set_kept(seg_id, True)

    def join_with_next(self, seg_id: int) -> bool:
        """Undo a split: merge a segment with the one after it (only when both are kept or both are discarded)."""
        i = next((k for k, s in enumerate(self._segs) if s.id == seg_id), None)
        if i is None or i + 1 >= len(self._segs):
            return False
        a, b = self._segs[i], self._segs[i + 1]
        if a.kept != b.kept:
            return False
        merged = Segment(a.id, a.start, b.end, a.kept)
        self._commit(self._segs[:i] + (merged,) + self._segs[i + 2:])
        return True

    # ---------------------------------------------------------------- undo / redo
    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._segs); self._segs = self._undo.pop(); return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._segs); self._segs = self._redo.pop(); return True
