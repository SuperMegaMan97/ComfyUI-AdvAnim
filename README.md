# ComfyUI-AdvAnim

<p align="center">
  <img src="https://github.com/SuperMegaMan97/ComfyUI-AdvAnim/blob/main/icon.webp" alt="ComfyUI-AdvAnim icon" width="256" />
</p>

Load, preview, process and save animations in ComfyUI.

## Installation

Place one copy in `ComfyUI/custom_nodes/ComfyUI-AdvAnim/`. Install the tools
for the nodes you use, restart ComfyUI and refresh the browser.

## Loading and previewing

| Node | How it works |
| --- | --- |
| **advAnim Load Image(s)** | Choose a folder in Sequential mode or one PNG, WebP, AVIF or JXL in Single mode. Returns the image, mask, positive prompt and filename. |
| **advAnim Load Animation** | Select one multiframe AVIF, WebP, WebM, MP4, MKV or MOV. Returns Images, Masks, Audio, +Prompt, Filename and Image Count. |
| **advAnim Preview Anim** | Shows a still or a muted, looping H.264 preview at about 0.25 MP or less. **FPS** accepts integers from 1 to 240 and defaults to **48**. Image(s) and optional Audio pass through unchanged. |

**Sequential** is the default for Load Image(s). Select a folder, confirm the
still-image count and click Run once. The workflow runs once per still in
natural filename order, skipping animations and subfolders. Use one connected
Sequential loader, leave Auto Queue off and keep the workflow open.
Switch to **Single** to pick one image. Load Animation always takes one file.

Both pickers open in the output folder. Masks are white where transparent.
Filenames omit the extension. Silent inputs return no audio.

**Frame selection** starts at 0. End Frame is inclusive and defaults to -1
(last frame). Frameskip 1 keeps every frame. Start 2, End 7 and Frameskip 2
keep frames 2, 4 and 6. Audio spans the selected interval. For constant-rate
sources, divide source FPS by Frameskip to preserve playback speed.
Preview FPS and save FPS are independent.

Connect **Audio** to Preview Anim and unmute the player to hear the loop.
Only the preview uses mono Opus at about 68 kbps. It plays the first audio
batch item up to the video duration. Shorter tracks end in silence.
Single images display as stills and pass audio through without playback.

## Saving

All save nodes support alpha, optional METADATA, numbered filenames,
inline previews and a Notify output. Default playback is 48 FPS.

| Node | Format | Requires |
| --- | --- | --- |
| **advAnim Save AVIF** | Still or animated, 8/10-bit | [avifenc](https://github.com/AOMediaCodec/libavif) with `-q` and `--qalpha` |
| **advAnim Save WEBP** | Still or animated, 8-bit, lossless by default | Pillow with WebP |
| **advAnim Save JXL** | Still or animated, 8/16-bit, lossless by default | [cjxl](https://github.com/libjxl/libjxl) with PNG/APNG support |
| **advAnim Save WEBM** | VP9 with optional Opus audio, lower CRF gives higher quality | [FFmpeg](https://ffmpeg.org/) with libvpx-vp9 and libopus for audio |

## Other nodes

- **advAnim Frameskip** keeps every Nth frame in an end-exclusive range.
  Reverse the endpoints to process both ends and keep the middle intact.
- **advAnim Counter** increments per execution and resets when the queue is idle.
- **advAnim BGREM** removes backgrounds with RMBG-3.0 and RIFE. Frameskip 2
  and Multiplier 1 preserve frame count while segmenting about half the frames.
  Use [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) or native Fibo 2.0.
  OpenCV is optional for refinement.

| Model | Default filename | Under `ComfyUI/models/` |
| :--- | :--- | :--- |
| RMBG-3.0 | `rmbg-3.0-bf16.safetensors` | `diffusion_models/` |
| Fibo2 CLIP | `qwen3vl_4b_fp8_scaled.safetensors` | `text_encoders/` |
| FLUX.2 VAE | `flux2-vae.safetensors` | `vae/` |
| RIFE | `rife_v4.26.safetensors` | `frame_interpolation/` |

## Decoder setup

Use Pillow with WebP and AVIF support. Still images can also use `avifdec`
or `djxl` with optional `jxlinfo`. Video loading and batch previews use
PyAV (`av`) with libvpx for transparent WebM and libx264 for previews. Audio previews also use libopus.

Add command-line tools to PATH or set `FFMPEG_BINARY`, `FFPROBE_BINARY`,
`AVIFENC`, `AVIFDEC`, `CJXL`, `DJXL` and `JXLINFO` as needed.
