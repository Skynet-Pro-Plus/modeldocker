"""Local masked replacement and opt-in Higgsfield Genjutsu Object Swap."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QSize, Signal, Slot
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from comfy_client import render_local
from genjutsu_client import render_swap
from swap_workflow import swap_graph
from ui.swap_view import SwapView

_VIDEO = "Videos (*.mp4 *.mov)"
_IMAGES = "Reference images (*.png *.jpg *.jpeg *.webp)"
_KINDS = ("Character", "Object", "Clothing")
_SUGGESTIONS = (
    "Replace the selected person with the character in the reference. Preserve pose, movement and lighting.",
    "Replace the selected object with the referenced product. Match its size, perspective and shadows.",
    "Replace the selected clothing with the reference outfit. Preserve the wearer's face and movement.",
)


def _button(caption, function):
    button = QPushButton(caption)
    button.clicked.connect(function)
    return button


def _label(text, style="mutedLabel"):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setObjectName(style)
    return label


class _Signals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class _SwapJob(QRunnable):
    def __init__(self, render, title, temp):
        super().__init__()
        self.render, self.title, self.temp = render, title, temp
        self.signals = _Signals()
        self.cancel = Event()

    def run(self):
        try:
            path = self.render(self.signals.progress.emit, self.cancel.is_set)
        except Exception as exc:
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(path, "")
        finally:
            if self.temp:
                self.temp.cleanup()


class SwapPanel(QWidget):
    busy_changed = Signal(bool)
    backend_changed = Signal()
    video_ready = Signal(object, str)

    def __init__(self, output, port):
        super().__init__()
        self.output = output
        self._port = port
        self.video = self.mask = None
        self.refs = []
        self._job = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.inputs = QWidget()
        area = QHBoxLayout(self.inputs)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(12)
        layout.addWidget(self.inputs, 1)
        left = QFrame()
        left.setObjectName("card")
        area.addWidget(left, 1)
        main = QVBoxLayout(left)
        main.setContentsMargins(16, 14, 16, 14)
        top = QHBoxLayout()
        self.source_label = _label("Source video", "sectionTitle")
        top.addWidget(self.source_label, 1)
        self.meta = _label("")
        top.addWidget(self.meta)
        top.addWidget(_button("Choose video", self.browse_video))
        main.addLayout(top)
        self.viewer = SwapView()
        self.viewer.video_requested.connect(self.browse_video)
        self.viewer.metadata_changed.connect(self._metadata)
        self.viewer.mask_changed.connect(self._mask_changed)
        main.addWidget(self.viewer, 1)
        self.mask_bar = QWidget()
        masks = QHBoxLayout(self.mask_bar)
        masks.setContentsMargins(0, 4, 0, 2)
        self.mask_label = _label("Pause and draw a box around the subject.")
        masks.addWidget(self.mask_label, 1)
        masks.addWidget(_button("Load mask", self._pick_mask))
        masks.addWidget(_button("Clear", self._clear_mask))
        main.addWidget(self.mask_bar)
        main.addWidget(_label("Replacement instructions", "cardTitle"))
        self.prompt = QPlainTextEdit()
        self.prompt.setMinimumHeight(60)
        self.prompt.setMaximumHeight(90)
        self.prompt.setPlaceholderText("Describe the subject to replace and what should take its place.")
        main.addWidget(self.prompt)

        right = QFrame()
        right.setObjectName("card")
        right.setFixedWidth(354)
        area.addWidget(right)
        pane = QVBoxLayout(right)
        pane.setContentsMargins(5, 7, 5, 7)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        pane.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        settings = QVBoxLayout(content)
        settings.setContentsMargins(10, 6, 10, 4)
        settings.setSpacing(9)
        settings.addWidget(_label("Replace a subject", "sectionTitle"))
        self.backend = QComboBox()
        self.backend.addItems(["Local  ·  Wan VACE", "Cloud  ·  Genjutsu Object Swap"])
        settings.addWidget(self.backend)
        self.kind = QComboBox()
        self.kind.addItems(_KINDS)
        settings.addWidget(self.kind)
        self.selection = QComboBox()
        self.selection.addItems(["Draw a box or load a mask", "Detect by name  ·  SAM 3"])
        settings.addWidget(self.selection)
        self.target = QLineEdit()
        self.target.setPlaceholderText("Target in source, e.g. red backpack")
        settings.addWidget(self.target)
        self.selection.currentIndexChanged.connect(self._backend)
        self.ref_label = _label("", "cardTitle")
        settings.addWidget(self.ref_label)
        self.thumbs = QListWidget()
        self.thumbs.setViewMode(QListView.IconMode)
        self.thumbs.setMovement(QListView.Static)
        self.thumbs.setResizeMode(QListView.Adjust)
        self.thumbs.setIconSize(QSize(78, 64))
        self.thumbs.setGridSize(QSize(94, 80))
        self.thumbs.setFixedHeight(94)
        settings.addWidget(self.thumbs)
        actions = QHBoxLayout()
        actions.addWidget(_button("Add reference", self._pick_refs))
        actions.addWidget(_button("Remove", self._remove_ref))
        settings.addLayout(actions)
        self.output_label = _label("Output")
        settings.addWidget(self.output_label)
        self.frames = QComboBox()
        self.frames.addItems(["17 frames", "33 frames", "49 frames", "81 frames"])
        self.frames.setCurrentIndex(2)
        self.frames.currentIndexChanged.connect(self._metadata)
        settings.addWidget(self.frames)
        self.resolution = QComboBox()
        self.resolution.addItems(["480p", "720p", "1080p"])
        self.resolution.setCurrentIndex(1)
        settings.addWidget(self.resolution)
        self.hint = _label("")
        settings.addWidget(self.hint)
        settings.addStretch()
        bottom = QHBoxLayout()
        self.export = _button("Export API graph", self._export)
        bottom.addWidget(self.export)
        self.preview = _button("Check mask", lambda: self._submit(preview=True))
        bottom.addWidget(self.preview)
        self.status = _label("")
        self.status.setMinimumHeight(38)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bottom.addWidget(self.status, 1)
        self.stop_button = _button("Stop waiting", self.stop)
        self.stop_button.hide()
        bottom.addWidget(self.stop_button)
        self.submit = _button("", self._submit)
        self.submit.setObjectName("primaryButton")
        bottom.addWidget(self.submit)
        layout.addLayout(bottom)
        self.kind.currentIndexChanged.connect(self._set_instruction)
        self.backend.currentIndexChanged.connect(self._backend)
        self._set_instruction()
        self._backend()

    @property
    def cloud(self):
        return self.backend.currentIndex() == 1

    @property
    def detect(self):
        return not self.cloud and self.selection.currentIndex() == 1

    def _set_instruction(self):
        if self.prompt.toPlainText() in ("", *_SUGGESTIONS):
            self.prompt.setPlainText(_SUGGESTIONS[self.kind.currentIndex()])

    def _backend(self):
        self.mask_bar.setVisible(not self.cloud and not self.detect)
        self.selection.setVisible(not self.cloud)
        self.target.setVisible(self.detect)
        self.frames.setVisible(not self.cloud)
        self.resolution.setVisible(self.cloud)
        self.export.setVisible(not self.cloud)
        self.preview.setVisible(not self.cloud)
        self.viewer.set_mask_enabled(not self.cloud and not self.detect and self.mask is None)
        self.submit.setText("Review paid request" if self.cloud else "Replace locally")
        if self.cloud:
            self.hint.setText(
                "Uses Higgsfield credits. Supply a 4–30 second clip with at least 409,600 pixels per frame. "
                "Identify the target in the instructions. Local masks stay on this computer."
            )
            self.status.setText("Requires the optional Higgsfield client and HF_KEY. Review before upload.")
        elif self.detect:
            self.hint.setText("Enter a visible subject to detect in every frame. Several similar subjects "
                              "may be selected. For precise edits, supply a mask instead.")
            self.status.setText("Requires Wan VACE and sam3.1_multiplex_fp16.safetensors under checkpoints.")
        else:
            self.hint.setText(
                "A box stays fixed for the clip. For moving subjects, load a matching mask video. "
                "White marks areas to replace, black keeps the original. Only the first reference is used."
            )
            self.status.setText("Requires Wan 2.1 VACE 1.3B, UMT5 and Wan VAE in ComfyUI.")
        self._metadata()
        self._show_refs()
        self.backend_changed.emit()

    def _metadata(self):
        size = self.viewer.frame_size
        self.meta.setText(
            f"{size.width()} × {size.height()}   ·   {self.viewer.duration_ms / 1000:.1f} s"
            if size.isValid() and self.video else ""
        )
        if self.cloud:
            self.output_label.setText("Output resolution")
        else:
            width, height, length, fps = self._dimensions()
            self.output_label.setText(f"Start of clip  ·  {width} × {height}  ·  {length / fps:.1f} s")

    def _dimensions(self):
        size = self.viewer.frame_size
        w, h = (size.width(), size.height()) if not size.isEmpty() else (512, 288)
        scale = 512 / max(w, h)
        width, height = [max(16, round(v * scale / 16) * 16) for v in (w, h)]
        fps = self.viewer.fps if 1 <= self.viewer.fps <= 240 else 16.0
        length = (17, 33, 49, 81)[self.frames.currentIndex()]
        return width, height, length, fps

    def browse_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a source video", "", _VIDEO)
        if path:
            self.set_source(Path(path))

    def set_source(self, path):
        self.video = path
        self.source_label.setText(path.name if path else "Source video")
        self.viewer.set_result(None)
        self.viewer.set_video(path)
        self._clear_mask()

    def _clear_mask(self):
        self.mask = None
        self.viewer.clear_mask()
        self.viewer.set_mask_enabled(not self.cloud and not self.detect)
        self._mask_changed()

    def _mask_changed(self):
        if self.mask:
            self.mask_label.setText(self.mask.name)
        elif self.viewer.has_mask():
            self.mask_label.setText("Fixed box  ·  Drag to redraw the target.")
        else:
            self.mask_label.setText("Pause and draw a box around the subject.")

    def _pick_mask(self):
        name, _ = QFileDialog.getOpenFileName(self, "Load a black and white mask", "",
                                               "Mask image or video (*.png *.mp4 *.mov)")
        if name:
            self.mask = Path(name)
            self.viewer.set_mask_enabled(False)
            self._mask_changed()

    def _pick_refs(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select replacement images", "", _IMAGES)
        if not paths:
            return
        new = list(dict.fromkeys([*self.refs, *(Path(p) for p in paths)]))
        if len(new) > (8 if self.cloud else 1):
            self.status.setText("Choose up to eight references." if self.cloud else
                                "Remove the previous image and choose one local reference.")
            return
        self.refs = new
        self._show_refs()

    def _show_refs(self):
        self.thumbs.clear()
        for i, path in enumerate(self.refs):
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            size = reader.size()
            if not size.isEmpty():
                reader.setScaledSize(size.scaled(130, 100, Qt.KeepAspectRatio))
            item = QListWidgetItem(QIcon(QPixmap.fromImage(reader.read())), str(i + 1))
            item.setToolTip(path.name)
            self.thumbs.addItem(item)
        self.ref_label.setText(f"Reference images  ·  {len(self.refs)} / 8" if self.cloud
                               else "Reference image  ·  First image only")

    def _remove_ref(self):
        if self.refs:
            self.refs.pop(self.thumbs.currentRow())
            self._show_refs()

    def _validate(self, preview=False):
        if (not self.video or not self.video.is_file() or self.viewer.duration_ms <= 0
                or self.viewer.frame_size.isEmpty()):
            return "Choose a readable source clip and wait for it to load."
        if not preview and (not self.refs or any(not p.is_file() for p in self.refs)):
            return "Add a replacement image."
        size = self.viewer.frame_size
        width, height, length, fps = self._dimensions()
        if self.cloud:
            if self.viewer.duration_ms < 4000 or size.width() * size.height() < 409600:
                return "Genjutsu requires at least 4 seconds and 409,600 pixels per frame."
            if len(self.prompt.toPlainText()) > 10000:
                return "Shorten the replacement instructions to 10,000 characters."
            if not os.getenv("HF_KEY"):
                return "Set HF_KEY for the optional Genjutsu service and restart ModelDocker."
        else:
            if self.viewer.fps > 120:
                return "Choose a source video at 120 fps or below."
            if self.detect and not self.target.text().strip():
                return "Name the target to detect in the original video."
            if not self.detect and not self.mask and not self.viewer.has_mask():
                return "Draw a target box or load a black and white mask first."
            if (self.viewer.duration_ms / 1000 * fps) + 0.5 < length:
                return "Select fewer frames or use a longer source clip."
        return ""

    def _local_inputs(self, directory, preview=False):
        width, height, length, fps = self._dimensions()
        video = "source" + self.video.suffix.lower()
        ref = ""
        files = {video: self.video}
        if not preview:
            ref = "reference" + self.refs[0].suffix.lower()
            files[ref] = self.refs[0]
        mask_name = target = ""
        if self.detect:
            target = self.target.text().strip()
        else:
            mask = self.mask or directory / "target.png"
            if not self.mask:
                self.viewer.save_mask(mask)
            mask_name = "target" + mask.suffix.lower()
            files[mask_name] = mask
        graph = swap_graph(video, ref, mask_name, self.prompt.toPlainText().strip(),
                           width=width, height=height, length=length, fps=fps,
                           target=target, preview=preview)
        return graph, files

    def _export(self):
        error = self._validate()
        if error:
            self.status.setText(error)
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export a ComfyUI API graph", "swap.json", "JSON (*.json)")
        if not path:
            return
        try:
            target = Path(path)
            with TemporaryDirectory() as folder:
                graph, files = self._local_inputs(Path(folder))
                if not self.mask and not self.detect:
                    mask = target.with_name(target.stem + "-mask.png")
                    if mask.exists():
                        self.status.setText("A mask with that name exists. Choose a different graph filename.")
                        return
                    mask.write_bytes(files["target.png"].read_bytes())
                    files["target.png"] = mask
                for node in graph.values():
                    if node["class_type"] in ("LoadImage", "LoadImageMask", "LoadVideo"):
                        for key, value in node["inputs"].items():
                            if isinstance(value, str) and value in files:
                                node["inputs"][key] = files[value].name
                target.write_text(json.dumps(graph, indent=2), encoding="utf-8")
            self.status.setText("Saved API graph. Place the input media in ComfyUI/input.")
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(str(exc))

    def _submit(self, *, preview=False):
        if self._job or (preview and self.cloud):
            return
        error = self._validate(preview)
        if error:
            self.status.setText(error)
            return
        temp = None
        if self.cloud:
            video, refs = self.video, self.refs.copy()
            prompt, resolution = self.prompt.toPlainText().strip(), self.resolution.currentText()
            note = (
                f"Send {video.name}, {len(refs)} reference image(s) and your instructions to "
                f"Higgsfield Genjutsu at {resolution}? This uses paid API credits. "
                "Clips longer than 30 seconds are trimmed. Stopping the wait does not cancel the charge."
            )
            if QMessageBox.question(self, "Confirm paid upload", note,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return

            def render(progress, cancelled):
                return render_swap(video, refs, prompt, resolution, self.output, progress, cancelled)
        else:
            temp = TemporaryDirectory()
            try:
                graph, files = self._local_inputs(Path(temp.name), preview)
            except (ValueError, OSError, RuntimeError) as exc:
                temp.cleanup()
                self.status.setText(str(exc))
                return
            port = self._port.value()

            def render(progress, cancelled):
                return render_local(graph, None, self.output, port, progress, cancelled, media=files)

        title = ("Genjutsu" if self.cloud else "Wan VACE") + "  ·  " + self.kind.currentText()
        if preview:
            title = "Mask preview"
        self._job = _SwapJob(render, title, temp)
        self._job.signals.progress.connect(self.status.setText)
        self._job.signals.finished.connect(self._finished)
        self._busy(True)
        self.status.setText("Preparing replacement…")
        QThreadPool.globalInstance().start(self._job)

    def _busy(self, active):
        self.inputs.setEnabled(not active)
        self.submit.setEnabled(not active)
        self.export.setEnabled(not active)
        self.preview.setEnabled(not active)
        self.stop_button.setVisible(active)
        self.stop_button.setEnabled(active)
        self.busy_changed.emit(active)

    def stop(self):
        if self._job:
            self._job.cancel.set()
            self.stop_button.setEnabled(False)
            self.status.setText("Stopping the wait. An accepted job may still finish.")

    @Slot(object, str)
    def _finished(self, result, error):
        title = self._job.title
        self._job = None
        self._busy(False)
        if not result:
            self.status.setText(error)
            return
        self.viewer.set_result(result)
        self.video_ready.emit(result, title)
        self.status.setText(f"{title} saved locally and added to chat.")

    def reset_session(self):
        self.set_source(None)
        self.refs = []
        self.target.clear()
        self.selection.setCurrentIndex(0)
        self.kind.setCurrentIndex(0)
        self.prompt.setPlainText(_SUGGESTIONS[0])
        self.backend.setCurrentIndex(0)
        self._backend()
