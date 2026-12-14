"""Check the public Genjutsu gallery for new or missing example assets.

Only the public landing page is requested. No videos, authenticated pages or
API endpoints are fetched. Use --html to inspect a previously saved page.
"""
from __future__ import annotations

import argparse
from html import unescape
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote
from urllib.request import Request, urlopen

CATALOG = Path(__file__).resolve().parent / "resources/camera/genjutsu_examples.json"
PAGE = "https://higgsfield.ai/genjutsu"
MAX_PAGE = 16 * 1024 * 1024
# The spelling of "genjutus" here follows the published CDN paths.
ASSET = re.compile(
    r"(?<![a-zA-Z0-9.-])static\.higgsfield\.ai/genjutus-fixes/"
    r"(?:usecases|showcases/v\d+)/item-\d+-\d+v(?:-poster\.webp|\.mp4|\.webm)"
    r"""(?=$|[?&#"',\s<>\\)])"""
)


def find_assets(html: str) -> dict:
    # Image proxies can percent-encode a full source URL inside their path.
    text = unquote(unescape(html)).replace(r"\/", "/").replace(r"\u002F", "/").replace(r"\u002f", "/")
    urls = {"https://" + match.group() for match in ASSET.finditer(text)}
    return {
        "posters": sorted(url for url in urls if url.endswith(".webp")),
        "videos": sorted(url for url in urls if url.endswith((".mp4", ".webm"))),
    }


def check(html: str, recipes: list[dict]) -> dict:
    expected = {url for recipe in recipes for url in recipe["posters"]}
    found = find_assets(html)
    seen = set(found["posters"])
    if not seen:
        return {"status": "unavailable", "reason": "No known poster pattern found. Check the page format.",
                "videos": found["videos"]}
    return {
        "status": "unchanged" if expected == seen else "review",
        "matched": len(expected & seen),
        "new_posters": sorted(seen - expected),
        "missing_posters": sorted(expected - seen),
        "videos": found["videos"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="read local gallery HTML offline")
    args = parser.parse_args()
    try:
        recipes = json.loads(CATALOG.read_text(encoding="utf-8"))["recipes"]
        if args.html:
            source = args.html.open("rb")
        else:
            source = urlopen(Request(PAGE, headers={"User-Agent": "ModelDocker-GalleryCheck/1.0"}), timeout=20)
        with source:
            data = source.read(MAX_PAGE + 1)
        if len(data) > MAX_PAGE:
            raise ValueError("Page larger than 16 MiB")
        report = check(data.decode("utf-8", errors="replace"), recipes)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Could not check gallery. {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return {"unchanged": 0, "review": 1, "unavailable": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
