"""One card per boundary between two adjacent clips: visual effect, sound mode, notes, preview."""
from __future__ import annotations

import html

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from core import effects as fx
from core.timeline import (AUDIO_MODE_HELP, AudioMode, BoundarySpec, FADE_MAX, FADE_MIN, FADE_STEP, Note,
                           OFFSET_MAX, OFFSET_MIN, OFFSET_STEP)
from .widgets import StepSpin

NOTE_STYLE = {"error": ("#ff6b6b", "✖"), "warn": ("#ffb454", "⚠"), "info": ("#8b92a1", "ⓘ")}
MODE_ROLE = {AudioMode.J_CUT: "Lead", AudioMode.L_CUT: "Tail", AudioMode.BRIDGE: "Bridge"}


class BoundaryCard(QFrame):
    changed = Signal()
    preview_requested = Signal(int)
    copy_picture_requested = Signal(int)
    copy_sound_requested = Signal(int)

    def __init__(self, index: int, left: str, right: str, spec: BoundarySpec):
        super().__init__()
        self.setObjectName("row")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)   # keep natural height; the panel scrolls instead
        self.index, self.spec = index, spec
        root = QVBoxLayout(self); root.setContentsMargins(12, 10, 12, 10); root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel(); title.setTextFormat(Qt.PlainText)
        fm = QFontMetrics(title.font())
        title.setText(f"{index + 1}   {fm.elidedText(left, Qt.ElideMiddle, 150)}  →  {fm.elidedText(right, Qt.ElideMiddle, 150)}")
        title.setToolTip(f"{left}  →  {right}")
        self.preview_btn = QPushButton("▶ Preview"); self.preview_btn.setToolTip(
            "Render a short low-resolution sample of this transition and open it in your video player.")
        self.preview_btn.clicked.connect(lambda: self.preview_requested.emit(self.index))
        self.copy_pic_btn = QPushButton("Copy picture to all")
        self.copy_pic_btn.setToolTip("Apply this boundary's picture transition and duration to all other boundaries.")
        self.copy_pic_btn.clicked.connect(lambda: self.copy_picture_requested.emit(self.index))
        self.copy_snd_btn = QPushButton("Copy sound to all")
        self.copy_snd_btn.setToolTip("Apply this boundary's sound mode, lead/tail, and fade to all other boundaries.")
        self.copy_snd_btn.clicked.connect(lambda: self.copy_sound_requested.emit(self.index))
        head.addWidget(title, 1); head.addWidget(self.copy_pic_btn); head.addWidget(self.copy_snd_btn); head.addWidget(self.preview_btn)
        root.addLayout(head)

        # ---- picture
        pic = QLabel("PICTURE"); pic.setObjectName("section")
        root.addWidget(pic)
        self.category = QComboBox(); self.effect = QComboBox()
        row = QHBoxLayout(); row.setSpacing(8); row.addWidget(self.category, 2); row.addWidget(self.effect, 3)
        root.addLayout(row)
        self.params_host = QWidget(); self.params_lay = QHBoxLayout(self.params_host)
        self.params_lay.setContentsMargins(0, 0, 0, 0); self.params_lay.setSpacing(8)
        root.addWidget(self.params_host)
        self.dur_row = QWidget(); dl = QHBoxLayout(self.dur_row); dl.setContentsMargins(0, 0, 0, 0)
        self.dur_label = QLabel("Duration")
        self.duration = StepSpin(fx.MIN_DURATION, fx.MAX_DURATION, fx.STEP, spec.duration)
        self.duration.setToolTip("Length of the visual transition (0.25 – 5 s, in 0.25 s steps).")
        dl.addWidget(self.dur_label); dl.addStretch(); dl.addWidget(self.duration)
        root.addWidget(self.dur_row)

        # ---- sound
        snd = QLabel("SOUND"); snd.setObjectName("section")
        root.addWidget(snd)
        self.mode = QComboBox()
        for m in AudioMode:
            self.mode.addItem(m.value, m); self.mode.setItemData(self.mode.count() - 1, AUDIO_MODE_HELP[m], Qt.ToolTipRole)
        self.mode_help = QLabel(); self.mode_help.setObjectName("hint"); self.mode_help.setWordWrap(True)
        root.addWidget(self.mode); root.addWidget(self.mode_help)
        g = QGridLayout(); g.setHorizontalSpacing(8); g.setVerticalSpacing(6)
        self.off_label, self.fade_label = QLabel("Lead / tail"), QLabel("Fade")
        self.offset = StepSpin(OFFSET_MIN, OFFSET_MAX, OFFSET_STEP, spec.audio_offset)
        self.offset.setToolTip("How far the sound is shifted from the picture (0.25 – 5 s). Independent of the visual duration.")
        self.fade = StepSpin(FADE_MIN, FADE_MAX, FADE_STEP, spec.audio_fade)
        self.fade.setToolTip("Short fade/crossfade at the audio handover to avoid clicks and harsh edges (0 – 2 s).")
        g.addWidget(self.off_label, 0, 0); g.addWidget(self.offset, 0, 1, Qt.AlignRight)
        g.addWidget(self.fade_label, 1, 0); g.addWidget(self.fade, 1, 1, Qt.AlignRight)
        g.setColumnStretch(0, 1)
        root.addLayout(g)

        self.notes = QLabel(); self.notes.setWordWrap(True); self.notes.setTextFormat(Qt.RichText)
        self.notes.setStyleSheet("background: transparent;")
        root.addWidget(self.notes)

        # ---- wiring (populate first, connect after, so initial fill emits nothing)
        for cat in fx.by_category():
            self.category.addItem(cat)
        self._fill_effects(fx.get(spec.effect_id).category, spec.effect_id)
        self.category.setCurrentText(fx.get(spec.effect_id).category)
        self.mode.setCurrentIndex(list(AudioMode).index(AudioMode(spec.audio_mode)))
        self._build_params()
        self._sync()
        self.category.currentTextChanged.connect(self._category_changed)
        self.effect.currentIndexChanged.connect(self._effect_changed)
        self.duration.valueChanged.connect(self._duration_changed)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.offset.valueChanged.connect(self._offset_changed)
        self.fade.valueChanged.connect(self._fade_changed)

    # ------------------------------------------------------------------ sizing
    def _fit(self):
        """Hold the true height-for-width as the minimum height. (QScrollArea underestimates cards that contain
        word-wrapped labels, which squeezed the rows; this makes the panel scroll instead.)"""
        h = self.layout().totalHeightForWidth(max(self.width(), 200))
        if h > 0 and h != self.minimumHeight():
            self.setMinimumHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._fit)

    # ------------------------------------------------------------------ picture
    def _fill_effects(self, category: str, select: str | None = None):
        self.effect.blockSignals(True); self.effect.clear()
        for e in fx.by_category()[category]:
            self.effect.addItem(e.label + ("  (manual)" if e.status == fx.MANUAL else ""), e.id)
            self.effect.setItemData(self.effect.count() - 1, e.description, Qt.ToolTipRole)
        if select:
            self.effect.setCurrentIndex(max(0, self.effect.findData(select)))
        self.effect.blockSignals(False)

    def _category_changed(self, category: str):
        self._fill_effects(category)
        self._effect_changed()

    def _effect_changed(self, *_):
        eid = self.effect.currentData()
        if eid is None:
            return
        self.spec.effect_id = eid
        self.spec.params = fx.default_params(eid)
        self._build_params(); self._sync(); self.changed.emit()

    def _build_params(self):
        while self.params_lay.count():
            w = self.params_lay.takeAt(0).widget()
            if w:
                w.hide(); w.setParent(None); w.deleteLater()
        eff = self.spec.effect()
        values = self.spec.all_params()
        for p in eff.params:
            box = QWidget(); bl = QHBoxLayout(box); bl.setContentsMargins(0, 0, 0, 0); bl.setSpacing(6)
            bl.addWidget(QLabel(p.label))
            if p.kind == "choice":
                w = QComboBox()
                for label, val in p.choices:
                    w.addItem(label, val)
                w.setCurrentIndex(max(0, w.findData(values[p.key])))
                w.currentIndexChanged.connect(lambda _=0, k=p.key, w=w: self._param(k, w.currentData()))
            elif p.kind == "float":
                w = StepSpin(p.minimum, p.maximum, p.step, float(values[p.key]), suffix=p.suffix, snap=False, width=76)
                w.valueChanged.connect(lambda v, k=p.key: self._param(k, v))
            else:  # colour
                w = QPushButton(values[p.key].upper()); self._paint(w, values[p.key])
                w.clicked.connect(lambda _=False, k=p.key, w=w: self._pick(k, w))
            bl.addWidget(w, 1)
            self.params_lay.addWidget(box, 1)
        self.params_host.setVisible(bool(eff.params))
        QTimer.singleShot(0, self._fit)

    def _param(self, key, value):
        self.spec.params[key] = value
        self.changed.emit()

    def _paint(self, btn: QPushButton, hexcolor: str):
        c = QColor(hexcolor)
        fg = "#000" if c.lightness() > 140 else "#fff"
        btn.setText(hexcolor.upper())
        btn.setStyleSheet(f"background: {hexcolor}; color: {fg}; font-weight: 700; border: 1px solid #555;")

    def _pick(self, key, btn):
        c = QColorDialog.getColor(QColor(self.spec.all_params()[key]), self, "Choose colour")
        if c.isValid():
            self._paint(btn, c.name()); self._param(key, c.name())

    def _duration_changed(self, v):
        self.spec.duration = v; self.changed.emit()

    # ------------------------------------------------------------------ sound
    def _mode_changed(self, *_):
        self.spec.audio_mode = self.mode.currentData(); self._sync(); self.changed.emit()

    def _offset_changed(self, v):
        self.spec.audio_offset = v; self.changed.emit()

    def _fade_changed(self, v):
        self.spec.audio_fade = v; self.changed.emit()

    def _sync(self):
        eff = self.spec.effect()
        self.dur_row.setVisible(eff.uses_duration)
        self.dur_label.setText("Duration" if eff.overlaps else "Effect length")
        mode = AudioMode(self.spec.audio_mode)
        on = mode != AudioMode.SYNC
        self.offset.setEnabled(on); self.fade.setEnabled(on)
        self.off_label.setText({AudioMode.J_CUT: "Lead  (sound starts earlier)", AudioMode.L_CUT: "Tail  (sound continues)",
                                AudioMode.BRIDGE: "Bridge  (sound carries over)",
                                AudioMode.ASYNC: "Offset  (sound starts this far in)"}.get(mode, "Lead / tail"))
        self.mode_help.setText(AUDIO_MODE_HELP[mode] + ("" if on else "  Lead/tail and fade apply to the other modes."))
        QTimer.singleShot(0, self._fit)

    # ------------------------------------------------------------------ feedback
    def set_notes(self, notes: list[Note]):
        lines = []
        for n in sorted(notes, key=lambda n: {"error": 0, "warn": 1, "info": 2}[n.level]):
            color, icon = NOTE_STYLE[n.level]
            lines.append(f'<span style="color:{color}">{icon} {html.escape(n.text)}</span>')
        self.notes.setText("<br>".join(lines)); self.notes.setVisible(bool(lines))
        QTimer.singleShot(0, self._fit)
        err = any(n.level == "error" for n in notes)
        self.setStyleSheet("QFrame#row { border: 1px solid #a33; }" if err else "")
