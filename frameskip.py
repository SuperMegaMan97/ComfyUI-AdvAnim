"""Keep every Nth frame inside one or two selected frame ranges."""
import torch


class AdvAnimFrameskip:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "start_frame": ("INT", {"default": 0, "min": 0, "max": 2147483647, "step": 1}),
            "end_frame": ("INT", {"default": 100, "min": 0, "max": 2147483647, "step": 1}),
            "frameskip": ("INT", {"default": 2, "min": 1, "max": 2147483647, "step": 1}),
            "images": ("IMAGE",),
        }}

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("Images",)
    FUNCTION = "apply_frameskip"
    CATEGORY = "advAnim"
    DESCRIPTION = (
        "Pass frames unchanged outside the selected range and keep every Nth "
        "frame inside it. If Start Frame is greater than End Frame, skip at "
        "both ends and pass the middle unchanged. Frame ranges are end-exclusive."
    )

    def apply_frameskip(self, start_frame, end_frame, frameskip, images):
        if not isinstance(images, torch.Tensor):
            raise TypeError("advAnim Frameskip expects a ComfyUI IMAGE tensor.")
        if images.ndim != 4:
            raise ValueError("advAnim Frameskip expects IMAGE shape [frames, height, width, channels].")

        count = int(images.shape[0])
        step = max(1, int(frameskip))
        start = min(count, max(0, int(start_frame)))
        end = min(count, max(0, int(end_frame)))
        if count == 0 or step == 1 or start == end:
            return (images,)

        indices = torch.arange(count, device=images.device)
        if start < end:
            # Ordinary interval: only [start, end) is decimated.
            keep = (indices < start) | (indices >= end) | ((indices - start) % step == 0)
        else:
            # Wrapped interval: decimate [0, end) and [start, count),
            # leaving the middle [end, start) untouched.
            in_prefix = indices < end
            in_suffix = indices >= start
            keep = (~(in_prefix | in_suffix)) | (in_prefix & (indices % step == 0)) | \
                   (in_suffix & ((indices - start) % step == 0))

        selected = indices[keep]
        return (images.index_select(0, selected),)
