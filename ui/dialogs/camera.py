"""Local Camera Studio. Only the background render job talks to ComfyUI."""
from __future__ import annotations

import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from camera_studio import (
    LENGTHS, MOVES, SIZES, TIMINGS, Shot, api_prompt, directions, export_plugin, workflow,
)
from comfy_client import render_local
from ui.theme import Palette


class _Signals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class _Render(QRunnable):
    def __init__(self, shot: Shot, image: Path | None, output: Path, port: int):
        super().__init__()
        self.shot, self.image, self.output, self.port = shot, image, output, port
        self.cancel = Event()
        self.signals = _Signals()

    def run(self):
        try:
            result = render_local(
                api_prompt(self.shot), self.image, self.output, self.port,
                self.signals.progress.emit, self.cancel.is_set,
            )
        except Exception as exc:
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(result, "")


def _combo(items, default=None):
    box = QComboBox()
    box.addItems(items)
    if default is not None:
        box.setCurrentText(default)
    return box


def _number(value, minimum, maximum):
    box = QSpinBox()
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


def _strength(value):
    box = QDoubleSpinBox()
    box.setRange(0, 1)
    box.setSingleStep(0.05)
    box.setValue(value)
    return box


def _label(text, style="mutedLabel"):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    label.setWordWrap(True)
    return label


def _button(text, action):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(action)
    return button


