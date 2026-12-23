"""Shared exporter input validation and runtime helpers."""

import math
import os
from pathlib import Path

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
    peak = float(images.max().item())
    if not math.isfinite(peak):
        # An isolated NaN or infinity must not change the scale of valid pixels.
        peak = float(torch.nan_to_num(
            images, nan=0.0, posinf=0.0, neginf=0.0
        ).max().item())
    if not floating or peak > 1.5:
        divisor = 255.0 if peak <= 255 else 1023.0 if peak <= 1023 else 65535.0
        images = images / divisor
    return torch.nan_to_num(
        images, nan=0.0, posinf=1.0, neginf=0.0
    ).clamp_(0.0, 1.0)


def select_image_depth(requested, detect, label):
    """Resolve an explicit input precision or lazily run the auto heuristic."""
    requested = str(requested).strip().lower()
    if requested == "auto":
        return detect()
    if requested in ("8-bit", "10-bit"):
        return int(requested.split("-", 1)[0])
    raise RuntimeError(f"{label}: Unsupported bit depth setting: {requested}")
