"""Custom-painted timeline widget (V4) for the Clip Editor."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from core.cutlist import CutList


class TimelineWidget(QWidget):
    seek_requested = Signal(float)
    range_changed = Signal(float, float)
    part_clicked = Signal(int)
    context_menu_requested = Signal(int, QPoint)

    def __init__(self, cutlist: CutList, parent=None):
        super().__init__(parent)
        self.cutlist = cutlist
        self.playhead_s = 0.0
        self.selected_part_id: int | None = None
        self.sel_range: tuple[float, float] | None = None
        self.zoom = 1.0
        self._dragging_seek = False
        self._dragging_range = False
        self._range_anchor = 0.0
        self.setMinimumHeight(92)
        self.setMouseTracking(True)

    def set_playhead(self, s: float) -> None:
        self.playhead_s = max(0.0, min(self.cutlist.duration, s))
        self.update()

    def _x_to_s(self, x: float) -> float:
        w = max(1, self.width() - 16)
        frac = max(0.0, min(1.0, (x - 8) / w))
        return frac * self.cutlist.duration

    def _s_to_x(self, s: float) -> float:
        w = max(1, self.width() - 16)
        d = self.cutlist.duration or 1.0
        return 8 + (s / d) * w

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        p.fillRect(rect, QColor("#181b22"))

        # Ruler
        p.setPen(QColor("#8b92a1"))
        d = self.cutlist.duration or 1.0
        steps = [0.1, 0.5, 1, 2, 5, 10, 30, 60, 300, 600]
        w = max(1, self.width() - 16)
        step = next((st for st in steps if (st / d) * w >= 60), 600)
        t = 0.0
        while t <= d + 1e-6:
            x = self._s_to_x(t)
            p.drawLine(int(x), 14, int(x), 22)
            m, sec = divmod(t, 60)
            lbl = f"{int(m)}:{sec:04.1f}" if step < 5 else f"{int(m)}:{int(sec):02d}"
            p.drawText(int(x) + 2, 12, lbl)
            t += step

        # Parts
        y0, h = 26, 48
        for idx, part in enumerate(self.cutlist.parts, 1):
            x0 = self._s_to_x(part.start)
            x1 = self._s_to_x(part.end)
            r = QRectF(x0, y0, max(2.0, x1 - x0), h)
            if part.kept:
                p.fillRect(r, QColor("#2f5bea"))
            else:
                p.fillRect(r, QColor("#353a46"))
                p.fillRect(r, QBrush(QColor("#555c6e"), Qt.BDiagPattern))
            pen_col = QColor("#ffffff") if part.id == self.selected_part_id else QColor("#14161b")
            p.setPen(QPen(pen_col, 2 if part.id == self.selected_part_id else 1))
            p.drawRect(r)
            if r.width() > 38:
                p.setPen(QColor("#ffffff"))
                tag = f"Part {idx}" + ("" if part.kept else " (discarded)")
                p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, tag)

        # Selection range
        if self.sel_range:
            a, b = sorted(self.sel_range)
            rx0, rx1 = self._s_to_x(a), self._s_to_x(b)
            p.fillRect(QRectF(rx0, y0, max(2.0, rx1 - rx0), h), QColor(255, 210, 80, 70))
            p.setPen(QPen(QColor("#ffd250"), 1.5))
            p.drawRect(QRectF(rx0, y0, max(2.0, rx1 - rx0), h))

        # Playhead
        px = self._s_to_x(self.playhead_s)
        p.setPen(QPen(QColor("#ff4d4f"), 2))
        p.drawLine(int(px), 16, int(px), rect.height() - 4)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        t = self._x_to_s(e.position().x())
        if e.button() == Qt.RightButton:
            part = self.cutlist.part_at(t)
            if part:
                self.selected_part_id = part.id
                self.update()
                self.context_menu_requested.emit(part.id, e.globalPosition().toPoint())
            return
        if e.button() == Qt.LeftButton:
            if e.modifiers() & Qt.ShiftModifier:
                self._dragging_range = True
                self._range_anchor = t
                self.sel_range = (t, t)
                self.range_changed.emit(t, t)
                self.update()
            else:
                self._dragging_seek = True
                part = self.cutlist.part_at(t)
                if part:
                    self.selected_part_id = part.id
                    self.part_clicked.emit(part.id)
                self.seek_requested.emit(t)

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        t = self._x_to_s(e.position().x())
        if self._dragging_range:
            a, b = sorted((self._range_anchor, t))
            self.sel_range = (a, b)
            self.range_changed.emit(a, b)
            self.update()
        elif self._dragging_seek:
            self.seek_requested.emit(t)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        self._dragging_seek = False
        self._dragging_range = False

    def wheelEvent(self, e: QWheelEvent) -> None:
        if e.modifiers() & Qt.ControlModifier:
            delta = 1.25 if e.angleDelta().y() > 0 else 0.8
            self.zoom = max(1.0, min(64.0, self.zoom * delta))
            self.update()
            e.accept()
        else:
            super().wheelEvent(e)
