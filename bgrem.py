"""advAnim BGREM: RMBG-3.0 with sampled-frame segmentation and joint image/mask interpolation."""
import inspect
import re

import numpy as np
import torch
import torch.nn.functional as F

try:
    import cv2
except Exception:
    cv2 = None


def _folder_files(folder_names, predicate=None):
    try:
        import folder_paths
    except Exception:
        return []
    found = set()
    for folder in folder_names:
        try:
            names = folder_paths.get_filename_list(folder) or []
        except Exception:
            names = []
        for name in names:
            if predicate is None or predicate(name):
                found.add(name)
    return sorted(found, key=lambda name: (name.lower(), name))


def _preferred(options, preferred, fallback="<no models found>"):
    if not options:
        return [fallback]
    selected = next((name for name in preferred if name in options), None)
    if selected is None:
        selected = options[0]
    return [selected, *[name for name in options if name != selected]]


def _unwrap(value):
    if hasattr(value, "result") and type(value).__name__ == "NodeOutput":
        blocked = getattr(value, "block_execution", None)
        if blocked:
            raise RuntimeError(str(blocked))
        value = value.result
    if isinstance(value, dict) and "result" in value:
        return value["result"]
    return value


def _first_output(value, label):
    value = _unwrap(value)
    if isinstance(value, (tuple, list)):
        if not value:
            raise RuntimeError(f"{label} returned no outputs.")
        return value[0]
    return value


def _call_legacy_node(class_name, method_names, **kwargs):
    try:
        import nodes
    except Exception as exc:
        raise RuntimeError("ComfyUI node registry is unavailable.") from exc

    cls = (getattr(nodes, "NODE_CLASS_MAPPINGS", {}) or {}).get(class_name)
    if cls is None:
        raise RuntimeError(f"Required ComfyUI node {class_name} is unavailable.")

    instance = cls()
    candidates = []
    fn_name = getattr(cls, "FUNCTION", None)
    if fn_name:
        candidates.append(fn_name)
    candidates.extend(method_names)

    for method_name in dict.fromkeys(candidates):
        method = getattr(instance, method_name, None)
        if not callable(method):
            continue
        try:
            signature = inspect.signature(method)
            accepts_kwargs = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in signature.parameters.values()
            )
            accepted = dict(kwargs) if accepts_kwargs else {
                key: val for key, val in kwargs.items()
                if key in signature.parameters
            }
        except (TypeError, ValueError):
            accepted = dict(kwargs)
        while True:
            try:
                return _unwrap(method(**accepted))
            except TypeError as exc:
                marker = "unexpected keyword argument "
                if marker not in str(exc):
                    raise
                unexpected = str(exc).split(marker, 1)[1].strip().strip("'\"")
                if unexpected not in accepted:
                    raise
                accepted.pop(unexpected)

    raise RuntimeError(f"{class_name} has no compatible loader method.")


def _load_rmbg_components(diffusion_model, clip_name, vae_name):
    model = _first_output(
        _call_legacy_node(
            "UNETLoader", ("load_unet", "load_model"),
            unet_name=diffusion_model, weight_dtype="default",
        ),
        "Diffusion model loader",
    )
    clip = _first_output(
        _call_legacy_node(
            "CLIPLoader", ("load_clip", "load_model"),
            clip_name=clip_name, type="fibo2", device="default",
        ),
        "CLIP loader",
    )
    vae = _first_output(
        _call_legacy_node(
            "VAELoader", ("load_vae", "load_model"),
            vae_name=vae_name,
        ),
        "VAE loader",
    )
    return model, clip, vae


def _rmbg3_class(registry, display_names):
    # The legacy mapping is preferred. Also accept the same RMBG-3.0 node
    # if its registration/display name changes (never substitute RMBG-2/VRMBG).
    cls = registry.get("AILab_RMBG3")
    if cls is not None:
        return cls
    for key, candidate in registry.items():
        names = (key, display_names.get(key, ""), getattr(candidate, "__name__", ""))
        for name in names:
            normalized = re.sub(r"[^a-z0-9]", "", str(name).lower())
            if normalized in ("ailabrmbg3", "ailabrmbg30", "rmbg3", "rmbg30",
                              "rmbg3rmbg", "rmbg30rmbg"):
                return candidate
    return None


