"""Optional Genjutsu service. Upload and render only after confirmation.

https://open.higgsfield.ai/models/higgsfield/genjutsu/object-swap/v1.0/api-reference
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
from uuid import uuid4

import httpx


MODES = ("object-swap", "motion-transfer", "restyle")
ENDPOINTS = {mode: f"https://api.higgsfield.ai/higgsfield/genjutsu/{mode}/v1.0" for mode in MODES}
ENDPOINT = ENDPOINTS["object-swap"]
STYLES = "https://api.higgsfield.ai/models/higgsfield/genjutsu/restyle/v1.0/presets"
RESOLUTIONS = ("480p", "720p", "1080p")
_MIB = 1024 * 1024
_MAX_OUTPUT = 512 * _MIB


class SwapError(RuntimeError):
    """A message suitable for display without credentials or signed URLs."""


def _validate_file(path: Path, video: bool) -> None:
    limit = 200 if video else 20
    formats = "MP4 or MOV" if video else "PNG, JPEG or WebP"
    if not path.is_file() or not 0 < path.stat().st_size <= limit * _MIB:
        raise SwapError(f"Choose a readable {formats} file up to {limit} MiB.")
    with path.open("rb") as file:
        header = file.read(16)
    ext = path.suffix.lower()
    if video:
        valid = ext in (".mp4", ".mov") and header[4:8] in (b"ftyp", b"moov", b"wide", b"mdat")
    else:
        valid = (
            (ext in (".jpg", ".jpeg") and header.startswith(b"\xff\xd8\xff"))
            or (ext == ".png" and header.startswith(b"\x89PNG\r\n\x1a\n"))
            or (ext == ".webp" and header[:4] == b"RIFF" and header[8:12] == b"WEBP")
        )
    if not valid:
        raise SwapError(f"Choose a valid {formats} file.")


def _media_url(value: str) -> str:
    if not isinstance(value, str):
        raise SwapError("Higgsfield did not provide a media URL.")
    url = urlsplit(value)
    host = (url.hostname or "").rstrip(".")
    if (url.scheme != "https" or url.username is not None or url.port not in (None, 443)
            or "." not in host or host.endswith((".localhost", ".local", ".internal"))
            or not host.split(".")[-1].isalpha() or ":" in host or "\\" in url.netloc):
        raise SwapError("Higgsfield returned an invalid media URL.")
    return value


def _download(url: str, folder: Path, check: Callable[[], None]) -> Path:
    # Never reuse an authenticated API client, cookies or headers for a CDN.
    target = folder / f"modeldocker_swap_{uuid4().hex}.mp4"
    temp = target.with_suffix(".part")
    try:
        with httpx.Client(timeout=60, follow_redirects=False, trust_env=False) as client:
            with client.stream("GET", _media_url(url)) as response:
                response.raise_for_status()
                if int(response.headers.get("content-length", 0)) > _MAX_OUTPUT:
                    raise SwapError("Higgsfield output exceeds the 512 MiB download limit.")
                with temp.open("xb") as file:
                    for chunk in response.iter_bytes(64 * 1024):
                        check()
                        if file.tell() + len(chunk) > _MAX_OUTPUT:
                            raise SwapError("Higgsfield output exceeds the 512 MiB download limit.")
                        file.write(chunk)
        check()
        with temp.open("rb") as file:
            if file.read(8)[4:] != b"ftyp":
                raise SwapError("Higgsfield did not return an MP4. Check your request history.")
        temp.replace(target)
        return target
    finally:
        temp.unlink(missing_ok=True)


def list_restyle_presets() -> list[dict]:
    """Only a catalog GET, with no uploads, redirects, paid submissions or disk cache."""
    key = os.getenv("HF_KEY", "").strip()
    if not key:
        raise SwapError("Set HF_KEY and restart ModelDocker to load available styles.")
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            response = client.get(STYLES, headers={"Authorization": f"Key {key}"})
            response.raise_for_status()
            items = response.json()["items"]
            if not isinstance(items, list):
                raise ValueError
            result = []
            for item in items:
                identifier, name = item["id"], item["name"]
                if (not isinstance(name, str) or not name.strip() or not isinstance(identifier, str)
                        or not re.fullmatch(r"[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", identifier)):
                    raise ValueError
                result.append({"id": identifier, "name": name.strip()})
            return result
    except Exception:
        raise SwapError("Could not load available styles. Check your Higgsfield credentials and Restyle access.") from None


def render_swap(
    video: Path,
    references: list[Path],
    prompt: str,
    resolution: str,
    output_dir: Path,
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
    *,
    mode: str = "object-swap",
    preset_id: str = "",
) -> Path:
    """Upload selected media, submit one paid job and download its result.

    The Studio panel checks clip length and frame size before confirmation.
    Cancelling here stops the local wait. A submitted job may still be charged.
    """
    request_id = ""
    deadline = time.monotonic() + 3600

    def check():
        if cancelled():
            raise SwapError("Stopped waiting. Submitted Higgsfield jobs may still incur charges.")
        if time.monotonic() >= deadline:
            raise SwapError("Timed out. Check Higgsfield request history before retrying.")

    check()
    if mode not in ENDPOINTS or resolution not in RESOLUTIONS or len(prompt) > 10000:
        raise SwapError("Check the Genjutsu mode, resolution and prompt length.")
    if mode == "restyle":
        if len(references) > 5 or not preset_id:
            raise SwapError("Select a current style and up to five character references.")
    elif not 1 <= len(references) <= 8 or preset_id:
        raise SwapError("Choose one to eight reference images without a style ID.")
    key = os.getenv("HF_KEY", "").strip()
    if not key:
        raise SwapError("Set HF_KEY in the app environment using your Higgsfield API credentials.")
    try:
        import higgsfield_client as sdk
    except ImportError:
        raise SwapError("Install the optional SDK with python -m pip install higgsfield-client.") from None

    phase = "checking the input files"
    try:
        _validate_file(video, True)
        for image in references:
            _validate_file(image, False)
        if mode == "restyle":
            check()
            progress("Verifying style availability.")
            if preset_id not in {style["id"] for style in list_restyle_presets()}:
                raise SwapError("This style is no longer available. Reload the list and select another.")
        output_dir.mkdir(parents=True, exist_ok=True)
        phase = "uploading media"
        urls = []
        for index, path in enumerate([video, *references], 1):
            check()
            progress(f"Uploading to Higgsfield · file {index} of {1 + len(references)}")
            urls.append(_media_url(sdk.upload_file(path)))
        payload = dict(video_url=urls[0], image_urls=urls[1:], prompt=prompt, resolution=resolution)
        if mode == "restyle":
            payload["preset_id"] = preset_id

        # The SDK retries some failed HTTP statuses even on paid POSTs.
        # Issue the generation POST exactly once and let the SDK poll by ID.
        check()
        phase = "submitting the job"
        progress("Submitting to Higgsfield.")
        with httpx.Client(timeout=90, follow_redirects=False, trust_env=False) as client:
            response = client.post(ENDPOINTS[mode], headers={"Authorization": f"Key {key}"}, json=payload)
            if response.status_code in (401, 403):
                raise SwapError("Higgsfield rejected the API credentials or model access.")
            if response.status_code == 402:
                raise SwapError("Higgsfield reports insufficient API credits.")
            response.raise_for_status()
            job = response.json()["request_id"]
            if not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job):
                raise SwapError("Invalid request ID. Check Higgsfield request history before retrying.")
            request_id = job

        phase = "checking job status"
        previous = None
        while True:
            check()
            status = sdk.status(request_id=request_id)
            if isinstance(status, sdk.Completed):
                break
            if isinstance(status, (sdk.Failed, sdk.NSFW, sdk.Cancelled)):
                raise SwapError(f"Higgsfield job {request_id} ended with status {type(status).__name__}.")
            if not isinstance(status, (sdk.Queued, sdk.InProgress)):
                raise SwapError("Unexpected status. Check Higgsfield request history before retrying.")
            if type(status) is not previous:
                state = "Queued" if isinstance(status, sdk.Queued) else "Rendering"
                progress(f"{state} at Higgsfield · {request_id}")
                previous = type(status)
            time.sleep(2)

        check()
        phase = "downloading the result"
        progress("Saving the Higgsfield video.")
        result = sdk.result(request_id=request_id)["video"]
        check()
        return _download(result.get("url") if isinstance(result, dict) else result, output_dir, check)
    except SwapError:
        raise
    except Exception:
        # Raw SDK and HTTP exceptions can include signed URLs or request data.
        hint = f" Request {request_id}." if request_id else ""
        raise SwapError(f"Error {phase}.{hint} Check Higgsfield request history before retrying.") from None
