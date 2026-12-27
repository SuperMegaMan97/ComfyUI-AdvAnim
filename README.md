# ComfyUI-AdvAnim

<p align="center">
  <img src="https://github.com/SuperMegaMan97/ComfyUI-AdvAnim/blob/main/icon.webp" alt="ComfyUI-AdvAnim icon" width="256" />
</p>

Advanced animation tools for ComfyUI. Remove backgrounds, preserve transparency,
and export images and animations in AVIF, WebP, WebM, or JPEG XL — directly from your workflow.

## Nodes

| Node | Description |
| :--- | :--- |
| **advAnim BGREM** | RMBG-3.0 background removal with RIFE interpolation and mask refinement. |
| **advAnim AVIF** | Static/animated AVIF with alpha, 8- or 10-bit encoding. |
| **advAnim WEBP** | Static/animated WebP with alpha, lossless or lossy. |
| **advAnim JXL** | Static/animated JPEG XL with alpha, lossless or lossy, 8- or 16-bit. |
| **advAnim WEBM** | VP9 WebM with alpha and optional Opus audio. |
| **advAnim Load Image(s)** | Load still images, masks, prompts and filenames individually or sequentially. |
| **advAnim Counter** | Per-node integer counter with queue-idle reset. |
| **advAnim Frameskip** | Decimate selected ranges of an IMAGE batch. |

## Installation

1. Clone or download into `ComfyUI/custom_nodes/ComfyUI-AdvAnim/`.
2. Install the dependencies for your chosen nodes.
3. Restart ComfyUI and refresh your browser.

