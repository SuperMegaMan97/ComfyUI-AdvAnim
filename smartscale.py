"""Megapixel-based image and mask resizing to standard aspect ratios."""

import math

import numpy as np


_RATIOS = ((1, 1), (2, 3), (3, 4), (9, 16), (3, 2), (4, 3), (16, 9), (21, 9))
_MULTIPLE = 32


def target_size(width, height, megapixels):
    """Calculate the nearest aligned width/height to the selected ratio's ideal size."""
    megapixels = float(megapixels)
    if width < 1 or height < 1 or not math.isfinite(megapixels) or megapixels <= 0:
        raise ValueError("Smart Scale requires positive dimensions and MegaPixels.")
    # Log distance treats reciprocal portrait/landscape ratios equally.
    ratio = min(_RATIOS, key=lambda r: abs(math.log((width / height) / (r[0] / r[1]))))
    aspect = ratio[0] / ratio[1]
    pixels = megapixels * 1_000_000
    def align(value):
        return max(_MULTIPLE, int(value / _MULTIPLE + 0.5) * _MULTIPLE)
    return align(math.sqrt(pixels * aspect)), align(math.sqrt(pixels / aspect))


def _lanczos(x):
    return np.where(np.abs(x) < 3, np.sinc(x) * np.sinc(x / 3), 0)


def _axis_samples(source, target):
    scale = min(1.0, target / source)
    center = (np.arange(target, dtype=np.float64) + 0.5) * source / target - 0.5
    taps = int(math.ceil(3 / scale))
    indices = np.floor(center).astype(np.intp)[:, None] + np.arange(1-taps, taps+1)
    distances = ((indices - center[:, None]) * scale).astype(np.float32)
    return indices.clip(0, source - 1), distances


def _axis_resize(frame, size, axis):
    if frame.shape[axis] == size:
        return frame
    source = np.moveaxis(frame, axis, 0)
    indices, distances = _axis_samples(len(source), size)
    weights = _lanczos(distances).astype(np.float32)
    weights /= weights.sum(axis=1, keepdims=True)
    result = np.zeros((size, *source.shape[1:]), dtype=np.float32)
    # Accumulate one tap at a time instead of building a large image x taps array.
    for tap in range(indices.shape[1]):
        result += source[indices[:, tap]] * weights[:, tap, None, None]
    return np.moveaxis(result, 0, axis)


def _separable(frame, width, height):
    # Reduce the intermediate size when one axis shrinks and the other grows.
    if width * frame.shape[0] <= height * frame.shape[1]:
        frame = _axis_resize(frame, width, 1)
        return _axis_resize(frame, height, 0)
    frame = _axis_resize(frame, height, 0)
    return _axis_resize(frame, width, 1)


def resize_frame(frame, width, height):
    """Lanczos-3 in float32; filter premultiplied RGBA to avoid colour fringes."""
    if frame.shape[:2] == (height, width):
        return frame
    rgba = frame.shape[-1] == 4
    if rgba:
        frame = frame.copy()
        frame[..., :3] *= frame[..., 3:4]
    result = _separable(frame, width, height)
    if rgba:
        alpha = result[..., 3:4]
        rgb = result[..., :3]
        np.divide(rgb, alpha, out=rgb, where=alpha > 1e-6)
        np.copyto(rgb, 0, where=alpha <= 1e-6)
    return np.clip(result, 0, 1, out=result)


def scale_batch(images, megapixels=1.0):
    import torch

    if not torch.is_tensor(images) or images.ndim not in (2, 3, 4):
        raise ValueError("Smart Scale expects IMAGE [B,H,W,C] or MASK [B,H,W].")
    if images.ndim == 4 and images.shape[-1] not in (1, 3, 4):
        raise ValueError("Smart Scale expects grayscale, RGB or RGBA images.")

    # Masks are single-channel images internally, but retain their original
    # mask shape at the output (including unbatched 2D masks).
    original_ndim = images.ndim
    batch = images
    if original_ndim == 2:
        batch = batch.unsqueeze(0)
    if original_ndim != 4:
        batch = batch.unsqueeze(-1)
    count, height, width, channels = batch.shape
    if min(count, height, width) < 1:
        raise ValueError("Smart Scale received an empty image or mask batch.")
    out_w, out_h = target_size(width, height, megapixels)
    if (out_w, out_h) == (width, height):
        return images

    output = batch.new_empty((count, out_h, out_w, channels))
    for i in range(count):
        frame = batch[i].detach().to(device="cpu", dtype=torch.float32).numpy()
        scaled = resize_frame(frame, out_w, out_h)
        output[i].copy_(torch.from_numpy(np.ascontiguousarray(scaled)))
    if original_ndim != 4:
        output = output.squeeze(-1)
    if original_ndim == 2:
        output = output.squeeze(0)
    return output


def scale_with_size(images, megapixels=1.0):
    result = scale_batch(images, megapixels)
    # IMAGE is [B,H,W,C]; MASK is [B,H,W] or [H,W].
    height, width = result.shape[1:3] if result.ndim == 4 else result.shape[-2:]
    return result, int(width), int(height)


_DESCRIPTION = (
    "Resize images or masks with Lanczos to the nearest standard aspect ratio "
    "and approximately the requested megapixels. Both dimensions are divisible "
    "by 32. Preserves transparency and the input type without cropping."
)

# MatchType is the same native connection mechanism as Resize Image/Mask.
# Retain V1 union sockets on older ComfyUI versions so the pack still loads.
try:
    from comfy_api.latest import io
except ImportError:
    io = None

if io is not None and hasattr(io, "MatchType"):
    class AdvAnimSmartScale(io.ComfyNode):
        @classmethod
        def define_schema(cls):
            template = io.MatchType.Template("input_type", [io.Image, io.Mask])
            return io.Schema(
                node_id="advAnim_SmartScale",
                display_name="advAnim Smart Scale",
                category="advAnim",
                description=_DESCRIPTION,
                inputs=[
                    io.MatchType.Input("images", template=template, display_name="Input"),
                    io.Float.Input("megapixels", display_name="MegaPixels",
                                   default=1.0, min=0.01, max=64.0, step=0.01),
                ],
                outputs=[io.MatchType.Output(template=template, display_name="Output"),
                         io.Int.Output(display_name="Width"),
                         io.Int.Output(display_name="Height")],
            )

        @classmethod
        def execute(cls, images, megapixels=1.0):
            return io.NodeOutput(*scale_with_size(images, megapixels))
else:
    class AdvAnimSmartScale:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {
                "images": ("IMAGE,MASK", {"display_name": "Input"}),
                "megapixels": ("FLOAT", {"display_name": "MegaPixels", "default": 1.0,
                                        "min": 0.01, "max": 64.0, "step": 0.01}),
            }}

        RETURN_TYPES = ("IMAGE,MASK", "INT", "INT")
        RETURN_NAMES = ("Output", "Width", "Height")
        FUNCTION = "scale"
        CATEGORY = "advAnim"
        DESCRIPTION = _DESCRIPTION

        def scale(self, images, megapixels=1.0):
            return scale_with_size(images, megapixels)
