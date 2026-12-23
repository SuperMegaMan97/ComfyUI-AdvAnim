"""Static and animated AVIF export using libavif."""

import mimetypes
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch

from .common import cpu_threads, normalize_image_batch, output_directory, select_image_depth
from .metadata import exif_bytes, metadata_payload, write_xmp
from .naming import atomic_install_file, numbered_output_path

# Ensure ComfyUI serves .avif preview files as image/avif, not a generic
# binary download type. Chromium can then decode the AVIF as an animated image.
mimetypes.add_type("image/avif", ".avif")


def _detect_bit_depth(images):
    """
    Detect whether normalized samples sit on the 8-bit grid.
    This is a precision heuristic: ComfyUI IMAGE has no original bit-depth metadata.
    """
    for frame in images:
        img = frame.detach().to(device="cpu", dtype=torch.float32).numpy()
        scaled = img * 255.0
        tolerance = 0.0001
        if not np.all(np.abs(scaled - np.rint(scaled)) <= tolerance):
            return 10
    return 8


def _write_preparation_png(img, path, depth, compression):
    """Write lossless PNG scanlines in bounded blocks, preserving RGB/RGBA."""
    height, width, channels = img.shape
    png_depth = 8 if depth == 8 else 16
    dtype = np.uint8 if png_depth == 8 else np.dtype(">u2")
    peak = 255.0 if png_depth == 8 else 65535.0
    color_type = {1: 0, 3: 2, 4: 6}[channels]
    row_bytes = width * channels * (png_depth // 8)
    rows_per_block = max(1, min(height, (2 * 1024**2) // (row_bytes + 1)))

    def chunk(file_obj, kind, data):
        file_obj.write(struct.pack(">I", len(data)))
        file_obj.write(kind)
        file_obj.write(data)
        file_obj.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(kind)) & 0xFFFFFFFF))

    with open(path, "wb") as file_obj:
        file_obj.write(b"\x89PNG\r\n\x1a\n")
        chunk(file_obj, b"IHDR", struct.pack(">IIBBBBB", width, height, png_depth, color_type, 0, 0, 0))
        compressor = zlib.compressobj(level=compression)
        for start in range(0, height, rows_per_block):
            block = img[start:start + rows_per_block]
            scaled = np.multiply(block, peak, dtype=np.float32)
            np.rint(scaled, out=scaled)
            pixels = scaled.astype(dtype)
            # Zero filter byte for each row. No Python loop per scanline.
            scanlines = np.zeros((len(block), row_bytes + 1), dtype=np.uint8)
            scanlines[:, 1:] = pixels.view(np.uint8).reshape(len(block), row_bytes)
            payload = compressor.compress(memoryview(scanlines))
            if payload:
                chunk(file_obj, b"IDAT", payload)
        payload = compressor.flush()
        if payload:
            chunk(file_obj, b"IDAT", payload)
        chunk(file_obj, b"IEND", b"")


def _save_frame(image, path, depth, compression):
    # The batch has already been normalized and clamped; avoid a second full
    # frame clipping allocation. A GPU frame still needs one CPU copy.
    img = image.detach().to(device="cpu", dtype=torch.float32).numpy()
    _write_preparation_png(img, path, depth, compression)


