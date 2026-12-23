"""Static and animated WebP exporter for advAnim.

Uses Pillow's libwebp encoder, matching ComfyUI's built-in SaveAnimatedWEBP
implementation. WebP bitstreams are 8-bit by format; 10-bit IMAGE tensors can be
accepted as input, but the encoded WebP necessarily quantizes to 8-bit.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import torch
from PIL import Image, features

from .common import cpu_threads, normalize_image_batch, output_directory, select_image_depth
from .metadata import exif_bytes, metadata_payload, xmp_packet
from .naming import numbered_output_path


class AdvWEBP:
    """Save one IMAGE as static WebP or an IMAGE batch as animated WebP."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"display_name": "image(s)"}),
                "filename_prefix": ("STRING", {"default": "advWEBP", "multiline": False}),
                "lossless": ("BOOLEAN", {"default": True}),
                "quality": (
                    "INT",
                    {"default": 80, "min": 0, "max": 100, "step": 1,
                     "tooltip": "0–100: higher means better lossy quality. "
                                "For lossless, higher values increase compression effort, not image quality."},
                ),
                "fps": ("INT", {"default": 48, "min": 1, "max": 240, "step": 1}),
                "speed": (["Quality", "Fast"], {"default": "Quality"}),
                "bit_depth": (
                    ["auto", "8-bit", "10-bit"],
                    {"default": "auto",
                     "tooltip": "Input precision hint. WebP output is limited to 8-bit."},
                ),
            },
            "optional": {
                "metadata": ("METADATA",),
            },
        }

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("Notify",)
    FUNCTION = "save"
    CATEGORY = "advAnim"
    OUTPUT_NODE = True

    @staticmethod
    def _detect_depth(images):
        # IMAGE has no source bit-depth metadata. This reports whether values
        # contain precision beyond an 8-bit grid; it is not authoritative.
        # Bound temporary memory for long animations.
        for start in range(0, images.shape[0], 4):
            scaled = images[start:start + 4].detach() * 255.0
            if torch.any(torch.abs(scaled - scaled.round()) > 1e-4):
                return 10
        return 8

    @staticmethod
    def _to_pil(frame):
        arr = frame.detach().to(device="cpu", dtype=torch.float32).numpy()
        arr = np.rint(arr * 255.0).astype(np.uint8)
        if arr.shape[-1] == 1:
            return Image.fromarray(arr[..., 0])
        return Image.fromarray(arr)

    @staticmethod
    def _convert_frames(batch):
        # Transfer the batch once, then parallelize lightweight PIL conversion.
        cpu_batch = batch.detach().to(device="cpu", dtype=torch.float32).contiguous()
        workers = max(1, min(cpu_threads(), int(cpu_batch.shape[0])))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(AdvWEBP._to_pil, cpu_batch.unbind(0)))

    def save(self, images, filename_prefix="advWEBP", lossless=True, quality=80,
             fps=48, speed="Quality", bit_depth="auto", metadata=None):
        if not features.check("webp"):
            raise RuntimeError("advWEBP: This Pillow installation was built without libwebp support.")
        try:
            quality = int(quality)
            fps = int(fps)
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("advWEBP: Quality and FPS must be integers.")
        if not 0 <= quality <= 100:
            raise RuntimeError("advWEBP: Quality must be between 0 and 100.")
        if not 1 <= fps <= 240:
            raise RuntimeError("advWEBP: FPS must be between 1 and 240.")
        if speed not in ("Quality", "Fast"):
            raise RuntimeError(f"advWEBP: Unknown speed mode: {speed}")
        batch = normalize_image_batch(images, (1, 3, 4), "advWEBP")
        frame_count, height, width, channels = map(int, batch.shape)
        input_depth = select_image_depth(bit_depth, lambda: self._detect_depth(batch), "advWEBP")

        # libwebp's Pillow API has no GPU encoder or exposed thread-count knob.
        # method=6 is the highest-effort compression setting; method=1 is a
        # deliberately quicker compromise. Frame-to-PIL conversion is parallel.
        method = 6 if speed == "Quality" else 1
        pil_frames = self._convert_frames(batch)
        output_dir = output_directory()
        prefix = filename_prefix or "advWEBP"

        with numbered_output_path(output_dir, prefix, "webp") as output_path:
            temp_path = output_path.with_name(f".{output_path.stem}.tmp.webp")
            try:
                save_options = {
                    "format": "WEBP",
                    "lossless": bool(lossless),
                    "quality": quality,
                    "method": method,
                    "exact": True,
                }
                if frame_count > 1:
                    save_options.update({
                        "save_all": True,
                        "append_images": pil_frames[1:],
                        "duration": max(1, round(1000.0 / fps)),
                        "loop": 0,
                    })
                meta_payload = metadata_payload(metadata)
                if meta_payload:
                    exif = exif_bytes(meta_payload)
                    xmp_bytes = xmp_packet(meta_payload)
                    if exif:
                        save_options["exif"] = exif
                    if xmp_bytes:
                        save_options["xmp"] = xmp_bytes
                pil_frames[0].save(temp_path, **save_options)
                if not temp_path.exists() or temp_path.stat().st_size == 0:
                    raise RuntimeError("advWEBP: Encoder did not create a WebP file.")
                os.replace(temp_path, output_path)
            finally:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass

        alpha_label = "RGBA input" if channels == 4 else "opaque input"
        mode_label = "Animated" if frame_count > 1 else "Static"
        precision_note = (
            f"{input_depth}-bit source precision → 8-bit WebP (WebP format limit)"
        )
        metadata_note = (
            f" | metadata: {len(meta_payload['metadata'])} fields embedded"
            if meta_payload else " | metadata: none supplied"
        )
        summary = (
            f"{mode_label} WebP | {width}x{height} | "
            f"{frame_count} frame(s)" + (f" @ {fps} FPS | " if frame_count > 1 else " | ") +
            f"{'lossless' if lossless else 'lossy'} | quality {quality} | "
            f"{speed} (method {method}) | {precision_note} | {alpha_label}{metadata_note}"
        )
        print(f"[advWEBP] {summary}")
        descriptor = {"filename": output_path.name, "subfolder": "", "type": "output"}
        ui = {"text": [summary], "images": [descriptor]}
        if frame_count > 1:
            ui["animated"] = (True,)
        return {"ui": ui, "result": (True,)}
