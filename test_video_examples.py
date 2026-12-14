"""Each checked-in example must remain identical to the Studio API exporter."""
import json
from pathlib import Path
import unittest

from check_genjutsu_gallery import check
from swap_workflow import swap_graph

ROOT = Path(__file__).parent
RECIPES = json.loads((ROOT / "resources/camera/genjutsu_examples.json").read_text(encoding="utf-8"))["recipes"]


class VideoExampleTests(unittest.TestCase):
    def test_catalog_matching_is_offline_and_deduplicates_carousels(self):
        urls = [url for item in RECIPES for url in item["posters"]]
        self.assertEqual(len(urls), len(set(urls)))
        page = "".join(f'<img src="{url}">' for url in urls)
        report = check((page + page).replace("/", "%2F"), RECIPES)
        self.assertEqual(report["status"], "unchanged")
        self.assertEqual(report["matched"], len(urls))
        self.assertEqual(report["videos"], [])
        self.assertEqual(check("<html></html>", RECIPES)["status"], "unavailable")
        new_url = urls[0].replace("item-1-", "item-987-")
        video = new_url.replace("-poster.webp", ".mp4")
        report = check(page.replace(urls[0], new_url) + f'<video src="{video}?x=1">', RECIPES)
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["missing_posters"], [urls[0]])
        self.assertEqual(report["new_posters"], [new_url])
        self.assertEqual(report["videos"], [video])

    def test_example_pack_matches_the_exporter(self):
        self.assertEqual(len({row["id"] for row in RECIPES}), len(RECIPES))
        for item in RECIPES:
            with self.subTest(example=item["id"]):
                mode = item["mode"]
                expected = swap_graph(
                    "source.mp4", "" if mode == "restyle" else "reference.png",
                    "target.png" if mode == "object-swap" else "", item["prompt"], mode=mode,
                )
                path = ROOT / "examples/genjutsu" / (item["id"] + ".json")
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)
                self.assertNotIn("https://", json.dumps(expected))

    def test_full_scene_guide_uses_only_source_video(self):
        for mode in ("motion-transfer", "restyle"):
            guide = swap_graph("source.mp4", "", "", "", mode=mode, preview=True)
            self.assertEqual(guide["40"]["class_type"], "Canny")
            self.assertEqual(guide["58"]["inputs"]["images"], ["40", 0])
            self.assertTrue({"51", "53", "37", "56"}.isdisjoint(guide))

    def test_no_masks_on_full_scene_edits(self):
        with self.assertRaises(ValueError):
            swap_graph("source.mp4", "ref.png", "mask.png", "", mode="motion-transfer")
        with self.assertRaises(ValueError):
            swap_graph("source.mp4", "", "", "", mode="bogus")


if __name__ == "__main__":
    unittest.main()