def _native_rmbg3(image, model, clip, vae, mask_blur, unload_model, steps):
    """Use the same Fibo 2.0 RMBG weights through ComfyUI's native nodes."""
    import nodes
    import comfy.model_management as mm

    registry = getattr(nodes, "NODE_CLASS_MAPPINGS", {}) or {}
    encoder = registry.get("TextEncodeFibo2")
    if encoder is None:
        try:
            from comfy_extras.nodes_fibo2 import TextEncodeFibo2 as encoder
        except ImportError as exc:
            raise RuntimeError(
                "advAnim BGREM: Neither AILab_RMBG3 nor native TextEncodeFibo2 is available. "
                "Check ComfyUI startup logs for the RMBG/Fibo import error."
            ) from exc
    print("[advAnim BGREM] AILab_RMBG3 unavailable; using native Fibo 2.0 matting.", flush=True)
    prompt = ('{"edit_instruction": "Generate a detailed grayscale alpha matte. '
              'Map the opaque foreground to white and the background to black. '
              'Produce soft, anti-aliased grayscale gradients at the edges of the subject '
              'to represent fine details and transparency."}')
    masks = []
    # Fibo's reference-image encoder expects a single source image; avoid
    # treating unrelated animation frames as multiple edit references.
    for frame in image[..., :3].split(1):
        # The V3 Autogrow input is a dictionary when called directly, not
        # the flattened image_1 key used in workflow JSON.
        reference = frame.contiguous()
        method = encoder.execute
        kwargs = dict(clip=clip, vae=vae, prompt=prompt, negative_prompt="",
                      width=0, height=0, batch_size=1)
        if "images" in inspect.signature(method).parameters:
            kwargs["images"] = {"image_1": reference}
        else:
            kwargs["image_1"] = reference
        encoded = _unwrap(method(**kwargs))
        if not isinstance(encoded, (tuple, list)) or len(encoded) < 3:
            raise RuntimeError("advAnim BGREM: TextEncodeFibo2 did not return positive, negative and latent.")
        conditioning, negative, latent = encoded[:3]
        if not isinstance(latent, dict) or "samples" not in latent:
            raise RuntimeError("advAnim BGREM: Unsupported TextEncodeFibo2 latent output.")
        sampled = _first_output(
            _call_legacy_node("KSampler", ("sample", "execute"),
                              model=model, seed=0, steps=int(steps), cfg=1.0,
                              sampler_name="euler", scheduler="simple",
                              positive=conditioning, negative=negative,
                              latent_image=latent, denoise=1.0),
            "RMBG-3.0 KSampler",
        )
        decoded = _first_output(
            _call_legacy_node("VAEDecode", ("decode", "execute"), vae=vae, samples=sampled),
            "RMBG-3.0 VAE decode",
        )
        matte = decoded[..., 0].float().clamp(0, 1)
        matte = F.interpolate(matte[:, None], size=image.shape[1:3],
                              mode="bicubic", align_corners=False)[:, 0].clamp(0, 1)
        radius = max(0, int(round(float(mask_blur))))
        if radius:
            # Separable Gaussian smoothing; keep border pixels replicated.
            axis = torch.arange(-radius, radius + 1, device=matte.device, dtype=matte.dtype)
            kernel = torch.exp(-0.5 * (axis / max(radius / 2.0, 0.5)) ** 2)
            kernel = kernel / kernel.sum()
            m = matte[:, None]
            m = F.conv2d(F.pad(m, (radius, radius, 0, 0), mode="replicate"),
                         kernel[None, None, None, :])
            m = F.conv2d(F.pad(m, (0, 0, radius, radius), mode="replicate"),
                         kernel[None, None, :, None])
            matte = m[:, 0]
        masks.append(matte.to(device=image.device, dtype=torch.float32))

    if unload_model:
        # Unload only the RMBG diffusion model, not the cached CLIP or VAE.
        # If ComfyUI changes its internal ledger, leave offloading to ComfyUI.
        loaded_models = getattr(mm, "current_loaded_models", None)
        if isinstance(loaded_models, list):
            for entry in list(loaded_models):
                patcher = getattr(entry, "model", None)
                if patcher is model or (patcher is not None and
                        callable(getattr(patcher, "is_clone", None)) and patcher.is_clone(model)):
                    if entry.model_unload():
                        loaded_models.remove(entry)
            if hasattr(mm, "soft_empty_cache"):
                mm.soft_empty_cache()
    return torch.cat(masks, dim=0)