class CameraStudioDialog(QDialog):
    video_ready = Signal(object, str)

    def __init__(self, parent: QWidget, palette: Palette, output: Path,
                 scene: str = "", image: Path | None = None):
        super().__init__(parent)
        self.output = output
        self.image = image
        self._job: _Render | None = None
        self._result: Path | None = None
        self.setWindowTitle("Camera Studio  /  ModelDocker")
        self.setObjectName("cameraStudio")
        self.resize(840, 590)
        self.setStyleSheet(f"""
            QDialog#cameraStudio {{ background: {palette.bg}; }}
            QSpinBox, QDoubleSpinBox {{
                background: {palette.panel_2}; border: 1px solid {palette.border};
                border-radius: 8px; padding: 6px; min-height: 22px;
            }}
            QAbstractSpinBox QLineEdit {{ border: none; padding: 0; }}
            QLabel#method {{ color: {palette.accent_hover}; font-weight: 600; }}
            QLabel#heading {{ font-size: 16pt; font-weight: 600; }}
            QComboBox:disabled, QAbstractSpinBox:disabled, QPushButton:disabled {{
                color: {palette.muted}; background: {palette.bg};
            }}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        self.settings = QWidget()
        root.addWidget(self.settings, 1)
        body = QVBoxLayout(self.settings)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(_label("Camera Studio", "heading"))
        top.addStretch()
        self.engine = QComboBox()
        for key, title in (("Native", "Wan  ·  Built-in nodes"), ("Mixer", "Wan  ·  Camera mixer"),
                           ("Preview", "3D preview  ·  No models")):
            self.engine.addItem(title, key)
        top.addWidget(self.engine)
        top.addSpacing(8)
        top.addWidget(QLabel("Local port"))
        self.port = _number(8188, 1, 65535)
        top.addWidget(self.port)
        body.addLayout(top)

        panels = QHBoxLayout()
        panels.setSpacing(12)
        body.addLayout(panels, 1)
        left, right = QFrame(), QFrame()
        for panel in (left, right):
            panel.setObjectName("card")
            panels.addWidget(panel, 1)
        grid = QGridLayout(left)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        self.move = _combo(MOVES, "Dolly In")
        self.strength = _strength(1.0)
        self.second = _combo(("Off", *MOVES))
        self.second_strength = _strength(0.35)
        self.timing = _combo(TIMINGS)
        self.length = _combo(LENGTHS)
        self.size_box = _combo(SIZES)
        self.seed = _number(72831, 0, 2**31 - 1)
        self.steps = _number(20, 1, 10000)
        for row, fields in enumerate((
            (("Camera move", self.move), ("Strength", self.strength)),
            (("Second move", self.second), ("Strength", self.second_strength)),
            (("Canvas", self.size_box), ("Clip at 16 fps", self.length)),
            (("Seed", self.seed), ("Steps", self.steps)),
        )):
            for col, (caption, control) in enumerate(fields):
                grid.addWidget(_label(caption), 2 * row, col)
                grid.addWidget(control, 2 * row + 1, col)
        grid.addWidget(_label("Motion timing"), 8, 0, 1, 2)
        grid.addWidget(self.timing, 9, 0, 1, 2)
        grid.setRowStretch(10, 1)

        detail = QVBoxLayout(right)
        detail.setContentsMargins(16, 14, 16, 14)
        detail.setSpacing(8)
        self.method = _label("", "method")
        self.guide = _label("", "valueLabel")
        self.tip = _label("")
        for label in (self.method, self.guide, self.tip):
            detail.addWidget(label)
        self.source = QWidget()
        inputs = QVBoxLayout(self.source)
        inputs.setContentsMargins(0, 4, 0, 0)
        inputs.addWidget(_label("First frame"))
        files = QHBoxLayout()
        self.filename = QLineEdit()
        self.filename.setReadOnly(True)
        self.filename.setPlaceholderText("Choose an image to render")
        self._set_image(image)
        files.addWidget(self.filename, 1)
        files.addWidget(_button("Browse", self._browse))
        files.addWidget(_button("Clear", lambda: self._set_image(None)))
        inputs.addLayout(files)
        inputs.addWidget(_label("Scene and subject motion"))
        self.scene = QPlainTextEdit(scene)
        self.scene.setPlaceholderText("Describe what happens. The camera direction is added automatically.")
        self.scene.setMinimumHeight(74)
        inputs.addWidget(self.scene, 1)
        detail.addWidget(self.source, 1)
        self.preview_info = _label(
            "The lighthouse shows the camera path at up to 512 pixels on the long edge. "
            "It uses no input image, scene text or Wan weights. Prompt-only effects look static."
        )
        detail.addWidget(self.preview_info, 1)
        self.requirements = _label("")
        detail.addWidget(self.requirements)

        self.status = _label("Ready")
        self.status.setMinimumHeight(36)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        actions = QHBoxLayout()
        self.save = _button("Save workflow", self._save)
        self.nodes = _button("Export nodes", self._export_nodes)
        self.open_video = _button("Open video", self._open_result)
        self.open_video.hide()
        actions.addWidget(self.save)
        actions.addWidget(self.nodes)
        actions.addWidget(self.open_video)
        actions.addStretch()
        self.close_btn = _button("Close", self.reject)
        self.run_btn = _button("Run locally", self._start)
        self.run_btn.setObjectName("primaryButton")
        actions.addWidget(self.close_btn)
        actions.addWidget(self.run_btn)
        root.addLayout(actions)

        for control in (self.engine, self.move, self.second):
            control.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        engine = self.engine.currentData()
        native, preview = engine == "Native", engine == "Preview"
        self.second.setEnabled(not native)
        self.second_strength.setEnabled(not native and self.second.currentText() != "Off")
        self.timing.setEnabled(not native)
        self.seed.setEnabled(not preview)
        self.steps.setEnabled(not preview)
        self.source.setVisible(not preview)
        self.preview_info.setVisible(preview)
        recipe = directions(self.move.currentText())
        if native:
            self.method.setText(f"Wan  /  {recipe['method']}  ·  {recipe['pose']}")
            self.guide.setText(recipe["limitation"])
        else:
            self.method.setText(recipe["path_method"])
            self.guide.setText(recipe["prompt"])
        self.tip.setText("Framing tip  ·  " + recipe["tip"])
        self.tip.setVisible(not preview)
        self.requirements.setText({
            "Native": "Requires Wan 2.1 Fun Camera. Choose Camera mixer to blend moves.",
            "Mixer": "Requires Wan 2.1 Fun Camera and the Camera Study nodes.",
            "Preview": "Export the nodes, unzip into ComfyUI/custom_nodes and restart ComfyUI.",
        }[engine])
        self.status.setText("Runs on this computer via ComfyUI. The chat draft stays in the composer.")

    def _set_image(self, path):
        self.image = path
        self.filename.setText(path.name if path else "")
        self.filename.setToolTip(str(path) if path else "")

    def _browse(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "Choose first frame", "", "Images (*.jpg *.jpeg *.png *.webp *.gif)"
        )
        if name:
            self._set_image(Path(name))

    def _shot(self):
        return Shot(
            engine=self.engine.currentData(), move=self.move.currentText(),
            strength=self.strength.value(), second=self.second.currentText(),
            second_strength=self.second_strength.value(), timing=self.timing.currentText(),
            size=self.size_box.currentText(), length=self.length.currentText(),
            seed=self.seed.value(), steps=self.steps.value(), scene=self.scene.toPlainText().strip(),
        )

    def _save(self):
        shot = self._shot()
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save ComfyUI workflow", f"{shot.engine}-{shot.move}.json", "Workflow (*.json)"
        )
        if not filename:
            return
        try:
            graph = workflow(shot, self.image.name if self.image else "example.png")
            Path(filename).write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
            self.status.setText("Saved workflow. Drop the JSON into ComfyUI. Select an input image for Wan.")
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))

    def _export_nodes(self):
        directory = QFileDialog.getExistingDirectory(self, "Save Camera Study ZIP in folder")
        if directory:
            try:
                path = export_plugin(Path(directory))
                self.status.setText(f"Extract {path.name} into ComfyUI/custom_nodes and restart ComfyUI.")
            except OSError as exc:
                self.status.setText(str(exc))

    def _start(self):
        if self._job:
            return
        shot = self._shot()
        image = None if shot.engine == "Preview" else self.image
        if shot.engine != "Preview" and not image:
            self.status.setText("Choose a first frame to render with Wan, or select 3D preview.")
            return
        self._job = _Render(shot, image, self.output, self.port.value())
        self._job.signals.progress.connect(self.status.setText)
        self._job.signals.finished.connect(self._finished)
        for item in (self.settings, self.save, self.nodes, self.run_btn):
            item.setEnabled(False)
        self.open_video.hide()
        self.close_btn.setText("Stop waiting")
        self.status.setText("Connecting to ComfyUI…")
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, str)
    def _finished(self, result, error):
        shot = self._job.shot
        self._job = None
        for item in (self.settings, self.save, self.nodes, self.run_btn, self.close_btn):
            item.setEnabled(True)
        self.close_btn.setText("Close")
        if not result:
            self.status.setText(error)
            return
        self._result = result
        self.open_video.show()
        label = f"{shot.engine}  ·  {shot.move}"
        if shot.engine != "Native" and shot.second != "Off":
            label += f" + {shot.second}"
        self.video_ready.emit(result, label)
        self.status.setText(f"Added to this chat and saved locally as {result.name}.")

    def _open_result(self):
        if self._result and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._result))):
            self.status.setText(f"Open the video at {self._result}")

    def reject(self):
        if self._job:
            self._job.cancel.set()
            self.close_btn.setEnabled(False)
            self.status.setText("Stopping the wait. Any queued job stays in ComfyUI.")
            return
        super().reject()
