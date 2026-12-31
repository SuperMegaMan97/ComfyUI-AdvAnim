"""Single-file animation input and low-resolution, pass-through previews."""
from collections import deque
from fractions import Fraction
from itertools import islice
import math
import uuid
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageOps

from .common import fps_input
from .imgpath import (DEFAULT_PATH, _alpha_mask, _color_mode, _directory,
                      _has_avif_codec, _image_metadata, _structured, _merge_metadata)

PICTURES = {".webp", ".avif"}
EXTENSIONS = PICTURES | {".webm", ".mp4", ".mkv", ".mov"}


def _picture(path):
    if path.suffix.lower() == ".avif" and not _has_avif_codec():
        raise RuntimeError("Animated AVIF requires Pillow with AVIF support or pillow-avif-plugin.")
    image = Image.open(path, formats=[path.suffix[1:].upper()])
    if getattr(image, "n_frames", 1) < 2:
        image.close()
        raise ValueError("Select a multiframe AVIF or WebP animation.")
    return image


def _video(path):
    import av
    fmt = "matroska" if path.suffix.lower() in (".webm", ".mkv") else "mov"
    return av.open(str(path), format=fmt)


def _stream(container):
    for stream in container.streams.video:
        if not (int(getattr(stream.disposition, "value", stream.disposition)) & 0x400):  # AV_DISPOSITION_ATTACHED_PIC
            return stream
    raise ValueError("No video track found.")


def is_animation(path):
    ext = path.suffix.lower()
    if ext not in EXTENSIONS or not path.is_file():
        return False
    try:
        if ext in PICTURES:
            with _picture(path):
                return True
        with _video(path) as container:
            stream = _stream(container)
            if stream.frames:
                return stream.frames > 1
            return len(list(islice(container.decode(stream), 2))) == 2
    except (OSError, ValueError, RuntimeError, EOFError, SyntaxError):
        return False


def _decode(container, stream):
    # FFmpeg's default VP9 decoder discards the WebM alpha side data.
    tags = {k.lower(): v for k, v in stream.metadata.items()}
    codec = stream.codec_context.name
    if tags.get("alpha_mode") == "1" and codec in ("vp8", "vp9"):
        import av
        decoder = av.CodecContext.create("libvpx-vp9" if codec == "vp9" else "libvpx", "r")
        for packet in container.demux(stream):
            yield from decoder.decode(packet)
    else:
        yield from container.decode(stream)


def _array(frame):
    alpha = any(c.is_alpha for c in frame.format.components)
    pixels = frame.to_ndarray(format="rgba" if alpha else "rgb24")
    turns = round(getattr(frame, "rotation", 0) / 90)
    return np.rot90(pixels, turns) if turns else pixels


def first_frame(path):
    if path.suffix.lower() in PICTURES:
        with _picture(path) as image:
            return ImageOps.exif_transpose(image)
    if path.suffix.lower() not in EXTENSIONS or not path.is_file():
        raise ValueError("Select a supported animation.")
    with _video(path) as container:
        frames = _decode(container, _stream(container))
        frame = next(frames, None)
        if frame is None or next(frames, None) is None:
            raise ValueError("Select a multiframe video.")
        return Image.fromarray(_array(frame))


def _audio(path, start, stop):
    import av
    with _video(path) as container:
        if not container.streams.audio:
            return None
        stream = container.streams.audio[0]
        rate = stream.codec_context.sample_rate or 48000
        layout = stream.codec_context.layout
        convert = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        samples = np.zeros((1, len(layout.channels), round((stop - start) * rate)), np.float32)
        cursor = 0
        for frame in container.decode(stream):
            time = frame.time if frame.pts is not None else cursor
            cursor = time + frame.samples / frame.sample_rate
            if cursor <= start:
                continue
            if time >= stop:
                break
            offset = round((time - start) * rate)
            for block in convert.resample(frame):
                left = max(0, offset)
                right = min(samples.shape[-1], offset + block.samples)
                if right > left:
                    samples[0, :, left:right] = block.to_ndarray()[:, left-offset:right-offset]
                offset += block.samples
        return {"waveform": torch.from_numpy(samples), "sample_rate": rate}


