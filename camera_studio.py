"""Camera recipes shared by OpenRouter prompts and local ComfyUI workflows.

Only the optional ComfyUI plugin imports torch, Pillow and NumPy.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

_ROOT = Path(__file__).resolve().parent / "resources" / "camera"
_PLUGIN = _ROOT / "custom_nodes" / "camera_study"
_CATALOG = json.loads((_PLUGIN / "directions.json").read_text(encoding="utf-8"))
MOVES = tuple(sorted(_CATALOG, key=str.casefold))
SIZES = ("512 x 288", "384 x 224", "512 x 512", "288 x 512", "640 x 368", "832 x 480")
LENGTHS = ("49 frames", "81 frames", "33 frames", "17 frames")
TIMINGS = ("Smooth", "Linear", "Ease in", "Ease out")
ENGINES = ("Native", "Mixer", "Preview")


def directions(name: str) -> dict:
    """Return an independent copy of one recipe, including its native Wan mapping."""
    return _CATALOG[name].copy()


def camera_prompt(text: str, move: str) -> str:
    if not move or move == "Off":
        return text
    return "\n\n".join(filter(None, (text.strip(), _CATALOG[move]["prompt"])))


@dataclass(frozen=True)
class Shot:
    engine: str = "Native"
    move: str = "Dolly In"
    strength: float = 1.0
    second: str = "Off"
    second_strength: float = 0.35
    timing: str = TIMINGS[0]
    size: str = SIZES[0]
    length: str = LENGTHS[0]
    seed: int = 72831
    steps: int = 20
    scene: str = ""

    def __post_init__(self):
        for key, choices in (("engine", ENGINES), ("move", MOVES), ("second", ("Off", *MOVES)),
                             ("timing", TIMINGS), ("size", SIZES), ("length", LENGTHS)):
            if getattr(self, key) not in choices:
                raise ValueError(f"Unknown camera {key}: {getattr(self, key)!r}")
        if not (0 <= self.strength <= 1 and 0 <= self.second_strength <= 1):
            raise ValueError("Camera strength must be between 0 and 1.")
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("Seed must be an unsigned 64-bit integer.")
        if type(self.steps) is not int or not 1 <= self.steps <= 10000:
            raise ValueError("Sampling steps must be between 1 and 10000.")


def workflow(shot: Shot, image_name: str = "example.png") -> dict:
    """Build a fresh editor graph. Local source paths never belong in exports."""
    graph = json.loads((_ROOT / f"{shot.engine.lower()}.json").read_text(encoding="utf-8"))
    graph["id"] = str(uuid4())
    graph["extra"]["description"] += f" / {shot.move}"
    nodes = {n["id"]: n for n in graph["nodes"]}
    values = {i: node["widgets_values"] for i, node in nodes.items()}
    values[59][0] += "-" + shot.move.replace(" ", "-")
    if shot.engine != "Native":
        values[63][:] = [shot.move, shot.strength, shot.second, shot.second_strength,
                         shot.timing, shot.size, shot.length, True,
                         shot.scene if shot.engine == "Mixer" else ""]
    if shot.engine == "Preview":
        return graph

    width, height = map(int, shot.size.split(" x "))
    frames = int(shot.length.split()[0])
    values[52][0] = PureWindowsPath(image_name).name or "example.png"
    values[3][0], values[3][2] = shot.seed, shot.steps
    values[56][:3] = [width, height, frames]
    if shot.engine == "Native":
        recipe = directions(shot.move)
        speed = round(recipe["speed"] * shot.strength, 5)
        values[57][:5] = [recipe["pose"], width, height, frames, speed]
        nodes[57]["title"] = f"{shot.move} / Camera settings"
        values[6][0] = camera_prompt(shot.scene, shot.move) if shot.strength else shot.scene
        values[7][0] = recipe["negative"]
        values[62][0] = (
            f"## {shot.move}\n\n{recipe['method']} / {recipe['pose']} / speed {speed}\n\n"
            f"{recipe['limitation']}\n\n### First frame\n\n{recipe['tip']}\n\n"
            "Select the starting image in Load Image. Keep the seed fixed to compare shots.\n\n"
            + values[62][0]
        )
    else:
        # A transition may intentionally include a cut. Avoid suppressing it.
        for move, strength in ((shot.move, shot.strength), (shot.second, shot.second_strength)):
            if move != "Off" and strength and "jump cuts" not in _CATALOG[move]["negative"]:
                values[7][0] = values[7][0].removeprefix("cuts, ")
    return graph


# Widget order for the three bundled templates only. None marks an editor-only
# widget (upload button or seed control). Wired inputs override widget defaults.
_WIDGETS = {
    "CLIPVisionLoader": ("clip_name",),
    "VAELoader": ("vae_name",),
    "CLIPLoader": ("clip_name", "type", "device"),
    "UNETLoader": ("unet_name", "weight_dtype"),
    "LoadImage": ("image", None),
    "ModelSamplingSD3": ("shift",),
    "KSampler": ("seed", None, "steps", "cfg", "sampler_name", "scheduler", "denoise"),
    "CLIPVisionEncode": ("crop",),
    "CreateVideo": ("fps", "bit_depth"),
    "VAEDecode": (),
    "SaveVideo": ("filename_prefix", "format", "codec"),
    "WanCameraEmbedding": ("camera_pose", "width", "height", "length", "speed", "fx", "fy", "cx", "cy"),
    "CLIPTextEncode": ("text",),
    "WanCameraImageToVideo": ("width", "height", "length", "batch_size"),
    "CameraStudyRig": ("motion_a", "strength_a", "motion_b", "strength_b", "timing",
                       "size", "length", "camera_text", "scene"),
    "CameraStudyWan": (),
    "CameraStudyPreview": (),
}


def api_prompt(shot: Shot) -> dict:
    """Convert the same editor workflow to ComfyUI's /prompt node dictionary."""
    graph = workflow(shot)
    links = {link[0]: [str(link[1]), link[2]] for link in graph["links"]}
    prompt = {}
    for node in graph["nodes"]:
        kind = node["type"]
        if kind == "MarkdownNote":
            continue
        widgets = zip(_WIDGETS[kind], node["widgets_values"], strict=True)
        inputs = {key: value for key, value in widgets if key}
        for socket in node["inputs"]:
            if socket["link"] is not None:
                inputs[socket["name"]] = links[socket["link"]]
        prompt[str(node["id"])] = {"class_type": kind, "inputs": inputs}
    return prompt


def export_plugin(directory: Path) -> Path:
    """Export a self-contained package to extract under ComfyUI/custom_nodes."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "camera_study.zip"
    if path.exists():
        path = directory / f"camera_study-{uuid4().hex[:8]}.zip"
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name in ("__init__.py", "paths.py", "studio.py", "directions.json"):
            archive.write(_PLUGIN / name, "camera_study/" + name)
    return path
