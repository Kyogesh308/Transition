"""Standalone Frame-Rate Conversion dialog (V4)."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout,
)

from core import fps_convert as fc
from core.ffjob import JobCancelled, JobError
from core.video_info import VideoInfo


class _FpsWorker(QObject):
    progress = Signal(float)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, info: VideoInfo, target_fps: str, method: str, out_path: str):
        super().__init__()
        self.info = info
        self.target_fps = target_fps
        self.method = method
        self.out_path = out_path
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            res = fc.convert(self.info, self.target_fps, self.method, self.out_path,
                             self.progress.emit, self.cancel_event)
            self.finished.emit(res)
        except JobCancelled:
            self.cancelled.emit()
        except JobError as e:
            self.failed.emit(str(e))
        except Exception as e:
            self.failed.emit(str(e))


class FpsDialog(QDialog):
    def __init__(self, info: VideoInfo, parent=None):
        super().__init__(parent)
        self.info = info
        self.setWindowTitle("Convert frame rate")
        self.setMinimumWidth(460)
        self._thread: QThread | None = None
        self._worker: _FpsWorker | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(QLabel(f"<b>{info.name}</b> — {info.fps:.3f} fps · {info.duration:.2f} s · {info.width}×{info.height}"))

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Target frame rate:"))
        self.preset = QComboBox()
        for label, _ in fc.PRESETS:
            self.preset.addItem(label)
        self.preset.addItem("Custom")
        self.preset.setCurrentText("30")
        self.custom = QLineEdit("30")
        self.custom.setEnabled(False)
        self.custom.setMaximumWidth(90)
        row1.addWidget(self.preset)
        row1.addWidget(self.custom)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Method:"))
        self.method = QComboBox()
        self.method.addItem("Standard (drop / repeat frames)", "standard")
        self.method.addItem("Smooth (blend frames)", "blend")
        self.method.addItem("Motion-interpolated (very slow)", "motion")
        row2.addWidget(self.method, 1)
        lay.addLayout(row2)

        self.explain = QLabel()
        self.explain.setWordWrap(True)
        lay.addWidget(self.explain)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_convert = QPushButton("Convert…")
        self.btn_convert.setObjectName("primary")
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_convert)
        lay.addLayout(btns)

        self.preset.currentTextChanged.connect(self._on_preset_changed)
        self.custom.textChanged.connect(self._update_explain)
        self.method.currentIndexChanged.connect(self._update_explain)
        self.btn_cancel.clicked.connect(self._on_cancel)
        self.btn_convert.clicked.connect(self._on_convert)
        self._update_explain()

    def _on_preset_changed(self, text: str) -> None:
        self.custom.setEnabled(text == "Custom")
        self._update_explain()

    def _target_str(self) -> str:
        if self.preset.currentText() == "Custom":
            return self.custom.text().strip()
        for label, val in fc.PRESETS:
            if label == self.preset.currentText():
                return val
        return "30"

    def _update_explain(self) -> None:
        try:
            frac = fc.parse_fps(self._target_str())
            m = self.method.currentData()
            msg = fc.describe_change(self.info.fps, float(frac), m)
            if m == "motion":
                if float(frac) <= self.info.fps + 0.05:
                    msg += "\nNote: Target is not higher than source; Standard will be used."
                else:
                    msg += f"\nWarning: ~{fc.slowness(self.info.height)}× real time (very slow)."
            self.explain.setText(msg)
            self.btn_convert.setEnabled(True)
        except ValueError as e:
            self.explain.setText(str(e))
            self.btn_convert.setEnabled(False)

    def _on_convert(self) -> None:
        target = self._target_str()
        base, ext = os.path.splitext(self.info.path)
        suggested = f"{base}_{target.replace('/', '_')}fps{ext}"
        out, _ = QFileDialog.getSaveFileName(self, "Save converted video", suggested, "Videos (*.mp4 *.mov *.mkv);;All files (*)")
        if not out:
            return
        self.btn_convert.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self._thread = QThread(self)
        self._worker = _FpsWorker(self.info, target, self.method.currentData(), out)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(lambda f: self.progress.setValue(int(f * 1000)))
        self._worker.finished.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.cancelled.connect(self._on_cancelled)
        self._thread.start()

    def _cleanup_thread(self) -> None:
        if self._thread:
            self._thread.quit()
            self._thread.wait(5000)
        self._thread = None
        self._worker = None
        self.btn_convert.setEnabled(True)

    def _on_done(self, path: str) -> None:
        self._cleanup_thread()
        QMessageBox.information(self, "Conversion complete", f"Saved:\n{path}")
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self._cleanup_thread()
        QMessageBox.critical(self, "Conversion failed", msg)

    def _on_cancelled(self) -> None:
        self._cleanup_thread()
        self.progress.setValue(0)

    def _on_cancel(self) -> None:
        if self._worker:
            self._worker.cancel_event.set()
        else:
            self.reject()
