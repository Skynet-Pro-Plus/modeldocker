"""Offline tests for the local ComfyUI interface. No weights or server required."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from comfy_client import ComfyError, RenderCancelled, render_local


def loader(field, options):
    return {"input": {"required": {field: options}}}


class LocalRenderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "videos"
        self.frame = Path(temp.name) / "original.jpg"
        self.frame.write_bytes(b"example input")
        self.graph = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan.safetensors"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "t5.safetensors"}},
            "52": {"class_type": "LoadImage", "inputs": {"image": "placeholder.png"}},
            "59": {"class_type": "SaveVideo", "inputs": {}},
        }
        self.info = {
            "UNETLoader": loader("unet_name", [["wan.safetensors"]]),
            "CLIPLoader": loader("clip_name", ["COMBO", {"options": ["t5.safetensors"]}]),
            "LoadImage": {}, "CameraStudyPreview": {}, "SaveVideo": {},
        }
        self.files = [{"filename": "result.mp4", "subfolder": "camera", "type": "output"}]
        self.history = {"job": {"outputs": {"59": {"images": self.files}}}}
        self.video = b"\x00\x00\x00\x18ftypisom"
        self.requests = []

    def server(self, request):
        self.assertEqual((request.url.scheme, request.url.host, request.url.port),
                         ("http", "127.0.0.1", 8188))
        self.assertNotIn("authorization", request.headers)
        route = request.url.path
        self.requests.append(route)
        if route == "/object_info":
            return httpx.Response(200, json=self.info)
        if route == "/upload/image":
            self.assertIn(self.frame.read_bytes(), request.content)
            self.assertNotIn(self.frame.name.encode(), request.content)
            self.assertRegex(request.content, rb'filename="modeldocker_[0-9a-f]{32}\.jpg"')
            return httpx.Response(200, json={"name": "uploaded.jpg"})
        if route == "/prompt":
            self.sent = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "job"})
        if route == "/history/job":
            return httpx.Response(200, json=self.history)
        if route == "/view":
            self.assertEqual(dict(request.url.params), self.files[0])
            return httpx.Response(200, content=self.video)
        self.fail(f"Unexpected request {route}")

    def render(self, server=None, cancelled=lambda: False, port=8188):
        return render_local(self.graph, self.frame, self.out, port, lambda message: None,
                            cancelled, transport=httpx.MockTransport(server or self.server))

    def test_swap_uploads_only_loaders_after_preflight(self):
        video = self.frame.with_suffix(".mp4")
        video.write_bytes(self.video)
        self.info.update({"LoadVideo": {}, "CLIPTextEncode": {}})
        graph = {
            "50": {"class_type": "LoadVideo", "inputs": {"file": "video.mp4"}},
            "51": {"class_type": "LoadImage", "inputs": {"image": "ref.jpg"}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "ref.jpg"}},
            "59": self.graph["59"],
        }
        files = {"video.mp4": video, "ref.jpg": self.frame}
        uploads = []

        def handler(request):
            if request.url.path == "/upload/image":
                self.assertIn("/object_info", self.requests)
                uploads.append(request.content)
                return httpx.Response(200, json={"name": f"remote{len(uploads)}"})
            return self.server(request)

        render_local(graph, None, self.out, 8188, lambda _: None, lambda: False,
                     media=files, transport=httpx.MockTransport(handler))
        self.assertEqual(len(uploads), 2)
        self.assertIn(self.video, uploads[0])
        self.assertEqual(self.sent["50"]["inputs"]["file"], "remote1")
        self.assertEqual(self.sent["51"]["inputs"]["image"], "remote2")
        self.assertEqual(self.sent["6"]["inputs"]["text"], "ref.jpg")
        self.assertEqual(graph["51"]["inputs"]["image"], "ref.jpg")

    def test_renders_once_after_waiting_and_preserves_graph(self):
        def pending(request):
            if request.url.path == "/history/job" and "/history/job" not in self.requests:
                self.requests.append(request.url.path)
                return httpx.Response(200, json={})
            return self.server(request)

        with patch("comfy_client.time.sleep"):
            output = self.render(pending)
        self.assertEqual(self.requests, ["/object_info", "/upload/image", "/prompt",
                                         "/history/job", "/history/job", "/view"])
        self.assertEqual(self.sent["52"]["inputs"]["image"], "uploaded.jpg")
        self.assertEqual(self.graph["52"]["inputs"]["image"], "placeholder.png")
        self.assertEqual(output.read_bytes(), self.video)
        self.assertEqual(output.parent, self.out)
        self.assertNotEqual(output.name, "result.mp4")

    def test_preview_skips_upload_and_saves_unique_videos(self):
        self.graph = {"42": {"class_type": "CameraStudyPreview", "inputs": {}},
                      "59": self.graph["59"]}
        self.history["job"]["outputs"]["59"] = {"gifs": self.files}
        self.assertNotEqual(self.render(), self.render())
        self.assertNotIn("/upload/image", self.requests)

    def test_missing_nodes_and_weights_prevent_upload(self):
        self.info["UNETLoader"] = loader("unet_name", [[]])
        with self.assertRaisesRegex(ComfyError, "wan.safetensors"):
            self.render()
        self.graph["42"] = {"class_type": "CameraStudyRig", "inputs": {}}
        with self.assertRaisesRegex(ComfyError, "camera_study"):
            self.render()
        self.assertEqual(self.requests, ["/object_info", "/object_info"])

    def test_stop_waiting_does_not_interrupt_queue(self):
        self.history = {}
        with patch("comfy_client.time.sleep"), self.assertRaises(RenderCancelled):
            self.render(cancelled=lambda: "/history/job" in self.requests)
        self.assertEqual(self.requests[-1], "/history/job")

    def test_render_error_prevents_download(self):
        self.history["job"]["status"] = {
            "status_str": "error", "messages": [["execution_error", {"exception_message": "OOM"}]]}
        with self.assertRaisesRegex(ComfyError, "OOM"):
            self.render()
        self.assertNotIn("/view", self.requests)

    def test_rejected_prompt_is_not_retried(self):
        def reject(request):
            if request.url.path == "/prompt":
                self.requests.append("/prompt")
                return httpx.Response(400, json={"error": {"details": "Invalid input"}})
            return self.server(request)

        with self.assertRaisesRegex(ComfyError, "Invalid input"):
            self.render(reject)
        self.assertEqual(self.requests, ["/object_info", "/upload/image", "/prompt"])

    def test_cancel_download_removes_partial_file(self):
        with self.assertRaises(RenderCancelled):
            self.render(cancelled=lambda: "/view" in self.requests)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_bad_download_leaves_no_files(self):
        self.video = b"<html>Error</html>"
        with self.assertRaisesRegex(ComfyError, "invalid MP4"):
            self.render()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_invalid_port_and_redirect_are_rejected(self):
        with self.assertRaisesRegex(ComfyError, "port"):
            self.render(port="8188@external.invalid")
        with self.assertRaisesRegex(ComfyError, "HTTP 302"):
            self.render(lambda request: httpx.Response(302, headers={"Location": "https://external.invalid/"}))

    def test_connection_error_includes_local_address(self):
        def disconnected(request):
            raise httpx.ConnectError("offline", request=request)

        with self.assertRaisesRegex(ComfyError, "127.0.0.1:8188"):
            self.render(disconnected)

    def test_real_client_ignores_unwritable_tls_log(self):
        # Cancel after transport initialization but before the first request.
        with patch.dict("os.environ", SSLKEYLOGFILE=str(self.out / "missing" / "keys.log")):
            with self.assertRaises(RenderCancelled):
                render_local(self.graph, self.frame, self.out, 8188, lambda text: None, lambda: True)


if __name__ == "__main__":
    unittest.main()
