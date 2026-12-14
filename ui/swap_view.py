"""Video comparison and a static target mask in source-frame coordinates."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, QSizeF, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
    QStackedWidget, QVBoxLayout, QWidget,
)

from ui.theme import DARK_PALETTE, Palette


class _Viewer(QWidget):
    requested = Signal()
    changed = Signal()
    metadata_changed = Signal()

    def __init__(self, editable=False):
        super().__init__()
        self.setMinimumSize(180, 120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.source = editable
        self.editable = editable
        self.frame = QImage()
        self.selection = QRectF()
        self.anchor = None
        self.drag = QRectF()
        self.rate = 0.0
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoOutput(self.sink)
        self.sink.videoFrameChanged.connect(self._receive)
        self.player.errorOccurred.connect(self._failed)
        self.player.mediaStatusChanged.connect(self._status)
        self.load(None)

    def load(self, path):
        self.player.stop()
        self.frame = QImage()
        self.rate = 0.0
        self.anchor = None
        self.selection = QRectF()
        self.hint = "Loading video…" if path else "+    Choose a source video"
        self.player.setSource(QUrl.fromLocalFile(str(path)) if path else QUrl())
        self.setCursor(Qt.PointingHandCursor if self.source else Qt.ArrowCursor)
        self.update()

    def _failed(self, error, message):
        self.hint = "Unable to play this video. Choose a different file."
        self.setToolTip(message)
        self.update()

    def _status(self, status):
        if status == QMediaPlayer.LoadedMedia and self.frame.isNull():
            # Ask the decoder for frame zero without starting continuous playback.
            self.player.pause()

    @Slot(QVideoFrame)
    def _receive(self, frame):
        if not frame.isValid() or self.player.source().isEmpty():
            return
        image = frame.toImage()
        if image.isNull():
            return
        # toImage applies the surface transformation. A frame may also specify
        # an additional rotation and mirror operation for presentation.
        rotation = frame.rotation().value if hasattr(frame, "rotation") else frame.rotationAngle().value
        if rotation:
            image = image.transformed(QTransform().rotate(rotation))
        if frame.mirrored():
            image = image.mirrored(True, False)
        rate = frame.streamFrameRate() if hasattr(frame, "streamFrameRate") else 0.0
        changed = image.size() != self.frame.size() or rate != self.rate
        self.frame, self.rate = image, rate
        if changed:
            self.setCursor(Qt.CrossCursor if self.editable else Qt.ArrowCursor)
            self.metadata_changed.emit()
        self.update()

    def viewport(self):
        if self.frame.isNull():
            return QRectF()
        size = QSizeF(self.frame.size()).scaled(QSizeF(self.size()), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def _normalized(self, point):
        area = self.viewport()
        return QPointF(min(1., max(0., (point.x() - area.x()) / area.width())),
                       min(1., max(0., (point.y() - area.y()) / area.height())))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self.frame.isNull():
            if self.source:
                self.requested.emit()
        elif self.editable and self.viewport().contains(event.position()):
            self.player.pause()
            self.anchor = self._normalized(event.position())
            self.drag = QRectF()

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            self.drag = QRectF(self.anchor, self._normalized(event.position())).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if self.anchor is None or event.button() != Qt.LeftButton:
            return
        self.mouseMoveEvent(event)
        self.anchor = None
        area = self.viewport()
        if self.drag.width() * area.width() >= 3 and self.drag.height() * area.height() >= 3:
            self.selection = self.drag
            self.changed.emit()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#05070b"))
        if self.frame.isNull():
            painter.setPen(QColor("#dbe4ff"))
            painter.drawText(self.rect().adjusted(10, 8, -10, -8),
                             Qt.AlignCenter | Qt.TextWordWrap, self.hint)
            return
        area = self.viewport()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(area, self.frame)
        target = self.drag if self.anchor is not None else self.selection
        if self.editable and not target.isEmpty():
            box = QRectF(area.x() + area.width() * target.x(), area.y() + area.height() * target.y(),
                         area.width() * target.width(), area.height() * target.height())
            painter.setClipRect(area)
            painter.fillRect(box, QColor(79, 70, 229, 80))
            painter.setPen(QPen(QColor("#10152c"), 4))
            painter.drawRect(box)
            painter.setPen(QPen(QColor("#a5b4fc"), 2))
            painter.drawRect(box)


class SwapView(QWidget):
    """Keep the original mask and metadata intact when reviewing the result."""
    video_requested = Signal()
    mask_changed = Signal()
    metadata_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        tabs = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.stack = QStackedWidget()
        self.source = _Viewer(editable=True)
        self.result = _Viewer()
        for index, viewer in enumerate((self.source, self.result)):
            button = QPushButton(("Original", "Result")[index])
            button.setCheckable(True)
            self.group.addButton(button, index)
            tabs.addWidget(button)
            self.stack.addWidget(viewer)
            viewer.player.durationChanged.connect(self._sync)
            viewer.player.positionChanged.connect(self._sync)
            viewer.player.playbackStateChanged.connect(self._sync)
            viewer.metadata_changed.connect(self._sync)
        self.source.requested.connect(self.video_requested.emit)
        self.source.changed.connect(self.mask_changed.emit)
        self.source.metadata_changed.connect(self.metadata_changed.emit)
        self.source.player.durationChanged.connect(lambda _: self.metadata_changed.emit())
        self.source.player.metaDataChanged.connect(self.metadata_changed.emit)
        self.group.button(1).setEnabled(False)
        self.group.idClicked.connect(self._switch)
        layout.addLayout(tabs)
        layout.addWidget(self.stack, 1)

        controls = QHBoxLayout()
        self.play = QPushButton("Play")
        self.play.setFixedWidth(70)
        self.play.clicked.connect(self._toggle)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setAccessibleName("Video position")
        self.seek.sliderPressed.connect(lambda: self.player.pause())
        self.seek.valueChanged.connect(self._seek)
        self.time = QLabel()
        self.time.setObjectName("mutedLabel")
        controls.addWidget(self.play)
        controls.addWidget(self.seek, 1)
        controls.addWidget(self.time)
        layout.addLayout(controls)
        self.apply_palette(DARK_PALETTE)
        self._switch(0)

    def apply_palette(self, p: Palette):
        self.setStyleSheet(f"""
            QPushButton {{ padding: 5px 8px; color: {p.text}; background: {p.panel_2};
                           border: 1px solid {p.border}; border-radius: 6px; }}
            QPushButton:hover {{ background: {p.panel_3}; }}
            QPushButton:checked {{ border-color: {p.accent}; font-weight: 600; }}
            QPushButton:disabled {{ color: {p.muted}; background: {p.bg}; }}
        """)

    @property
    def player(self):
        return self.stack.currentWidget().player

    @property
    def frame_size(self) -> QSize:
        return self.source.frame.size()

    @property
    def fps(self) -> float:
        return float(self.source.player.metaData().value(QMediaMetaData.VideoFrameRate)
                     or self.source.rate or 0)

    @property
    def duration_ms(self) -> int:
        return self.source.player.duration()

    def set_video(self, path: Path | None):
        self.set_result(None)
        self.source.load(path)
        self._sync()
        self.mask_changed.emit()

    def set_result(self, path: Path | None):
        self.result.load(path)
        self.group.button(1).setEnabled(bool(path))
        self._switch(1 if path else 0)
        if path and self.isVisible():
            self.player.play()

    def _switch(self, index):
        if not self.player.source().isEmpty():
            self.player.pause()
        self.group.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)
        self._sync()

    def _toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _seek(self, ms):
        self.player.setPosition(ms)

    def _sync(self):
        player = self.player
        self.play.setEnabled(not self.stack.currentWidget().frame.isNull())
        self.play.setText("Pause" if player.playbackState() == QMediaPlayer.PlayingState else "Play")
        self.seek.blockSignals(True)
        self.seek.setRange(0, player.duration())
        if not self.seek.isSliderDown():
            self.seek.setValue(player.position())
        self.seek.blockSignals(False)
        self.time.setText(f"{player.position()/1000:.1f} / {player.duration()/1000:.1f} s")

    def hideEvent(self, event):
        self.player.pause()
        super().hideEvent(event)

    def set_mask_enabled(self, enabled: bool):
        self.source.editable = enabled
        self.source.anchor = None
        if not self.source.frame.isNull():
            self.source.setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)
        self.source.update()

    def clear_mask(self):
        self.source.anchor = None
        self.source.selection = QRectF()
        self.source.update()
        self.mask_changed.emit()

    def has_mask(self) -> bool:
        return not self.source.selection.isEmpty()

    def save_mask(self, path: Path) -> None:
        if not self.has_mask() or self.frame_size.isEmpty():
            raise ValueError("Draw a target region on the original video first.")
        mask = QImage(self.frame_size, QImage.Format_Grayscale8)
        if mask.isNull():
            raise OSError("Unable to allocate the target mask.")
        mask.fill(0)
        painter = QPainter(mask)
        painter.scale(mask.width(), mask.height())
        painter.fillRect(self.source.selection, Qt.white)
        painter.end()
        if not mask.save(str(path), "PNG"):
            raise OSError("Could not save the target mask.")
