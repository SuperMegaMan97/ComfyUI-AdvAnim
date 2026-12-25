"""Static and animated JPEG XL export using libjxl's cjxl executable."""
import mimetypes
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from .common import cpu_threads, normalize_image_batch, output_directory
from .metadata import exif_bytes, metadata_payload, xmp_packet
from .naming import atomic_install_file, numbered_output_path

mimetypes.add_type("image/jxl", ".jxl")


def _find_cjxl():
    configured = os.environ.get("CJXL", "").strip()
    for candidate in (configured, Path(sys.prefix) / "Scripts" / "cjxl.exe",
                      Path(sys.prefix) / "bin" / "cjxl",
                      Path(__file__).with_name("cjxl.exe"), shutil.which("cjxl")):
        if candidate and (os.path.isfile(candidate) or shutil.which(str(candidate))):
            return str(candidate)
    raise RuntimeError("AdvJXL: cjxl was not found. Install libjxl's command-line tools "
                       "and put cjxl on PATH, or set CJXL to its executable path.")


def _depth(batch, bit_depth):
    if bit_depth == "8-bit":
        return 8
    if bit_depth == "16-bit":
        return 16
    if bit_depth != "auto":
        raise RuntimeError(f"AdvJXL: Unsupported bit depth: {bit_depth}")
    for frame in batch:
        scaled = frame * 255.0
        if torch.any(torch.abs(scaled - scaled.round()) > 1e-4):
            return 16
    return 8


def _write_png_sequence(path, arrays, count, width, height, channels, depth, fps):
    """Stream PNG/APNG frames, including exact 1/fps delays and full RGBA."""
    animated = count > 1
    dtype = np.uint8 if depth == 8 else np.dtype(">u2")
    maximum = 255 if depth == 8 else 65535
    row_bytes = width * channels * (depth // 8)
    block_rows = max(1, min(height, (2 * 1024**2) // (row_bytes + 1)))

    with open(path, "wb") as stream:
        def chunk(kind, data):
            stream.write(struct.pack(">I", len(data)))
            stream.write(kind)
            stream.write(data)
            stream.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(kind)) & 0xffffffff))

        stream.write(b"\x89PNG\r\n\x1a\n")
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth,
                                  {1: 0, 3: 2, 4: 6}[channels], 0, 0, 0))
        chunk(b"sRGB", b"\x00")
        if animated:
            chunk(b"acTL", struct.pack(">II", count, 0))  # infinite looping
        sequence = 0

        for index, arr in enumerate(arrays):
            if animated:
                chunk(b"fcTL", struct.pack(">IIIIIHHBB", sequence, width, height,
                                          0, 0, 1, fps, 0, 0))
                sequence += 1
            compressor = zlib.compressobj(1)

            def emit(payload):
                nonlocal sequence
                if not payload:
                    return
                if index == 0:
                    chunk(b"IDAT", payload)
                else:
                    chunk(b"fdAT", struct.pack(">I", sequence) + payload)
                    sequence += 1

            for start in range(0, height, block_rows):
                rows = arr[start:start + block_rows]
                pixels = np.rint(rows * maximum).astype(dtype)
                scanlines = np.zeros((len(rows), row_bytes + 1), dtype=np.uint8)
                scanlines[:, 1:] = pixels.view(np.uint8).reshape(len(rows), row_bytes)
                emit(compressor.compress(memoryview(scanlines)))
            emit(compressor.flush())
        chunk(b"IEND", b"")


def _arrays(batch):
    for frame in batch:
        yield frame.detach().to(device="cpu", dtype=torch.float32).numpy()


def _box(kind, data):
    return struct.pack(">I4s", len(data) + 8, kind) + data


def _embed_metadata(source, target, payload):
    """Insert standard JPEG XL Exif and XMP container boxes, not sidecars."""
    exif = exif_bytes(payload)
    if exif.startswith(b"Exif\x00\x00"):
        exif = exif[6:]
    metadata = _box(b"Exif", b"\x00" * 4 + exif) + _box(b"xml ", xmp_packet(payload))
    signature = b"\x00\x00\x00\x0cJXL \r\n\x87\n"
    with open(source, "rb") as src, open(target, "wb") as dst:
        start = src.read(12)
        src.seek(0)
        if start.startswith(b"\xff\x0a"):
            dst.write(signature)
            dst.write(_box(b"ftyp", b"jxl \x00\x00\x00\x00jxl "))
            dst.write(metadata)
            # Size zero extends the final codestream box to end of file.
            dst.write(struct.pack(">I4s", 0, b"jxlc"))
        elif start == signature:
            dst.write(src.read(12))
            # Preserve ftyp and optional level box before inserting metadata.
            while True:
                header = src.read(8)
                if len(header) != 8:
                    raise RuntimeError("AdvJXL: Invalid JPEG XL container.")
                size, kind = struct.unpack(">I4s", header)
                if kind not in (b"ftyp", b"jxll"):
                    src.seek(-8, os.SEEK_CUR)
                    break
                if size < 8 or size > 65536:
                    raise RuntimeError("AdvJXL: Invalid JPEG XL header box.")
                dst.write(header + src.read(size - 8))
            dst.write(metadata)
        else:
            raise RuntimeError("AdvJXL: Encoder output is not JPEG XL.")
        shutil.copyfileobj(src, dst)


