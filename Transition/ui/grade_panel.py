"""Colour Grading dialog (V5): per-clip controls, .cube LUT import, before/after split preview."""
from __future__ import annotations

import copy
import os
import tempfile

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from core.grade import Grade, RANGES


class _SplitPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._before: QPixmap | None = None
        self._after: QPixmap | None = None
        self._split = 0.5
        self.setMinimumSize(480, 270)

    def set_images(self, before: QPixmap | None, after: QPixmap | None) -> None:
        self._before = before
        self._after = after
        self.update()

    def set_split(self, frac: float) -> None:
        self._split = max(0.0, min(1.0, frac))
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        if not self._before and not self._after:
            p.setPen(Qt.white)
            p.drawText(self.rect(), Qt.AlignCenter, "Preview")
            return
        w, h = self.width(), self.height()
        x = int(w * self._split)
        if self._before:
            b = self._before.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(0, 0, b, 0, 0, x, h)
        if self._after:
            a = self._after.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(x, 0, a, x, 0, w - x, h)
        p.setPen(Qt.white)
        p.drawLine(x, 0, x, h)


class GradeDialog(QDialog):
    apply_all_requested = Signal(object)   # Grade

    def __init__(self, clip_name: str, grade: Grade | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Colour Grade — {clip_name}")
        self.resize(900, 560)
        self.grade = copy.deepcopy(grade) if grade else Grade()
        self._controls: dict[str, tuple[QSlider, QDoubleSpinBox]] = {}

        root = QHBoxLayout(self)
        left = QVBoxLayout()
        self.preview = _SplitPreview(self)
        self.split_slider = QSlider(Qt.Horizontal)
        self.split_slider.setRange(0, 100)
        self.split_slider.setValue(50)
        self.split_slider.valueChanged.connect(lambda v: self.preview.set_split(v / 100.0))
        left.addWidget(self.preview, 1)
        left.addWidget(QLabel("Before / After split:"))
        left.addWidget(self.split_slider)
        root.addLayout(left, 3)

        right = QVBoxLayout()
        form = QFormLayout()
        for field_name, (lo, hi, default) in RANGES.items():
            sl = QSlider(Qt.Horizontal)
            sl.setRange(int(lo * 100), int(hi * 100))
            val = float(getattr(self.grade, field_name))
            sl.setValue(int(round(val * 100)))
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setSingleStep(0.05)
            sp.setValue(val)
            sl.valueChanged.connect(lambda v, f=field_name, s=sp: self._on_slider(f, v / 100.0, s))
            sp.valueChanged.connect(lambda v, f=field_name, s=sl: self._on_spin(f, v, s))
            row = QHBoxLayout()
            row.addWidget(sl, 1)
            row.addWidget(sp)
            form.addRow(field_name.capitalize() + ":", row)
            self._controls[field_name] = (sl, sp)
        right.addLayout(form)

        lut_row = QHBoxLayout()
        self.lut_lbl = QLabel(os.path.basename(self.grade.lut_path) if self.grade.lut_path else "No .cube LUT")
        btn_lut = QPushButton("Import .cube…")
        btn_lut.clicked.connect(self._pick_lut)
        lut_row.addWidget(self.lut_lbl, 1)
        lut_row.addWidget(btn_lut)
        right.addLayout(lut_row)

        btns = QHBoxLayout()
        btn_reset = QPushButton("Reset")
        btn_apply_all = QPushButton("Apply to all")
        btn_ok = QPushButton("OK")
        btn_ok.setObjectName("primary")
        btn_cancel = QPushButton("Cancel")
        btn_reset.clicked.connect(self._reset)
        btn_apply_all.clicked.connect(lambda: self.apply_all_requested.emit(copy.deepcopy(self.grade)))
        btn_ok.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        for b in (btn_reset, btn_apply_all, btn_cancel, btn_ok):
            btns.addWidget(b)
        right.addLayout(btns)
        root.addLayout(right, 2)

    def _on_slider(self, field_name: str, val: float, spin: QDoubleSpinBox) -> None:
        spin.blockSignals(True)
        spin.setValue(val)
        spin.blockSignals(False)
        setattr(self.grade, field_name, val)

    def _on_spin(self, field_name: str, val: float, slider: QSlider) -> None:
        slider.blockSignals(True)
        slider.setValue(int(round(val * 100)))
        slider.blockSignals(False)
        setattr(self.grade, field_name, val)

    def _pick_lut(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import 3D LUT", "", "CUBE LUT (*.cube);;All files (*)")
        if path:
            self.grade.lut_path = path
            self.lut_lbl.setText(os.path.basename(path))

    def _reset(self) -> None:
        self.grade = Grade()
        self.lut_lbl.setText("No .cube LUT")
        for field_name, (sl, sp) in self._controls.items():
            val = float(getattr(self.grade, field_name))
            sl.blockSignals(True); sl.setValue(int(round(val * 100))); sl.blockSignals(False)
            sp.blockSignals(True); sp.setValue(val); sp.blockSignals(False)