| Node | Dependencies |
| :--- | :--- |
| AVIF | [libavif](https://github.com/AOMediaCodec/libavif) (`avifenc` with `-q` and `--qalpha`). |
| JXL | [libjxl](https://github.com/libjxl/libjxl) (`cjxl` with PNG/APNG support). |
| WEBP | Pillow with WebP support. |
| WEBM | [FFmpeg](https://ffmpeg.org/) with `libvpx-vp9` and `libopus` for audio. |
| Load Image(s) | Pillow with WebP/AVIF support (or `avifdec`); `djxl` for JXL, preferably with `jxlinfo`. |
| BGREM | [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) or native Fibo 2.0 nodes, built-in RIFE nodes, OpenCV for optional refinement. |

PyTorch, NumPy and Pillow are normally supplied by ComfyUI; `piexif` and
`psutil` are optional. Put command-line tools on PATH or set their executable
paths via `FFMPEG_BINARY`, `FFPROBE_BINARY`, `AVIFENC`, `AVIFDEC`, `CJXL`, `DJXL` and `JXLINFO`.

> [!IMPORTANT]
> Before upgrading, remove the old plugin folder (including any named `advAnim`)
> to avoid duplicate nodes or obsolete scripts.

## Exporting animations

Connect an IMAGE or batch to an exporter. All four support alpha, inline
previews, optional LoRA Manager-compatible METADATA, sequential output filenames
(e.g. `animation-01.avif`), and a **Notify** Boolean after successful saving.
Default FPS is **48**; bit depth defaults to automatic.

| Format | Quality (default) | Other settings / notes |
| :--- | :--- | :--- |
| AVIF | 0–100 (50); alpha 0–100 (60) | Speed 0–10 (8); higher is faster. |
| WebP | 0–100 (80) | Lossless by default; Quality/Fast speed; always 8-bit. |
| JPEG XL | 0–100 (80) | Lossless by default; effort 3–9 (7); Auto 8/16-bit. |
| WebM | CRF 0–63 (30) | Lower is better; optional AUDIO; CPU VP9. |

Higher quality is better except WebM; lossless WebP quality controls compression
effort. JXL quality 100 is lossless. AVIF/WebP/JXL export stills for single-frame
inputs. JXL previews show the PNG/APNG input, not decoded output quality.
WebM pads odd dimensions and matches audio to video duration; CRF 0 still
uses RGB-to-YUV conversion. 10-bit alpha requires a compatible FFmpeg build.

## Loading images

**advAnim Load Image(s)** accepts still PNG, WebP, AVIF and JPEG XL files.

- **Sequential (default):** Click **Load Image Path**, browse to a server folder
  and select it. Confirm the number of viable still images with **OK**. The
  default `./outputs` points to ComfyUI's configured output directory.
  Subfolders and animations are excluded. Run once (queue count 1, Auto Queue
  off) to snapshot eligible files in natural filename order and execute the
  entire workflow once per image. The node displays the current image and
  one-based counter; the counter resets when the sequence ends.
- **Single:** Click **Load Image** and select a thumbnail in ascending,
  case-insensitive natural filename order (0–9, A–Z). Hover for filenames.
  The selected image appears in the node; the counter is hidden.

Both pickers support parent navigation and typed server paths (Enter).
Previews resize with the node; grid thumbnails are loaded lazily.
Switching modes remembers the last folder and image for the current session.
JXL candidates may require validation on selection without `jxlinfo`.

Outputs: **Image**, **Mask**, **+Prompt**, and **Filename** (plural labels
in Sequential). Filename excludes the extension. The mask follows ComfyUI's
alpha convention: white = transparent, black = opaque; RGB-only inputs
get a black mask. Alpha is retained, EXIF orientation applied, and embedded
PNG parameters, API prompt graphs, EXIF and XMP prompt metadata are read
(empty string if missing).

> [!IMPORTANT]
> Sequential requires one connected Sequential loader per workflow. Keep
> the browser open and originating workflow selected for live previews.
> Each job uses the original compiled settings/seeds; new files aren't
> added mid-sequence. Interrupt to stop. Direct API jobs require individual
> file paths. Legacy Batch workflows must select a file instead; API-only
> legacy prompt connections need output slot 2 instead of slot 1.

## Background removal

**advAnim BGREM** combines RMBG-3.0 segmentation (anchor frames in batches of
four), RGB/alpha RIFE interpolation, and detail-preserving mask refinement.
If ComfyUI-RMBG is absent, native Fibo 2.0 provides a fallback with potentially
slightly different masks.

### Models

| Model | Default filename | Under `ComfyUI/models/` |
| :--- | :--- | :--- |
| RMBG-3.0 | `rmbg-3.0-bf16.safetensors` | `diffusion_models/` |
| Fibo2 CLIP | `qwen3vl_4b_fp8_scaled.safetensors` | `text_encoders/` |
| FLUX.2 VAE | `flux2-vae.safetensors` | `vae/` |
| RIFE | `rife_v4.26.safetensors` | `frame_interpolation/` |

### Settings

| Setting | Default | Description |
| :--- | :---: | :--- |
| Frameskip | 2 | Segment every Nth frame; interpolate gaps. |
| Multiplier | 1 | Interpolation multiplier. |
| Blur | 1 | Soften mask edges. |
| Tighten | 1.1 | Detail-preserving erosion; 0 disables. |
| Refine | False | Improve foreground colors. |
| Unload | False | Unload RMBG after segmentation. |
| Steps | 1 | Sampling steps. |

> [!TIP]
> Frameskip **2**, Multiplier **1** processes roughly half the frames while
> preserving frame count. Frameskip **1**, Multiplier **1** processes all frames;
> Multiplier **2** nearly doubles the frame count. Match export FPS to playback.
> Input/output must fit in memory; RIFE loads only when required.

## Utilities

**advAnim Counter:** Outputs an integer starting at Start Number (default 0),
increments per execution, and displays a compact title badge even when
collapsed. Each node resets independently after the queue becomes idle.

**advAnim Frameskip:** Keeps every Nth frame inside the selected end-exclusive
range (defaults: Start 0, End 100, Frameskip 2). If Start exceeds End,
decimates the leading and trailing ranges independently, preserving the
middle. Frameskip 1 passes all frames.