def _run_rmbg3(image, model, clip, vae, mask_blur, refine_foreground,
               unload_model, steps):
    try:
        import nodes
    except Exception as exc:
        raise RuntimeError("ComfyUI node registry is unavailable.") from exc

    cls = _rmbg3_class(getattr(nodes, "NODE_CLASS_MAPPINGS", {}) or {},
                       getattr(nodes, "NODE_DISPLAY_NAME_MAPPINGS", {}) or {})
    if cls is None:
        return _native_rmbg3(image, model, clip, vae, mask_blur, unload_model, steps)
    instance = cls()
    method_name = getattr(cls, "FUNCTION", "process")
    method = getattr(instance, method_name, None)
    if not callable(method):
        method = getattr(instance, "process", None)
    if not callable(method):
        raise RuntimeError("AILab_RMBG3 does not expose its process method.")

    result = method(
        model=model,
        clip=clip,
        vae=vae,
        image=image[..., :3].contiguous(),
        sensitivity=1.0,
        mask_blur=int(round(float(mask_blur))),
        mask_offset=0,
        invert_output=False,
        refine_foreground=bool(refine_foreground),
        unload_model=bool(unload_model),
        steps=int(steps),
        seed=0,
        background="Alpha",
        background_color="#222222",
    )
    result = _unwrap(result)
    if not isinstance(result, (tuple, list)) or len(result) < 2:
        raise RuntimeError("AILab_RMBG3 did not return IMAGE and MASK.")
    mask = result[1]
    # The RMBG RGB(A) output is unused; release it before mask processing.
    del result
    if not torch.is_tensor(mask):
        raise RuntimeError("AILab_RMBG3 returned a non-tensor MASK.")
    mask = mask.to(device=image.device, dtype=torch.float32)
    if mask.ndim == 2:
        mask = mask.unsqueeze(0)
    elif mask.ndim == 4 and mask.shape[1] == 1:
        mask = mask[:, 0]
    elif mask.ndim == 4 and mask.shape[-1] == 1:
        mask = mask[..., 0]
    if mask.ndim != 3:
        raise RuntimeError(f"Unexpected RMBG mask shape: {tuple(mask.shape)}")
    if mask.shape[0] != image.shape[0]:
        raise RuntimeError(
            f"RMBG returned {mask.shape[0]} masks for {image.shape[0]} frames."
        )
    if mask.shape[-2:] != image.shape[1:3]:
        mask = F.interpolate(
            mask[:, None], size=image.shape[1:3],
            mode="bilinear", align_corners=False,
        )[:, 0]
    return mask.clamp(0.0, 1.0)


def _load_rife_model(model_name):
    try:
        from comfy_extras.nodes_frame_interpolation import FrameInterpolationModelLoader
    except Exception as exc:
        raise RuntimeError(
            "This ComfyUI version does not expose the core frame-interpolation loader."
        ) from exc
    loaded = FrameInterpolationModelLoader.execute(model_name)
    return _first_output(loaded, "RIFE model loader")


def _mask_to_bw_image(mask):
    if mask.ndim != 2:
        raise RuntimeError(f"Expected [H,W] mask, got {tuple(mask.shape)}")
    bw = mask.clamp(0.0, 1.0)[..., None]
    return bw.expand(-1, -1, 3).contiguous()


def _bw_image_to_mask(image):
    if image.ndim not in (3, 4) or image.shape[-1] not in (1, 3, 4):
        raise RuntimeError(f"Expected [H,W,C] or [B,H,W,C] image, got {tuple(image.shape)}")
    if image.shape[-1] == 1:
        return image[..., 0]
    return image[..., :3].mean(dim=-1)


def _rife_interpolate_pair_images(interp_model, image_a, image_b, multiplier):
    """Interpolate a pair of IMAGE frames, returning multiplier+1 frames including endpoints."""
    if int(multiplier) <= 1:
        return torch.stack((image_a, image_b), dim=0).contiguous()
    try:
        from comfy_extras.nodes_frame_interpolation import FrameInterpolate
    except Exception as exc:
        raise RuntimeError(
            "This ComfyUI version does not expose the core FrameInterpolate node."
        ) from exc

    pair_images = torch.stack((image_a, image_b), dim=0).contiguous()
    result = FrameInterpolate.execute(
        interp_model=interp_model,
        images=pair_images,
        multiplier=int(multiplier),
    )
    result = _first_output(result, "RIFE interpolation")
    if not torch.is_tensor(result):
        raise RuntimeError("RIFE did not return an IMAGE tensor.")
    if result.ndim != 4 or result.shape[-1] not in (1, 3, 4):
        raise RuntimeError(f"Unexpected RIFE output shape: {tuple(result.shape)}")
    if result.shape[0] != int(multiplier) + 1:
        raise RuntimeError(
            f"RIFE returned {result.shape[0]} frames; expected {int(multiplier) + 1}."
        )
    return result[..., :3].contiguous()


