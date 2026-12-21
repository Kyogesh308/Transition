"""Main window: sequence list, per-boundary transition settings, output controls, export."""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from itertools import count

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QDoubleSpinBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core import transition_engine as te
from core.transition_engine import Boundary
from core.video_exporter import ExportCancelled, ExportError, export
from core.video_info import VideoError, VideoInfo, format_duration, missing_tools, probe

VIDEO_FILTER = "Videos (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)"

STYLE = """
* { font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }
QMainWindow, QWidget#root { background: #14161b; }
QLabel { color: #d7dae0; }
QLabel#title { font-size: 26px; font-weight: 700; color: #ffffff; }
QLabel#subtitle, QLabel#hint { color: #8b92a1; }
QLabel#section { font-size: 12px; font-weight: 700; color: #8b92a1; letter-spacing: 1px; }
QFrame#card { background: #1c1f26; border: 1px solid #272b34; border-radius: 10px; }
QFrame#row { background: #232732; border: 1px solid #2c313d; border-radius: 8px; }
QListWidget { background: #1c1f26; border: 1px solid #272b34; border-radius: 8px; color: #e6e8ec;
              outline: none; padding: 4px; }
QListWidget::item { padding: 9px 8px; border-radius: 6px; }
QListWidget::item:selected { background: #2f5bea; color: white; }
QListWidget::item:hover:!selected { background: #262a35; }
QLineEdit, QComboBox, QDoubleSpinBox { background: #12141a; color: #e6e8ec; border: 1px solid #323847;
              border-radius: 6px; padding: 6px 8px; min-height: 18px; }
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: #4c7dff; }
QComboBox QAbstractItemView { background: #1c1f26; color: #e6e8ec; selection-background-color: #2f5bea; }
QDoubleSpinBox:disabled, QComboBox:disabled { color: #5d6472; }
QPushButton { background: #2a2f3b; color: #e6e8ec; border: 1px solid #353b4a; border-radius: 6px;
              padding: 7px 14px; }
QPushButton:hover { background: #343a49; }
QPushButton:disabled { color: #5d6472; background: #20232b; border-color: #272b34; }
QPushButton#primary { background: #2f5bea; border: none; color: white; font-weight: 700;
                      padding: 10px 28px; font-size: 14px; }
QPushButton#primary:hover { background: #4a73ff; }
QPushButton#primary:disabled { background: #25324f; color: #7d89a8; }
QProgressBar { background: #12141a; border: 1px solid #272b34; border-radius: 6px; height: 12px;
               text-align: center; color: transparent; }
QProgressBar::chunk { background: #2f5bea; border-radius: 5px; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; }
QScrollBar::handle:vertical { background: #353b4a; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""

STATUS_COLORS = {"ready": "#8b92a1", "work": "#6ea0ff", "ok": "#4cd08a", "bad": "#ff6b6b", "warn": "#ffb454"}


@dataclass
class Clip:
    uid: int
    info: VideoInfo


class ExportWorker(QObject):
    progress = Signal(float)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, clips, boundaries, path, total):
        super().__init__()
        self.clips, self.boundaries, self.path, self.total = clips, boundaries, path, total
        self.cancel_event = threading.Event()

    def run(self):
        try:
            result = export(self.clips, self.boundaries, self.path, self.total,
                            self.progress.emit, self.cancel_event)
            self.finished.emit(result)
        except ExportCancelled:
            self.cancelled.emit()
        except ExportError as e:
            self.failed.emit(str(e))
        except Exception as e:  # never let a thread die silently
            self.failed.emit(f"Unexpected error: {e}")


class TransitionRow(QFrame):
    """Settings for one boundary: 'Clip A → Clip B', effect, and duration."""
    changed = Signal()

    def __init__(self, index: int, left: str, right: str, boundary: Boundary):
        super().__init__()
        self.setObjectName("row")
        self.boundary = boundary
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 10, 12, 10); lay.setSpacing(8)
        title = QLabel(); title.setTextFormat(Qt.PlainText)
        fm = QFontMetrics(title.font())
        title.setText(f"{index}   {fm.elidedText(left, Qt.ElideMiddle, 130)}  →  {fm.elidedText(right, Qt.ElideMiddle, 130)}")
        title.setToolTip(f"{left}  →  {right}")
        lay.addWidget(title)
        ctl = QHBoxLayout(); ctl.setSpacing(8)
        self.combo = QComboBox(); self.combo.addItems(list(te.TRANSITIONS))
        self.combo.setCurrentText(boundary.name)
        self.spin = QDoubleSpinBox()
        self.spin.setRange(te.MIN_DURATION, te.MAX_DURATION); self.spin.setSingleStep(te.STEP)
        self.spin.setDecimals(2); self.spin.setSuffix(" s"); self.spin.setValue(boundary.duration)
        self.spin.setButtonSymbols(QAbstractSpinBox.NoButtons); self.spin.setAlignment(Qt.AlignCenter)
        self.spin.setFixedWidth(70)
        self.minus, self.plus = QPushButton("−"), QPushButton("+")
        for b in (self.minus, self.plus):
            b.setFixedSize(30, 30); b.setStyleSheet("padding: 0; font-size: 16px; font-weight: 700;")
            b.setAutoRepeat(True); b.setToolTip("Decrease duration" if b is self.minus else "Increase duration")
        self.minus.clicked.connect(lambda: self.spin.stepBy(-1)); self.plus.clicked.connect(lambda: self.spin.stepBy(1))
        ctl.addWidget(self.combo, 1); ctl.addWidget(self.minus); ctl.addWidget(self.spin); ctl.addWidget(self.plus)
        lay.addLayout(ctl)
        self._sync_enabled()
        self.combo.currentTextChanged.connect(self._edited)
        self.spin.valueChanged.connect(self._edited)

    def _edited(self, *_):
        self.boundary.name = self.combo.currentText()
        self.boundary.duration = round(self.spin.value(), 2)
        self._sync_enabled()
        self.changed.emit()

    def _sync_enabled(self):
        on = self.boundary.name != te.HARD_CUT
        for w in (self.spin, self.minus, self.plus): w.setEnabled(on)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Transition")
        self.resize(1040, 700); self.setMinimumSize(900, 600)
        self.setStyleSheet(STYLE)
        self.clips: list[Clip] = []
        self.settings: dict[tuple[int, int], Boundary] = {}  # keyed by (outgoing uid, incoming uid)
        self._uid = count(1)
        self.thread: QThread | None = None
        self.worker: ExportWorker | None = None
        self._build_ui()
        self._refresh()
        tools = missing_tools()
        if tools:
            self._set_status("bad", f"{' and '.join(t.upper() for t in tools)} not found — see README for installation.")
            QTimer.singleShot(200, lambda: QMessageBox.critical(
                self, "FFmpeg not found",
                f"Transition needs FFmpeg to work, but {', '.join(tools)} could not be found on your PATH.\n\n"
                "Install FFmpeg (see the README for steps for Windows, macOS and Linux), then restart Transition."))

    # ---------------------------------------------------------------- UI construction
    def _card(self, title: str, widget_or_layout, hint: str = "") -> QFrame:
        card = QFrame(); card.setObjectName("card")
        lay = QVBoxLayout(card); lay.setContentsMargins(16, 14, 16, 16); lay.setSpacing(10)
        head = QHBoxLayout(); lab = QLabel(title.upper()); lab.setObjectName("section"); head.addWidget(lab)
        head.addStretch()
        if hint:
            h = QLabel(hint); h.setObjectName("hint"); head.addWidget(h)
        lay.addLayout(head)
        (lay.addLayout if hasattr(widget_or_layout, "addWidget") and not isinstance(widget_or_layout, QWidget)
         else lay.addWidget)(widget_or_layout)
        return card

    def _build_ui(self):
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        outer = QVBoxLayout(root); outer.setContentsMargins(24, 20, 24, 20); outer.setSpacing(14)

        head = QVBoxLayout(); head.setSpacing(0)
        t = QLabel("Transition"); t.setObjectName("title")
        s = QLabel("Combine videos with a transition between each clip."); s.setObjectName("subtitle")
        head.addWidget(t); head.addWidget(s); outer.addLayout(head)

        body = QHBoxLayout(); body.setSpacing(14); outer.addLayout(body, 1)

        # --- sequence
        seq = QVBoxLayout(); seq.setSpacing(10)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.model().rowsMoved.connect(lambda *a: QTimer.singleShot(0, self._order_changed))
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.empty_hint = QLabel("No videos yet.\nClick “Add videos…” to get started.")
        self.empty_hint.setObjectName("hint"); self.empty_hint.setAlignment(Qt.AlignCenter)
        stack = QVBoxLayout(self.list); stack.addWidget(self.empty_hint)
        seq.addWidget(self.list, 1)
        btns = QHBoxLayout(); btns.setSpacing(8)
        self.btn_add = QPushButton("Add videos…"); self.btn_up = QPushButton("▲ Up")
        self.btn_down = QPushButton("▼ Down"); self.btn_remove = QPushButton("Remove"); self.btn_clear = QPushButton("Clear all")
        for b in (self.btn_add, self.btn_up, self.btn_down, self.btn_remove): btns.addWidget(b)
        btns.addStretch(); btns.addWidget(self.btn_clear); seq.addLayout(btns)
        self.total_label = QLabel(""); self.total_label.setObjectName("hint"); seq.addWidget(self.total_label)
        self.btn_add.clicked.connect(self.add_videos)
        self.btn_up.clicked.connect(lambda: self._move(-1)); self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_remove.clicked.connect(self.remove_selected); self.btn_clear.clicked.connect(self.clear_all)
        w = QWidget(); w.setLayout(seq); seq.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self._card("Sequence", w, "drag to reorder"), 3)

        # --- transitions
        self.tr_host = QWidget(); self.tr_layout = QVBoxLayout(self.tr_host)
        self.tr_layout.setContentsMargins(0, 0, 6, 0); self.tr_layout.setSpacing(8)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(self.tr_host)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.addWidget(self._card("Transitions", scroll, "one per pair of clips"), 2)

        # --- output
        out = QVBoxLayout(); out.setSpacing(8)
        r1 = QHBoxLayout(); r1.addWidget(QLabel("Folder"), 0)
        self.folder_edit = QLineEdit(); self.folder_edit.setPlaceholderText("Choose where to save the video")
        self.folder_edit.setText(os.path.expanduser("~/Videos") if os.path.isdir(os.path.expanduser("~/Videos"))
                                 else os.path.expanduser("~"))
        self.btn_browse = QPushButton("Browse…"); r1.addWidget(self.folder_edit, 1); r1.addWidget(self.btn_browse)
        r2 = QHBoxLayout(); r2.addWidget(QLabel("Filename"), 0)
        self.name_edit = QLineEdit("combined.mp4"); r2.addWidget(self.name_edit, 1)
        for lab in (r1.itemAt(0).widget(), r2.itemAt(0).widget()): lab.setFixedWidth(64)
        out.addLayout(r1); out.addLayout(r2)
        ow = QWidget(); ow.setLayout(out); out.setContentsMargins(0, 0, 0, 0)
        self.btn_browse.clicked.connect(self.browse_folder)

        bottom = QHBoxLayout(); bottom.setSpacing(14)
        bottom.addWidget(self._card("Output", ow), 3)
        run = QVBoxLayout(); run.setSpacing(8)
        self.status = QLabel(); self.status.setWordWrap(True)
        self.progress = QProgressBar(); self.progress.setRange(0, 1000); self.progress.setTextVisible(False)
        btn_row = QHBoxLayout(); btn_row.addStretch()
        self.btn_cancel = QPushButton("Cancel"); self.btn_create = QPushButton("Create"); self.btn_create.setObjectName("primary")
        btn_row.addWidget(self.btn_cancel); btn_row.addWidget(self.btn_create)
        run.addWidget(self.status); run.addWidget(self.progress); run.addLayout(btn_row)
        rw = QWidget(); rw.setLayout(run); run.setContentsMargins(0, 0, 0, 0)
        bottom.addWidget(self._card("Export", rw), 2)
        outer.addLayout(bottom)
        self.btn_create.clicked.connect(self.start_export); self.btn_cancel.clicked.connect(self.cancel_export)
        self._set_status("ready", "Ready to export.")

    # ---------------------------------------------------------------- state helpers
    def _set_status(self, kind: str, text: str):
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {STATUS_COLORS[kind]}; font-weight: 600;")

    @property
    def busy(self) -> bool:
        return self.thread is not None

    def _boundaries(self) -> list[Boundary]:
        out = []
        for a, b in zip(self.clips, self.clips[1:]):
            out.append(self.settings.setdefault((a.uid, b.uid), Boundary()))
        return out

    def _item_text(self, n: int, c: Clip) -> str:
        i = c.info
        meta = f"{format_duration(i.duration)}  ·  {i.width}×{i.height}  ·  {i.fps:.3g} fps  ·  {'audio' if i.has_audio else 'no audio'}"
        return f"{n}.  {i.name}\n      {meta}"

    def _refresh(self, keep_uid: int | None = None):
        """Rebuild list + transition rows from self.clips."""
        self.list.blockSignals(True)
        self.list.clear()
        for n, c in enumerate(self.clips, 1):
            it = QListWidgetItem(self._item_text(n, c)); it.setData(Qt.UserRole, c.uid)
            it.setToolTip(c.info.path); self.list.addItem(it)
            if c.uid == keep_uid: self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        self.empty_hint.setVisible(not self.clips)

        while self.tr_layout.count():
            w = self.tr_layout.takeAt(0).widget()
            if w:  # detach immediately so a stale row can never linger on screen
                w.hide(); w.setParent(None); w.deleteLater()
        bounds = self._boundaries()
        if len(self.clips) < 2:
            hint = QLabel("Add at least two videos to configure transitions.")
            hint.setObjectName("hint"); hint.setWordWrap(True); self.tr_layout.addWidget(hint)
        for n, (a, b, bd) in enumerate(zip(self.clips, self.clips[1:], bounds), 1):
            row = TransitionRow(n, a.info.name, b.info.name, bd); row.changed.connect(self._update_total)
            self.tr_layout.addWidget(row)
        self.tr_layout.addStretch()
        self._update_total(); self._update_buttons()

    def _update_total(self):
        if len(self.clips) >= 2:
            tot = te.output_duration([c.info for c in self.clips], self._boundaries())
            self.total_label.setText(f"{len(self.clips)} clips  ·  estimated output length {format_duration(tot)}")
        else:
            self.total_label.setText(f"{len(self.clips)} clip" + ("" if len(self.clips) == 1 else "s"))

    def _update_buttons(self):
        busy = self.busy; row = self.list.currentRow(); n = len(self.clips)
        self.btn_add.setEnabled(not busy); self.btn_clear.setEnabled(not busy and n > 0)
        self.btn_remove.setEnabled(not busy and row >= 0)
        self.btn_up.setEnabled(not busy and row > 0); self.btn_down.setEnabled(not busy and 0 <= row < n - 1)
        self.list.setEnabled(not busy); self.tr_host.setEnabled(not busy)
        self.btn_create.setEnabled(not busy and n >= 2 and not missing_tools())
        self.btn_cancel.setVisible(busy); self.btn_browse.setEnabled(not busy)
        self.folder_edit.setEnabled(not busy); self.name_edit.setEnabled(not busy)

    # ---------------------------------------------------------------- sequence actions
    def add_videos(self):
        if missing_tools():
            QMessageBox.critical(self, "FFmpeg not found", "FFprobe is required to read videos. See the README."); return
        paths, _ = QFileDialog.getOpenFileNames(self, "Add videos", os.path.expanduser("~"), VIDEO_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths: list[str]):
        if not paths: return
        self._set_status("work", "Validating files…"); self.repaint()
        errors, last = [], None
        for p in paths:
            try:
                info = probe(p)
            except VideoError as e:
                errors.append(f"• {os.path.basename(p)}: {e}"); continue
            c = Clip(next(self._uid), info); self.clips.append(c); last = c.uid
        self._refresh(keep_uid=last)
        if errors:
            self._set_status("warn", f"{len(errors)} file(s) could not be added.")
            QMessageBox.warning(self, "Some files were skipped", "These files could not be added:\n\n" + "\n".join(errors))
        else:
            self._set_status("ready", "Ready to export." if len(self.clips) >= 2 else "Add one more video to continue.")

    def _order_changed(self):
        by_uid = {c.uid: c for c in self.clips}
        uids = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        sel = self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None
        self.clips = [by_uid[u] for u in uids]
        self._refresh(keep_uid=sel)

    def _move(self, d: int):
        r = self.list.currentRow(); t = r + d
        if r < 0 or not (0 <= t < len(self.clips)): return
        uid = self.clips[r].uid
        self.clips[r], self.clips[t] = self.clips[t], self.clips[r]
        self._refresh(keep_uid=uid)

    def remove_selected(self):
        r = self.list.currentRow()
        if r < 0: return
        del self.clips[r]
        self._refresh(keep_uid=self.clips[min(r, len(self.clips) - 1)].uid if self.clips else None)

    def clear_all(self):
        self.clips.clear(); self.settings.clear(); self._refresh()
        self._set_status("ready", "Ready to export.")
        self.progress.setValue(0)

    def browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose output folder", self.folder_edit.text() or os.path.expanduser("~"))
        if d: self.folder_edit.setText(d)

    # ---------------------------------------------------------------- export
    def _resolve_output(self) -> str | None:
        folder = self.folder_edit.text().strip()
        name = self.name_edit.text().strip()
        if not folder or not os.path.isdir(folder):
            self._fail_validation("The output folder does not exist. Choose a valid folder."); return None
        if not os.access(folder, os.W_OK):
            self._fail_validation("The output folder is not writable. Choose a different folder."); return None
        if not name or any(ch in name for ch in '<>:"/\\|?*') or name in (".", ".."):
            self._fail_validation("Enter a valid filename (it cannot contain  < > : \" / \\ | ? * )."); return None
        if not name.lower().endswith(".mp4"): name += ".mp4"
        path = os.path.join(folder, name)
        if os.path.exists(path):
            ans = QMessageBox.question(self, "File already exists", f"“{name}” already exists in this folder.\n\nReplace it?",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                self._set_status("ready", "Ready to export."); return None
        if any(os.path.abspath(path) == os.path.abspath(c.info.path) for c in self.clips):
            self._fail_validation("The output file cannot be one of the input videos. Choose a different filename."); return None
        return path

    def _fail_validation(self, msg: str):
        self._set_status("bad", "Export failed.")
        QMessageBox.warning(self, "Cannot create video", msg)

    def start_export(self):
        if self.busy: return
        self._set_status("work", "Validating files…"); self.repaint()
        infos = [c.info for c in self.clips]
        # re-check every input still exists and is readable
        for c in self.clips:
            try:
                fresh = probe(c.info.path)
            except VideoError as e:
                self._fail_validation(f"“{c.info.name}” can no longer be used: {e}\nRemove it from the sequence and try again."); return
            c.info = fresh
        infos = [c.info for c in self.clips]
        bounds = [Boundary(b.name, b.duration) for b in self._boundaries()]
        errors = te.validate(infos, bounds)
        if errors:
            self._fail_validation("\n\n".join(errors)); return
        path = self._resolve_output()
        if not path: return

        self.progress.setValue(0)
        self.worker = ExportWorker(infos, bounds, path, te.output_duration(infos, bounds))
        self.thread = QThread(self); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_done); self.worker.failed.connect(self._on_failed)
        self.worker.cancelled.connect(self._on_cancelled)
        self._set_status("work", "Processing…")
        self.thread.start(); self._update_buttons()

    def cancel_export(self):
        if self.worker:
            self._set_status("warn", "Cancelling…"); self.btn_cancel.setEnabled(False)
            self.worker.cancel_event.set()

    def _on_progress(self, frac: float):
        self.progress.setValue(int(frac * 1000)); self._set_status("work", f"Processing…  {frac * 100:.0f}%")

    def _teardown(self):
        if self.thread:
            self.thread.quit(); self.thread.wait(5000)
        self.thread = None; self.worker = None; self._update_buttons()

    def _on_done(self, path: str):
        self._teardown(); self.progress.setValue(1000)
        self._set_status("ok", f"Export completed.\n{path}")
        box = QMessageBox(self); box.setWindowTitle("Export completed"); box.setIcon(QMessageBox.Information)
        box.setText("Your video was created successfully."); box.setInformativeText(path)
        open_btn = box.addButton("Show in folder", QMessageBox.ActionRole); box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def _on_failed(self, msg: str):
        self._teardown(); self.progress.setValue(0); self._set_status("bad", "Export failed.")
        QMessageBox.critical(self, "Export failed", msg)

    def _on_cancelled(self):
        self._teardown(); self.progress.setValue(0); self._set_status("warn", "Export cancelled.")

    def closeEvent(self, e):
        if self.busy:
            if QMessageBox.question(self, "Export in progress", "An export is running. Cancel it and quit?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                e.ignore(); return
            self.worker.cancel_event.set(); self.thread.quit(); self.thread.wait(8000)
        e.accept()
