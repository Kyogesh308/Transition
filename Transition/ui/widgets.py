"""Small reusable widgets."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractSpinBox, QDoubleSpinBox, QHBoxLayout, QPushButton, QWidget


class StepSpin(QWidget):
    """A number box with visible − / + buttons (the native spin arrows are invisible on a dark theme).

    With ``snap`` the value is rounded to a multiple of ``step`` (e.g. durations in 0.25 s increments).
    """
    valueChanged = Signal(float)

    def __init__(self, minimum: float, maximum: float, step: float, value: float, *, decimals: int = 2,
                 suffix: str = " s", snap: bool = True, width: int = 72):
        super().__init__()
        self._step, self._snap = step, snap
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        self.minus, self.plus = QPushButton("−"), QPushButton("+")
        for b, tip in ((self.minus, "Decrease"), (self.plus, "Increase")):
            b.setFixedSize(28, 28); b.setToolTip(tip); b.setAutoRepeat(True); b.setAutoRepeatInterval(90)
            b.setStyleSheet("padding: 0; font-size: 16px; font-weight: 700;")
        self.spin = QDoubleSpinBox()
        self.spin.setRange(minimum, maximum); self.spin.setSingleStep(step); self.spin.setDecimals(decimals)
        self.spin.setSuffix(suffix); self.spin.setValue(value); self.spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin.setAlignment(Qt.AlignCenter); self.spin.setFixedWidth(width)
        lay.addWidget(self.minus); lay.addWidget(self.spin); lay.addWidget(self.plus)
        self.minus.clicked.connect(lambda: self.spin.stepBy(-1)); self.plus.clicked.connect(lambda: self.spin.stepBy(1))
        self.spin.valueChanged.connect(self._changed)

    def _changed(self, v: float):
        if self._snap:
            snapped = round(round(v / self._step) * self._step, 6)
            snapped = min(max(snapped, self.spin.minimum()), self.spin.maximum())
            if abs(snapped - v) > 1e-9:
                self.spin.blockSignals(True); self.spin.setValue(snapped); self.spin.blockSignals(False)
                v = snapped
        self.valueChanged.emit(v)

    def value(self) -> float:
        return self.spin.value()

    def setValue(self, v: float, silent: bool = True):
        self.spin.blockSignals(silent); self.spin.setValue(v); self.spin.blockSignals(False)

    def setRange(self, lo: float, hi: float):
        self.spin.blockSignals(True); self.spin.setRange(lo, hi); self.spin.blockSignals(False)

    def setToolTip(self, text: str):
        super().setToolTip(text); self.spin.setToolTip(text)