def _protect_thin_linear_details(alpha, threshold=0.22):
    """Detect continuous thin line structures before mask tightening.

    Optimized version: operate on a cached boolean mask so repeated threshold
    comparisons and float accumulations are avoided.
    """
    h, w = alpha.shape[-2:]
    if h < 5 or w < 5:
        return torch.zeros_like(alpha, dtype=torch.bool)

    binary = alpha >= threshold
    padded = F.pad(binary, (2, 2, 2, 2), value=False)
    center = padded[..., 2:2 + h, 2:2 + w]
    protected = torch.zeros_like(center)
    axes = (
        ((0, 1), (1, 0)),
        ((1, 0), (0, 1)),
        ((1, 1), (1, -1)),
        ((1, -1), (1, 1)),
    )
    for (dy, dx), (py, px) in axes:
        before = padded[..., 2 - dy:2 - dy + h, 2 - dx:2 - dx + w]
        after = padded[..., 2 + dy:2 + dy + h, 2 + dx:2 + dx + w]
        run = before & after
        cross_count = torch.zeros_like(center, dtype=torch.uint8)
        for distance in (1, 2):
            for sign in (-1, 1):
                cross = padded[
                    ...,
                    2 + sign * distance * py:2 + sign * distance * py + h,
                    2 + sign * distance * px:2 + sign * distance * px + w,
                ]
                cross_count.add_(cross.to(torch.uint8))
        protected |= center & run & (cross_count <= 1)
    return protected


def _smart_tighten_mask(alpha, pixels):
    """Fractional erosion that restores continuous thin strands after tightening."""
    amount = max(0.0, min(2.0, float(pixels)))
    if amount <= 0.0:
        return alpha

    protected = _protect_thin_linear_details(alpha)
    padded_1 = F.pad(alpha, (1, 1, 1, 1), value=0.0)
    eroded_1 = -F.max_pool2d(-padded_1, kernel_size=3, stride=1, padding=0)
    mix_1 = min(amount, 1.0)
    tightened = alpha + (eroded_1 - alpha) * mix_1

    if amount > 1.0:
        padded_2 = F.pad(alpha, (2, 2, 2, 2), value=0.0)
        eroded_2 = -F.max_pool2d(-padded_2, kernel_size=5, stride=1, padding=0)
        tightened = tightened + (eroded_2 - tightened) * (amount - 1.0)

    return torch.where(protected, alpha, tightened).clamp_(0.0, 1.0)


def _refine_rgb_from_mask(rgb, mask):
    """Apply RMBG-3.0's fast foreground-colour estimation to all output frames."""
    if cv2 is None:
        raise RuntimeError(
            "OpenCV and NumPy are required for RMBG foreground refinement."
        )

    source = rgb.detach().float().cpu().numpy()
    alpha = mask.detach().float().cpu().numpy()
    refined = []
    kernel = (91, 91)
    for frame, matte in zip(source, alpha):
        matte = np.clip(matte, 0.0, 1.0).astype(np.float32)
        a = matte[..., None]
        mean_a = cv2.blur(matte, kernel)[..., None]
        mean_ia = cv2.blur(frame.astype(np.float32) * a, kernel)
        foreground = np.clip(mean_ia / np.maximum(mean_a, 1e-4), 0.0, 1.0)
        blended = foreground * (1.0 - a) + frame * a
        refined.append(np.clip(blended, 0.0, 1.0))
    return torch.from_numpy(np.stack(refined)).to(device=rgb.device, dtype=rgb.dtype)


