"""Offline graph contracts. No model files or ComfyUI installation required."""
import json
import unittest

from swap_workflow import SAM_MODEL, VACE_MODEL, swap_graph


def sample(mask="__mask__.png", **kwargs):
    return swap_graph("__video__.mp4", "__image__.png", mask, "A red panda", **kwargs)


class SwapGraphTests(unittest.TestCase):
    def test_connected_json_graph_for_all_mask_modes(self):
        for graph in (sample(), sample("mask.mp4"), sample("", target="cat")):
            self.assertEqual(json.loads(json.dumps(graph)), graph)
            seen = set()
            active = set()

            def walk(node):
                self.assertNotIn(node, active)
                if node in seen:
                    return
                active.add(node)
                for value in graph[node]["inputs"].values():
                    if isinstance(value, list):
                        self.assertEqual(len(value), 2)
                        self.assertIsInstance(value[1], int)
                        walk(value[0])
                active.remove(node)
                seen.add(node)

            walk("59")
            self.assertEqual(seen, set(graph))
            self.assertNotIn("52", graph)
            self.assertEqual(graph["59"]["class_type"], "SaveVideo")
            self.assertEqual(graph["37"]["inputs"]["unet_name"], VACE_MODEL)
            self.assertEqual(graph["50"]["inputs"]["file"], "__video__.mp4")
            self.assertEqual(graph["51"]["inputs"]["image"], "__image__.png")

    def test_single_mask_repeated_after_resizing(self):
        graph = sample(length=33, width=288, height=512, fps=24)
        self.assertEqual(graph["53"]["inputs"]["image"], "__mask__.png")
        self.assertEqual(graph["18"]["class_type"], "RepeatImageBatch")
        self.assertEqual(graph["18"]["inputs"], {"image": ["16", 0], "amount": 33})
        for node in ("13", "14", "16"):
            inputs = graph[node]["inputs"]
            self.assertEqual((inputs["target_width"], inputs["target_height"]), (288, 512))
        self.assertAlmostEqual(graph["10"]["inputs"]["duration"], 33 / 24)
        self.assertFalse(graph["10"]["inputs"]["strict_duration"])
        self.assertEqual(graph["58"]["inputs"]["fps"], ["11", 2])
        self.assertEqual(graph["58"]["inputs"]["audio"], ["11", 1])

    def test_animated_mask_limits_output_to_shorter_clip(self):
        graph = sample("tracking.MP4", length=81, fps=30)
        self.assertEqual(graph["53"]["class_type"], "LoadVideo")
        self.assertEqual(graph["53"]["inputs"]["file"], "tracking.MP4")
        self.assertEqual(graph["15"]["inputs"]["duration"], graph["10"]["inputs"]["duration"])
        self.assertEqual(graph["19"]["inputs"]["image"], ["18", 0])
        self.assertEqual(graph["20"]["inputs"]["length"], ["19", 2])
        self.assertEqual(graph["33"]["inputs"]["destination"], ["20", 0])
        self.assertNotIn("RepeatImageBatch", {node["class_type"] for node in graph.values()})

    def test_text_detection_replaces_mask_file(self):
        graph = sample("", target="  red car  ")
        self.assertNotIn("53", graph)
        self.assertEqual(graph["20"]["inputs"]["ckpt_name"], SAM_MODEL)
        self.assertEqual(graph["21"]["inputs"], {"clip": ["20", 1], "text": "red car"})
        self.assertEqual(graph["22"]["class_type"], "SAM3_Detect")
        self.assertEqual(graph["22"]["inputs"]["conditioning"], ["21", 0])
        self.assertFalse(graph["22"]["inputs"]["individual_masks"])

    def test_reference_trim_and_original_background(self):
        graph = sample(seed=0)
        self.assertEqual(graph["3"]["inputs"]["seed"], 0)
        self.assertEqual(graph["56"]["inputs"]["reference_image"], ["14", 0])
        self.assertEqual(graph["56"]["inputs"]["control_video"], ["27", 0])
        self.assertEqual(graph["56"]["inputs"]["control_masks"], ["24", 0])
        self.assertEqual(graph["57"]["inputs"]["trim_amount"], ["56", 3])
        self.assertEqual(graph["8"]["inputs"]["samples"], ["57", 0])
        self.assertEqual(graph["32"]["inputs"]["operation"], "multiply")
        self.assertEqual(graph["33"]["inputs"]["mask"], ["32", 0])
        self.assertEqual(graph["33"]["inputs"]["destination"], ["13", 0])
        self.assertEqual(graph["33"]["inputs"]["source"], ["8", 0])
        self.assertEqual(graph["58"]["inputs"]["images"], ["33", 0])

    def test_no_local_paths_and_reject_invalid_inputs(self):
        graph = swap_graph("C:/private/clip.mp4", "/private/photo.jpg", "/private/mask.png", "")
        self.assertNotIn("private", json.dumps(graph))
        for args in ({"mask": ""}, {"target": "person"}, {"mask": "file.exe"},
                     {"fps": 0}, {"length": 48}, {"width": 500}, {"seed": -1}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                sample(**args)


if __name__ == "__main__":
    unittest.main()
