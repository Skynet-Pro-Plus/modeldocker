"""Offline checks for the packaged camera graphs. No ComfyUI server required."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from camera_studio import (
    ENGINES, MOVES, Shot, api_prompt, camera_prompt, directions, export_plugin, workflow,
)


class CameraStudioTests(unittest.TestCase):
    def test_catalog_and_prompt(self):
        self.assertEqual(len(set(MOVES)), 65)
        self.assertEqual(camera_prompt("  unchanged  ", ""), "  unchanged  ")
        for move in MOVES:
            recipe = directions(move)
            for key in ("prompt", "tip", "method", "pose", "limitation", "path_method"):
                self.assertTrue(recipe[key], (move, key))
            self.assertEqual(camera_prompt("", move), recipe["prompt"])
            self.assertEqual(camera_prompt("Scene", move), "Scene\n\n" + recipe["prompt"])

    def test_camera_path_labels(self):
        for move, expected in (("Static", "Locked camera"),
                               ("Focus Change", "Prompt with fixed camera"),
                               ("Zoom In", "Lens curve and prompt"),
                               ("Road Rush", "Partial path and prompt"),
                               ("Dolly In", "Camera path and prompt")):
            self.assertEqual(directions(move)["path_method"], expected)

    def test_api_connections_match_editor_for_every_move(self):
        for engine in ENGINES:
            for move in MOVES:
                with self.subTest(engine=engine, move=move):
                    shot = Shot(engine=engine, move=move)
                    editor, api = workflow(shot), api_prompt(shot)
                    self.assertIn("MIT License", editor["extra"]["template_license"])
                    self.assertIn("Copyright (c) 2023-present Comfy Org", editor["extra"]["template_license"])
                    nodes = {node["id"]: node for node in editor["nodes"]}
                    self.assertEqual(set(api), {str(i) for i in nodes if i != 62})
                    self.assertEqual(api["59"]["class_type"], "SaveVideo")
                    for key, src, out, dst, slot, kind in editor["links"]:
                        socket = nodes[dst]["inputs"][slot]
                        self.assertEqual((socket["link"], socket["type"]), (key, kind))
                        self.assertEqual(nodes[src]["outputs"][out]["type"], kind)
                        self.assertEqual(api[str(dst)]["inputs"][socket["name"]], [str(src), out])

    def test_native_settings(self):
        shot = Shot(strength=0.5, size="288 x 512", length="33 frames", seed=42, steps=15,
                    scene="Bird", second="Jib Up", timing="Ease out")
        api = api_prompt(shot)
        self.assertNotIn("63", api)
        self.assertEqual(api["52"]["inputs"], {"image": "example.png"})
        self.assertEqual(api["6"]["inputs"]["text"], camera_prompt("Bird", "Dolly In"))
        pose = api["57"]["inputs"]
        self.assertEqual((pose["camera_pose"], pose["speed"]), ("Zoom In", 0.3))
        self.assertEqual((pose["width"], pose["height"], pose["length"]), (288, 512, 33))
        sampler = api["3"]["inputs"]
        self.assertEqual((sampler["seed"], sampler["steps"]), (42, 15))
        self.assertNotIn("fixed", sampler.values())
        self.assertNotIn("private", json.dumps(workflow(shot, "private/image.png")))
        off = api_prompt(Shot(strength=0, scene="Bird"))
        self.assertEqual(off["6"]["inputs"]["text"], "Bird")
        self.assertEqual(off["57"]["inputs"]["speed"], 0)
        shake = api_prompt(Shot(move="Handheld"))
        self.assertNotIn("camera jitter", shake["7"]["inputs"]["text"])

    def test_mixer_and_preview_share_controls(self):
        settings = dict(second="Flying Cam Transition", second_strength=0.2,
                        scene="Bird", timing="Linear", size="384 x 224", length="17 frames")
        mixer = api_prompt(Shot(engine="Mixer", **settings))
        preview = api_prompt(Shot(engine="Preview", **settings))
        self.assertEqual(mixer["6"]["inputs"]["text"], ["63", 1])
        self.assertNotIn("cuts", mixer["7"]["inputs"]["text"])
        rig = mixer["63"]["inputs"]
        self.assertEqual((rig["motion_b"], rig["strength_b"]), (settings["second"], 0.2))
        self.assertEqual(rig["scene"], "Bird")
        self.assertEqual(preview["63"]["inputs"], dict(rig, scene=""))
        self.assertEqual(set(preview), {"63", "64", "58", "59"})

    def test_invalid_controls(self):
        for field, bad in (("seed", -1), ("steps", 0), ("engine", "../native"), ("move", "Off"),
                           ("strength", 2), ("second_strength", float("nan")), ("length", "8")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                Shot(**{field: bad})

    def test_plugin_export_no_overwrite(self):
        with TemporaryDirectory() as temp:
            original = Path(temp) / "camera_study.zip"
            original.write_bytes(b"existing")
            with ZipFile(export_plugin(Path(temp))) as archive:
                self.assertEqual(original.read_bytes(), b"existing")
                names = {"__init__.py", "paths.py", "studio.py", "directions.json"}
                self.assertEqual(set(archive.namelist()), {"camera_study/" + n for n in names})
                catalog = json.loads(archive.read("camera_study/directions.json"))
                self.assertEqual(catalog, {m: directions(m) for m in MOVES})


if __name__ == "__main__":
    unittest.main()