class AdvAnimBGREM:
    @classmethod
    def INPUT_TYPES(cls):
        diffusion_models = _folder_files(("diffusion_models", "unet"))
        clips = _folder_files(("text_encoders", "clip"))
        vaes = _folder_files(("vae",))
        rife_models = _folder_files(
            ("frame_interpolation",),
            predicate=lambda name: "rife" in name.lower(),
        )

        return {
            "required": {
                "image": ("IMAGE", {"display_name": "Image"}),
                "diffusion_model": (
                    _preferred(diffusion_models, ("rmbg-3.0-bf16.safetensors",)),
                    {"display_name": "Model"},
                ),
                "clip_name": (
                    _preferred(clips, ("qwen3vl_4b_fp8_scaled.safetensors",)),
                    {"display_name": "Clip"},
                ),
                "vae_name": (
                    _preferred(vaes, ("flux2-vae.safetensors",)),
                    {"display_name": "VAE"},
                ),
                "rife_model": (
                    _preferred(rife_models, ("rife_v4.26.safetensors",)),
                    {"display_name": "RIFE"},
                ),
                "frameskip": (
                    "INT",
                    {"default": 2, "min": 1, "max": 12, "step": 1,
                     "display_name": "Frameskip"},
                ),
                "multiplier": (
                    "INT",
                    {"default": 1, "min": 1, "max": 4, "step": 1,
                     "display_name": "Multiplier"},
                ),
                "mask_blur": (
                    "INT",
                    {"default": 1, "min": 0, "max": 64, "step": 1,
                     "display_name": "Blur"},
                ),
                "tighten": (
                    "FLOAT",
                    {"default": 1.1, "min": 0.0, "max": 2.0, "step": 0.1,
                     "display_name": "Tighten"},
                ),
                "refine_foreground": (
                    "BOOLEAN", {"default": False, "display_name": "Refine"},
                ),
                "unload_model": (
                    "BOOLEAN", {"default": False, "display_name": "Unload"},
                ),
                "steps": (
                    "INT",
                    {"default": 1, "min": 1, "max": 20, "step": 1,
                     "display_name": "Steps"},
                ),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("Image",)
    FUNCTION = "process"
    CATEGORY = "advAnim"
    DESCRIPTION = (
        "All-in-one RMBG-3.0 background removal. Runs RMBG on every Nth input "
        "frame in bounded batches, then interpolates the RGB and mask anchors "
        "with RIFE. Each segment is composited directly into a preallocated "
        "Float32 RGBA IMAGE output to reduce peak memory."
    )

    @torch.no_grad()
    def process(self, image, diffusion_model, clip_name, vae_name, rife_model,
                frameskip=2, multiplier=1, mask_blur=1, tighten=1.1,
                refine_foreground=False, unload_model=False, steps=1):
        if not torch.is_tensor(image) or image.ndim != 4 or image.shape[-1] not in (3, 4):
            raise ValueError("advAnim BGREM expects IMAGE shaped [B,H,W,3] or [B,H,W,4].")
        if any(size < 1 for size in image.shape[:3]):
            raise ValueError("advAnim BGREM received an empty image batch or frame.")

        frameskip = max(1, min(12, int(frameskip)))
        multiplier = max(1, min(4, int(multiplier)))
        anchor_batch_size = 4
        frame_count, height, width, _ = image.shape
        frame_count = int(frame_count)
        # Keep a view of the source; do not duplicate the whole animation.
        rgb = image[..., :3]

        def source_frame(index):
            return rgb[index].float().clamp(0.0, 1.0).contiguous()

        anchor_indices = list(range(0, frame_count, frameskip))
        if anchor_indices[-1] != frame_count - 1:
            anchor_indices.append(frame_count - 1)

        segment_pairs = max(0, len(anchor_indices) - 1)
        progress_total = max(1, len(anchor_indices) + (segment_pairs * 2) + 1)
        pbar = None
        try:
            import comfy.utils
            pbar = comfy.utils.ProgressBar(progress_total)
        except Exception:
            pbar = None

        def advance_progress():
            if pbar is not None:
                try:
                    pbar.update(1)
                except Exception:
                    pass

        model, clip, vae = _load_rmbg_components(
            diffusion_model, clip_name, vae_name
        )

        total_anchor_frames = len(anchor_indices)
        anchor_masks = torch.empty(
            (total_anchor_frames, height, width),
            dtype=torch.float32, device=image.device,
        )
        for start in range(0, total_anchor_frames, anchor_batch_size):
            end = min(start + anchor_batch_size, total_anchor_frames)
            indices = anchor_indices[start:end]
            # Advanced indexing makes a fresh tensor, so in-place clamping
            # here is safe and does not alter ComfyUI's cached input.
            anchor_batch = rgb[indices].float().contiguous().clamp_(0.0, 1.0)
            source_frame_list = ", ".join(str(i + 1) for i in indices)
            print(
                f"[advAnim BGREM] RMBG anchors {start + 1}-{end}/{total_anchor_frames} "
                f"(source frames {source_frame_list})",
                flush=True,
            )
            chunk_masks = _run_rmbg3(
                anchor_batch, model, clip, vae,
                mask_blur, refine_foreground,
                bool(unload_model) and end == total_anchor_frames,
                steps,
            )
            anchor_masks[start:end].copy_(chunk_masks)
            del anchor_batch, chunk_masks
            for _ in indices:
                advance_progress()

        # Let ComfyUI manage model caching/offloading; the node itself no
        # longer needs model handles during RIFE or compositing.
        del model, clip, vae

        # Decide whether any segment actually needs RIFE beyond a simple pair stack.
        use_rife = any(
            ((anchor_indices[idx + 1] - anchor_indices[idx]) * multiplier) > 1
            for idx in range(len(anchor_indices) - 1)
        )
        interp_model = None
        if use_rife:
            if not rife_model or rife_model == "<no models found>":
                raise RuntimeError(
                    "Interpolation requires a RIFE model in "
                    "ComfyUI/models/frame_interpolation."
                )
            interp_model = _load_rife_model(rife_model)

        # The endpoints overlap between adjacent segments. Keep the first
        # segment's left endpoint and skip it for all subsequent segments.
        output_count = (frame_count - 1) * multiplier + 1
        rgba = None
        postprocess_batch = 4

        def allocate_output(device):
            return torch.empty(
                (output_count, height, width, 4),
                dtype=torch.float32, device=device,
            )

        def finish_chunk(destination, mask):
            # Tightening and refinement are spatial, not temporal; processing
            # a few frames at a time preserves the per-frame algorithm.
            mask = _smart_tighten_mask(mask.float().clamp(0.0, 1.0), tighten)
            if refine_foreground:
                refined = _refine_rgb_from_mask(destination[..., :3], mask)
                destination[..., :3].copy_(refined)
            destination[..., 3].copy_(mask)

        if len(anchor_indices) == 1:
            rgba = allocate_output(image.device)
            rgba[0, ..., :3].copy_(source_frame(0))
            finish_chunk(rgba, anchor_masks[0:1])
        else:
            total_segments = len(anchor_indices) - 1
            cursor = 0
            for segment_index in range(total_segments):
                left = anchor_indices[segment_index]
                right = anchor_indices[segment_index + 1]
                gap = right - left
                factor = max(1, int(gap * multiplier))
                skip = int(segment_index > 0)
                count = factor + 1 - skip

                print(
                    f"[advAnim BGREM] Segment {segment_index + 1}/{total_segments} "
                    f"(frames {left + 1}->{right + 1}, factor={factor})",
                    flush=True,
                )

                rgb_left, rgb_right = source_frame(left), source_frame(right)
                seg_rgb = _rife_interpolate_pair_images(
                    interp_model, rgb_left, rgb_right, factor
                )
                if rgba is None:
                    rgba = allocate_output(seg_rgb.device)
                destination = rgba[cursor:cursor + count]
                destination[..., :3].copy_(seg_rgb[skip:])
                # Release the RGB interpolation before allocating its mask
                # counterpart, rather than retaining both segment streams.
                del seg_rgb, rgb_left, rgb_right
                advance_progress()

                mask_left = _mask_to_bw_image(anchor_masks[segment_index])
                mask_right = _mask_to_bw_image(anchor_masks[segment_index + 1])
                seg_mask_images = _rife_interpolate_pair_images(
                    interp_model, mask_left, mask_right, factor
                )
                del mask_left, mask_right
                advance_progress()

                for offset in range(0, count, postprocess_batch):
                    end = min(offset + postprocess_batch, count)
                    # Match the original RGB-to-mask conversion, but only
                    # materialize one small group of alpha frames at a time.
                    mask_images = seg_mask_images[skip + offset:skip + end]
                    mask = _bw_image_to_mask(mask_images).to(device=rgba.device)
                    finish_chunk(destination[offset:end], mask)
                    del mask_images, mask

                del seg_mask_images, destination
                cursor += count

            if cursor != output_count:
                raise RuntimeError(
                    f"BGREM wrote {cursor} frames; expected {output_count}."
                )

        del anchor_masks, interp_model
        advance_progress()

        print(
            f"[advAnim BGREM] Input {frame_count} frame(s); "
            f"RMBG anchor frames={len(anchor_indices)}; "
            f"output {rgba.shape[0]} frame(s); "
            f"frameskip={frameskip}; multiplier={multiplier}.",
            flush=True,
        )
        return (rgba,)

