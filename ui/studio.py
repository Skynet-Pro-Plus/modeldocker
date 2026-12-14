"""Local Camera Studio. Only the background render job talks to ComfyUI."""
from __future__ import annotations

import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QTabBar, QScrollArea, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from camera_studio import (
    LENGTHS, MOVES, SIZES, TIMINGS, Shot, api_prompt, directions, export_plugin, workflow,
)
from comfy_client import render_local
from ui.theme import Palette
from ui.motion_browser import MotionBrowser
from ui.studio_monitor import StudioMonitor
from ui.swap_panel import SwapPanel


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


class CameraStudio(QWidget):
    """A persistent workspace. No provider request is sent on tab changes."""
    video_ready = Signal(object, str)
    busy_changed = Signal(bool)
    prompt_ready = Signal(str)
    MODES = ("Native", "Mixer", "Preview", "Prompt", "Swap")

    def __init__(self, parent: QWidget, palette: Palette, output: Path):
        super().__init__(parent)
        self.output = output
        self.image: Path | None = None
        self._job: _Render | None = None
        self._result: Path | None = None
        self.setObjectName("cameraStudio")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        self.tools = QTabBar()
        self.tools.setObjectName("studioTools")
        self.tools.setDrawBase(False)
        self.tools.setExpanding(False)
        for title in ("Image to video", "Camera mixer", "3D preview", "Prompt builder", "Subject swap"):
            self.tools.addTab(title)
        header.addWidget(self.tools)
        header.addStretch()
        self.server = QLabel("Local ComfyUI  /  Port")
        self.server.setObjectName("mutedLabel")
        self.port = _number(8188, 1, 65535)
        self.port.setFixedWidth(90)
        header.addWidget(self.server)
        header.addWidget(self.port)
        root.addLayout(header)

        self.camera = QWidget()
        page = QVBoxLayout(self.camera)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(10)
        root.addWidget(self.camera, 1)
        self.swap = SwapPanel(output, self.port)
        self.swap.hide()
        root.addWidget(self.swap, 1)
        self.swap.video_ready.connect(self.video_ready.emit)
        self.swap.busy_changed.connect(self._swap_busy)
        self.swap.backend_changed.connect(self._connection_visibility)
        body = QHBoxLayout()
        body.setSpacing(12)
        page.addLayout(body, 1)
        self.browser = MotionBrowser()
        body.addWidget(self.browser)
        center = QFrame()
        center.setObjectName("card")
        body.addWidget(center, 1)
        detail = QVBoxLayout(center)
        detail.setContentsMargins(14, 12, 14, 14)
        detail.setSpacing(9)
        self.monitor = StudioMonitor()
        detail.addWidget(self.monitor, 3)

        self.source = QWidget()
        frame = QHBoxLayout(self.source)
        frame.setContentsMargins(0, 0, 0, 0)
        self.filename = QLineEdit()
        self.filename.setReadOnly(True)
        self.filename.setPlaceholderText("Choose a first frame")
        frame.addWidget(self.filename, 1)
        frame.addWidget(_button("Browse", self._browse))
        frame.addWidget(_button("Clear", lambda: self._set_image(None)))
        detail.addWidget(self.source)

        self.scene_label = _label("Scene and subject motion", "cardTitle")
        self.scene = QPlainTextEdit()
        self.scene.setPlaceholderText("Describe the subject and action. The camera direction is added automatically.")
        self.scene.setMinimumHeight(74)
        self.scene.setMaximumHeight(160)
        detail.addWidget(self.scene_label)
        detail.addWidget(self.scene, 1)
        self.preview_info = _label(
            "The motion sample shows the primary move. Render a 3D preview to see both moves and "
            "their timing on the lighthouse at up to 512 pixels. Prompt-only effects stay static."
        )
        detail.addWidget(self.preview_info)
        self.combined = QPlainTextEdit()
        self.combined.setReadOnly(True)
        self.combined.setMinimumHeight(86)
        self.combined.setMaximumHeight(150)
        detail.addWidget(self.combined, 1)

        self.panel = QFrame()
        self.panel.setObjectName("card")
        self.panel.setFixedWidth(322)
        body.addWidget(self.panel)
        outer = QVBoxLayout(self.panel)
        outer.setContentsMargins(4, 6, 4, 6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        self.settings = QWidget()
        scroll.setWidget(self.settings)
        grid = QGridLayout(self.settings)
        grid.setContentsMargins(10, 6, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        grid.addWidget(_label("Shot settings", "sectionTitle"), 0, 0, 1, 2)
        self.move = _combo(MOVES, "Dolly In")
        self.strength = _strength(1.0)
        self.second = _combo(("Off", *MOVES))
        self.second_strength = _strength(0.35)
        self.timing = _combo(TIMINGS)
        self.length = _combo(LENGTHS)
        self.size_box = _combo(SIZES)
        self.seed = _number(72831, 0, 2**31 - 1)
        self.steps = _number(20, 1, 10000)
        self._fields = {}
        for row, fields in enumerate((
            (("Camera move", self.move), ("Strength", self.strength)),
            (("Second move", self.second), ("Strength", self.second_strength)),
            (("Canvas", self.size_box), ("Clip at 16 fps", self.length)),
            (("Seed", self.seed), ("Steps", self.steps)),
            (("Motion timing", self.timing),),
        )):
            for col, (caption, control) in enumerate(fields):
                label = _label(caption)
                self._fields[control] = label
                grid.addWidget(label, row * 2 + 1, col, 1, 3 - len(fields))
                grid.addWidget(control, row * 2 + 2, col, 1, 3 - len(fields))
                if isinstance(control, QComboBox):
                    control.setMinimumWidth(64)
                    control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.method = _label("", "method")
        self.guide = _label("", "valueLabel")
        self.tip = _label("")
        self.requirements = _label("")
        for i, line in enumerate((self.method, self.guide, self.tip, self.requirements)):
            grid.addWidget(line, 11 + i, 0, 1, 2)
        grid.setRowStretch(15, 1)

        footer = QHBoxLayout()
        self.save = _button("Save workflow", self._save)
        self.nodes = _button("Export nodes", self._export_nodes)
        self.copy = _button("Copy prompt", self._copy_prompt)
        self.open_video = _button("Open video", self._open_result)
        self.open_video.hide()
        self.stop_btn = _button("Stop waiting", self.stop)
        self.stop_btn.hide()
        self.run_btn = _button("Run locally", self._start)
        self.run_btn.setObjectName("primaryButton")
        self.status = _label("")
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status.setMinimumHeight(38)
        for widget in (self.save, self.nodes, self.copy, self.open_video):
            footer.addWidget(widget)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.stop_btn)
        footer.addWidget(self.run_btn)
        page.addLayout(footer)

        self.monitor.frame_requested.connect(self._browse)
        self.monitor.path_dropped.connect(self._set_image)
        self.browser.move_selected.connect(self.move.setCurrentText)
        self.move.currentTextChanged.connect(self._select_move)
        self.tools.currentChanged.connect(self._refresh)
        self.second.currentTextChanged.connect(self._refresh)
        self.scene.textChanged.connect(self._update_prompt)
        self.apply_palette(palette)
        self._select_move(self.move.currentText())

    def apply_palette(self, p: Palette):
        self.setStyleSheet(f"""
            QTabBar#studioTools::tab {{
                background: {p.panel_2}; color: {p.muted}; padding: 9px 16px;
                margin-right: 5px; border-radius: 8px; font-weight: 600;
            }}
            QTabBar#studioTools::tab:hover {{color: {p.text_strong}; background: {p.panel_3};}}
            QTabBar#studioTools::tab:selected {{background: {p.accent}; color: white;}}
            QSpinBox, QDoubleSpinBox {{
                background: {p.panel_2}; border: 1px solid {p.border};
                border-radius: 8px; padding: 6px; min-height: 22px;
            }}
            QAbstractSpinBox QLineEdit {{ border: none; padding: 0; }}
            QLabel#method {{ color: {p.accent_hover}; font-weight: 600; padding-top: 8px; }}
            QComboBox:disabled, QAbstractSpinBox:disabled, QPushButton:disabled {{
                color: {p.muted}; background: {p.bg};
            }}
        """)
        self.browser.apply_palette(p)
        self.monitor.apply_palette(p)
        self.swap.viewer.apply_palette(p)

    @property
    def mode(self):
        return self.MODES[self.tools.currentIndex()]

    def _select_move(self, name):
        self.browser.set_move(name)
        self.monitor.set_move(name)
        self._refresh()

    def _connection_visibility(self):
        local = self.mode != "Prompt" and not (self.mode == "Swap" and self.swap.cloud)
        self.server.setVisible(local)
        self.port.setVisible(local)

    def _swap_busy(self, busy):
        self.tools.setEnabled(not busy)
        self.port.setEnabled(not busy)
        self.busy_changed.emit(busy)

    def _refresh(self):
        self.camera.setVisible(self.mode != "Swap")
        self.swap.setVisible(self.mode == "Swap")
        self._connection_visibility()
        if self.mode == "Swap":
            return
        native, preview, prompt = self.mode == "Native", self.mode == "Preview", self.mode == "Prompt"
        mixed = self.mode in ("Preview", "Mixer")
        for widget, label in self._fields.items():
            visible = {
                self.strength: not prompt, self.second: not native, self.second_strength: mixed,
                self.timing: mixed, self.size_box: not prompt, self.length: not prompt,
                self.seed: native or self.mode == "Mixer", self.steps: native or self.mode == "Mixer",
            }.get(widget, True)
            label.setVisible(visible)
            widget.setVisible(visible)
        self.second_strength.setEnabled(self.second.currentText() != "Off")
        self.source.setVisible(not preview and not prompt)
        self.preview_info.setVisible(preview)
        self.combined.setVisible(prompt)
        self.scene.setVisible(not preview)
        self.scene_label.setVisible(not preview)
        self.run_btn.setText("Use in chat" if prompt else "Render preview" if preview else "Generate video")
        self.copy.setVisible(not preview)
        for widget in (self.save, self.nodes, self.port, self.server):
            widget.setVisible(not prompt)
        recipe = directions(self.move.currentText())
        self.method.setText(f"Wan  /  {recipe['method']}  ·  {recipe['pose']}" if native
                            else "Camera direction" if prompt else recipe["path_method"])
        self.guide.setText(recipe["limitation"] if native else recipe["prompt"])
        self.tip.setText("Framing tip  ·  " + recipe["tip"])
        self.tip.setVisible(not preview)
        self.requirements.setText({
            "Native": "Uses Wan 2.1 Fun Camera with built-in ComfyUI nodes.",
            "Mixer": "Requires Wan 2.1 Fun Camera and the Camera Study nodes.",
            "Preview": "Export the nodes, unzip into ComfyUI/custom_nodes and restart ComfyUI.",
            "Prompt": "Use in chat copies the combined text into your draft. Nothing is sent automatically.",
        }[self.mode])
        self.status.setText("Edit the scene and choose up to two camera moves." if prompt
                            else "Local render  ·  The chat draft stays in the composer.")
        self._update_prompt()

    def _update_prompt(self):
        moves = [self.move.currentText()]
        if self.mode != "Native" and self.second.currentText() not in ("Off", *moves):
            moves.append(self.second.currentText())
        lines = [self.scene.toPlainText().strip()]
        for i, move in enumerate(moves):
            if self.mode != "Prompt" and (self.strength, self.second_strength)[i].value() == 0:
                continue
            if len(moves) > 1 and move in ("General", "Static"):
                continue
            lines.append(directions(move)["prompt"])
        self.combined.setPlainText("\n\n".join(filter(None, lines)))

    def _copy_prompt(self):
        self._update_prompt()
        QApplication.clipboard().setText(self.combined.toPlainText())
        self.status.setText("Copied the scene and camera direction.")

    def _set_image(self, path):
        if self._job:
            return
        self.image = Path(path) if path else None
        self.filename.setText(self.image.name if path else "")
        self.filename.setToolTip(str(path) if path else "")
        self.monitor.set_image(self.image)
        if self.image and self.mode in ("Preview", "Prompt"):
            self.tools.setCurrentIndex(0)

    def load_draft(self, scene, image):
        if not self._job:
            self.scene.setPlainText(scene)
            self._set_image(image)

    def reset_session(self):
        self.swap.reset_session()
        self.load_draft("", None)
        self._result = None
        self.open_video.hide()
        self.monitor.set_result(None)
        self.monitor.set_move(self.move.currentText())
        self._refresh()

    def _browse(self):
        if self._job:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, "Choose first frame", "", "Images (*.jpg *.jpeg *.png *.webp *.gif)"
        )
        if name:
            self._set_image(Path(name))

    def _shot(self):
        return Shot(
            engine=self.mode, move=self.move.currentText(),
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
        if self.mode == "Prompt":
            self.prompt_ready.emit(self.combined.toPlainText())
            return
        shot = self._shot()
        image = None if shot.engine == "Preview" else self.image
        if shot.engine != "Preview" and not image:
            self.status.setText("Choose a first frame to render with Wan, or select 3D preview.")
            return
        self._job = _Render(shot, image, self.output, self.port.value())
        self._job.signals.progress.connect(self.status.setText)
        self._job.signals.finished.connect(self._finished)
        self._busy(True)
        self.open_video.hide()
        self.status.setText("Connecting to ComfyUI…")
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, str)
    def _finished(self, result, error):
        shot = self._job.shot
        self._job = None
        self._busy(False)
        if not result:
            self.open_video.setVisible(self._result is not None)
            self.status.setText(error)
            return
        self._result = result
        self.monitor.set_result(result)
        self.open_video.show()
        label = f"{shot.engine}  ·  {shot.move}"
        if shot.engine != "Native" and shot.second != "Off":
            label += f" + {shot.second}"
        self.video_ready.emit(result, label)
        self.status.setText(f"Added to this chat and saved locally as {result.name}.")

    def _open_result(self):
        if self._result and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._result))):
            self.status.setText(f"Open the video at {self._result}")

    def _busy(self, busy):
        for item in (self.tools, self.browser, self.settings, self.source, self.scene,
                     self.port, self.save, self.nodes, self.run_btn):
            item.setEnabled(not busy)
        self.stop_btn.setVisible(busy)
        self.stop_btn.setEnabled(busy)
        self.busy_changed.emit(busy)

    def stop(self):
        self.swap.stop()
        if self._job:
            self._job.cancel.set()
            self.stop_btn.setEnabled(False)
            self.status.setText("Stopping the wait. Any queued job stays in ComfyUI.")
