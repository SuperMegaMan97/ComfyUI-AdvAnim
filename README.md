# ComfyUI-AdvAnim

<p align="center">
  <img src="icon.webp" alt="ComfyUI-AdvAnim icon" width="256" />
</p>

A collection of ComfyUI nodes for loading, resizing, previewing, processing and saving still images and animations, including transparent backgrounds and modern image formats.

## Getting started

[ComfyUI](https://www.comfy.org/) is a visual editor where you build a workflow by connecting nodes. Each node performs a task; its sockets pass data such as images, masks or audio to the next node.

1. Install ComfyUI using the [installation guide](https://docs.comfy.org/installation). Update it before installing AdvAnim, especially if you plan to use AI background removal.
2. Download this repository and extract it into `ComfyUI/custom_nodes/ComfyUI-AdvAnim/`. Make sure `__init__.py` is directly inside that folder, not another nested folder.
3. Install the optional tools or model files listed below for the features you plan to use.
4. Restart ComfyUI and refresh your browser. Double-click the workflow canvas, search for `advAnim`, and select a node.
5. Connect the `Image(s)` output of a loader to the image input of another node by dragging a cable between the sockets. Click **Run** to execute the workflow.

A simple workflow to try first:

`advAnim Load Image(s) → advAnim Smart Scale → advAnim Preview Anim → advAnim Save WEBP`

For a single picture, set the loader's Mode to **Single**. For an animation, substitute **advAnim Load Animation**. You do not need AI models to load, resize, preview or save files.

## Loading and previewing

| Node | Purpose |
| --- | --- |
| **advAnim Load Image(s)** | Loads still PNG, WebP, AVIF or JPEG XL (JXL) files. Returns the image, transparency mask, embedded positive prompt (if available) and filename without extension. |
| **advAnim Load Animation** | Loads one animated AVIF, WebP, WebM, MP4, MKV or MOV file. Returns frames, masks, audio if present, positive prompt, filename and frame count. |
| **advAnim Preview Anim** | Displays a still or a looping video preview of an image batch. Optional Audio and Image(s) are passed through unchanged, so you can connect another node afterward. |

**Load Image(s) modes:** Sequential processes one still image per workflow run in natural filename order. Choose a folder, confirm the image count and click Run once. Keep the workflow open, leave Auto Queue off and use one connected Sequential loader. Animated files and subfolders are skipped. Single (default) selects one still file. Both file pickers start in the output folder. Both loaders display the original width × height below their previews.

**Frame selection:** Load Animation numbers frames starting at 0. End Frame includes the specified frame; -1 means the last frame. Frameskip 1 keeps every frame; Start 2, End 7, Frameskip 2 keeps frames 2, 4 and 6. Audio covers the selected interval. For constant-frame-rate input, divide the original FPS by Frameskip to maintain playback speed.

A **mask** is a grayscale image indicating which pixels to process; the loaders return white where the source is transparent. A batch is a group of images of the same size, such as consecutive animation frames.

**Preview:** FPS means frames per second. Preview FPS accepts 1–240 and defaults to 48, independently of the save FPS. Video previews are H.264 at approximately 0.25 MP or less; this does not reduce the resolution of the output images. Connect Audio and unmute the player to hear its mono Opus preview (first audio batch item, limited to the video duration; shorter audio ends in silence). A single still passes audio through without playback.

## Image and animation processing

### advAnim Smart Scale

Resize a still, every frame of an animation, or a mask without entering width or height. Connect either an IMAGE or MASK to the shared socket; the output retains the same type.

- **MegaPixels** (default 1.0): the approximate number of millions of pixels in each output image or mask. For example, 1.0 is about one million pixels.

Smart Scale always uses Lanczos resampling, which retains fine edges and detail. No AI upscaling model is needed.

Smart Scale selects the closest standard width-to-height ratio from **1:1, 2:3, 3:4, 9:16, 3:2, 4:3, 16:9 and 21:9**, using proportional ratio difference so portrait and landscape are treated equally. Both output dimensions are rounded to the nearest multiple of 32 for compatibility with common AI workflows. The result may therefore differ slightly from the requested megapixel count and ratio. MegaPixels accepts 0.01–64.0; large values need more memory.

For example, at 1.0 MP a square image becomes 992 × 992, while a 16:9 image becomes 1344 × 736. The full image is resized without cropping or padding, so snapping a nonstandard ratio may stretch it. Transparency and frame count are preserved. Scaling runs on the CPU, one frame at a time; larger resolutions can take longer.

### advAnim Frameskip

Keeps every Nth frame inside a selected range, leaving frames outside it untouched. Unlike the loader's inclusive End Frame, this node uses an exclusive end. Start 0, End 10 and Frameskip 2 keep frames 0, 2, 4, 6 and 8 within that range. Reversing Start and End processes both ends of the animation while retaining the middle. Adjust save FPS if you want to compensate for removed frames.

### advAnim Counter

Returns an integer that increases with each workflow execution, starting at Start Number (default 0). It resets when the entire queue becomes idle. Useful for naming or counting sequential jobs.

### advAnim BGREM

Removes the background of still images or animations using BRIA RMBG-3.0 and outputs images with an alpha channel (transparency). Connect the result to an AdvAnim save node to keep the transparent background.

For animations, BGREM can remove the background on selected frames and use **RIFE frame interpolation** to estimate the frames in between. Interpolation means creating intermediate frames from existing ones, rather than running background removal on every frame.

| Setting | Purpose |
| --- | --- |
| Frameskip (2) | Runs background removal on every Nth frame and always includes the last frame. Set 1 to process every frame. |
| Multiplier (1) | 1 keeps the original frame count; higher values create extra frames between originals (N frames become (N − 1) × Multiplier + 1). Increase save FPS proportionally for similar playback speed. |
| Blur (1) | Softens mask edges. |
| Tighten (1.1) | Shrinks the foreground mask to reduce unwanted edges while protecting thin details. Set 0 to disable. |
| Refine (off) | Helps remove background color fringes at edges; requires OpenCV. |
| Unload (off) | Releases the background removal diffusion model from GPU memory after its work. |
| Steps (1) | Number of AI processing iterations. Higher values take longer and may change accuracy. |

#### BGREM model setup

A model is a downloaded file containing learned AI weights. BGREM needs several compatible files, not just the main background removal model. It loads them internally, so you do not need to add separate model loader nodes.

Update ComfyUI and either install [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) or use a ComfyUI version with native Fibo 2.0 support. For RIFE, use a version with the built-in frame interpolation model loader.

Download the files below from Hugging Face and place each in its corresponding folder under `ComfyUI/models/`. Create missing folders if necessary. On the Hugging Face file page, use the Download button; some models are several gigabytes.

| Node setting | Download | Destination folder |
| --- | --- | --- |
| Model — main background removal AI (choose one) | [RMBG-3.0 BF16](https://huggingface.co/1038lab/RMBG-3.0/resolve/main/RMBG-3.0-bf16.safetensors) (default preference) or [RMBG-3.0 FP8](https://huggingface.co/1038lab/RMBG-3.0/resolve/main/RMBG-3.0-fp8.safetensors) (smaller) | `diffusion_models/` |
| Clip — text/image encoder that helps the AI understand its task | [qwen3vl_4b_fp8_scaled.safetensors](https://huggingface.co/Comfy-Org/Qwen3-VL/blob/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors) | `text_encoders/` |
| VAE — converts between pixels and the model's internal image representation | [flux2-vae.safetensors](https://huggingface.co/Comfy-Org/Flux-2-Dev/blob/main/split_files/vae/flux2-vae.safetensors) | `vae/` |
| RIFE — creates intermediate animation frames | [rife_v4.26.safetensors](https://huggingface.co/Comfy-Org/Frame-Interpolation/blob/main/frame_interpolation/rife_v4.26.safetensors) | `frame_interpolation/` |

Model pages: [ComfyUI-compatible RMBG-3.0 files](https://huggingface.co/1038lab/RMBG-3.0) · [Original BRIA model](https://huggingface.co/briaai/RMBG-3.0). Check the model licenses for your intended use.

Restart ComfyUI, then select the downloaded files in BGREM's Model, Clip, VAE and RIFE menus. RIFE is only needed when intermediate frames must be generated; for a still image or Frameskip 1 with Multiplier 1, it is not required.

## Saving images and animations

Connect Image(s) to any of the following save nodes. A single image is saved as a still in the image formats; batches become animations. All four support alpha transparency, automatically numbered filenames, optional METADATA, inline previews and a Boolean **Notify** output.

| Node | Format and settings | Requirements |
| --- | --- | --- |
| **advAnim Save AVIF** | Still or animated AVIF, 8/10-bit; color and alpha quality (higher is better), speed and bit depth. | [libavif](https://github.com/AOMediaCodec/libavif) `avifenc` with `-q` and `--qalpha` support. |
| **advAnim Save WEBP** | Still or animated WebP, 8-bit; lossless by default, with quality and speed controls. | Pillow with WebP support. |
| **advAnim Save JXL** | Still or animated JPEG XL, 8/16-bit; lossless by default, with quality and encoding effort controls. | [libjxl](https://github.com/libjxl/libjxl) `cjxl` with PNG/APNG input support. |
| **advAnim Save WEBM** | VP9 video with optional Opus audio; 8/10-bit settings, quality (CRF: lower is better, 0 is lossless). | [FFmpeg](https://ffmpeg.org/) with libvpx-vp9 and libopus for audio. |

**Filename Prefix** sets the base output name. Files are saved in ComfyUI's output folder; existing files are not overwritten. **FPS** controls playback speed and defaults to 48. **Lossless** preserves image data without lossy compression, subject to the format's bit-depth limits. **Bit Depth** controls color precision (or uses automatic selection where offered).

Connect an Audio output to Save WEBM to include sound; the image formats do not store audio. The optional METADATA socket accepts compatible generation metadata (such as prompt and model settings) for embedding in the file.

## Optional tools and troubleshooting

Only install what your workflow needs. ComfyUI already supplies core Python dependencies such as PyTorch, NumPy and Pillow.

| Feature | Additional setup |
| --- | --- |
| Load still AVIF or WebP | Pillow with support for the format; `avifdec` can also decode still AVIF. |
| Load still JPEG XL | Install libjxl's `djxl`; `jxlinfo` is optional for animation detection. |
| Load animated AVIF or WebP | Pillow with matching animation support (or the pillow-avif-plugin for AVIF). |
| Load video / preview batches | PyAV (`av`), with libvpx for transparent WebM, libx264 for video previews and libopus for audio previews. |
| BGREM Refine option | OpenCV (`opencv-python` or an appropriate headless build). |

Use ComfyUI's own Python environment when installing Python packages. For example, run `python -m pip install av` with that environment activated. On Windows portable, use the bundled Python executable (usually `python_embeded/python.exe`) rather than a separate system Python.

Command-line tools such as FFmpeg, libavif and libjxl are separate programs, not AI models. Install their executables and make them available on your system PATH, or set the corresponding environment variable to the full executable path: `FFMPEG_BINARY`, `FFPROBE_BINARY`, `AVIFENC`, `AVIFDEC`, `CJXL`, `DJXL`, `JXLINFO`.

If a node is missing, check the ComfyUI startup console for import errors and confirm the extension is in the correct folder. If a model menu is empty, check the model's destination folder and restart ComfyUI. If you run out of memory, try a smaller model, lower resolution, or fewer animation frames.

## License

See the [MIT license](LICENSE) for AdvAnim. Third-party models and encoders have their own licenses.
