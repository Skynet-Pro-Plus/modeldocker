"""Headless camera UI tests with isolated settings and no provider calls."""
import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from camera_studio import MOVES, camera_prompt
from openrouter_client import ModelInfo
from ui.motion_browser import motion_frame
from ui.main_window import ModelDockerMainWindow


class CameraUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        with patch.object(ModelDockerMainWindow, "_startup_auth_and_load", lambda s: None):
            self.window = ModelDockerMainWindow()
            self.window.show()
            self.app.processEvents()
        self.addCleanup(self.window.close)
        self.composer = self.window.composer

    def dialog(self):
        self.window.title_bar.workspace_tabs.setCurrentIndex(1)
        dialog = self.window.studio
        dialog.load_draft("Scene", self.root / "frame.png")
        self.app.processEvents()
        return dialog

    def test_local_launch_and_button_without_key(self):
        with patch.object(ModelDockerMainWindow, "_startup_auth_and_load") as auth:
            local = ModelDockerMainWindow(camera_start=True)
            self.app.processEvents()
            self.assertIs(local.workspaces.currentWidget(), local.studio)
            auth.assert_not_called()
            local.close()
        self.assertTrue(self.composer.camera_btn.isVisible())
        self.composer.input_edit.setPlainText("Scene draft")
        self.composer.camera_btn.click()
        self.assertTrue(self.window.studio.isVisible())
        self.assertEqual(self.window.studio.scene.toPlainText(), "Scene draft")
        self.assertEqual(self.composer.get_input_text(), "Scene draft")

    def test_gallery_selection_and_tab_state(self):
        studio = self.dialog()
        self.assertEqual(set(studio.browser.tiles), set(MOVES))
        for move in MOVES:
            self.assertFalse(motion_frame(move, 4).isNull(), move)
        studio.browser.search.setText("crane")
        self.assertTrue(studio.browser.tiles["Dolly In"].isHidden())
        studio.browser.tiles["Crane Up"].click()
        self.assertEqual(studio.move.currentText(), "Crane Up")
        self.assertEqual(studio.monitor.stack.currentIndex(), 0)
        self.window.title_bar.workspace_tabs.setCurrentIndex(0)
        self.window.title_bar.workspace_tabs.setCurrentIndex(1)
        self.assertEqual(studio.move.currentText(), "Crane Up")
        self.assertEqual(studio.scene.toPlainText(), "Scene")
        self.window._on_new_session()
        self.assertEqual(studio.scene.toPlainText(), "")
        self.assertIsNone(studio.image)

    def test_prompt_tool_prepares_text_without_sending(self):
        studio = self.dialog()
        studio.tools.setCurrentIndex(3)
        studio.second.setCurrentText("Crane Up")
        expected = camera_prompt(camera_prompt("Scene", "Dolly In"), "Crane Up")
        self.assertEqual(studio.combined.toPlainText(), expected)
        studio.run_btn.click()
        self.assertEqual(self.composer.get_input_text(), expected)
        self.assertEqual(self.window.workspaces.currentIndex(), 0)
        self.assertFalse(self.window.session.messages)

    def test_save_workflow_and_missing_input(self):
        dialog = self.dialog()
        self.assertFalse(dialog.second.isVisible())
        dialog.tools.setCurrentIndex(1)
        self.assertTrue(dialog.second.isVisible())
        dialog.second.setCurrentText("Crane Up")
        self.assertTrue(dialog.second_strength.isEnabled())
        target = self.root / "demo.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            dialog.save.click()
        nodes = {n["id"]: n for n in json.loads(target.read_text(encoding="utf-8"))["nodes"]}
        self.assertEqual(nodes[52]["widgets_values"][0], "frame.png")
        self.assertEqual(nodes[63]["widgets_values"][2], "Crane Up")
        dialog._set_image(None)
        dialog.run_btn.click()
        self.assertIn("first frame", dialog.status.text())
        self.assertIsNone(dialog._job)

    def test_subject_swap_mask_and_target_selection(self):
        studio = self.window.studio
        self.window.title_bar.workspace_tabs.setCurrentIndex(1)
        studio.tools.setCurrentIndex(4)
        panel = studio.swap
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.cloud)
        self.assertTrue(studio.port.isVisible())
        panel.video = self.root / "shot.mp4"
        panel.viewer.source.frame = QImage(640, 360, QImage.Format_RGB32)
        panel.viewer.source.selection = QRectF(0.25, 0.25, 0.5, 0.5)
        graph, files = panel._local_inputs(self.root, preview=True)
        self.assertEqual(set(files), {"source.mp4", "target.png"})
        self.assertNotIn("51", graph)
        self.assertNotIn("56", graph)
        mask = QImage(str(files["target.png"]))
        self.assertEqual(mask.pixelColor(0, 0).red(), 0)
        self.assertEqual(mask.pixelColor(320, 180).red(), 255)
        panel.selection.setCurrentIndex(1)
        panel.target.setText("red bicycle")
        panel.refs = [self.root / "bike.png"]
        graph, files = panel._local_inputs(self.root)
        self.assertEqual(graph["21"]["inputs"]["text"], "red bicycle")
        self.assertEqual(set(files), {"source.mp4", "reference.png"})
        panel.backend.setCurrentIndex(1)
        self.assertFalse(studio.port.isVisible())
        self.assertFalse(panel.preview.isVisible())
        self.assertFalse(panel.target.isVisible())
        self.window._on_new_session()
        self.assertIsNone(panel.video)
        self.assertFalse(panel.refs)
        self.assertFalse(panel.cloud)

    def test_example_picker_routes_modes_without_uploads(self):
        studio = self.window.studio
        self.window.title_bar.workspace_tabs.setCurrentIndex(1)
        studio.tools.setCurrentIndex(4)
        panel = studio.swap
        with patch("ui.swap_panel.render_swap") as cloud, patch("ui.swap_panel.render_local") as local:
            for i in range(1, panel.examples.count()):
                panel.examples.setCurrentIndex(i)
                item = panel.examples.currentData()
                panel.apply_example.click()
                self.assertEqual(panel.mode, item["mode"])
                self.assertEqual(panel.prompt.toPlainText(), item["prompt"])
                self.assertEqual(panel.mask_bar.isVisible(), panel.masked)
                panel._example_links()
                self.assertGreaterEqual(len(panel.menu.actions()), 2)
            self.assertEqual(panel.mode, "restyle")
            panel.backend.setCurrentIndex(1)
            self.assertTrue(panel.style.isVisible())
            self.assertFalse(panel.mask_bar.isVisible())
            self.assertFalse(panel.preview.isVisible())
            cloud.assert_not_called()
            local.assert_not_called()

    def test_paid_swap_requires_explicit_confirmation(self):
        panel = self.window.studio.swap
        panel.backend.setCurrentIndex(1)
        panel.video = self.root / "example.mp4"
        panel.refs = [self.root / "subject.png"]
        with patch.object(panel, "_validate", return_value=""), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question, \
                patch("ui.swap_panel.render_swap") as cloud:
            panel.submit.click()
            question.assert_called_once()
            self.assertEqual(question.call_args.args[-1], QMessageBox.No)
            self.assertIsNone(panel._job)
            cloud.assert_not_called()

    def test_preview_worker_keeps_local_video_out_of_chat_requests(self):
        dialog = self.dialog()
        dialog.tools.setCurrentIndex(2)
        self.assertFalse(dialog.source.isVisible())
        with patch("ui.studio.render_local", return_value=self.root / "preview.mp4") as render, \
                patch.object(dialog.monitor, "set_result") as display:
            dialog.run_btn.click()
            self.assertFalse(self.window.title_bar.session_combo.isEnabled())
            deadline = time.monotonic() + 5
            while dialog._job and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.assertIsNone(dialog._job)
            graph, image, output, port, *_ = render.call_args.args
            self.assertIsNone(image)
            self.assertEqual((output, port), (self.window.generated_video_dir, 8188))
            display.assert_called_once_with(self.root / "preview.mp4")
            self.assertTrue(self.window.title_bar.session_combo.isEnabled())
            self.assertNotIn("52", graph)
            self.assertNotIn("Scene", graph["63"]["inputs"]["scene"])
        self.assertTrue(self.window.session.messages[-1]["_local_video"])
        self.assertEqual(self.window._messages_for_request(), [])
        self.assertTrue(dialog.run_btn.isEnabled())

    def test_openrouter_video_direction_is_optional_and_applied_once(self):
        model = ModelInfo("test/video", "Test", "Example", output_modalities=["text", "video"])
        self.window.client = Mock()
        self.composer.update_for_model(model)
        menu = self.composer.video_options_menu
        self.assertEqual(menu.camera_combo.count(), len(MOVES) + 1)
        self.assertFalse(self.composer.is_video_output_requested())
        for move in ("Dolly In", ""):
            self.composer.input_edit.setPlainText("Scene")
            if move:
                menu.camera_combo.setCurrentText(move)
                menu.camera_combo.activated.emit(menu.camera_combo.currentIndex())
            else:
                menu.request_check.setChecked(True)
            self.assertTrue(self.composer.is_video_output_requested())
            with patch.object(self.window, "_active_model", return_value=model), \
                    patch.object(self.window, "_run_video_worker") as video:
                self.window._send_message()
            self.assertEqual(video.call_args.args[1], camera_prompt("Scene", move))
            self.assertFalse(self.composer.is_video_output_requested())
            self.assertEqual(menu.camera_combo.currentData(), "")


if __name__ == "__main__":
    unittest.main()
