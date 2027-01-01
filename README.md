# ComfyUI-AdvAnim

<table>
  <tr>
    <td width="100%" valign="middle"><h1>ComfyUI-AdvAnim</h1></td>
    <td valign="middle" nowrap>
      <a href="https://ko-fi.com/supermegaman">
        <img src="https://img.shields.io/badge/Ko--fi-F16061?style=flat&logo=ko-fi&logoColor=white" alt="Ko-fi" height="24" />
      </a>
    </td>
  </tr>
</table>

<p align="center">
  <img src="icon.webp" alt="ComfyUI-AdvAnim icon" width="256" />
</p>

ComfyUI nodes for still images, animations, video, masks, audio and generation metadata.

## Formats

| Media | Load | Save |
| --- | --- | --- |
| Still images | PNG, WebP, AVIF, JXL | WebP, AVIF, JXL |
| Animated images | WebP, AVIF | WebP, AVIF, JXL |
| Video | WebM, MP4, MKV, MOV | WebM with optional Opus audio |

## Install

1. Extract the extension to `ComfyUI/custom_nodes/ComfyUI-AdvAnim/`. Put `__init__.py` directly in that folder.
2. Install the tools your nodes need. Only BGREM requires model downloads.
3. Restart ComfyUI, refresh the browser and search for `advAnim`.

## Load and preview

### advAnim Load Image(s)

- **Single** loads one still image.
- **Sequential** queues one run per file in natural filename order. It skips animations and subfolders.
- For Sequential, use one connected loader, turn off Auto Queue, click Run once and keep the workflow open.
- Outputs the image, transparency mask, Metadata and filename without extension.

### advAnim Load Animation

- Loads one animation or video. Outputs frames, masks, optional audio, Metadata, filename and frame count.
- Frame numbers start at 0. **End Frame** includes the selected frame. Use `-1` for the last frame.
- **Frameskip** keeps every Nth frame. Audio covers the selected interval. For constant-rate video, divide source FPS by Frameskip to keep playback speed.

Both loaders show source dimensions. White mask areas are transparent. Black areas are opaque.

### advAnim Preview Anim

- Shows a still or looping video. Unmute for mono audio.
- Preview FPS ranges from 1 to 240 and defaults to 48. Set save FPS separately.
- Video previews use up to 0.25 MP. The original images and audio pass through unchanged.

## advAnim Metadata Parse

Connect **Metadata** from either loader. Select one field per node. To restore an old prompt connection, insert Metadata Parse and select **+Prompt**.

| Selection | Output |
| --- | --- |
| +Prompt (default), -Prompt | STRING with LoRA tags removed |
| Size | Width and Height (INT) |
| Seed, Steps | INT |
| CFG | FLOAT |
| Model | Local checkpoint or diffusion model filename |
| Lora Stack | LORA_STACK with separate model and CLIP strengths |
| Sampler, Scheduler | KSampler dropdown names |

- Convert downstream dropdowns to inputs to receive names.
- Loaders read advAnim metadata, A1111 parameters and standard ComfyUI API graphs. Without metadata they return an empty dictionary.
- Missing prompts return empty text. The parser skips invalid or unresolved LoRAs and returns an empty stack if none remain.
- Invalid dimensions, numeric settings, model names or sampling choices stop the run when selected. A sampler with no schedule defaults to `normal`.
- Connect Metadata directly to a save node to carry generation settings forward.

## Process

### advAnim Smart Scale

- Resizes images, animations and masks with Lanczos. Preserves alpha, frame count and input type.
- **MegaPixels** sets the target area per frame. Range 0.01–64, default 1.0.
- Snaps to the closest ratio (1:1, 2:3, 3:4, 9:16, 3:2, 4:3, 16:9 or 21:9). Rounds both dimensions to multiples of 32. Resizing can stretch the image.
- Outputs the scaled batch plus actual **Width** and **Height** as integers.

### advAnim Frameskip

Keeps every Nth frame within the selected range. End Frame is exclusive. Frames outside the range stay unchanged. Reverse Start and End to process both ends and keep the middle.

### advAnim Counter

Increments once per workflow execution. Starts at **Start Number** (default 0) and resets when the queue becomes idle.

### advAnim BGREM

- Removes backgrounds with BRIA RMBG-3.0 and outputs RGBA images.
- **Frameskip** sets the processing interval. **Multiplier** increases frame count. RIFE fills intermediate frames. Multiply save FPS by the same factor to keep playback speed.
- **Blur** softens edges. **Tighten** shrinks the foreground mask. **Refine** reduces color fringes and requires OpenCV.
- **Steps** sets processing iterations. **Unload** frees model memory after processing.

Use ComfyUI with native Fibo 2.0 support or install [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG). Place files under `ComfyUI/models/`, restart and select them in BGREM.

| Setting | Download | Folder |
| --- | --- | --- |
| Model | [RMBG-3.0 BF16](https://huggingface.co/1038lab/RMBG-3.0/resolve/main/RMBG-3.0-bf16.safetensors) or [RMBG-3.0 FP8](https://huggingface.co/1038lab/RMBG-3.0/resolve/main/RMBG-3.0-fp8.safetensors) | `diffusion_models/` |
| Clip | [qwen3vl_4b_fp8_scaled.safetensors](https://huggingface.co/Comfy-Org/Qwen3-VL/blob/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors) | `text_encoders/` |
| VAE | [flux2-vae.safetensors](https://huggingface.co/Comfy-Org/Flux-2-Dev/blob/main/split_files/vae/flux2-vae.safetensors) | `vae/` |
| RIFE | [rife_v4.26.safetensors](https://huggingface.co/Comfy-Org/Frame-Interpolation/blob/main/frame_interpolation/rife_v4.26.safetensors) | `frame_interpolation/` |

Choose one RMBG model. RIFE requires ComfyUI's frame interpolation loader. Skip RIFE for stills or when Frameskip and Multiplier both equal 1.

## Save

Each save node supports transparency, Metadata, inline previews and a Boolean **Notify** output. **Filename Prefix** sets the base name. Files are numbered in ComfyUI's output folder. FPS defaults to 48.

| Node | Settings | Required encoder |
| --- | --- | --- |
| advAnim Save AVIF | 8/10-bit, color and alpha quality, speed | [libavif](https://github.com/AOMediaCodec/libavif) `avifenc` with `-q` and `--qalpha` |
| advAnim Save WEBP | 8-bit, lossless by default, quality and speed | Pillow with WebP |
| advAnim Save JXL | 8/16-bit, lossless by default, quality and effort | [libjxl](https://github.com/libjxl/libjxl) `cjxl` with PNG/APNG support |
| advAnim Save WEBM | VP9, 8/10-bit, CRF 0 for lossless, optional audio | [FFmpeg](https://ffmpeg.org/) with libvpx-vp9 and libopus for audio |

## Decoder setup

- **WebP and AVIF** require Pillow with the matching codec. AVIF also supports `pillow-avif-plugin` or `avifdec` for stills.
- **JXL** requires `djxl`. Optional `jxlinfo` detects animations.
- **Video loading and batch previews** require PyAV (`av`). Use libvpx for transparent WebM, libx264 for video previews and libopus for audio previews.
- Install Python packages in ComfyUI's Python environment. Add executables to PATH or set `FFMPEG_BINARY`, `FFPROBE_BINARY`, `AVIFENC`, `AVIFDEC`, `CJXL`, `DJXL` or `JXLINFO` to their full paths.

[MIT license](LICENSE). Third-party licenses apply to models and encoders.
