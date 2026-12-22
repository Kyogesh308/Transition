"""Main window: sequence list, per-clip trim/volume, per-boundary transition cards, output controls, export."""
from __future__ import annotations

import copy
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from itertools import count

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core import presets, project_io as pio
from core.settings import Settings
from core.timeline import BoundarySpec, ClipSpec, SeqOptions
from core.transition_engine import OutputOptions, Project
from core.video_exporter import ExportCancelled, ExportError, export, render_preview
from core.video_info import VideoError, VideoInfo, format_duration, missing_tools, probe
from .boundary_card import BoundaryCard
from .widgets import StepSpin

VIDEO_FILTER = "Videos (*.mp4 *.mov *.mkv *.avi *.webm *.m4v);;All files (*)"

STYLE = """
* { font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }
QMainWindow, QWidget#root { background: #14161b; }
QLabel { color: #d7dae0; }
QLabel#title { font-size: 26px; font-weight: 700; color: #ffffff; }
QLabel#subtitle, QLabel#hint { color: #8b92a1; }
QLabel#section { font-size: 11px; font-weight: 700; color: #8b92a1; letter-spacing: 1px; }
QFrame#card { background: #1c1f26; border: 1px solid #272b34; border-radius: 10px; }
QFrame#row { background: #232732; border: 1px solid #2c313d; border-radius: 8px; }
QListWidget { background: #1c1f26; border: 1px solid #272b34; border-radius: 8px; color: #e6e8ec;
              outline: none; padding: 4px; }
QListWidget::item { padding: 8px 8px; border-radius: 6px; }
QListWidget::item:selected { background: #2f5bea; color: white; }
QListWidget::item:hover:!selected { background: #262a35; }
QLineEdit, QComboBox, QDoubleSpinBox { background: #12141a; color: #e6e8ec; border: 1px solid #323847;
              border-radius: 6px; padding: 5px 8px; min-height: 18px; }
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: #4c7dff; }
QComboBox QAbstractItemView { background: #1c1f26; color: #e6e8ec; selection-background-color: #2f5bea; }
QDoubleSpinBox:disabled, QComboBox:disabled { color: #5d6472; }
QCheckBox { color: #d7dae0; spacing: 6px; }
QToolTip { background: #232732; color: #e6e8ec; border: 1px solid #3a4152; padding: 4px; }
QPushButton { background: #2a2f3b; color: #e6e8ec; border: 1px solid #353b4a; border-radius: 6px; padding: 6px 12px; }
QPushButton:hover { background: #343a49; }
QPushButton:disabled { color: #5d6472; background: #20232b; border-color: #272b34; }
QPushButton#primary { background: #2f5bea; border: none; color: white; font-weight: 700; padding: 10px 28px; font-size: 14px; }
QPushButton#primary:hover { background: #4a73ff; }
QPushButton#primary:disabled { background: #25324f; color: #7d89a8; }
QProgressBar { background: #12141a; border: 1px solid #272b34; border-radius: 6px; height: 12px; text-align: center; color: transparent; }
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
    spec: ClipSpec

    @property
    def info(self) -> VideoInfo:
        return self.spec.info


class JobWorker(QObject):
    """Runs one export (or one boundary preview) off the UI thread."""
    progress = Signal(float)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, project: Project, path: str, preview_boundary: int | None = None):
        super().__init__()
        self.project, self.path, self.preview_boundary = project, path, preview_boundary
        self.cancel_event = threading.Event()

    def run(self):
        try:
            if self.preview_boundary is None:
                result = export(self.project, self.path, self.progress.emit, self.cancel_event)
            else:
                result = render_preview(self.project, self.preview_boundary, self.path, self.cancel_event, self.progress.emit)
            self.finished.emit(result)
        except ExportCancelled:
            self.cancelled.emit()
        except ExportError as e:
            self.failed.emit(str(e))
        except Exception as e:  # never let a thread die silently
            self.failed.emit(f"Unexpected error: {e}")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Transition")
        self.resize(1280, 860); self.setMinimumSize(1100, 720)
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)
        self.prefs = Settings()
        self.project_path: str | None = None
        self.clips: list[Clip] = []
        self.settings: dict[tuple[int, int], BoundarySpec] = {}   # keyed by (outgoing uid, incoming uid)
        self.seq = SeqOptions()
        self._uid = count(1)
        self._adjacent: set[tuple[int, int]] = set()
        self.thread: QThread | None = None
        self.worker: JobWorker | None = None
        self._job_kind = ""
        self._job_start = 0.0
        self._last_progress_time = 0.0
        self._last_progress_frac = 0.0
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._update_elapsed_status)
        self._tmpdir: str | None = None
        self.cards: list[BoundaryCard] = []
        self._build_ui()
        self.prefs.restore_geometry(self)
        self._refresh()
        tools = missing_tools()
        if tools:
            self._set_status("bad", f"{' and '.join(t.upper() for t in tools)} not found — see README for installation.")
            QTimer.singleShot(200, lambda: QMessageBox.critical(
                self, "FFmpeg not found",
                f"Transition needs FFmpeg to work, but {', '.join(tools)} could not be found on your PATH.\n\n"
                "Install FFmpeg (see the README for steps for Windows, macOS and Linux), then restart Transition."))

    # ---------------------------------------------------------------- UI construction
    def _card(self, title: str, content, hint: str = "") -> QFrame:
        card = QFrame(); card.setObjectName("card")
        lay = QVBoxLayout(card); lay.setContentsMargins(16, 14, 16, 16); lay.setSpacing(10)
        head = QHBoxLayout(); lab = QLabel(title.upper()); lab.setObjectName("section"); head.addWidget(lab); head.addStretch()
        if hint:
            h = QLabel(hint); h.setObjectName("hint"); head.addWidget(h)
        lay.addLayout(head); lay.addWidget(content)
        return card

    def _build_ui(self):
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        outer = QVBoxLayout(root); outer.setContentsMargins(24, 18, 24, 18); outer.setSpacing(12)
        head = QVBoxLayout(); head.setSpacing(0)
        t = QLabel("Transition"); t.setObjectName("title")
        s = QLabel("Join clips with picture transitions and sound-led cuts."); s.setObjectName("subtitle")
        head.addWidget(t); head.addWidget(s); outer.addLayout(head)
        body = QHBoxLayout(); body.setSpacing(14); outer.addLayout(body, 1)

        # ---- sequence + selected clip
        seq = QWidget(); sl = QVBoxLayout(seq); sl.setContentsMargins(0, 0, 0, 0); sl.setSpacing(8)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove); self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.model().rowsMoved.connect(lambda *a: QTimer.singleShot(0, self._order_changed))
        self.list.itemSelectionChanged.connect(self._selection_changed)
        self.empty_hint = QLabel("No videos yet.\nClick “Add videos…” to get started."); self.empty_hint.setObjectName("hint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        QVBoxLayout(self.list).addWidget(self.empty_hint)
        sl.addWidget(self.list, 1)
        btns = QHBoxLayout(); btns.setSpacing(8)
        self.btn_add, self.btn_up, self.btn_down = QPushButton("Add videos…"), QPushButton("▲ Up"), QPushButton("▼ Down")
        self.btn_remove, self.btn_clear = QPushButton("Remove"), QPushButton("Clear all")
        for b in (self.btn_add, self.btn_up, self.btn_down, self.btn_remove):
            btns.addWidget(b)
        btns.addStretch(); btns.addWidget(self.btn_clear); sl.addLayout(btns)
        self.btn_add.clicked.connect(self.add_videos)
        self.btn_up.clicked.connect(lambda: self._move(-1)); self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_remove.clicked.connect(self.remove_selected); self.btn_clear.clicked.connect(self.clear_all)

        sel = QFrame(); sel.setObjectName("row")
        gl = QVBoxLayout(sel); gl.setContentsMargins(12, 10, 12, 10); gl.setSpacing(8)
        self.sel_title = QLabel("Selected clip"); self.sel_title.setObjectName("section"); gl.addWidget(self.sel_title)
        r = QHBoxLayout(); r.setSpacing(8)
        self.trim_in = StepSpin(0, 1, 0.1, 0, snap=False, width=76); self.trim_out = StepSpin(0, 1, 0.1, 1, snap=False, width=76)
        self.volume = StepSpin(0, 400, 5, 100, decimals=0, suffix=" %", snap=False, width=64)
        self.btn_reset_trim = QPushButton("Reset")
        for lab, w in (("In", self.trim_in), ("Out", self.trim_out), ("Volume", self.volume)):
            r.addWidget(QLabel(lab)); r.addWidget(w)
        r.addStretch(); r.addWidget(self.btn_reset_trim); gl.addLayout(r)
        self.sel_hint = QLabel("Trim in/out choose the part of the clip used (also for match cuts and jump cuts)."); self.sel_hint.setObjectName("hint")
        self.sel_hint.setWordWrap(True); gl.addWidget(self.sel_hint)
        sl.addWidget(sel)
        self.total_label = QLabel(""); self.total_label.setObjectName("hint"); sl.addWidget(self.total_label)
        self.trim_in.valueChanged.connect(self._clip_edited); self.trim_out.valueChanged.connect(self._clip_edited)
        self.volume.valueChanged.connect(self._clip_edited); self.btn_reset_trim.clicked.connect(self._reset_trim)
        body.addWidget(self._card("Sequence", seq, "drag to reorder"), 4)

        # ---- transitions
        self.tr_host = QWidget(); self.tr_layout = QVBoxLayout(self.tr_host)
        self.tr_layout.setContentsMargins(0, 0, 6, 0); self.tr_layout.setSpacing(10)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(self.tr_host)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body.addWidget(self._card("Transitions", scroll, "picture and sound, per pair of clips"), 5)

        # ---- output
        out = QWidget(); ol = QVBoxLayout(out); ol.setContentsMargins(0, 0, 0, 0); ol.setSpacing(8)
        r1 = QHBoxLayout(); lab = QLabel("Folder"); lab.setFixedWidth(64); r1.addWidget(lab)
        self.folder_edit = QLineEdit(); self.folder_edit.setPlaceholderText("Choose where to save the video")
        videos = os.path.expanduser("~/Videos")
        self.folder_edit.setText(videos if os.path.isdir(videos) else os.path.expanduser("~"))
        self.btn_browse = QPushButton("Browse…"); r1.addWidget(self.folder_edit, 1); r1.addWidget(self.btn_browse)
        r2 = QHBoxLayout(); lab2 = QLabel("Filename"); lab2.setFixedWidth(64); r2.addWidget(lab2)
        self.name_edit = QLineEdit("combined.mp4"); r2.addWidget(self.name_edit, 1)
        r3 = QHBoxLayout(); r3.setSpacing(8)
        self.chk_in, self.chk_out = QCheckBox("Fade in from black"), QCheckBox("Fade out to black")
        self.fade_in, self.fade_out = StepSpin(0.25, 5.0, 0.25, 1.0), StepSpin(0.25, 5.0, 0.25, 1.0)
        self.fade_in.setEnabled(False); self.fade_out.setEnabled(False)
        r3.addWidget(self.chk_in); r3.addWidget(self.fade_in); r3.addSpacing(10); r3.addWidget(self.chk_out); r3.addWidget(self.fade_out); r3.addStretch()
        ol.addLayout(r1); ol.addLayout(r2); ol.addLayout(r3)
        self.btn_browse.clicked.connect(self.browse_folder)
        for chk, sp in ((self.chk_in, self.fade_in), (self.chk_out, self.fade_out)):
            chk.toggled.connect(lambda on, sp=sp: (sp.setEnabled(on), self._seq_edited()))
            sp.valueChanged.connect(lambda *_: self._seq_edited())
        bottom = QHBoxLayout(); bottom.setSpacing(14)
        bottom.addWidget(self._card("Output", out), 4)
        run = QWidget(); rl = QVBoxLayout(run); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(8)
        self.status = QLabel(); self.status.setWordWrap(True)
        self.progress = QProgressBar(); self.progress.setRange(0, 1000); self.progress.setTextVisible(False)
        row = QHBoxLayout(); row.addStretch()
        self.btn_cancel = QPushButton("Cancel"); self.btn_create = QPushButton("Create"); self.btn_create.setObjectName("primary")
        row.addWidget(self.btn_cancel); row.addWidget(self.btn_create)
        rl.addWidget(self.status); rl.addWidget(self.progress); rl.addLayout(row)
        bottom.addWidget(self._card("Export", run), 5)
        outer.addLayout(bottom)
        self.btn_create.clicked.connect(self.start_export); self.btn_cancel.clicked.connect(self.cancel_job)
        self._set_status("ready", "Ready to export.")

    # ---------------------------------------------------------------- state helpers
    def _set_status(self, kind: str, text: str):
        self.status.setText(text); self.status.setStyleSheet(f"color: {STATUS_COLORS[kind]}; font-weight: 600;")

    @property
    def busy(self) -> bool:
        return self.thread is not None

    def _boundaries(self) -> list[BoundarySpec]:
        return [self.settings.setdefault((a.uid, b.uid), BoundarySpec()) for a, b in zip(self.clips, self.clips[1:])]

    def project(self) -> Project:
        return Project([c.spec for c in self.clips], self._boundaries(),
                       SeqOptions(self.fade_in.value() if self.chk_in.isChecked() else 0.0,
                                  self.fade_out.value() if self.chk_out.isChecked() else 0.0))

    def _item_text(self, n: int, c: Clip) -> str:
        i, s = c.info, c.spec
        trimmed = s.tin > 0.005 or abs(s.tout - i.duration) > 0.005
        dur = f"{format_duration(s.tout - s.tin)} of {format_duration(i.duration)}" if trimmed else format_duration(i.duration)
        extra = (f"  ·  ✂ {s.tin:.1f}–{s.tout:.1f}s" if trimmed else "") + (f"  ·  vol {s.volume * 100:.0f}%" if abs(s.volume - 1) > 0.005 else "")
        return (f"{n}.  {i.name}\n      {dur}  ·  {i.width}×{i.height}  ·  {i.fps:.3g} fps  ·  "
                f"{'audio' if i.has_audio else 'no audio'}{extra}")

    def _refresh(self, keep_uid: int | None = None, notify_reset: bool = False):
        """Rebuild the list and transition cards from self.clips."""
        self.list.blockSignals(True); self.list.clear()
        for n, c in enumerate(self.clips, 1):
            it = QListWidgetItem(self._item_text(n, c)); it.setData(Qt.UserRole, c.uid); it.setToolTip(c.info.path)
            self.list.addItem(it)
            if c.uid == keep_uid:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        self.empty_hint.setVisible(not self.clips)

        adjacent = {(a.uid, b.uid) for a, b in zip(self.clips, self.clips[1:])}
        fresh = [k for k in adjacent - self._adjacent if k not in self.settings]
        self._adjacent = adjacent

        while self.tr_layout.count():
            w = self.tr_layout.takeAt(0).widget()
            if w:
                w.hide(); w.setParent(None); w.deleteLater()
        self.cards = []
        if len(self.clips) < 2:
            hint = QLabel("Add at least two videos to configure transitions."); hint.setObjectName("hint"); hint.setWordWrap(True)
            self.tr_layout.addWidget(hint)
        for i, (a, b, spec) in enumerate(zip(self.clips, self.clips[1:], self._boundaries())):
            card = BoundaryCard(i, a.info.name, b.info.name, spec)
            card.changed.connect(self._replan); card.preview_requested.connect(self.start_preview)
            self.tr_layout.addWidget(card); self.cards.append(card)
        self.tr_layout.addStretch()
        self._selection_changed(); self._replan()
        if notify_reset and fresh and len(self.clips) >= 2:
            self._set_status("warn", f"{len(fresh)} transition{'s' if len(fresh) > 1 else ''} set to defaults because the "
                                     f"neighbouring clips changed. Settings are kept per pair of clips.")

    def _replan(self):
        """Re-validate everything from the plan: totals, per-boundary notes, status line, button states."""
        plan = self.project().plan() if len(self.clips) >= 2 else None
        if plan is not None:
            for i, card in enumerate(self.cards):
                card.set_notes(plan.notes_for(i))
            self.total_label.setText(f"{len(self.clips)} clips  ·  estimated output length {format_duration(plan.total)}"
                                     if plan.ok else f"{len(self.clips)} clips  ·  fix the highlighted settings")
            if not self.busy and plan.errors:
                self._set_status("bad", "⚠ " + plan.errors[0].text)
            elif not self.busy and self.status.text().startswith("⚠"):
                self._set_status("ready", "Ready to export.")
        else:
            self.total_label.setText(f"{len(self.clips)} clip" + ("" if len(self.clips) == 1 else "s"))
        self._update_buttons()

    def _update_buttons(self):
        busy, row, n = self.busy, self.list.currentRow(), len(self.clips)
        self.btn_add.setEnabled(not busy); self.btn_clear.setEnabled(not busy and n > 0)
        self.btn_remove.setEnabled(not busy and row >= 0)
        self.btn_up.setEnabled(not busy and row > 0); self.btn_down.setEnabled(not busy and 0 <= row < n - 1)
        self.list.setEnabled(not busy); self.tr_host.setEnabled(not busy)
        self.btn_create.setEnabled(not busy and n >= 2 and not missing_tools())
        self.btn_cancel.setVisible(busy); self.btn_cancel.setEnabled(busy)
        for w in (self.btn_browse, self.folder_edit, self.name_edit, self.chk_in, self.chk_out):
            w.setEnabled(not busy)

    # ---------------------------------------------------------------- selected clip (trim / volume)
    def _selected(self) -> Clip | None:
        r = self.list.currentRow()
        return self.clips[r] if 0 <= r < len(self.clips) else None

    def _selection_changed(self):
        c = self._selected()
        for w in (self.trim_in, self.trim_out, self.volume, self.btn_reset_trim):
            w.setEnabled(c is not None and not self.busy)
        if c is None:
            self.sel_title.setText("SELECTED CLIP — select a clip to trim it or change its volume"); self._update_buttons(); return
        d = c.info.duration
        self.sel_title.setText(f"SELECTED CLIP — {c.info.name}")
        self.trim_in.setRange(0, max(0, d - 0.25)); self.trim_out.setRange(0.25, d)
        self.trim_in.setValue(c.spec.tin); self.trim_out.setValue(c.spec.tout)
        self.volume.setValue(c.spec.volume * 100)
        self.volume.setEnabled(c.info.has_audio and not self.busy)
        self._update_buttons()

    def _clip_edited(self, *_):
        c = self._selected()
        if not c:
            return
        d = c.info.duration
        c.spec.trim_in = round(self.trim_in.value(), 3)
        out = round(self.trim_out.value(), 3)
        c.spec.trim_out = None if out >= d - 0.005 else out
        c.spec.volume = self.volume.value() / 100
        self.list.item(self.list.currentRow()).setText(self._item_text(self.list.currentRow() + 1, c))
        self._replan()

    def _reset_trim(self):
        c = self._selected()
        if c:
            c.spec.trim_in, c.spec.trim_out = 0.0, None
            self._selection_changed(); self._clip_edited()

    def _seq_edited(self):
        self._replan()

    # ---------------------------------------------------------------- sequence actions
    def add_videos(self):
        if missing_tools():
            QMessageBox.critical(self, "FFmpeg not found", "FFprobe is required to read videos. See the README."); return
        paths, _ = QFileDialog.getOpenFileNames(self, "Add videos", os.path.expanduser("~"), VIDEO_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths: list[str]):
        if not paths:
            return
        self._set_status("work", "Validating files…"); self.repaint()
        errors, last = [], None
        for p in paths:
            try:
                info = probe(p)
            except VideoError as e:
                errors.append(f"• {os.path.basename(p)}: {e}"); continue
            c = Clip(next(self._uid), ClipSpec(info)); self.clips.append(c); last = c.uid
        self._refresh(keep_uid=last)
        if errors:
            self._set_status("warn", f"{len(errors)} file(s) could not be added.")
            QMessageBox.warning(self, "Some files were skipped", "These files could not be added:\n\n" + "\n".join(errors))
        elif not self.status.text().startswith("⚠"):
            self._set_status("ready", "Ready to export." if len(self.clips) >= 2 else "Add one more video to continue.")

    def _order_changed(self):
        by_uid = {c.uid: c for c in self.clips}
        uids = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        sel = self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None
        self.clips = [by_uid[u] for u in uids]
        self._refresh(keep_uid=sel, notify_reset=True)

    def _move(self, d: int):
        r = self.list.currentRow(); t = r + d
        if r < 0 or not (0 <= t < len(self.clips)):
            return
        uid = self.clips[r].uid
        self.clips[r], self.clips[t] = self.clips[t], self.clips[r]
        self._refresh(keep_uid=uid, notify_reset=True)

    def remove_selected(self):
        r = self.list.currentRow()
        if r < 0:
            return
        del self.clips[r]
        self._refresh(keep_uid=self.clips[min(r, len(self.clips) - 1)].uid if self.clips else None, notify_reset=True)

    def clear_all(self):
        self.clips.clear(); self.settings.clear(); self._adjacent = set(); self._refresh()
        self._set_status("ready", "Ready to export."); self.progress.setValue(0)

    def browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose output folder", self.folder_edit.text() or os.path.expanduser("~"))
        if d:
            self.folder_edit.setText(d)

    # ---------------------------------------------------------------- jobs
    def _fail_validation(self, msg: str):
        self._set_status("bad", "Export failed.")
        QMessageBox.warning(self, "Cannot create video", msg)

    def _refresh_infos(self) -> bool:
        """Make sure every input is still readable (it may have been moved or deleted since it was added)."""
        for c in self.clips:
            try:
                fresh = probe(c.info.path)
            except VideoError as e:
                self._fail_validation(f"“{c.info.name}” can no longer be used: {e}\nRemove it from the sequence and try again.")
                return False
            c.spec.info = fresh
        return True

    def _check_plan(self):
        """Return the project if its plan is valid and the user accepts any warnings, else None."""
        project = self.project(); plan = project.plan()
        if not plan.ok:
            self._fail_validation("\n\n".join(n.text for n in plan.errors)); return None
        warns = plan.warnings
        if warns:
            ans = QMessageBox.question(self, "Check before continuing",
                                       "\n\n".join("⚠ " + n.text for n in warns) + "\n\nContinue anyway?",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if ans != QMessageBox.Yes:
                self._set_status("ready", "Ready to export."); return None
        return project

    def _resolve_output(self) -> str | None:
        folder, name = self.folder_edit.text().strip(), self.name_edit.text().strip()
        if not folder or not os.path.isdir(folder):
            self._fail_validation("The output folder does not exist. Choose a valid folder."); return None
        if not os.access(folder, os.W_OK):
            self._fail_validation("The output folder is not writable. Choose a different folder."); return None
        if not name or any(ch in name for ch in '<>:"/\\|?*') or name in (".", ".."):
            self._fail_validation("Enter a valid filename (it cannot contain  < > : \" / \\ | ? * )."); return None
        if not name.lower().endswith(".mp4"):
            name += ".mp4"
        path = os.path.join(folder, name)
        if os.path.exists(path):
            ans = QMessageBox.question(self, "File already exists", f"“{name}” already exists in this folder.\n\nReplace it?",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                self._set_status("ready", "Ready to export."); return None
        if any(os.path.abspath(path) == os.path.abspath(c.info.path) for c in self.clips):
            self._fail_validation("The output file cannot be one of the input videos. Choose a different filename."); return None
        return path

    def _launch(self, project: Project, path: str, kind: str, preview_boundary: int | None = None):
        self.progress.setValue(0)
        self.worker = JobWorker(project, path, preview_boundary); self._job_kind = kind
        self.thread = QThread(self); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished.connect(self._on_done); self.worker.failed.connect(self._on_failed)
        self.worker.cancelled.connect(self._on_cancelled)
        self._set_status("work", "Rendering preview…" if kind == "preview" else "Processing…")
        self.thread.start(); self._update_buttons()

    def start_export(self):
        if self.busy:
            return
        self._set_status("work", "Validating files…"); self.repaint()
        if not self._refresh_infos():
            return
        project = self._check_plan()
        if not project:
            return
        path = self._resolve_output()
        if not path:
            return
        self._launch(project, path, "export")

    def start_preview(self, boundary: int):
        if self.busy:
            return
        if not self._refresh_infos():
            return
        project = self._check_plan()
        if not project:
            return
        if self._tmpdir is None:
            self._tmpdir = tempfile.mkdtemp(prefix="transition_preview_")
        path = os.path.join(self._tmpdir, f"preview_{boundary + 1}.mp4")
        self._launch(project, path, "preview", boundary)

    def cancel_job(self):
        if self.worker:
            self._set_status("warn", "Cancelling…"); self.btn_cancel.setEnabled(False)
            self.worker.cancel_event.set()

    def _on_progress(self, frac: float):
        if self._job_start == 0.0:
            self._job_start = time.monotonic()
            self._last_progress_time = self._job_start
            self._elapsed_timer.start()
        if abs(frac - self._last_progress_frac) > 1e-4:
            self._last_progress_frac = frac
            self._last_progress_time = time.monotonic()
        self.progress.setValue(int(frac * 1000))
        self._update_elapsed_status()

    def _update_elapsed_status(self):
        if not self.busy:
            return
        now = time.monotonic()
        elapsed = int(now - self._job_start) if self._job_start else 0
        m, s = divmod(elapsed, 60)
        prefix = "Rendering preview" if self._job_kind == "preview" else "Processing"
        msg = f"{prefix}…  {self._last_progress_frac * 100:.0f}%  ·  elapsed {m}:{s:02d}"
        if self._last_progress_time and (now - self._last_progress_time) >= 15.0:
            msg += "  ·  still working (complex effects can take a moment)"
        self._set_status("work", msg)

    def _teardown(self):
        self._elapsed_timer.stop()
        self._job_start = 0.0
        self._last_progress_time = 0.0
        self._last_progress_frac = 0.0
        if self.thread:
            self.thread.quit(); self.thread.wait(5000)
        self.thread = None; self.worker = None
        self._selection_changed(); self._update_buttons()

    def _on_done(self, path: str):
        kind = self._job_kind
        self._teardown(); self.progress.setValue(1000)
        if kind == "preview":
            self._set_status("ok", "Preview ready — opening in your video player.")
            QDesktopServices.openUrl(QUrl.fromLocalFile(path)); return
        self._set_status("ok", f"Export completed.\n{path}")
        box = QMessageBox(self); box.setWindowTitle("Export completed"); box.setIcon(QMessageBox.Information)
        box.setText("Your video was created successfully."); box.setInformativeText(path)
        open_btn = box.addButton("Show in folder", QMessageBox.ActionRole); box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    def _on_failed(self, msg: str):
        kind = self._job_kind
        self._teardown(); self.progress.setValue(0)
        self._set_status("bad", "Preview failed." if kind == "preview" else "Export failed.")
        QMessageBox.critical(self, "Preview failed" if kind == "preview" else "Export failed", msg)

    def _on_cancelled(self):
        kind = self._job_kind
        self._teardown(); self.progress.setValue(0)
        self._set_status("warn", "Preview cancelled." if kind == "preview" else "Export cancelled.")

    def dragEnterEvent(self, e):
        if not self.busy and e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.busy:
            return
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add_paths(paths)

    def closeEvent(self, e):
        if self.busy:
            if QMessageBox.question(self, "Job in progress", "A render is running. Cancel it and quit?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                e.ignore(); return
            self.worker.cancel_event.set(); self.thread.quit(); self.thread.wait(8000)
        self.prefs.save_geometry(self)
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)       # preview files are temporary
        e.accept()
