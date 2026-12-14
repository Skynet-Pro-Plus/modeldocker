"""Rebuild Camera Studio's motion strips. Requires NumPy and Pillow with WebP."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "resources" / "camera"
# Reuse the actual camera paths and 3D renderer without importing ComfyUI or torch.
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ASSETS / "custom_nodes" / "camera_study"))
from camera_studio import MOVES
from paths import LOCKED, trajectory
from studio import render


WIDTH, HEIGHT, FRAMES = 384, 216, 8


def thumbnail_strip(move):
    poses, lenses = trajectory(move, 1.0, "Off", 0.0, "Smooth", FRAMES)
    if move in LOCKED:
        poses, lenses = poses[:1], lenses[:1]
    # Supersample the water and small details before reducing each frame.
    frames = render(poses, lenses, WIDTH * 2, HEIGHT * 2)

    # Subtle print-like grades distinguish thumbnails while keeping the same
    # horizon, focal points and camera transform as the full preview.
    grades = (
        ((.00, .02, .05), (1.03, 1.04, 1.02)),  # daylight
        ((.05, .00, .08), (1.16, .93, .80)),    # amber
        ((.02, .04, .11), (.90, 1.04, 1.10)),   # cool
        ((.04, .00, .11), (1.14, .87, 1.00)),   # dusk
        ((.00, .05, .07), (1.08, 1.05, .90)),   # sea green
    )
    shadow, light = grades[sum(move.encode("utf-8")) % len(grades)]
    color = (frames - .5) * 1.09 + .5
    color = np.array(shadow) + color * (np.array(light) - shadow)
    y, x = np.mgrid[-1:1:HEIGHT * 2j, -1:1:WIDTH * 2j]
    color *= (1.04 - .115 * (x * x + y * y))[None, :, :, None]
    images = [
        Image.fromarray(frame).resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
        for frame in np.rint(color.clip(0, 1) * 255).astype(np.uint8)
    ]
    strip = Image.new("RGB", (WIDTH * FRAMES, HEIGHT))
    for index in range(FRAMES):
        strip.paste(images[index % len(images)], (WIDTH * index, 0))
    return strip


def main():
    # One independently decodable WebP per move keeps the UI's memory bounded.
    output = ASSETS / "gallery" / "motions.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for move in MOVES:
            encoded = BytesIO()
            thumbnail_strip(move).save(encoded, format="WEBP", quality=76, method=4)
            # No local timestamps or platform-specific permissions in the archive.
            info = ZipInfo(move + ".webp", date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, encoded.getvalue())
    with ZipFile(output) as archive:
        for move in MOVES:
            with Image.open(BytesIO(archive.read(move + ".webp"))) as image:
                image.load()
                assert image.size == (WIDTH * FRAMES, HEIGHT)
    print(f"Rendered {len(MOVES)} paths to {output.name}, {output.stat().st_size:,} bytes.")


if __name__ == "__main__":
    main()
