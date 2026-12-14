"""Headless camera UI tests with isolated settings and no provider calls."""
import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog

from camera_studio import MOVES, camera_prompt
from openrouter_client import ModelInfo
from ui.dialogs.camera import CameraStudioDialog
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
        dialog = CameraStudioDialog(
            self.window, self.window.theme_manager.palette, self.root,
            "Scene", self.root / "frame.png",
        )
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_local_launch_and_button_without_key(self):
        with patch.object(ModelDockerMainWindow, "_startup_auth_and_load") as auth, \
                patch.object(ModelDockerMainWindow, "_open_camera_studio") as open_camera:
            local = ModelDockerMainWindow(camera_start=True)
            self.app.processEvents()
            open_camera.assert_called_once()
            auth.assert_not_called()
            local.close()
        self.assertTrue(self.composer.camera_btn.isVisible())
        self.composer.input_edit.setPlainText("Scene draft")
        with patch("ui.main_window.CameraStudioDialog") as studio:
            self.composer.camera_btn.click()
            studio.return_value.exec.assert_called_once()
            self.assertEqual(studio.call_args.args[-2:], ("Scene draft", None))
        self.assertEqual(self.composer.get_input_text(), "Scene draft")

    def test_save_workflow_and_missing_input(self):
        dialog = self.dialog()
        self.assertFalse(dialog.second.isEnabled())
        dialog.engine.setCurrentIndex(1)
        self.assertTrue(dialog.second.isEnabled())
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

    def test_preview_worker_keeps_local_video_out_of_chat_requests(self):
        dialog = self.dialog()
        dialog.engine.setCurrentIndex(2)
        self.assertFalse(dialog.source.isVisible())
        dialog.video_ready.connect(self.window._add_camera_video)
        with patch("ui.dialogs.camera.render_local", return_value=self.root / "preview.mp4") as render:
            dialog.run_btn.click()
            deadline = time.monotonic() + 5
            while dialog._job and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.assertIsNone(dialog._job)
            graph, image, output, port, *_ = render.call_args.args
            self.assertIsNone(image)
            self.assertEqual((output, port), (self.root, 8188))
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