def _prepare_worker_count(batch, cpu_count, frame_count, width, height, channels):
    # Each worker uses small scanline blocks rather than full-frame float,
    # quantization and compression buffers. Account for a full CPU copy
    # when input lives on GPU.
    per_worker = 32 * 1024**2
    if batch.device.type != "cpu":
        per_worker += width * height * channels * 4
    try:
        import psutil
        budget = max(1, min(2 * 1024**3, psutil.virtual_memory().available // 5))
    except ImportError:
        budget = 512 * 1024**2
    return max(1, min(frame_count, cpu_count, 12, budget // per_worker))


def _safe_filename(value):
    value = os.path.basename(str(value or "advAVIF").strip())
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value)
    value = value.strip("._-")
    if value.lower().endswith(".avif"):
        value = value[:-5]
    return value[:120] or "advAVIF"


def _find_avifenc():
    configured = os.environ.get("AVIFENC", "").strip()
    candidates = [
        configured,
        os.path.join(sys.prefix, "Scripts", "avifenc.exe"),
        os.path.join(sys.prefix, "bin", "avifenc"),
        os.path.join(os.path.dirname(__file__), "avifenc.exe"),
        shutil.which("avifenc") or "",
        "/usr/bin/avifenc",
    ]
    for candidate in candidates:
        if candidate and (os.path.isfile(candidate) or shutil.which(candidate)):
            return candidate
    raise RuntimeError(
        "AdvAVIF: avifenc was not found. Install libavif/avifenc and put it on PATH, "
        "or set the AVIFENC environment variable to its full path."
    )


class AdvAVIF:
    """Static or animated AVIF encoder using libavif's avifenc tool."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"display_name": "image(s)"}),
                "filename_prefix": ("STRING", {"default": "advAVIF", "multiline": False}),
                "fps": ("INT", {"default": 48, "min": 1, "max": 240, "step": 1}),
                "quality": (
                    "INT",
                    {"default": 50, "min": 0, "max": 100, "step": 1,
                     "tooltip": "0–100: higher means better color quality."},
                ),
                "alpha_quality": (
                    "INT",
                    {"default": 60, "min": 0, "max": 100, "step": 1,
                     "tooltip": "0–100: higher means better alpha quality."},
                ),
                "speed": ("INT", {"default": 8, "min": 0, "max": 10, "step": 1}),
                "bit_depth": (["auto", "8-bit", "10-bit"], {"default": "auto"}),
            },
            "optional": {
                "metadata": ("METADATA",),
            },
        }

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("Notify",)
    FUNCTION = "encode"
    CATEGORY = "advAnim"
    OUTPUT_NODE = True

    def encode(
        self,
        images,
        filename_prefix="advAVIF",
        fps=48,
        quality=50,
        alpha_quality=60,
        speed=8,
        bit_depth="auto",
        metadata=None,
    ):
        try:
            fps = int(fps)
            quality = int(quality)
            alpha_quality = int(alpha_quality)
            speed = int(speed)
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("AdvAVIF: FPS, quality, alpha quality, and speed must be integers.")

        if not 1 <= fps <= 240:
            raise RuntimeError("AdvAVIF: FPS must be between 1 and 240.")
        if not 0 <= quality <= 100 or not 0 <= alpha_quality <= 100:
            raise RuntimeError("AdvAVIF: Quality and alpha quality must be between 0 and 100.")
        if not 0 <= speed <= 10:
            raise RuntimeError("AdvAVIF: Speed must be between 0 and 10.")

        batch = normalize_image_batch(images, (1, 3, 4), "AdvAVIF")
        frame_count, height, width, channels = map(int, batch.shape)
        depth = select_image_depth(bit_depth, lambda: _detect_bit_depth(batch), "AdvAVIF")
        avifenc = _find_avifenc()
        output_dir = output_directory()
        meta_payload = metadata_payload(metadata)
        filename = _safe_filename(filename_prefix)

        with numbered_output_path(output_dir, filename, "avif") as output_path:
            with tempfile.TemporaryDirectory(prefix="advavif_frames_") as temp_dir:
                prep_start = time.perf_counter()
                frame_paths = [
                    str(Path(temp_dir) / f"frame_{i:08d}.png")
                    for i in range(frame_count)
                ]
                cpu_count = cpu_threads()
                workers = _prepare_worker_count(batch, cpu_count, frame_count, width, height, channels)
                # Store uncompressed lossless PNGs when the temporary drive
                # has enough room; otherwise keep light lossless compression.
                raw_bytes = frame_count * height * (1 + width * channels * (1 if depth == 8 else 2))
                free_bytes = shutil.disk_usage(temp_dir).free
                compression = 0 if free_bytes > raw_bytes * 1.15 + 2 * 1024**3 else 1
                print(f"[advAVIF] Preparing {frame_count} frames with {workers} workers "
                      f"(PNG compression {compression}, {depth}-bit AVIF)", flush=True)

                def save_index(index):
                    _save_frame(batch[index], frame_paths[index], depth, compression)

                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for start in range(0, frame_count, workers):
                        list(pool.map(save_index, range(start, min(start + workers, frame_count))))
                print(f"[advAVIF] PNG preparation: {time.perf_counter() - prep_start:.2f}s "
                      f"({workers} workers)", flush=True)

                command = [avifenc]
                # A single input is a still AVIF; --fps is only meaningful for
                # image sequences and is omitted for static output.
                if frame_count > 1:
                    command.extend(["--fps", str(fps)])
                command.extend([
                    "--depth", str(depth), "--jobs", "all", "-q", str(quality),
                    "--qalpha", str(alpha_quality), "-s", str(speed),
                ])
                # Explicit tiles increase parallel work on large frames. Keep
                # automatic tiling for smaller images and low-core machines.
                if width >= 3000 and height >= 1600 and cpu_count >= 8:
                    command.extend(["--tilecolslog2", "2", "--tilerowslog2", "1"])
                # libaom enables row multithreading by default in modern builds.
                if meta_payload:
                    xmp_path = Path(temp_dir) / "metadata.xmp"
                    write_xmp(meta_payload, xmp_path)
                    command.extend(["--xmp", str(xmp_path)])
                    exif_path = Path(temp_dir) / "metadata.exif"
                    exif_path.write_bytes(exif_bytes(meta_payload))
                    command.extend(["--exif", str(exif_path)])
                command.extend(frame_paths)
                temp_output = Path(temp_dir) / "encoded.avif"
                command.append(str(temp_output))

                env = os.environ.copy()
                env["LC_ALL"] = "C"
                env["LANG"] = "C"
                encode_start = time.perf_counter()
                result = subprocess.run(
                    command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env, check=False,
                )
                print(f"[advAVIF] AV1 encoding: {time.perf_counter() - encode_start:.2f}s")
                if result.returncode != 0:
                    details = (result.stderr or result.stdout or "No encoder error output.")[-8000:]
                    raise RuntimeError(
                        f"AdvAVIF: avifenc failed with exit code {result.returncode}.\n{details}"
                    )
                if not temp_output.exists() or temp_output.stat().st_size == 0:
                    raise RuntimeError("AdvAVIF: avifenc returned success but did not create an output file.")
                atomic_install_file(temp_output, output_path)
        has_alpha_channel = channels == 4
        file_size = output_path.stat().st_size / 1024.0
        metadata_note = (
            f" | metadata: {len(meta_payload['metadata'])} fields embedded"
            if meta_payload else " | metadata: none supplied"
        )
        summary = (
            f"{'Animated' if frame_count > 1 else 'Static'} AVIF | {width}x{height} | "
            f"{frame_count} frame(s)" + (f" @ {fps} FPS | " if frame_count > 1 else " | ") +
            f"{depth}-bit | quality {quality} | alpha quality {alpha_quality} | "
            f"speed {speed} | {file_size:.1f} KB | "
            f"{'RGBA input' if has_alpha_channel else 'RGB input (opaque)'}{metadata_note}"
        )
        print(f"[advAVIF] {summary}")

        # A dedicated frontend <img> widget displays AVIF directly. Do not
        # emit ComfyUI's generic `animated` flag: its current frontend routes
        # non-PNG/WebP animated outputs through the video player, which cannot
        # play an AVIF image sequence.
        preview_descriptor = {
            "filename": output_path.name,
            "subfolder": "",
            "type": "output",
        }

        return {
            "ui": {
                "text": [summary],
                "avif_preview": [preview_descriptor],
            },
            "result": (True,),
        }