def _read_video(path, start, end, step):
    frames = deque()
    with _video(path) as container:
        stream = _stream(container)
        tags = {k.lower(): v for k, v in {**container.metadata, **stream.metadata}.items()}
        metadata = {}
        for key in ("advanimmetadata", "parameters", "comment", "description"):
            _merge_metadata(metadata, _structured(tags.get(key, "")))
        for key in ("positive_prompt", "prompt"):
            _merge_metadata(metadata, _structured(tags.get(key, "")))
        interval = 1 / float(stream.average_rate or 24)
        previous = None
        for i, frame in enumerate(_decode(container, stream)):
            time = frame.time if frame.pts is not None else i * interval
            if end >= 0 and i > end:
                stop = time
                break
            if i == start:
                begin = time
            if i >= start and (i - start) % step == 0:
                frames.append(_array(frame))
            duration = getattr(frame, "duration", 0)
            stop = time + (float(duration * frame.time_base) if duration and frame.time_base
                           else time - previous if previous is not None else interval)
            previous = time
        if not frames:
            raise ValueError("Start Frame is past the last available frame.")
        if i == 0:
            raise ValueError("Select a video with at least two frames.")
        has_audio = bool(container.streams.audio)
    # Container counts can be missing or wrong. Release each decoded frame
    # as its destination is filled, before allocating the audio waveform.
    batch = np.empty((len(frames), *frames[0].shape), dtype=np.float32)
    for dest in batch:
        np.multiply(frames.popleft(), np.float32(1 / 255), out=dest)
    audio = _audio(path, begin, stop) if has_audio and stop > begin else None
    return batch, metadata, audio


class AdvLoadAnimation:
    CATEGORY = "advAnim"
    FUNCTION = "load"
    RETURN_TYPES = ("IMAGE", "MASK", "AUDIO", "METADATA", "STRING", "INT")
    RETURN_NAMES = ("Images", "Masks", "Audio", "Metadata", "Filename", "Image Count")
    DESCRIPTION = "Load one animation. Frame numbers start at zero. End Frame is inclusive (-1 selects the last frame)."

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "animation_path": ("ADVANIM_IMAGE_PATH", {"default": DEFAULT_PATH,
                "tooltip": "Animated AVIF, WebP, WebM, MP4, MKV or MOV"}),
            "start_frame": ("INT", {"display_name": "Start Frame", "default": 0, "min": 0}),
            "end_frame": ("INT", {"display_name": "End Frame", "default": -1, "min": -1,
                                  "tooltip": "Inclusive. -1 uses the last frame."}),
            "frameskip": ("INT", {"display_name": "Frameskip", "default": 1, "min": 1,
                                  "tooltip": "Keep every Nth frame from Start Frame."}),
        }}

    @classmethod
    def IS_CHANGED(cls, animation_path=DEFAULT_PATH, **kwargs):
        path = _directory(animation_path)
        return path.stat().st_mtime_ns if path.is_file() else float("nan")

    def load(self, animation_path=DEFAULT_PATH, start_frame=0, end_frame=-1, frameskip=1):
        path = _directory(animation_path)
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            raise ValueError("Select one animated AVIF, WebP, WebM, MP4, MKV or MOV file.")
        if start_frame < 0 or frameskip < 1 or (end_frame != -1 and end_frame < start_frame):
            raise ValueError("Invalid frame range or Frameskip.")
        if path.suffix.lower() in PICTURES:
            with _picture(path) as image:
                image.load()
                metadata = _image_metadata(image)
                end = min(end_frame, image.n_frames - 1) if end_frame >= 0 else image.n_frames - 1
                if start_frame > end:
                    raise ValueError("Start Frame is past the last available frame.")
                indices = range(start_frame, end + 1, frameskip)
                for index, i in enumerate(indices):
                    image.seek(i)
                    pixels = np.asarray(ImageOps.exif_transpose(image).convert(_color_mode(image)))
                    if index == 0:
                        batch = np.empty((len(indices), *pixels.shape), dtype=np.float32)
                    np.multiply(pixels, np.float32(1 / 255), out=batch[index])
                audio = None
        else:
            batch, metadata, audio = _read_video(path, start_frame, end_frame, frameskip)
        images = torch.from_numpy(batch)
        return images, _alpha_mask(images), audio, metadata, path.stem, len(images)


