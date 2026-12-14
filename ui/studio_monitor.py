"""Studio monitor for the selected motion, a local still and the rendered clip."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
    QStackedWidget, QVBoxLayout, QWidget,
)

from camera_studio import directions
from ui.motion_browser import motion_frame
from ui.theme import DARK_PALETTE, Palette


class _ImageSignals(QObject):
    ready = Signal(int, QImage)


class _ReadImage(QRunnable):
    """Decode the still off the UI thread and account for EXIF rotation."""

    def __init__(self, path, generation):
        super().__init__()
        self.path, self.generation = path, generation
        self.signals = _ImageSignals()

    def run(self):
        reader = QImageReader(str(self.path))
        reader.setAutoTransform(True)
        size = reader.size()
        if max(size.width(), size.height()) > 1600:
            reader.setScaledSize(size.scaled(1600, 1600, Qt.KeepAspectRatio))
        self.signals.ready.emit(self.generation, reader.read())


class _Screen(QLabel):
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.original = QPixmap()
        self.setStyleSheet("background: #05070b; color: #e6e8ef; border-radius: 7px;")

    def display(self, source, fallback=""):
        self.original = source
        if source.isNull():
            self.setText(fallback)
        else:
            self.setPixmap(source.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.original.isNull():
            self.display(self.original)


class StudioMonitor(QWidget):
    frame_requested = Signal()
    path_dropped = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._generation = 0
        self._move = "Dolly In"
        self._frame = 0
        self._timer = QTimer(self)
        self._timer.setInterval(165)
        self._timer.timeout.connect(self._advance)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.group = QButtonGroup(self)
        for index, text in enumerate(("Motion", "First frame", "Result")):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self.group.addButton(button, index)
            tabs.addWidget(button)
        self.group.button(2).setEnabled(False)
        layout.addLayout(tabs)
        self.stack = QStackedWidget()
        self.sample = _Screen()
        self.still = _Screen()
        self.video = QVideoWidget()
        self.video.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        for screen in (self.sample, self.still, self.video):
            self.stack.addWidget(screen)
        layout.addWidget(self.stack, 1)
        self.pick = QPushButton(self.still)
        self.pick.setAccessibleName("Choose first frame")
        self.pick.setCursor(Qt.PointingHandCursor)
        self.pick.clicked.connect(self.frame_requested.emit)
        self.pick.setStyleSheet("QPushButton {background:transparent; border:0}"
                               "QPushButton:hover {border:1px solid #818cf8}")
        self.pick.setToolTip("Click to choose an image or drop a local image here")
        self.caption = QLabel()
        self.caption.setObjectName("mutedLabel")
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.caption.setFixedHeight(26)
        layout.addWidget(self.caption)

        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        self.controls = QWidget()
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.play = QPushButton("Play")
        self.play.setFixedWidth(66)
        self.play.clicked.connect(self._toggle_playback)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setAccessibleName("Video position")
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.seek.sliderReleased.connect(lambda: self.player.setPosition(self.seek.value()))
        self.time = QLabel("0.0 / 0.0 s")
        self.time.setObjectName("mutedLabel")
        row.addWidget(self.play)
        row.addWidget(self.seek, 1)
        row.addWidget(self.time)
        layout.addWidget(self.controls)
        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(lambda ms: self.seek.setMaximum(int(ms)))
        self.player.playbackStateChanged.connect(
            lambda state: self.play.setText("Pause" if state == QMediaPlayer.PlayingState else "Play")
        )
        self.player.errorOccurred.connect(self._playback_error)
        self.group.idClicked.connect(self._switch)
        self.apply_palette(DARK_PALETTE)
        self.set_image(None)
        self._switch(0)

    def apply_palette(self, palette: Palette):
        p = palette
        self.setStyleSheet(f"""
            QPushButton {{ padding: 4px 6px; color: {p.muted}; background: {p.panel_2};
                           border: 1px solid {p.border}; border-radius: 6px; }}
            QPushButton:hover {{ color: {p.text}; background: {p.panel_3}; }}
            QPushButton:checked {{ color: {p.text_strong}; border-color: {p.accent};
                                   background: {p.panel_3}; font-weight: 600; }}
            QPushButton:disabled {{ color: {p.muted}; background: {p.bg}; }}
        """)

    def sizeHint(self):
        return QSize(470, 328)

    def _switch(self, index):
        self.group.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)
        self.controls.setVisible(index == 2)
        self.caption.setVisible(index != 2)
        if index == 0:
            kind = "Fixed camera" if self._fixed() else "Motion sample"
            self.caption.setText(f"{kind}   ·   {self._move} only")
            self._frame = 0
            self._advance()
        elif index == 1:
            self.caption.setText("Drop an image or click to browse")
        if index != 2:
            self.player.pause()
        elif self.isVisible():
            self.player.play()
        if index == 0 and self.isVisible() and not self._fixed():
            self._timer.start()
        else:
            self._timer.stop()

    def _fixed(self):
        return directions(self._move)["path_method"] in ("Locked camera", "Prompt with fixed camera")

    def set_move(self, name: str):
        self._move = name
        self._switch(0)

    def set_image(self, path: Path | None):
        self._generation += 1
        if path is None:
            self.still.display(QPixmap(), "+   Choose a first frame")
            if self.stack.currentIndex() == 1:
                self._switch(0)
            return
        self.still.display(QPixmap(), "Loading image…")
        self._switch(1)
        task = _ReadImage(path, self._generation)
        task.signals.ready.connect(self._image_ready)
        QThreadPool.globalInstance().start(task)

    @Slot(int, QImage)
    def _image_ready(self, generation, image):
        if generation == self._generation:
            self.still.display(QPixmap.fromImage(image), "Unable to preview. Choose another image.")

    def set_result(self, path: Path | None):
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(path)) if path else QUrl())
        self.group.button(2).setEnabled(bool(path))
        if path:
            self._switch(2)
        elif self.stack.currentIndex() == 2:
            self._switch(0)

    def _advance(self):
        self.sample.display(motion_frame(self._move, self._frame), "Motion sample unavailable")
        self._frame = (self._frame + 1) % 8

    def _position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(int(ms))
        self.time.setText(f"{ms/1000:.1f} / {self.player.duration()/1000:.1f} s")

    def _toggle_playback(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _playback_error(self, error, message):
        if self.stack.currentIndex() == 2:
            self.caption.setText("Playback failed. Try Open video.")
            self.caption.setToolTip(message)
            self.caption.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.pick.setGeometry(self.rect())

    def hideEvent(self, event):
        self._timer.stop()
        self.player.pause()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.stack.currentIndex() == 0 and not self._fixed():
            self._timer.start()

    @staticmethod
    def _drop_path(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                return path
        return None

    def dragEnterEvent(self, event):
        if self._drop_path(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        path = self._drop_path(event)
        if path:
            self.path_dropped.emit(path)
            event.acceptProposedAction()
        else:
            event.ignore()