def _preview(batch, fps):
    """Portable source preview: browsers do not consistently decode JXL animations."""
    try:
        import folder_paths
        directory = Path(folder_paths.get_temp_directory()) / "advjxl"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"advjxl_{uuid.uuid4().hex}.png"
        count, height, width, channels = map(int, batch.shape)
        ratio = min(1.0, 768 / max(height, width))
        pw, ph = max(1, round(width * ratio)), max(1, round(height * ratio))

        def frames():
            for arr in _arrays(batch):
                if (pw, ph) == (width, height):
                    yield arr
                    continue
                pixels = np.rint(arr * 255).astype(np.uint8)
                pil = Image.fromarray(pixels[..., 0] if channels == 1 else pixels)
                resized = np.asarray(pil.resize((pw, ph), Image.Resampling.LANCZOS),
                                     dtype=np.float32) / 255
                yield resized[..., None] if channels == 1 else resized

        try:
            _write_png_sequence(path, frames(), count, pw, ph, channels, 8, fps)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {"filename": path.name, "subfolder": "advjxl", "type": "temp",
                "note": "JPEG XL input preview (PNG/APNG; not a decoded quality preview)"}
    except Exception as exc:
        print(f"[advJXL] Preview unavailable; saved file is intact: {exc}", flush=True)
        return None


class AdvJXL:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"display_name": "image(s)"}),
                "filename_prefix": ("STRING", {"default": "advJXL", "multiline": False}),
                "lossless": ("BOOLEAN", {"default": True}),
                "quality": ("INT", {"default": 80, "min": 0, "max": 100, "step": 1,
                                    "tooltip": "Higher = better lossy quality; 100 is lossless. Ignored in lossless mode."}),
                "fps": ("INT", {"default": 48, "min": 1, "max": 240, "step": 1}),
                "effort": ("INT", {"default": 7, "min": 3, "max": 9, "step": 1,
                                   "tooltip": "Higher = slower encoding, usually better compression."}),
                "bit_depth": (["auto", "8-bit", "16-bit"], {"default": "auto"}),
            },
            "optional": {"metadata": ("METADATA",)},
        }

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("Notify",)
    FUNCTION = "encode"
    CATEGORY = "advAnim"
    OUTPUT_NODE = True

    def encode(self, images, filename_prefix="advJXL", lossless=True, quality=80,
               fps=48, effort=7, bit_depth="auto", metadata=None):
        try:
            quality, fps, effort = int(quality), int(fps), int(effort)
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("AdvJXL: Quality, FPS and effort must be integers.")
        if not (0 <= quality <= 100 and 1 <= fps <= 240 and 3 <= effort <= 9):
            raise RuntimeError("AdvJXL: Quality must be 0–100, FPS 1–240 and effort 3–9.")
        cjxl = _find_cjxl()
        batch = normalize_image_batch(images, (1, 3, 4), "AdvJXL")
        count, height, width, channels = map(int, batch.shape)
        depth = _depth(batch, bit_depth)
        lossless = bool(lossless) or quality == 100
        payload = metadata_payload(metadata)

        with numbered_output_path(output_directory(), filename_prefix or "advJXL", "jxl") as output:
            with tempfile.TemporaryDirectory(prefix="advjxl_") as tmp:
                source = Path(tmp) / "frames.png"
                encoded = Path(tmp) / "encoded.jxl"
                _write_png_sequence(source, _arrays(batch), count, width, height, channels, depth, fps)
                command = [cjxl, str(source), str(encoded), "-e", str(effort),
                           "--num_threads", str(cpu_threads())]
                command += ["-d", "0"] if lossless else ["-q", str(quality)]
                env = dict(os.environ, LC_ALL="C", LANG="C")
                result = subprocess.run(command, capture_output=True, text=True,
                                        errors="replace", env=env, check=False)
                if result.returncode:
                    raise RuntimeError(f"AdvJXL: cjxl failed ({result.returncode}).\n"
                                       + (result.stderr or result.stdout)[-8000:])
                if not encoded.is_file() or not encoded.stat().st_size:
                    raise RuntimeError("AdvJXL: cjxl did not create a JPEG XL file.")
                with encoded.open("rb") as stream:
                    magic = stream.read(12)
                if not (magic.startswith(b"\xff\x0a") or magic == b"\x00\x00\x00\x0cJXL \r\n\x87\n"):
                    raise RuntimeError("AdvJXL: cjxl did not produce a JPEG XL bitstream.")
                if payload:
                    with_meta = Path(tmp) / "metadata.jxl"
                    _embed_metadata(encoded, with_meta, payload)
                    encoded = with_meta
                atomic_install_file(encoded, output)

        summary = (f"{'Animated' if count > 1 else 'Static'} JPEG XL | {width}x{height} | "
                   f"{count} frame(s)" + (f" @ {fps} FPS" if count > 1 else "") +
                   f" | {depth}-bit | " + ("lossless" if lossless else f"quality {quality}") +
                   f" | effort {effort} | {output.stat().st_size / 1024:.1f} KB"
                   + (" | RGBA input" if channels == 4 else " | opaque input")
                   + (f" | metadata: {len(payload['metadata'])} fields embedded" if payload else " | metadata: none supplied"))
        print(f"[advJXL] {summary}", flush=True)
        ui = {"text": [summary]}
        descriptor = _preview(batch, fps)
        if descriptor is not None:
            ui["jxl_preview"] = [descriptor]
        return {"ui": ui, "result": (True,)}