def _preview_audio(container, audio, count, fps):
    """Feed one small mono block at a time alongside video, without editing the source."""
    import av
    waveform = audio["waveform"] if isinstance(audio, dict) else audio.waveform
    rate = int(audio["sample_rate"] if isinstance(audio, dict) else audio.sample_rate)
    samples = torch.as_tensor(waveform).detach()
    if samples.ndim == 3:
        samples = samples[0]
    if samples.ndim == 1:
        samples = samples[None]
    if samples.ndim != 2 or not samples.shape[0] or rate <= 0:
        raise ValueError("Preview Anim expects audio shaped [batch, channels, samples] and a positive sample rate.")
    end = min(samples.shape[1], round(count * rate / fps))
    if not end:
        return None

    stream = container.add_stream("libopus", rate=48000)
    stream.layout = "mono"
    stream.bit_rate = 68000
    stream.options = {"compression_level": "2"}
    cursor = 0

    def feed(frame_number):
        nonlocal cursor
        limit = round(frame_number * rate / fps)
        while cursor < min(limit, end):
            stop = min(cursor + 4096, end)
            mono = samples[:, cursor:stop].mean(0, keepdim=True, dtype=torch.float32)
            block = av.AudioFrame.from_ndarray(mono.clamp_(-1, 1).cpu().numpy(), format="fltp", layout="mono")
            block.sample_rate = rate
            block.time_base = Fraction(1, rate)
            block.pts = cursor
            for packet in stream.encode(block):
                container.mux(packet)
            cursor = stop
        if frame_number == count:
            for packet in stream.encode():
                container.mux(packet)

    return feed


def _encode_preview(images, path, fps, audio):
    import av
    _, h, w, _ = images.shape
    scale = min(1, math.sqrt(250000 / (w * h)))
    width, height = (max(2, 2 * round(n * scale / 2)) for n in (w, h))
    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width, stream.height = width, height
        stream.pix_fmt = "yuv420p"
        stream.codec_context.sample_aspect_ratio = Fraction(w * height, h * width).limit_denominator(65535)
        stream.options = {"preset": "veryfast", "crf": "35", "tune": "zerolatency"}
        feed = _preview_audio(container, audio, len(images), fps) if audio is not None else None
        # Sample on the source device. CPU batches use NumPy to avoid launching
        # a large thread pool for every small frame.
        rows = ((np.arange(height) + 0.5) * h / height).astype(int)[:, None]
        cols = ((np.arange(width) + 0.5) * w / width).astype(int)
        pixels = np.empty((height, width, 3), np.uint8)
        for index in range(len(images)):
            rgb = images[index, ..., :3].detach()
            if rgb.device.type == "cpu" and rgb.dtype == torch.float32:
                small = rgb.numpy()[rows, cols]
                np.clip(small, 0, 1, out=small)
                np.multiply(small, 255, out=pixels, casting="unsafe")
                del small
            else:
                if (height, width) != (h, w):
                    rgb = torch.nn.functional.interpolate(
                        rgb.permute(2, 0, 1)[None], (height, width), mode="bilinear",
                        align_corners=False)[0].permute(1, 2, 0)
                pixels = rgb.mul(255).clamp_(0, 255).to(device="cpu", dtype=torch.uint8).numpy()
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
            if feed:
                feed(index + 1)
        for packet in stream.encode():
            container.mux(packet)


class AdvPreviewAnim:
    CATEGORY = "advAnim"
    FUNCTION = "preview"
    OUTPUT_NODE = True
    RETURN_TYPES = ("IMAGE", "AUDIO")
    RETURN_NAMES = ("Image(s)", "Audio")
    DESCRIPTION = "Preview a still or a muted loop. Unmute to hear optional audio. Both inputs pass through unchanged."

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "images": ("IMAGE", {"display_name": "Image(s)"}),
            "fps": fps_input(),
        }, "optional": {"audio": ("AUDIO", {"display_name": "Audio"})}}

    def preview(self, images, fps=48, audio=None):
        import folder_paths
        if type(fps) is not int or not 1 <= fps <= 240:
            raise ValueError("FPS must be an integer between 1 and 240.")
        if images.ndim != 4 or min(images.shape[:3]) < 1 or images.shape[-1] not in (3, 4):
            raise ValueError("Preview Anim expects a non-empty RGB or RGBA image batch.")
        video = len(images) > 1
        name = "advAnim_" + uuid.uuid4().hex + (".mp4" if video else ".png")
        path = Path(folder_paths.get_temp_directory()) / name
        try:
            if video:
                _encode_preview(images, path, fps, audio)
            else:
                # Bound float scratch space even for very large stills.
                source = images[0].detach()
                pixels = torch.empty(source.shape, dtype=torch.uint8, device="cpu")
                for row in range(0, len(source), 128):
                    pixels[row:row+128].copy_(source[row:row+128].mul(255).clamp_(0, 255))
                Image.fromarray(pixels.numpy()).save(path, compress_level=1)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        info = {"filename": name, "type": "temp", "subfolder": "", "video": video}
        return {"ui": {"anim_preview": [info]}, "result": (images, audio)}
