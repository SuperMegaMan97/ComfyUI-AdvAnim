# ComfyUI-AdvAnim

<p align="center">
  <img src="https://github.com/SuperMegaMan97/ComfyUI-AdvAnim/blob/main/icon.webp" alt="ComfyUI-TreeStyles icon" width="256" />
</p>


Advanced animation tools for ComfyUI. Remove backgrounds, preserve transparency,
and export images and animations (with alpha) in AVIF, WebP, WebM, or JPEG XL — directly from your workflow.

## Nodes

| Node | Description |
| :--- | :--- |
| **advAnim BGREM** | RMBG-3.0 background removal with RIFE frame interpolation and detail-preserving mask refinement. |
| **advAnim AVIF** | Static and animated AVIF with transparency and 8-bit or 10-bit encoding. |
| **advAnim WEBP** | Static and animated WebP with transparency, lossless and lossy compression. |
| **advAnim JXL** | Static and animated JPEG XL with transparency, lossless and lossy encoding, and 8-bit or 16-bit precision. |
| **advAnim WEBM** | VP9 WebM with transparency and optional Opus audio. |

## Installation

1. Clone or download this repository into `ComfyUI/custom_nodes/ComfyUI-AdvAnim/`.
2. Install the dependencies for the nodes you intend to use.
3. Restart ComfyUI and refresh your browser.

### Dependencies

| Node | Requirements |
| :--- | :--- |
| AVIF | [libavif](https://github.com/AOMediaCodec/libavif), with `avifenc` supporting `-q` and `--qalpha`. |
| JXL | [libjxl](https://github.com/libjxl/libjxl) command-line tools (cjxl), with PNG/APNG input support. |
| WEBP | Pillow with WebP support (normally included with ComfyUI). |
| WEBM | [FFmpeg](https://ffmpeg.org/) with `libvpx-vp9`; `libopus` for audio. |
| BGREM | [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) or ComfyUI's native Fibo 2.0 nodes, plus built-in RIFE interpolation nodes. OpenCV is required for optional foreground refinement. |

Python dependencies include PyTorch, NumPy, and Pillow, normally supplied by ComfyUI.
`piexif` and `psutil` are optional.

Make FFmpeg, avifenc, and cjxl available on your system's `PATH`, or set the
`FFMPEG_BINARY`, `AVIFENC`, and `CJXL` environment variables to their executable paths.
`FFPROBE_BINARY` can also be set to specify the optional FFmpeg verification tool.

> [!IMPORTANT]
> When upgrading, remove the old plugin folder (including any folder named
> `advAnim`) before installing the new version to avoid obsolete scripts or duplicate nodes.

## Exporting animations

Connect an `IMAGE` or image batch to one of the export nodes. Files are saved
to the ComfyUI output directory with sequential filenames such as
`animation-01.avif`, `animation-02.avif`, and so on.

All four exporters include inline previews and optional `METADATA` support
for LoRA Manager-compatible generation parameters.

Each exporter has a single Boolean output, **Notify**, which returns `True`
after a successful save. Connect it to a notification or downstream control node.

### Quality reference

| Format | Quality range | Default | Direction |
| :--- | :---: | :---: | :--- |
| AVIF — color | 0–100 | 50 | Higher = better |
| AVIF — alpha | 0–100 | 60 | Higher = better |
| WebP | 0–100 | 80 | Higher = better (lossy) |
| JPEG XL | 0–100 | 80 | Higher = better (lossy); 100 = lossless |
| WebM | 0–63 | 30 | Lower = better |

**Lossless WebP:** higher values increase compression effort, not image quality.
All quality guides are available as hover tooltips.

### Export settings

All exporters default to **48 FPS** and automatic bit depth.

| Format | Additional controls | Notes |
| :--- | :--- | :--- |
| AVIF | Alpha quality, speed (default `8`) | Speed 0–10; higher is faster. Auto bit depth estimates input precision. |
| WebP | Lossless (default `True`), speed (`Quality` or `Fast`) | WebP files are always 8-bit, regardless of input precision. |
| JPEG XL | Lossless (default `True`), effort 3–9 (default `7`) | Auto selects 8- or 16-bit; higher effort is slower. |
| WebM | Optional AUDIO | 0 CRF requests lossless VP9 encoding, but RGB-to-YUV conversion still applies. |

AVIF, WebP and JPEG XL export a still image when given a single frame.
WebM uses CPU-based VP9 encoding. Its 10-bit alpha mode requires a compatible
FFmpeg build; otherwise, use automatic or 8-bit mode. Odd dimensions are padded
to even dimensions, and optional audio is padded or trimmed to match the video.

JPEG XL uses a PNG/APNG input preview (up to 768 pixels on its longest side) because browser JPEG XL animation support varies. The preview is not a decoded quality comparison; the saved output is a real .jxl file.

## Background removal

**advAnim BGREM** combines RMBG-3.0 segmentation and RIFE interpolation in one node.

It processes selected anchor frames in batches of four, interpolates both RGB
and alpha between the anchors, and returns a single RGBA `IMAGE` batch ready
for export. Mask tightening helps preserve fine hair and line-art details.

If the external RMBG-3.0 node is missing from the registry, BGREM falls back to ComfyUI’s native Fibo 2.0 encoder, sampler and VAE decoder with the same selected models. This fallback may have slight mask differences and processes references individually.

### Models

Place the models in their respective ComfyUI model directories.

| Model | Default filename | Directory under `ComfyUI/models/` |
| :--- | :--- | :--- |
| RMBG-3.0 | `rmbg-3.0-bf16.safetensors` | `diffusion_models/` |
| Fibo2 CLIP | `qwen3vl_4b_fp8_scaled.safetensors` | `text_encoders/` |
| FLUX.2 VAE | `flux2-vae.safetensors` | `vae/` |
| RIFE | `rife_v4.26.safetensors` | `frame_interpolation/` |

### Settings

| Setting | Default | Description |
| :--- | :---: | :--- |
| Frameskip | 2 | Process every Nth source frame with RMBG; interpolate the gaps. |
| Multiplier | 1 | Interpolation multiplier for the original frame sequence. |
| Blur | 1 | Soften mask edges. |
| Tighten | 1.1 | Detail-preserving mask erosion; 0 disables tightening. |
| Refine | False | Improve foreground color estimation. |
| Unload | False | Unload the RMBG diffusion model after segmentation. |
| Steps | 1 | RMBG-3.0 sampling steps. |

| Frameskip | Multiplier | Result |
| :---: | :---: | :--- |
| 1 | 1 | Process every frame; preserve the original frame count. |
| 2 | 1 | Process approximately half the frames; preserve the original frame count. |
| 2 | 2 | Process approximately half the frames; nearly double the frame count. |

> [!TIP]
> Start with Frameskip **2** and Multiplier **1** for efficient background
> removal without changing the number of frames. Set the export FPS to match
> your intended playback rate.

The output and original input must still fit in available memory. RIFE is loaded
only when interpolation is required.
