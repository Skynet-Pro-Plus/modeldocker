"""Reference-guided video editing with opt-in cloud processing."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QSize, Signal, Slot, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from comfy_client import render_local
from genjutsu_client import MODES, list_restyle_presets, render_swap
from swap_workflow import swap_graph
from ui.swap_view import SwapView

_EXAMPLES = Path(__file__).resolve().parents[1] / "resources" / "camera" / "genjutsu_examples.json"
_CATALOG = json.loads(_EXAMPLES.read_text(encoding="utf-8"))
_MODE_TITLES = ("Object Swap", "Motion Transfer", "Restyle")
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
        examples = QHBoxLayout()
        self.examples = QComboBox()
        self.examples.addItem("Choose a Genjutsu example")
        for item in _CATALOG["recipes"]:
            self.examples.addItem(item["title"], item)
        self.examples.setToolTip("Public examples with original ModelDocker instructions")
        self.examples.setMinimumContentsLength(12)
        self.examples.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        examples.addWidget(self.examples, 1)
        self.links = QPushButton("View example")
        self.menu = QMenu(self.links)
        self.menu.aboutToShow.connect(self._example_links)
        self.links.setMenu(self.menu)
        examples.addWidget(self.links)
        self.apply_example = _button("Apply setup", self._apply_example)
        self.apply_example.setEnabled(False)
        self.examples.currentIndexChanged.connect(lambda index: self.apply_example.setEnabled(index > 0))
        examples.addWidget(self.apply_example)
        main.addLayout(examples)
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
        main.addWidget(_label("Editing instructions", "cardTitle"))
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
        settings.addWidget(_label("Video workflow", "sectionTitle"))
        self.backend = QComboBox()
        self.backend.addItems(["Local  ·  Wan VACE", "Cloud  ·  Genjutsu"])
        settings.addWidget(self.backend)
        self.operation = QComboBox()
        self.operation.addItems(_MODE_TITLES)
        settings.addWidget(self.operation)
        self.style = QComboBox()
        self.style.setMinimumContentsLength(14)
        self.style.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.style.addItem("Select a current style", "")
        self.refresh_styles = _button("Load styles from Higgsfield", self._load_styles)
        settings.addWidget(self.style)
        settings.addWidget(self.refresh_styles)
        self._catalog_task = None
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
        self.operation.currentIndexChanged.connect(self._operation_changed)
        self.backend.currentIndexChanged.connect(self._backend)
        self._set_instruction()
        self._backend()

    @property
    def cloud(self):
        return self.backend.currentIndex() == 1

    @property
    def mode(self):
        return MODES[self.operation.currentIndex()]

    @property
    def masked(self):
        return self.mode == "object-swap"

    @property
    def detect(self):
        return self.masked and not self.cloud and self.selection.currentIndex() == 1

    @property
    def max_refs(self):
        return (5 if self.mode == "restyle" else 8) if self.cloud else 1

    def _example_links(self):
        self.menu.clear()
        item = self.examples.currentData()

        def add_link(title, url):
            action = self.menu.addAction(title)
            action.triggered.connect(lambda _checked=False: QDesktopServices.openUrl(QUrl(url)))

        add_link("Open Genjutsu gallery", _CATALOG["gallery"])
        if not item:
            return
        if not item["posters"]:
            add_link("Open workflow guide", _CATALOG["article"])
            return
        for i, url in enumerate(item["posters"]):
            first = item["first_label"]
            other = "Variant" if first == "Result" else "Output"
            name = first if not i else f"{other} {i}"
            add_link(f"{name}  ·  poster", url)

    def _apply_example(self):
        item = self.examples.currentData()
        if not item:
            return
        previous = self.prompt.toPlainText().strip()
        known = set(_SUGGESTIONS) | {row["prompt"] for row in _CATALOG["recipes"]}
        if previous and previous not in known and QMessageBox.question(
                self, "Apply example", "Replace the current editing instructions?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.operation.setCurrentIndex(MODES.index(item["mode"]))
        self.kind.setCurrentText(item["subject"])
        self.prompt.setPlainText(item["prompt"])
        self.style.setCurrentIndex(0)
        self.viewer.set_result(None)
        self._backend()
        self.status.setText("Applied an editable reconstruction. Choose your own source and check the settings.")

    def _operation_changed(self):
        if self.prompt.toPlainText() in _SUGGESTIONS:
            self.prompt.clear()
        if self.masked:
            self._set_instruction()
        self._backend()

    def _load_styles(self):
        if self._catalog_task or self._job or not self.cloud or self.mode != "restyle":
            return
        self.status.setText("Reading current style names from Higgsfield. No media is sent.")
        self.refresh_styles.setEnabled(False)
        self._catalog_task = _SwapJob(lambda progress, cancelled: list_restyle_presets(), "", None)
        self._catalog_task.signals.finished.connect(self._styles_loaded)
        QThreadPool.globalInstance().start(self._catalog_task)

    @Slot(object, str)
    def _styles_loaded(self, items, error):
        self._catalog_task = None
        self.refresh_styles.setEnabled(True)
        if not self.cloud or self.mode != "restyle" or self._job:
            return
        self.style.clear()
        self.style.addItem("Select a current style", "")
        for item in items or []:
            self.style.addItem(item["name"], item["id"])
        self.status.setText(error or f"Loaded {len(items or [])} styles. Select one before rendering.")

    def _set_instruction(self):
        if self.prompt.toPlainText() in ("", *_SUGGESTIONS):
            self.prompt.setPlainText(_SUGGESTIONS[self.kind.currentIndex()])

    def _backend(self):
        local_mask = self.masked and not self.cloud
        self.mask_bar.setVisible(local_mask and not self.detect)
        self.selection.setVisible(local_mask)
        self.kind.setVisible(self.masked)
        self.style.setVisible(self.cloud and self.mode == "restyle")
        self.refresh_styles.setVisible(self.cloud and self.mode == "restyle")
        self.preview.setText("Check mask" if self.masked else "Preview edges")
        self.prompt.setPlaceholderText("Describe the target and replacement." if self.masked else
                                       "Describe the new scene, character or visual style.")
        self.target.setVisible(self.detect)
        self.frames.setVisible(not self.cloud)
        self.resolution.setVisible(self.cloud)
        self.export.setVisible(not self.cloud)
        self.preview.setVisible(not self.cloud)
        self.viewer.set_mask_enabled(local_mask and not self.detect and self.mask is None)
        self.submit.setText("Review paid request" if self.cloud else "Render locally")
        if self.cloud and self.mode == "restyle":
            self.hint.setText("Load a current style with HF_KEY. Character images are optional. "
                              "Choose a 4–30 second clip. Paid API credits apply.")
            self.status.setText("A recipe suggests a look. Select a live provider style separately.")
        elif self.cloud and not self.masked:
            self.hint.setText("Rebuild the scene from 1–8 references and a 4–30 second source. "
                              "The source guides timing and movement. Paid API credits apply.")
            self.status.setText("The cloud workflow requires the Higgsfield SDK and HF_KEY.")
        elif not self.masked:
            self.hint.setText("Local VACE follows the moving edges in the video. It can change the entire "
                              "frame. Fine contours guide restyling and coarser ones guide recasting.")
            self.status.setText("Check the edge preview without weights. A full render requires Wan VACE.")
        elif self.cloud:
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
        self.viewer.set_mask_enabled(self.masked and not self.cloud and not self.detect)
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
        if len(new) > self.max_refs:
            self.status.setText(f"Choose at most {self.max_refs} reference image(s) for this workflow.")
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
        caption = "Optional characters" if self.mode == "restyle" else "Reference images"
        self.ref_label.setText(f"{caption}  ·  {len(self.refs)} / {self.max_refs}")

    def _remove_ref(self):
        if self.refs:
            self.refs.pop(self.thumbs.currentRow())
            self._show_refs()

    def _validate(self, preview=False):
        if (not self.video or not self.video.is_file() or self.viewer.duration_ms <= 0
                or self.viewer.frame_size.isEmpty()):
            return "Choose a readable source clip and wait for it to load."
        if not preview:
            if len(self.refs) > self.max_refs:
                return f"Remove extra images. This workflow supports {self.max_refs} reference image(s)."
            if (not self.refs and self.mode != "restyle") or any(not p.is_file() for p in self.refs):
                return "Add a reference image."
            if self.mode == "restyle":
                if self.cloud and not self.style.currentData():
                    return "Load and select a current Higgsfield style first."
                if not self.cloud and not self.prompt.toPlainText().strip():
                    return "Describe a visual style for the local render."
        size = self.viewer.frame_size
        width, height, length, fps = self._dimensions()
        if self.cloud:
            if self.viewer.duration_ms < 4000:
                return "Genjutsu requires at least four seconds of video."
            if self.masked and size.width() * size.height() < 409600:
                return "Object Swap requires at least 409,600 pixels per frame."
            if len(self.prompt.toPlainText()) > 10000:
                return "Shorten the replacement instructions to 10,000 characters."
            if not os.getenv("HF_KEY"):
                return "Set HF_KEY for the optional Genjutsu service and restart ModelDocker."
        else:
            if self.viewer.fps > 120:
                return "Choose a source video at 120 fps or below."
            if self.detect and not self.target.text().strip():
                return "Name the target to detect in the original video."
            if self.masked and not self.detect and not self.mask and not self.viewer.has_mask():
                return "Draw a target box or load a black and white mask first."
            if (self.viewer.duration_ms / 1000 * fps) + 0.5 < length:
                return "Select fewer frames or use a longer source clip."
        return ""

    def _local_inputs(self, directory, preview=False):
        width, height, length, fps = self._dimensions()
        video = "source" + self.video.suffix.lower()
        ref = ""
        files = {video: self.video}
        if not preview and self.refs:
            ref = "reference" + self.refs[0].suffix.lower()
            files[ref] = self.refs[0]
        mask_name = target = ""
        if self.detect:
            target = self.target.text().strip()
        elif self.masked:
            mask = self.mask or directory / "target.png"
            if not self.mask:
                self.viewer.save_mask(mask)
            mask_name = "target" + mask.suffix.lower()
            files[mask_name] = mask
        graph = swap_graph(video, ref, mask_name, self.prompt.toPlainText().strip(),
                           width=width, height=height, length=length, fps=fps,
                           target=target, preview=preview, mode=self.mode)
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
                if self.masked and not self.mask and not self.detect:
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
        mode, operation = self.mode, self.operation.currentText()
        if self.cloud:
            video, refs = self.video, self.refs.copy()
            prompt, resolution = self.prompt.toPlainText().strip(), self.resolution.currentText()
            preset_id = self.style.currentData() if mode == "restyle" else ""
            style_name = f" ({self.style.currentText()})" if preset_id else ""
            note = (
                f"Send {video.name}, {len(refs)} reference image(s) and your instructions to "
                f"Higgsfield Genjutsu {operation}{style_name} at {resolution}? This uses paid API credits. "
                "Clips longer than 30 seconds are trimmed. Stopping the wait does not cancel the charge."
            )
            if QMessageBox.question(self, "Confirm paid upload", note,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return

            def render(progress, cancelled):
                return render_swap(video, refs, prompt, resolution, self.output, progress, cancelled,
                                   mode=mode, preset_id=preset_id)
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

        title = ("Genjutsu" if self.cloud else "Wan VACE") + "  ·  " + operation
        if preview:
            title = "Mask preview" if self.masked else "Edge preview"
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
        self.examples.setCurrentIndex(0)
        self.style.setCurrentIndex(0)
        self.operation.setCurrentIndex(0)
        self.target.clear()
        self.selection.setCurrentIndex(0)
        self.kind.setCurrentIndex(0)
        self.prompt.setPlainText(_SUGGESTIONS[0])
        self.backend.setCurrentIndex(0)
        self._backend()
