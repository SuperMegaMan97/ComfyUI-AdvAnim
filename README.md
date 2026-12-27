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
| **advAnim Load Image(s)** | Load still PNG, WebP, AVIF and JXL images with masks and prompts, one at a time or across a whole folder. |
| **advAnim Counter** | Per-node integer counter with a collapsed-node title badge and queue-idle reset. |
| **advAnim Frameskip** | Selectively decimate one frame range, or both ends of a wrapped range, in an IMAGE batch. |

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
| Load Image(s) | Pillow (WebP/AVIF support), or avifdec as an AVIF fallback. JPEG XL loading requires djxl; jxlinfo is recommended for recognizing animations before decoding. |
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

## Loading image folders

**advAnim Load Image(s)** supports two modes:

- **Sequential (default):** Click **Load Image Path** to select a directory on the
  ComfyUI server. The current path is centered below the button; long paths show
  the last complete components that fit within 20 path characters, plus an
  ellipsis, with the full path on hover. The default is `./outputs` (ComfyUI's
  configured output directory). Selecting a folder explicitly saves its exact
  resolved path. The selector shows the number of supported image files directly
  in the folder; subfolders are not scanned and animations are skipped. Press the normal Run button once with queue
  count set to 1 and Auto Queue disabled. The extension snapshots eligible
  still images in natural filename order, then submits one full workflow job
  per image, waiting for the previous one to succeed. The counter is one-based
  during execution, the current image appears in a preview beneath the toggle,
  and the counter resets at completion, failure or interruption. The last
  displayed image remains visible until a new sequence, mode or path is chosen. Path/mode controls are disabled while
  the sequence runs. Repeated Run calls for the same active loader share its
  existing queue response rather than starting a duplicate or throwing an error.
- **Single:** Click **Load Image** to browse folders and the image-only
  thumbnail grid. Click an image once to select it and close the picker.
  Hover a thumbnail to see its filename. The selected filename is centered
  beneath the button.
  The original full path is available on hover. The counter is hidden and
  the selected image is previewed beneath the mode toggle. In both modes
  the preview fills the remaining node space and scales in both directions
  when the node is resized, without changing the image aspect ratio.
  Outputs are named **Image**, **Mask**, **+Prompt** and **Filename**, and
  retain the same slot indices/connections as Sequential's **Image(s)**,
  **Mask(s)**, **+Prompt(s)** and **Filename(s)**. Both modes read prompt metadata;
  missing metadata produces an empty string. The filename output is a STRING
  containing the current image's basename without its final extension
  (e.g. `Casual_Happy.avif` becomes `Casual_Happy`). Each Sequential job
  outputs its own filename. Switching modes remembers the
  last directory and image during the current session.

Both selectors support the up arrow for parent navigation and typing an
absolute or relative server path followed by Enter. The Single selector
lists still-image candidates in a 168 × 168 pixel thumbnail grid, with names
shown on hover. Folder names remain visible for navigation.
CPU-only PNG thumbnails are loaded lazily near the visible area and released
when scrolled out of view. Preview requests never alter the workflow. JPEG XL candidates may be validated on selection
if jxlinfo is not installed. Animations are rejected. If browsing is unavailable,
type the path manually.

The mask is derived from image transparency using ComfyUI Load Image's
convention: transparent pixels are white, opaque pixels black, semi-transparent
pixels intermediate gray. Images without alpha get a black, full-size mask.
This does not run background removal or segmentation. PNG parameters,
ComfyUI API prompt graphs, EXIF generation comments, and XMP metadata are
supported. Alpha is retained in the image output; use RGB conversion if a
downstream node requires it. Only still PNG, WebP, AVIF and JPEG XL files
are loaded, with EXIF orientation applied. Animated files and videos are ignored
in Sequential and rejected in Single.

Pillow with AVIF support is preferred. Older installations may use
`pillow-avif-plugin` or `avifdec`. Install libjxl command-line tools for JPEG XL
loading and place `djxl` and preferably `jxlinfo` on PATH.
`AVIFDEC`, `DJXL`, and `JXLINFO` can specify executable paths if needed.

Keep the ComfyUI browser tab open until Sequential finishes. Keep the originating
workflow selected for node preview updates on every subsequent image.
Follow-up jobs retain the original queue mechanism, and refresh the originating
canvas from execution outputs and completed job history. A temporary green
outline follows running nodes on compatible classic canvas renderers.
Intermediate sampler progress and newer Vue node highlights still depend on
the ComfyUI frontend. Only one connected
Sequential loader is supported per workflow; Single loaders may be used alongside
it. Each job uses a frozen copy of the compiled prompt, including seed values
and other settings. The submitted job's loader is set to Single with the individual
image path, so continuation jobs cannot recursively start another sequence.
The visible directory widget remains unchanged. Files generated after the snapshot
are not included. ComfyUI can reuse independent cached nodes; models are not
forcibly unloaded. Interrupt the active job to stop the sequence. If the browser
closes, a submitted job can finish, but the remaining jobs will not be submitted.
Direct API submissions must supply an individual file path; the loader no longer
supports image batches.

The internal node class and boolean input name `list_mode` are retained for
saved workflows: true means Sequential and false now means Single. Existing
Sequential workflows keep their connections. Previous Batch workflows must
choose a file instead of a directory. Older prompt connections are migrated
from output slot 1 to 2 by the frontend; API-only legacy workflows must adjust
their indices manually.


## advAnim Counter

**advAnim Counter** outputs an integer that starts at `Start Number` (default
`0`) and increments once each time the node executes. Its current value is
shown as a compact gray `#` badge in the node title, so it remains visible
when the node is collapsed. Each Counter node maintains its own value. The
backend and title badge reset to the configured start number after the ComfyUI
queue has remained idle.

## advAnim Frameskip

**advAnim Frameskip** takes and returns a ComfyUI `IMAGE` batch. It passes
frames unchanged outside the selected interval and keeps every Nth frame
inside it. `Start Frame` defaults to `0`, `End Frame` to `100`, and
`Frameskip` to `2`. Frame ranges use an end-exclusive boundary.

When Start Frame is lower than End Frame, only `[Start Frame, End Frame)` is
decimated. When Start Frame is greater than End Frame, the range wraps: the
leading `[0, End Frame)` and trailing `[Start Frame, frame count)` sections
are decimated independently, while the middle is passed through unchanged.
A Frameskip value of `1` passes every frame. The node uses tensor indexing
and does not modify the input batch.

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
