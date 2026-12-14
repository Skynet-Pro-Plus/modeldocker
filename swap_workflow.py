"""Generate a ComfyUI API prompt for a local, reference-guided Wan VACE edit.

Uses stock nodes only. See https://docs.comfy.org/tutorials/video/wan/vace
and the ComfyUI template video_wan_vace_inpainting for conditioning details.
"""
from __future__ import annotations

from pathlib import PureWindowsPath


VACE_MODEL = "wan2.1_vace_1.3B_fp16.safetensors"
SAM_MODEL = "sam3.1_multiplex_fp16.safetensors"
_VIDEO_TYPES = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi"}
_IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _filename(value: str, suffixes: set[str]) -> str:
    # Exports should contain ComfyUI input filenames, never client paths.
    name = PureWindowsPath(value).name
    if PureWindowsPath(name).suffix.lower() not in suffixes:
        raise ValueError(f"Unsupported input file: {name}")
    return name


def swap_graph(video_name: str, image_name: str, mask_name: str, prompt: str, *,
               seed: int = 72831, width: int = 512, height: int = 288,
               length: int = 49, fps: float = 16.0, target: str = "",
               preview: bool = False, mode: str = "object-swap") -> dict:
    """Edit up to 'length' frames from the beginning, at the source frame rate.

    White selects the region to regenerate. Use a single grayscale image, an
    aligned mask video, or omit mask_name and supply a SAM subject label in
    target. fps is the source rate estimate used to bound decoding, not a
    retiming control. Clips with different mask and source rates are unsuitable.
    """
    if any(type(n) is not int or n % 16 or not 16 <= n <= 4096 for n in (width, height)):
        raise ValueError("Width and height must be multiples of 16 between 16 and 4096.")
    if type(length) is not int or not 5 <= length <= 81 or length % 4 != 1:
        raise ValueError("Choose a frame count of 4n + 1 from 5 through 81.")
    if not 1 <= fps <= 120:
        raise ValueError("Expected a source frame rate from 1 to 120 fps.")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("Expected an unsigned 64-bit seed.")
    if mode not in ("object-swap", "motion-transfer", "restyle"):
        raise ValueError("Unknown video editing mode.")
    full_frame = mode != "object-swap"
    if full_frame and (mask_name or target.strip()):
        raise ValueError("A full-scene edit cannot also target a mask.")
    if not full_frame and bool(mask_name) == bool(target.strip()):
        raise ValueError("Choose one mask file or a subject to detect.")
    video_name = _filename(video_name, _VIDEO_TYPES)
    if not preview and (image_name or mode != "restyle"):
        image_name = _filename(image_name, _IMAGE_TYPES)
    if mask_name:
        mask_name = _filename(mask_name, _IMAGE_TYPES | _VIDEO_TYPES)

    graph = {}

    def add(identifier, node_type, **inputs):
        graph[str(identifier)] = {"class_type": node_type, "inputs": inputs}
        return [str(identifier), 0]

    def clip(loader, name, start):
        loaded = add(loader, "LoadVideo", file=name)
        limited = add(start, "Video Slice", video=loaded, start_time=0.0,
                      duration=length / fps, strict_duration=False)
        frames = add(start + 1, "GetVideoComponents", video=limited)
        return add(start + 2, "ImageFromBatch", image=frames, batch_index=0, length=length)

    def fit(identifier, image, color="black"):
        return add(identifier, "ResizeAndPadImage", image=image, target_width=width,
                   target_height=height, padding_color=color, interpolation="bilinear")

    def composite(identifier, destination, source, mask):
        return add(identifier, "ImageCompositeMasked", destination=destination,
                   source=source, x=0, y=0, resize_source=False, mask=mask)

    original = fit(13, clip(50, video_name, 10))
    if full_frame:
        # Local approximation. Edge detail controls how much of the source
        # outline survives. These thresholds are editable ModelDocker defaults.
        lo, hi = (0.15, 0.40) if mode == "restyle" else (0.30, 0.65)
        control = add(40, "Canny", image=original, low_threshold=lo, high_threshold=hi)
        if preview:
            video = add(58, "CreateVideo", images=control, fps=["11", 2], bit_depth=8)
            add(59, "SaveVideo", video=video, filename_prefix="video/ModelDocker/Edges",
                format="auto", codec="auto")
            return graph
    else:
        if target.strip():
            detector = add(20, "CheckpointLoaderSimple", ckpt_name=SAM_MODEL)
            concept = add(21, "CLIPTextEncode", clip=["20", 1], text=target.strip())
            detected = add(22, "SAM3_Detect", model=detector, image=original,
                           conditioning=concept, threshold=0.5, refine_iterations=2,
                           individual_masks=False)
            matte = add(23, "GrowMask", mask=detected, expand=5, tapered_corners=True)
        else:
            if PureWindowsPath(mask_name).suffix.lower() in _VIDEO_TYPES:
                frames = fit(18, clip(53, mask_name, 15))
                # Never repeat the beginning of a prematurely ending mask clip.
                add(19, "GetImageSize", image=frames)
                original = add(20, "ImageFromBatch", image=original, batch_index=0, length=["19", 2])
            else:
                still = add(15, "ImageFromBatch", image=add(53, "LoadImage", image=mask_name),
                            batch_index=0, length=1)
                # WanVaceToVideo pads missing masks with white. Repeat only after
                # resizing or a high-resolution PNG could consume several GB.
                frames = add(18, "RepeatImageBatch", image=fit(16, still), amount=length)
            channel = add(22, "ImageToMask", image=frames, channel="red")
            matte = add(23, "ThresholdMask", mask=channel, value=0.5)

        if preview:
            # A lightweight overlay lets the user inspect fast-moving masks
            # before loading VACE or uploading any replacement reference.
            tint = add(24, "EmptyImage", width=width, height=height, batch_size=length, color=0x7456F9)
            amount = add(25, "SolidMask", value=0.48, width=width, height=height)
            alpha = add(26, "MaskComposite", destination=matte, source=amount, x=0, y=0, operation="multiply")
            overlay = composite(27, original, tint, alpha)
            video = add(58, "CreateVideo", images=overlay, fps=["11", 2], bit_depth=8)
            add(59, "SaveVideo", video=video, filename_prefix="video/ModelDocker/Mask",
                format="auto", codec="auto")
            return graph

        # Remove the old subject before conditioning. Leave a small generation
        # margin around the mask for context, never composite that margin back.
        expanded = add(24, "GrowMask", mask=matte, expand=3, tapered_corners=True)
        fill = add(26, "MaskToImage", mask=add(25, "InvertMask", mask=expanded))
        control = composite(27, original, fill, expanded)

    conditioning = {}
    if not full_frame:
        conditioning["control_masks"] = expanded
    if image_name:
        conditioning["reference_image"] = fit(14, add(51, "LoadImage", image=image_name), "white")
    model = add(37, "UNETLoader", unet_name=VACE_MODEL, weight_dtype="default")
    text = add(38, "CLIPLoader", clip_name="umt5_xxl_fp8_e4m3fn_scaled.safetensors",
               type="wan", device="default")
    vae = add(39, "VAELoader", vae_name="wan_2.1_vae.safetensors")
    positive = add(6, "CLIPTextEncode", clip=text, text=prompt.strip() or
                   "The reference subject fits naturally into the shot, consistent motion and lighting.")
    negative = add(7, "CLIPTextEncode", clip=text, text=(
        "flicker, identity drift, duplicated subjects, ghosting, deformed features, "
        "unnatural movement, mismatched shadows, visible seams, watermarks"))
    add(56, "WanVaceToVideo", positive=positive, negative=negative, vae=vae,
        width=width, height=height, length=length, batch_size=1, strength=1.0,
        control_video=control, **conditioning)
    shifted = add(54, "ModelSamplingSD3", model=model, shift=5.0)
    sampled = add(3, "KSampler", model=shifted, seed=seed, steps=20, cfg=6.0,
                  sampler_name="uni_pc", scheduler="simple", denoise=1.0,
                  positive=["56", 0], negative=["56", 1], latent_image=["56", 2])
    trimmed = add(57, "TrimVideoLatent", samples=sampled, trim_amount=["56", 3])
    replacement = add(8, "VAEDecode", samples=trimmed, vae=vae)

    if full_frame:
        add(41, "GetImageSize", image=original)
        edited = add(42, "ImageFromBatch", image=replacement, batch_index=0, length=["41", 2])
    else:
        # Feather toward the interior only. Preserve the unmasked source at the
        # chosen canvas resolution and emit no more frames than the source has.
        blurred = add(30, "ImageBlur", image=add(29, "MaskToImage", mask=matte),
                      blur_radius=3, sigma=1.5)
        alpha = add(32, "MaskComposite", destination=matte,
                    source=add(31, "ImageToMask", image=blurred, channel="red"),
                    x=0, y=0, operation="multiply")
        edited = composite(33, original, replacement, alpha)
    video = add(58, "CreateVideo", images=edited, audio=["11", 1], fps=["11", 2], bit_depth=8)
    prefix = mode if full_frame else "Swap"
    add(59, "SaveVideo", video=video, filename_prefix=f"video/ModelDocker/{prefix}",
        format="auto", codec="auto")
    return graph
