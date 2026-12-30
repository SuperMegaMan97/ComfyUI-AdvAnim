"""Shared exporter input validation and runtime helpers."""

import math
import os
from pathlib import Path
import struct
import zlib

import numpy as np
import torch


def output_directory():
    """Use ComfyUI's output directory, with a standalone testing fallback."""
    try:
        import folder_paths
    except ImportError:
        return Path(__file__).resolve().parents[2] / "output"
    return Path(folder_paths.get_output_directory())


def cpu_threads():
    """Respect CPU affinity where supported (including containers)."""
    try:
        count = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        count = os.cpu_count() or 1
    return max(1, count)


def normalize_image_batch(images, channels, label):
    """Return a detached Float32 B/H/W/C tensor in [0, 1]."""
    if not torch.is_tensor(images):
        images = torch.as_tensor(images)
    if images.ndim == 3:
        images = images.unsqueeze(0)
    if images.ndim != 4 or images.shape[-1] not in channels:
        allowed = ", ".join(map(str, channels))
        raise ValueError(
            f"{label}: Expected IMAGE [B,H,W,C] with {allowed} channels; "
            f"got {tuple(images.shape)}."
        )
    if any(size < 1 for size in images.shape[:3]):
        raise ValueError(f"{label}: Image batch or frame dimensions are empty.")

    # Convert before inspecting the range: some unsigned integer types do not
    # implement reductions in PyTorch. Never modify a workflow's cached input.
    floating = torch.is_floating_point(images)
    images = images.detach().float()
    low, peak = torch.aminmax(images)
    peak = peak.item()
    # Exporters only read this tensor. Reuse valid ComfyUI input as-is.
    if floating and peak <= 1 and low.item() >= 0:
        return images
    if not math.isfinite(peak):
        # An isolated NaN or infinity must not change the scale of valid pixels.
        peak = float(torch.nan_to_num(
            images, nan=0.0, posinf=0.0, neginf=0.0
        ).max().item())
    if not floating or peak > 1.5:
        divisor = 255.0 if peak <= 255 else 1023.0 if peak <= 1023 else 65535.0
        images = images / divisor
    else:
        images = images.clone()
    return images.nan_to_num_(nan=0.0, posinf=1.0, neginf=0.0).clamp_(0, 1)


def fps_input():
    return "INT", {"default": 48, "min": 1, "max": 240, "step": 1}


def select_image_depth(requested, batch, label, high=10):
    """Infer extra precision in bounded chunks when no hint is supplied."""
    requested = str(requested).strip().lower()
    if requested in ("8-bit", f"{high}-bit"):
        return int(requested.split("-")[0])
    if requested != "auto":
        raise RuntimeError(f"{label}: Unsupported bit depth setting: {requested}")
    for frame in batch:
        scaled = frame * 255
        if (scaled - scaled.round()).abs_().amax() > 1e-4:
            return high
    return 8


def save_result(path, summary):
    """Serve the finished file directly through the matching preview widget."""
    descriptor = {"filename": path.name, "subfolder": "", "type": "output"}
    key = path.suffix[1:].lower() + "_preview"
    return {"ui": {"text": [summary], key: [descriptor]}, "result": (True,)}


def write_png_sequence(path, arrays, count, width, height, channels, depth, fps, *,
                       compression=1, srgb=True):
    """Stream PNG/APNG frames, including exact 1/fps delays and full RGBA."""
    animated = count > 1
    dtype = np.uint8 if depth == 8 else np.dtype(">u2")
    maximum = 255 if depth == 8 else 65535
    row_bytes = width * channels * (depth // 8)
    block_rows = max(1, min(height, (2 * 1024**2) // (row_bytes + 1)))

    with open(path, "wb") as stream:
        def chunk(kind, data):
            stream.write(struct.pack(">I", len(data)))
            stream.write(kind)
            stream.write(data)
            stream.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(kind)) & 0xffffffff))

        stream.write(b"\x89PNG\r\n\x1a\n")
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth,
                                  {1: 0, 3: 2, 4: 6}[channels], 0, 0, 0))
        if srgb:
            chunk(b"sRGB", b"\x00")
        if animated:
            chunk(b"acTL", struct.pack(">II", count, 0))  # infinite looping
        sequence = 0

        for index, arr in enumerate(arrays):
            if animated:
                chunk(b"fcTL", struct.pack(">IIIIIHHBB", sequence, width, height,
                                          0, 0, 1, fps, 0, 0))
                sequence += 1
            compressor = zlib.compressobj(compression)

            def emit(payload):
                nonlocal sequence
                if not payload:
                    return
                if index == 0:
                    chunk(b"IDAT", payload)
                else:
                    chunk(b"fdAT", struct.pack(">I", sequence) + payload)
                    sequence += 1

            for start in range(0, height, block_rows):
                rows = arr[start:start + block_rows]
                scaled = np.multiply(rows, maximum, dtype=np.float32, order="C")
                pixels = np.rint(scaled, out=scaled).astype(dtype)
                scanlines = np.zeros((len(rows), row_bytes + 1), dtype=np.uint8)
                scanlines[:, 1:] = pixels.view(np.uint8).reshape(len(rows), row_bytes)
                emit(compressor.compress(memoryview(scanlines)))
            emit(compressor.flush())
        chunk(b"IEND", b"")
