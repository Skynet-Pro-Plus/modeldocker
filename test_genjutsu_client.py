"""Offline checks for the optional paid API. All credentials, uploads and HTTP are fake."""
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

import genjutsu_client as swap


class SwapTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "input.mp4"
        self.image = self.root / "ref.png"
        self.video.write_bytes(b"\x00\x00\x00\x18ftypisom")
        self.image.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.output = self.root / "results"
        self.data = b"\x00\x00\x00\x18ftypisom" + b"0" * 100000
        self.job_code = 200
        self.url = "https://media.example.com/output.mp4?signature=private"
        self.sdk = SimpleNamespace(**{
            name: type(name, (), {}) for name in
            ("Queued", "InProgress", "Failed", "Completed", "Cancelled", "NSFW")
        })
        self.sdk.upload_file = Mock(side_effect=lambda p: f"https://media.example.com/{p.name}")
        self.sdk.status = Mock(return_value=self.sdk.Completed())
        self.sdk.result = Mock(side_effect=lambda **kwargs: {"video": {"url": self.url}})
        self.progress = Mock()
        self.requests = []
        client = httpx.Client

        def fake_client(**kwargs):
            return client(transport=httpx.MockTransport(self.handle), **kwargs)

        for context in (
            patch.dict("os.environ", {"HF_KEY": "fake:credential", "SSLKEYLOGFILE": ""}),
            patch.dict(sys.modules, {"higgsfield_client": self.sdk}),
            patch.object(swap.httpx, "Client", side_effect=fake_client),
            patch.object(swap.time, "sleep"),
        ):
            context.start()
            self.addCleanup(context.stop)

    def handle(self, request):
        self.requests.append(request)
        if request.method == "POST":
            return httpx.Response(self.job_code, json={"request_id": "job-123"})
        return httpx.Response(200, content=self.data)

    def run_swap(self, **extra):
        args = dict(video=self.video, references=[self.image], prompt="Change the cup",
                    resolution="720p", output_dir=self.output, progress=self.progress,
                    cancelled=lambda: False)
        return swap.render_swap(**{**args, **extra})

    def test_request_shape_and_download(self):
        self.sdk.status.side_effect = [self.sdk.Queued(), self.sdk.InProgress(), self.sdk.Completed()]
        path = self.run_swap()
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(path.suffix, ".mp4")
        self.assertEqual(self.sdk.upload_file.call_count, 2)
        self.sdk.result.assert_called_once_with(request_id="job-123")
        post, download = self.requests
        self.assertEqual(str(post.url), "https://api.higgsfield.ai/higgsfield/genjutsu/object-swap/v1.0")
        self.assertEqual(post.headers["Authorization"], "Key fake:credential")
        self.assertEqual(json.loads(post.content), {
            "video_url": "https://media.example.com/input.mp4",
            "image_urls": ["https://media.example.com/ref.png"],
            "prompt": "Change the cup", "resolution": "720p",
        })
        self.assertNotIn("Authorization", download.headers)
        self.assertEqual(str(download.url), self.url)
        self.assertNotIn("private", str(self.progress.call_args_list))

    def test_motion_transfer_has_its_own_route(self):
        self.run_swap(mode="motion-transfer")
        post = self.requests[0]
        self.assertTrue(str(post.url).endswith("/genjutsu/motion-transfer/v1.0"))
        self.assertNotIn("preset_id", json.loads(post.content))

    def test_live_style_validation_before_upload(self):
        style_id = "14121314-5454-4242-8989-123456789101"
        with patch.object(swap, "list_restyle_presets", return_value=[]):
            with self.assertRaises(swap.SwapError):
                self.run_swap(mode="restyle", preset_id=style_id, references=[])
        self.sdk.upload_file.assert_not_called()
        with patch.object(swap, "list_restyle_presets", return_value=[{"id": style_id}]):
            self.run_swap(mode="restyle", preset_id=style_id, references=[])
        self.assertEqual(self.sdk.upload_file.call_count, 1)
        post = self.requests[0]
        self.assertTrue(str(post.url).endswith("/genjutsu/restyle/v1.0"))
        self.assertEqual(json.loads(post.content)["preset_id"], style_id)
        self.assertEqual(json.loads(post.content)["image_urls"], [])

    def test_catalog_request_has_no_media(self):
        style = {"id": "14121314-5454-4242-8989-123456789101", "name": "Test"}
        with patch.object(self, "handle", return_value=httpx.Response(200, json={"items": [style]})) as send:
            self.assertEqual(swap.list_restyle_presets(), [style])
        request = send.call_args.args[0]
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url), swap.STYLES)
        self.assertFalse(request.content)
        self.sdk.upload_file.assert_not_called()

    def test_invalid_mode_and_wrong_preset_usage(self):
        for kwargs in ({"mode": "unknown"}, {"mode": "restyle"}, {"mode": "motion-transfer", "preset_id": "bad"},
                       {"mode": "restyle", "preset_id": "bad", "references": [self.image] * 6}):
            with self.assertRaises(swap.SwapError):
                self.run_swap(**kwargs)
        self.sdk.upload_file.assert_not_called()

    def test_validation_before_any_upload(self):
        for kwargs in ({"references": []}, {"references": [self.image] * 9},
                       {"resolution": "4k"}, {"prompt": "a" * 10001},
                       {"references": [self.image, self.video]}, {"video": self.image}):
            with self.subTest(kwargs=list(kwargs)), self.assertRaises(swap.SwapError):
                self.run_swap(**kwargs)
        self.sdk.upload_file.assert_not_called()

    def test_optional_setup_and_stop_before_upload(self):
        with patch.dict("os.environ", {"HF_KEY": ""}), self.assertRaisesRegex(swap.SwapError, "HF_KEY"):
            self.run_swap()
        with patch.dict(sys.modules, {"higgsfield_client": None}), self.assertRaisesRegex(
            swap.SwapError, "pip install"
        ):
            self.run_swap()
        with self.assertRaisesRegex(swap.SwapError, "Stopped"):
            self.run_swap(cancelled=lambda: True)
        self.sdk.upload_file.assert_not_called()

    def test_stop_between_uploads_prevents_submission(self):
        with self.assertRaisesRegex(swap.SwapError, "Stopped"):
            self.run_swap(cancelled=lambda: self.sdk.upload_file.called)
        self.assertEqual(self.sdk.upload_file.call_count, 1)
        self.assertFalse(self.requests)

    def test_ambiguous_failure_never_resubmits(self):
        self.job_code = 502
        with self.assertRaisesRegex(swap.SwapError, "request history"):
            self.run_swap()
        self.assertEqual(len(self.requests), 1)
        self.sdk.status.assert_not_called()

    def test_terminal_failure_never_fetches_result(self):
        for failed in (self.sdk.Failed, self.sdk.NSFW, self.sdk.Cancelled):
            self.sdk.status.return_value = failed()
            with self.assertRaisesRegex(swap.SwapError, failed.__name__):
                self.run_swap()
        self.sdk.result.assert_not_called()

    def test_invalid_media_and_size_limit_leave_no_partial_files(self):
        self.data = b"not a movie"
        with self.assertRaisesRegex(swap.SwapError, "MP4"):
            self.run_swap()
        with patch.object(swap, "_MAX_OUTPUT", 3), self.assertRaisesRegex(swap.SwapError, "limit"):
            self.run_swap()
        self.assertFalse(list(self.output.iterdir()))

    def test_untrusted_or_non_https_url_is_never_downloaded(self):
        for self.url in ("http://example.com/x", "https://key@example.com/x",
                         "https://127.0.0.1/x", "file:///video.mp4"):
            with self.assertRaises(swap.SwapError):
                self.run_swap()
        self.assertTrue(all(req.method == "POST" for req in self.requests))

    def test_errors_do_not_include_secret_or_signed_urls(self):
        self.sdk.upload_file.side_effect = RuntimeError("fake:credential " + self.url)
        with self.assertRaises(swap.SwapError) as caught:
            self.run_swap()
        self.assertNotIn("fake:credential", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
