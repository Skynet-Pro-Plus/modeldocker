"""Synchronous ComfyUI rendering for ModelDocker's background camera worker."""
from __future__ import annotations

import ssl
import time
from copy import deepcopy
from pathlib import Path
from typing import Callable
from urllib.parse import quote
from uuid import uuid4

import httpx


class ComfyError(RuntimeError):
    pass


class RenderCancelled(ComfyError):
    pass


_LOADER_FIELDS = {
    "CheckpointLoaderSimple": "ckpt_name",
    "UNETLoader": "unet_name",
    "VAELoader": "vae_name",
    "CLIPLoader": "clip_name",
    "CLIPVisionLoader": "clip_name",
}


def _response(response: httpx.Response) -> dict:
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ComfyError("Unexpected response. Check that this port belongs to ComfyUI.")
    return data


def _preflight(graph: dict, info: dict) -> None:
    missing = sorted({node["class_type"] for node in graph.values()} - info.keys())
    if missing:
        hint = ("Install camera_study under ComfyUI/custom_nodes and restart ComfyUI."
                if any(name.startswith("CameraStudy") for name in missing)
                else "Update ComfyUI and restart it.")
        raise ComfyError(f"Missing ComfyUI nodes: {', '.join(missing)}. {hint}")

    models = []
    for node in graph.values():
        kind = node["class_type"]
        field = _LOADER_FIELDS.get(kind)
        if not field:
            continue
        name = node["inputs"][field]
        spec = info[kind]["input"]["required"][field]
        choices = spec[1]["options"] if spec[0] == "COMBO" else spec[0]
        if name not in choices:
            models.append(name)
    if models:
        raise ComfyError("Install these models and refresh ComfyUI: " + ", ".join(models))


def _video_file(record: dict) -> dict:
    status = record.get("status") or {}
    if status.get("status_str") == "error":
        for event, details in reversed(status.get("messages", [])):
            if event == "execution_error":
                message = str(details.get("exception_message") or "See the ComfyUI console.")
                raise ComfyError(f"ComfyUI render failed: {message.strip()[:450]}")
        raise ComfyError("ComfyUI render failed or was interrupted. Check its console.")

    output = record.get("outputs", {}).get("59", {})
    # SaveVideo uses PreviewVideo, which places video metadata under "images".
    for key in ("images", "videos", "gifs"):
        for item in output.get(key, []):
            filename = item.get("filename", "")
            if item.get("type", "output") == "output" and filename.lower().endswith(".mp4"):
                return {"filename": filename, "subfolder": item.get("subfolder", ""), "type": "output"}
    raise ComfyError("The render finished without an MP4 from the Save Video node.")


def _download(client: httpx.Client, params: dict, output_dir: Path, check: Callable[[], None]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"modeldocker_comfy_{uuid4().hex}.mp4"
    temp = target.with_suffix(".part")
    try:
        with client.stream("GET", "/view", params=params) as response:
            response.raise_for_status()
            with temp.open("xb") as out:
                for chunk in response.iter_bytes(64 * 1024):
                    check()
                    out.write(chunk)
        check()
        with temp.open("rb") as video:
            if video.read(8)[4:] != b"ftyp":
                raise ComfyError("ComfyUI returned an invalid MP4. Check its output directory.")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def render_local(
    graph: dict,
    image: Path | None,
    output_dir: Path,
    port: int,
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
    *,
    transport: httpx.BaseTransport | None = None,
    media: dict[str, Path] | None = None,
) -> Path:
    """Queue one local render. Stopping the wait leaves ComfyUI's queue alone."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ComfyError("Enter a local ComfyUI port between 1 and 65535.")
    needs_image = graph.get("52", {}).get("class_type") == "LoadImage"
    if needs_image and (image is None or not image.is_file()
                        or image.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}):
        raise ComfyError("Select a PNG, JPEG, WebP or GIF as the first frame.")
    # Only replace explicit placeholders in loader nodes. User prompt text
    # and model names must remain unchanged even if they contain these strings.
    sources = []
    if media:
        for key, node in graph.items():
            kind = node["class_type"]
            if kind not in ("LoadVideo", "LoadImage", "LoadImageMask"):
                continue
            field = "file" if kind == "LoadVideo" else "image"
            marker = node["inputs"].get(field)
            path = media.get(marker)
            if not path or not path.is_file():
                raise ComfyError("Missing source video, target mask or reference image.")
            if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm"}:
                raise ComfyError("Unsupported input file type.")
            sources.append((key, field, path))
        if not sources:
            raise ComfyError("This graph has no source media nodes.")

    def check() -> None:
        if cancelled():
            raise RenderCancelled("Stopped waiting. Any queued job stays in ComfyUI.")

    endpoint = f"http://127.0.0.1:{port}"
    try:
        # HTTPX initializes TLS even for plain HTTP. Avoid opening an inherited
        # SSLKEYLOGFILE, which can be inaccessible on a managed Windows desktop.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with httpx.Client(base_url=endpoint, timeout=httpx.Timeout(30, connect=4), trust_env=False,
                          follow_redirects=False, verify=context, transport=transport) as client:
            check()
            progress("Checking local ComfyUI nodes and models…")
            _preflight(graph, _response(client.get("/object_info")))
            if sources:
                graph = deepcopy(graph)
                for number, (key, field, path) in enumerate(sources, 1):
                    check()
                    progress(f"Sending local input {number} of {len(sources)} to ComfyUI.")
                    filename = f"modeldocker_{uuid4().hex}{path.suffix.lower()}"
                    with path.open("rb") as src:
                        upload = _response(client.post("/upload/image", files={"image": (filename, src)}))
                    graph[key]["inputs"][field] = upload["name"]
            if needs_image:
                check()
                progress("Sending the first frame to local ComfyUI…")
                filename = f"modeldocker_{uuid4().hex}{image.suffix.lower()}"
                with image.open("rb") as src:
                    upload = _response(client.post("/upload/image", files={"image": (filename, src)}))
                graph = deepcopy(graph)
                graph["52"]["inputs"]["image"] = upload["name"]

            check()
            job = _response(client.post("/prompt", json={"prompt": graph}))
            if not job.get("prompt_id"):
                raise ComfyError("ComfyUI did not return a job ID. Check its queue.")
            job_id = quote(job["prompt_id"], safe="")
            progress("Waiting for ComfyUI to finish rendering…")
            deadline = time.monotonic() + 3600
            while time.monotonic() < deadline:
                check()
                result = _response(client.get(f"/history/{job_id}")).get(job["prompt_id"])
                if result:
                    check()
                    params = _video_file(result)
                    progress("Saving video…")
                    return _download(client, params, output_dir, check)
                time.sleep(1)
            raise ComfyError("Timed out after one hour. Check ComfyUI for the queued video.")
    except httpx.HTTPStatusError as exc:
        response = exc.response
        reason = f"HTTP {response.status_code} on {exc.request.url.path}"
        if exc.request.url.path == "/prompt":
            try:
                error = response.json()["error"]
                reason = error.get("details") or error.get("message") or reason
            except (ValueError, KeyError, AttributeError, TypeError):
                pass
        raise ComfyError(f"ComfyUI request failed: {str(reason)[:450]}") from exc
    except httpx.RequestError as exc:
        raise ComfyError(f"Check ComfyUI at {endpoint} and its queue. Connection failed: {exc}") from exc
    except OSError as exc:
        raise ComfyError(f"Could not read the input media or save the video: {exc}") from exc
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ComfyError("Unexpected ComfyUI response. Check the server version and port.") from exc
