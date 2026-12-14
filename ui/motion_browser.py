"""Searchable camera presets with a shared, offline motion contact sheet."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from camera_studio import MOVES, directions
from ui.theme import DARK_PALETTE, Palette


_SHEET = Path(__file__).resolve().parents[1] / "resources" / "camera" / "gallery" / "motions.zip"
_GROUPS = {
    "Dolly": ("Dolly In", "Dolly Out", "Dolly Left", "Dolly Right", "Double Dolly",
              "Super Dolly In", "Super Dolly Out"),
    "Pan & tilt": ("Pan Left", "Pan Right", "Tilt Up", "Tilt Down", "Whip Pan", "Dutch Angle", "Incline"),
    "Orbit": ("360 Orbit", "Arc Left", "Arc Right", "3D Rotation", "Bullet Time", "Lazy Susan", "Hero Cam"),
    "Zoom": tuple(move for move in MOVES if "Zoom" in move),
    "Aerial": ("Crane Up", "Crane Down", "Jib Up", "Jib Down", "Aerial Pullback", "FPV Drone",
               "Overhead", "Crane Over The Head", "Flying Cam Transition"),
    "Tracking": ("Head Tracking", "Handheld", "Object POV", "Snorricam", "Car Chasing",
                 "Car Grip", "Road Rush", "Robo Arm", "Buckle Up", "BTS"),
}
_GROUPS["Effects"] = tuple(move for move in MOVES if not any(move in group for group in _GROUPS.values()))
_ORDER = tuple(move for group in _GROUPS.values() for move in group)


@lru_cache(maxsize=12)
def _strip(name: str) -> QPixmap:
    # Keep the visible rows in memory without decoding all 520 frames.
    sheet = QPixmap()
    try:
        with ZipFile(_SHEET) as archive:
            sheet.loadFromData(archive.read(name + ".webp"), "WEBP")
    except (OSError, KeyError, BadZipFile):
        pass
    return sheet


def motion_frame(name: str, index: int) -> QPixmap:
    """Return one unscaled widescreen frame on the Qt GUI thread."""
    if name not in MOVES:
        return QPixmap()
    strip = _strip(name)
    if strip.isNull():
        return QPixmap()
    if directions(name)["path_method"] in ("Locked camera", "Prompt with fixed camera"):
        index = 4
    width = strip.width() // 8
    return strip.copy(index % 8 * width, 0, width, strip.height())


class _Tile(QAbstractButton):
    def __init__(self, name: str):
        super().__init__()
        self.setText(name)
        self.setAccessibleName(name)
        self.setToolTip(directions(name)["prompt"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(113)
        self.setCursor(Qt.PointingHandCursor)
        self.colors = DARK_PALETTE
        self.selected = False
        self.frame = 4
        self.timer = QTimer(self)
        self.timer.setInterval(145)
        self.timer.timeout.connect(self._step)

    def _step(self):
        self.frame = (self.frame + 1) % 8
        self.update()

    def enterEvent(self, event):
        self.frame = 0
        self.timer.start()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.timer.stop()
        self.frame = 4
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def sizeHint(self):
        return QSize(144, 113)

    def paintEvent(self, event):
        c = self.colors
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        card = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = QPainterPath()
        shape.addRoundedRect(card, 9, 9)
        hover = self.underMouse() or self.hasFocus()
        p.setClipPath(shape)
        p.fillPath(shape, QColor(c.panel_3 if self.selected or hover else c.panel_2))
        image = motion_frame(self.text(), self.frame)
        area = QRectF(1, 1, card.width(), card.height() - 29)
        if not image.isNull():
            p.drawPixmap(area, image, QRectF(image.rect()))
        else:
            p.setPen(QColor(c.muted))
            p.drawText(area, Qt.AlignCenter, "Preview unavailable")
        p.setClipping(False)
        border = c.accent_hover if self.selected else c.border_strong if hover else c.border
        p.setPen(QPen(QColor(border), 2 if self.selected else 1))
        p.drawPath(shape)
        if self.selected:
            center = QPointF(card.right() - 15, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.accent))
            p.drawEllipse(center, 10, 10)
            p.setPen(QPen(Qt.white, 2, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(center + QPointF(-4, 0), center + QPointF(-1, 3))
            p.drawLine(center + QPointF(-1, 3), center + QPointF(4, -3))
        caption = QRectF(6, area.bottom(), self.width() - 12, 29)
        font = self.font()
        font.setWeight(QFont.DemiBold if self.selected else QFont.Medium)
        for size in (13, 12, 11, 10):
            font.setPixelSize(size)
            if QFontMetrics(font).horizontalAdvance(self.text()) <= caption.width():
                break
        p.setFont(font)
        p.setPen(QColor(c.text_strong if self.selected else c.text))
        p.drawText(caption, Qt.AlignCenter, self.text())
        p.end()


class MotionBrowser(QWidget):
    move_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(350)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        title = QHBoxLayout()
        heading = QLabel("Camera moves")
        heading.setObjectName("sectionTitle")
        self.count = QLabel()
        self.count.setObjectName("mutedLabel")
        title.addWidget(heading, 1)
        title.addWidget(self.count)
        root.addLayout(title)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search moves")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)
        self.category = QComboBox()
        self.category.addItems(("All moves", *_GROUPS))
        self.category.setAccessibleName("Motion category")
        filters.addWidget(self.search, 1)
        filters.addWidget(self.category)
        root.addLayout(filters)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll.verticalScrollBar().setSingleStep(45)
        content = QWidget()
        self.grid = QGridLayout(content)
        self.grid.setContentsMargins(0, 0, 6, 0)
        self.grid.setSpacing(9)
        self.grid.setAlignment(Qt.AlignTop)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self.scroll.setWidget(content)
        root.addWidget(self.scroll, 1)
        self.empty = QLabel("No matching moves. Try another search.", content)
        self.empty.setObjectName("mutedLabel")
        self.tiles = {}
        for name in _ORDER:
            tile = _Tile(name)
            tile.setParent(content)
            tile.clicked.connect(lambda checked=False, move=name: self._choose(move))
            self.tiles[name] = tile
        self._selected = ""
        self.search.textChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self._filter()
        self.set_move("Dolly In")

    def _filter(self):
        while self.grid.count():
            self.grid.takeAt(0)
        group = _GROUPS.get(self.category.currentText(), _ORDER)
        words = self.search.text().lower().split()
        count = 0
        for name, tile in self.tiles.items():
            match = name in group and all(word in name.lower() for word in words)
            tile.setVisible(match)
            if match:
                self.grid.addWidget(tile, *divmod(count, 2))
                count += 1
        self.count.setText(f"{count} of {len(MOVES)}" if count != len(MOVES) else f"{count} presets")
        self.empty.setVisible(not count)
        if not count:
            self.grid.addWidget(self.empty, 0, 0, 1, 2)
        self.scroll.verticalScrollBar().setValue(0)

    def _choose(self, name):
        self.set_move(name)
        self.move_selected.emit(name)

    def set_move(self, name: str):
        if name not in self.tiles or self._selected == name:
            return
        self._selected = name
        for move, tile in self.tiles.items():
            tile.selected = move == name
            tile.update()
        if self.isVisible() and self.tiles[name].isVisible():
            self.scroll.ensureWidgetVisible(self.tiles[name], 0, 4)

    def apply_palette(self, palette: Palette):
        for tile in self.tiles.values():
            tile.colors = palette
            tile.update()
