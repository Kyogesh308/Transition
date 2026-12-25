"""In-app video player widget (V4) using QtMultimedia's bundled FFmpeg backend."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, QUrl, Qt, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QVBoxLayout, QWidget


class PlayerWidget(QWidget):
    position_changed = Signal(float)
    loaded = Signal(float, float)      # duration_s, fps
    error = Signal(str)
    playback_state_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fps = 30.0
        self._duration = 0.0
        self._seek_target_ms: int | None = None
        self._seek_set_at = 0.0

        self._video = QVideoWidget(self)
        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setVideoOutput(self._video)
        self._player.setAudioOutput(self._audio)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._video)

        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll_position)

        self._player.positionChanged.connect(self._on_pos_changed)
        self._player.durationChanged.connect(self._on_dur_changed)
        self._player.playbackStateChanged.connect(self._on_state_changed)
        self._player.errorOccurred.connect(self._on_error)

    def load(self, path: str, fps: float = 30.0, duration: float = 0.0) -> None:
        self._fps = fps if fps > 0 else 30.0
        self._duration = max(0.0, duration)
        self._player.setSource(QUrl.fromLocalFile(path))

    def play(self) -> None:
        self._player.play()

    def pause(self) -> None:
        self._player.pause()

    def is_playing(self) -> bool:
        return self._player.playbackState() == QMediaPlayer.PlayingState

    def toggle_play(self) -> None:
        if self.is_playing():
            self.pause()
        else:
            self.play()

    def seek_s(self, seconds: float) -> None:
        ms = max(0, int(round(seconds * 1000)))
        self._seek_target_ms = ms
        self._seek_set_at = time.monotonic()
        self._player.setPosition(ms)
        self.position_changed.emit(ms / 1000.0)

    def seek_frame(self, frame: int) -> None:
        ms = max(0, int(round(frame * 1000.0 / self._fps)))
        self._seek_target_ms = ms
        self._seek_set_at = time.monotonic()
        self._player.setPosition(ms)
        self.position_changed.emit(ms / 1000.0)

    def step(self, delta_frames: int) -> None:
        self.pause()
        cur_frame = int(round(self.position_s() * self._fps))
        self.seek_frame(max(0, cur_frame + delta_frames))

    def set_rate(self, rate: float) -> None:
        self._player.setPlaybackRate(rate)

    def set_volume(self, vol: float) -> None:
        self._audio.setVolume(max(0.0, min(1.0, vol)))

    def set_muted(self, muted: bool) -> None:
        self._audio.setMuted(muted)

    def position_s(self) -> float:
        return self._player.position() / 1000.0

    def _poll_position(self) -> None:
        self.position_changed.emit(self.position_s())

    def _on_pos_changed(self, ms: int) -> None:
        if self._seek_target_ms is not None:
            if abs(ms - self._seek_target_ms) > (1000.0 / self._fps) and (time.monotonic() - self._seek_set_at) < 0.3:
                return
            self._seek_target_ms = None
        self.position_changed.emit(ms / 1000.0)

    def _on_dur_changed(self, ms: int) -> None:
        if ms > 0:
            self._duration = ms / 1000.0
        self.loaded.emit(self._duration, self._fps)

    def _on_state_changed(self, state) -> None:
        playing = state == QMediaPlayer.PlayingState
        if playing:
            self._timer.start()
        else:
            self._timer.stop()
        self.playback_state_changed.emit(playing)

    def _on_error(self, err, msg: str) -> None:
        self.error.emit(msg or "This video cannot be played in the editor.")
