"""Colour Matching dialog (V5): match selected clips to a reference clip."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSlider, QVBoxLayout,
)


class MatchDialog(QDialog):
    def __init__(self, clip_names: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Match colours")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("Reference clip:"))
        self.ref_combo = QComboBox()
        self.ref_combo.addItems(clip_names)
        lay.addWidget(self.ref_combo)

        lay.addWidget(QLabel("Clips to match:"))
        self.target_list = QListWidget()
        for i, name in enumerate(clip_names):
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if i != 0 else Qt.Unchecked)
            self.target_list.addItem(it)
        lay.addWidget(self.target_list)

        row = QHBoxLayout()
        row.addWidget(QLabel("Strength:"))
        self.strength = QSlider(Qt.Horizontal)
        self.strength.setRange(0, 100)
        self.strength.setValue(80)
        self.strength_lbl = QLabel("80%")
        self.strength.valueChanged.connect(lambda v: self.strength_lbl.setText(f"{v}%"))
        row.addWidget(self.strength, 1)
        row.addWidget(self.strength_lbl)
        lay.addLayout(row)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_cancel = QPushButton("Cancel")
        btn_ok = QPushButton("Match")
        btn_ok.setObjectName("primary")
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

    def selected_targets(self) -> list[int]:
        ref = self.ref_combo.currentIndex()
        return [i for i in range(self.target_list.count())
                if i != ref and self.target_list.item(i).checkState() == Qt.Checked]
