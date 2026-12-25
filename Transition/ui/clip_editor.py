"""Modal Clip Editor dialog (V4): play, split, cut out selection, discard/restore, save parts, add to project."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMenu,
    QMessageBox, QProgressBar, QPushButton, QSlider, QVBoxLayout,
)

from core import clip_cut
from core.cutlist import CutList, Part
from core.ffjob import JobCancelled, JobError
from core.video_info import VideoInfo
from .player_widget import PlayerWidget
from .timeline_widget import TimelineWidget


class _SavePartsWorker(QObject):
    progress = Signal(float)
    finished = Signal(list)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, info: VideoInfo, parts: list[tuple[int, Part]], out_dir: str, fast: bool):
        super().__init__()
        self.info = info
        self.parts = parts
        self.out_dir = out_dir
        self.fast = fast
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            res = clip_cut.save_parts(self.info, self.parts, self.out_dir, self.fast,
                                      self.progress.emit, self.cancel_event)
            self.finished.emit(res)
        except JobCancelled:
            self.cancelled.emit()
        except JobError as e:
            self.failed.emit(str(e))
        except Exception as e:
            self.failed.emit(str(e))


class ClipEditor(QDialog):
    add_parts_requested = Signal(list, bool)   # list[tuple[float, float]], replace_original

    def __init__(self, info: VideoInfo, initial_in: float = 0.0, initial_out: float | None = None,
                 from_sequence: bool = False, parent=None):
        super().__init__(parent)
        self.info = info
        self.from_sequence = from_sequence
        self.setWindowTitle(f"Clip Editor — {info.name}")
        self.resize(1000, 700)
        self.cutlist = CutList(info.duration, info.fps)
        self._dirty = False
        self._thread: QThread | None = None
        self._worker: _SavePartsWorker | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        self.player = PlayerWidget(self)
        lay.addWidget(self.player, 1)

        # Transport bar
        tr = QHBoxLayout()
        self.btn_prev = QPushButton("⏮")
        self.btn_step_b = QPushButton("◀◀")
        self.btn_play = QPushButton("▶")
        self.btn_step_f = QPushButton("▶▶")
        self.btn_next = QPushButton("⏭")
        self.time_lbl = QLabel("00:00.000  f0")
        self.vol_slider = QSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(100)
        self.vol_slider.setMaximumWidth(90)
        self.rate_box = QComboBox()
        for r in ("0.5×", "1×", "2×"):
            self.rate_box.addItem(r)
        self.rate_box.setCurrentText("1×")
        self.skip_discarded = QCheckBox("Skip discarded")
        self.skip_discarded.setChecked(True)
        for w in (self.btn_prev, self.btn_step_b, self.btn_play, self.btn_step_f, self.btn_next,
                  self.time_lbl, self.vol_slider, self.rate_box, self.skip_discarded):
            tr.addWidget(w)
        tr.addStretch()
        lay.addLayout(tr)

        self.timeline = TimelineWidget(self.cutlist, self)
        lay.addWidget(self.timeline)

        self.status_lbl = QLabel("")
        lay.addWidget(self.status_lbl)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        # Action bar
        act = QHBoxLayout()
        self.btn_split = QPushButton("Split (S)")
        self.btn_cutout = QPushButton("Cut out selection (X)")
        self.btn_discard = QPushButton("Discard (Del)")
        self.btn_restore = QPushButton("Restore (R)")
        self.btn_join = QPushButton("Join with next (J)")
        self.btn_undo = QPushButton("Undo")
        self.btn_redo = QPushButton("Redo")
        self.btn_save = QPushButton("Save parts…")
        self.btn_add = QPushButton("Add to project")
        self.btn_add.setObjectName("primary")
        for w in (self.btn_split, self.btn_cutout, self.btn_discard, self.btn_restore, self.btn_join,
                  self.btn_undo, self.btn_redo):
            act.addWidget(w)
        act.addStretch()
        act.addWidget(self.btn_save)
        act.addWidget(self.btn_add)
        lay.addLayout(act)

        # Wire signals
        self.player.position_changed.connect(self._on_pos)
        self.player.playback_state_changed.connect(lambda p: self.btn_play.setText("⏸" if p else "▶"))
        self.timeline.seek_requested.connect(self.player.seek_s)
        self.timeline.context_menu_requested.connect(self._show_context_menu)
        self.btn_play.clicked.connect(self.player.toggle_play)
        self.btn_step_b.clicked.connect(lambda: self.player.step(-1))
        self.btn_step_f.clicked.connect(lambda: self.player.step(1))
        self.btn_prev.clicked.connect(lambda: self._jump_boundary(-1))
        self.btn_next.clicked.connect(lambda: self._jump_boundary(1))
        self.vol_slider.valueChanged.connect(lambda v: self.player.set_volume(v / 100.0))
        self.rate_box.currentTextChanged.connect(lambda t: self.player.set_rate(float(t.rstrip("×"))))

        self.btn_split.clicked.connect(self._do_split)
        self.btn_cutout.clicked.connect(self._do_cutout)
        self.btn_discard.clicked.connect(lambda: self._set_kept(False))
        self.btn_restore.clicked.connect(lambda: self._set_kept(True))
        self.btn_join.clicked.connect(self._do_join)
        self.btn_undo.clicked.connect(self._do_undo)
        self.btn_redo.clicked.connect(self._do_redo)
        self.btn_save.clicked.connect(self._do_save_parts)
        self.btn_add.clicked.connect(self._do_add_to_project)

        for key, fn in (
            (Qt.Key_Space, self.player.toggle_play),
            (Qt.Key_S, self._do_split),
            (Qt.Key_X, self._do_cutout),
            (Qt.Key_Delete, lambda: self._set_kept(False)),
            (Qt.Key_R, lambda: self._set_kept(True)),
            (Qt.Key_J, self._do_join),
            (Qt.Key_Left, lambda: self.player.step(-1)),
            (Qt.Key_Right, lambda: self.player.step(1)),
            (QKeySequence.Undo, self._do_undo),
            (QKeySequence.Redo, self._do_redo),
            (QKeySequence.Save, self._do_save_parts),
        ):
            QShortcut(QKeySequence(key), self).activated.connect(fn)

        self.player.load(info.path, info.fps, info.duration)
        if initial_in > 0:
            self.player.seek_s(initial_in)

    def _on_pos(self, s: float) -> None:
        if self.skip_discarded.isChecked() and self.player.is_playing():
            part = self.cutlist.part_at(s)
            if part and not part.kept:
                nxt = next((p for p in self.cutlist.parts if p.start >= part.end - 1e-6 and p.kept), None)
                if nxt:
                    self.player.seek_s(nxt.start)
                    return
                self.player.pause()
        self.timeline.set_playhead(s)
        f = int(round(s * self.info.fps))
        m, sec = divmod(s, 60)
        self.time_lbl.setText(f"{int(m):02d}:{sec:06.3f}  f{f}")

    def _jump_boundary(self, direction: int) -> None:
        cur = self.player.position_s()
        edges = sorted({0.0, self.info.duration} | {p.start for p in self.cutlist.parts} | {p.end for p in self.cutlist.parts})
        if direction < 0:
            prev = [e for e in edges if e < cur - 0.05]
            if prev:
                self.player.seek_s(prev[-1])
        else:
            nxt = [e for e in edges if e > cur + 0.05]
            if nxt:
                self.player.seek_s(nxt[0])

    def _selected_part(self) -> Part | None:
        if self.timeline.selected_part_id is not None:
            p = next((x for x in self.cutlist.parts if x.id == self.timeline.selected_part_id), None)
            if p:
                return p
        return self.cutlist.part_at(self.player.position_s())

    def _do_split(self) -> None:
        if self.cutlist.split(self.player.position_s()):
            self._dirty = True
            self.timeline.update()
            self.status_lbl.setText("Split added.")
        else:
            self.status_lbl.setText("Cannot split here (too close to start, end, or another split).")

    def _do_cutout(self) -> None:
        if not self.timeline.sel_range:
            self.status_lbl.setText("Shift+drag on the timeline to select a range first.")
            return
        a, b = self.timeline.sel_range
        if self.cutlist.cut_out(a, b):
            self._dirty = True
            self.timeline.sel_range = None
            self.timeline.update()
            self.status_lbl.setText("Selection isolated as its own part.")
        else:
            self.status_lbl.setText("Selection must lie inside one part and be at least 2 frames.")

    def _set_kept(self, kept: bool) -> None:
        part = self._selected_part()
        if part and self.cutlist.set_kept(part.id, kept):
            self._dirty = True
            self.timeline.update()

    def _do_join(self) -> None:
        part = self._selected_part()
        if part and self.cutlist.join_next(part.id):
            self._dirty = True
            self.timeline.update()
        else:
            self.status_lbl.setText("Select a part that has a following part to join with.")

    def _do_undo(self) -> None:
        if self.cutlist.undo():
            self.timeline.update()

    def _do_redo(self) -> None:
        if self.cutlist.redo():
            self.timeline.update()

    def _show_context_menu(self, part_id: int, global_pos) -> None:
        menu = QMenu(self)
        menu.addAction("Split here", self._do_split)
        menu.addAction("Cut out selection", self._do_cutout)
        part = next((x for x in self.cutlist.parts if x.id == part_id), None)
        if part:
            menu.addAction("Discard" if part.kept else "Restore", lambda: self._set_kept(not part.kept))
        menu.addAction("Join with next", self._do_join)
        menu.exec(global_pos)

    def _do_save_parts(self) -> None:
        kept = [(i, p) for i, p in enumerate(self.cutlist.parts, 1) if p.kept]
        if not kept:
            QMessageBox.warning(self, "No parts", "All parts are discarded. Restore at least one part to save.")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Choose folder for saved parts", os.path.dirname(self.info.path))
        if not out_dir:
            return
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.btn_save.setEnabled(False)
        self._thread = QThread(self)
        self._worker = _SavePartsWorker(self.info, kept, out_dir, fast=False)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(lambda f: self.progress.setValue(int(f * 1000)))
        self._worker.finished.connect(self._on_save_done)
        self._worker.failed.connect(self._on_save_failed)
        self._thread.start()

    def _on_save_done(self, paths: list[str]) -> None:
        if self._thread:
            self._thread.quit()
            self._thread.wait(5000)
        self._thread = None
        self._worker = None
        self.btn_save.setEnabled(True)
        self._dirty = False
        QMessageBox.information(self, "Parts saved", "Saved:\n" + "\n".join(paths))

    def _on_save_failed(self, msg: str) -> None:
        if self._thread:
            self._thread.quit()
            self._thread.wait(5000)
        self._thread = None
        self._worker = None
        self.btn_save.setEnabled(True)
        QMessageBox.critical(self, "Save failed", msg)

    def _do_add_to_project(self) -> None:
        kept = [(p.start, p.end) for p in self.cutlist.parts if p.kept]
        if not kept:
            QMessageBox.warning(self, "No parts", "Restore at least one part to add to the project.")
            return
        replace = False
        if self.from_sequence:
            ans = QMessageBox.question(self, "Add to project",
                                       "Replace the original clip with these parts?",
                                       QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
            if ans == QMessageBox.Cancel:
                return
            replace = ans == QMessageBox.Yes
        self._dirty = False
        self.add_parts_requested.emit(kept, replace)
        self.accept()

    def closeEvent(self, e) -> None:
        if self._dirty:
            ans = QMessageBox.question(self, "Unsaved cuts",
                                       "You have unsaved cuts. Close without saving?",
                                       QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                e.ignore()
                return
        self.player.pause()
        e.accept()
