"""VP9 WebM export with alpha transparency and optional Opus audio."""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path

import numpy as np
import torch

from .common import cpu_threads, normalize_image_batch, output_directory
from .metadata import metadata_payload
from .naming import atomic_install_file, numbered_output_path


class AdvWEBM:
    """
    Encode a ComfyUI IMAGE batch to VP9 WebM with transparency.

    VP9 alpha is encoded through libvpx-vp9 on the CPU. NVIDIA NVENC does not
    provide a VP9 encoder, so this node deliberately does not silently switch
    to H.264/HEVC/AV1 and lose the requested WebM/VP9-alpha format.
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_prefix": (
                    "STRING",
                    {"default": "AdvWEBM", "multiline": False},
                ),
                "fps": (
                    "FLOAT",
                    {"default": 48.0, "min": 1.0, "max": 240.0, "step": 0.1},
                ),
                "quality": (
                    "INT",
                    {"default": 30, "min": 0, "max": 63, "step": 1,
                     "tooltip": "0–63: lower means better quality. 0 requests lossless VP9 encoding."},
                ),
                "bit_depth": (
                    ["auto", "8-bit", "10-bit"],
                    {"default": "auto"},
                ),
            },
            "optional": {
                "audio": ("AUDIO",),
                "metadata": ("METADATA",),
            },
        }

    RETURN_TYPES = ("BOOLEAN",)
    RETURN_NAMES = ("Notify",)
    FUNCTION = "encode"
    CATEGORY = "advAnim"
    OUTPUT_NODE = True

    @staticmethod
    def _ffmpeg_path():
        configured = os.environ.get("FFMPEG_BINARY", "").strip()
        candidate = configured or shutil.which("ffmpeg")
        if not candidate:
            raise RuntimeError(
                "AdvWEBM: FFmpeg was not found. Install FFmpeg with libvpx-vp9 "
                "support, or set FFMPEG_BINARY to its executable path."
            )
        try:
            result = subprocess.run(
                [candidate, "-hide_banner", "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=15,
                check=False,
            )
        except Exception as exc:
            raise RuntimeError(f"AdvWEBM: Unable to run FFmpeg: {exc}") from exc
        if result.returncode != 0:
            raise RuntimeError(
                "AdvWEBM: The configured FFmpeg executable did not run:\n"
                + result.stdout[-3000:]
            )
        return candidate

    @staticmethod
    def _ffmpeg_encoder_info(ffmpeg):
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-h", "encoder=libvpx-vp9"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=20,
            check=False,
        )
        output = result.stdout or ""
        if result.returncode != 0 or "Encoder libvpx-vp9" not in output:
            raise RuntimeError(
                "AdvWEBM: This FFmpeg build does not expose the libvpx-vp9 "
                "encoder. Install an FFmpeg build compiled with libvpx-vp9."
            )

        match = re.search(r"Supported pixel formats:\s*(.+)", output)
        return set(match.group(1).split()) if match else set()

    @staticmethod
    def _select_depth(requested, pixel_formats):
        supports_8 = "yuva420p" in pixel_formats
        supports_10 = "yuva420p10le" in pixel_formats

        if not supports_8:
            raise RuntimeError(
                "AdvWEBM: This libvpx-vp9 encoder does not advertise yuva420p, "
                "which is required for standard 8-bit VP9 transparency."
            )

        requested = str(requested).strip().lower()
        if requested == "8-bit":
            return 8
        if requested == "10-bit":
            if not supports_10:
                raise RuntimeError(
                    "AdvWEBM: The installed libvpx-vp9 encoder does not support "
                    "yuva420p10le (10-bit with alpha). This is not the same as "
                    "ordinary 10-bit VP9 without transparency. Choose Auto or "
                    "8-bit, or install an encoder build that explicitly supports "
                    "10-bit YUVA."
                )
            return 10

        # Auto chooses the highest bit depth that the actual alpha encoder
        # advertises, rather than guessing from FFmpeg's general pixel formats.
        if requested != "auto":
            raise RuntimeError(f"AdvWEBM: Unsupported bit depth setting: {requested}")
        return 10 if supports_10 else 8

    @staticmethod
    def _normalize_image_batch(images):
        images = normalize_image_batch(images, (3, 4), "AdvWEBM")
        if images.shape[-1] == 3:
            alpha = torch.ones(
                (*images.shape[:-1], 1),
                device=images.device,
                dtype=images.dtype,
            )
            images = torch.cat((images, alpha), dim=-1)

        return images

    @staticmethod
    def _to_raw_frames(images, depth):
        # Quantize on the source device, then perform one contiguous transfer
        # to host memory instead of synchronizing the GPU once per frame.
        if depth == 10:
            packed = (images * 65535.0).round().to(torch.uint16)
        else:
            packed = (images * 255.0).round().to(torch.uint8)

        packed = packed.detach().to(device="cpu").contiguous().numpy()
        return packed.astype("<u2", copy=False) if depth == 10 else packed

    @staticmethod
    def _write_audio_wav(audio, destination):
        if audio is None:
            return False

        if isinstance(audio, dict):
            waveform = audio.get("waveform")
            sample_rate = audio.get("sample_rate", 48000)
        else:
            waveform = getattr(audio, "waveform", None)
            sample_rate = getattr(audio, "sample_rate", 48000)

        if waveform is None:
            raise RuntimeError(
                "AdvWEBM: Audio input must be a ComfyUI AUDIO value containing "
                "'waveform' and 'sample_rate'."
            )

        if torch.is_tensor(waveform):
            waveform = waveform.detach().to(device="cpu", dtype=torch.float32).numpy()
        else:
            waveform = np.asarray(waveform, dtype=np.float32)

        # ComfyUI AUDIO convention: [batch, channels, samples].
        if waveform.ndim == 3:
            if waveform.shape[0] < 1:
                raise RuntimeError("AdvWEBM: Audio waveform batch is empty.")
            waveform = waveform[0]
        elif waveform.ndim == 1:
            waveform = waveform[None, :]
        elif waveform.ndim != 2:
            raise RuntimeError(
                f"AdvWEBM: Unsupported audio waveform shape {waveform.shape}."
            )

        channels, sample_count = waveform.shape
        if sample_count < 1:
            return False
        if channels < 1 or channels > 8:
            raise RuntimeError(
                f"AdvWEBM: Audio must have between 1 and 8 channels; got {channels}."
            )

        try:
            sample_rate = int(sample_rate)
        except (TypeError, ValueError, OverflowError):
            sample_rate = 48000
        if sample_rate < 8000 or sample_rate > 384000:
            raise RuntimeError(f"AdvWEBM: Invalid audio sample rate: {sample_rate}.")

        waveform = np.nan_to_num(
            waveform, nan=0.0, posinf=1.0, neginf=-1.0
        )
        waveform = np.clip(waveform, -1.0, 1.0)
        pcm = np.rint(waveform.T * 32767.0).astype("<i2", copy=False)

        with wave.open(str(destination), "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm.tobytes())

        return True

    @staticmethod
    def _tile_columns(width, cpu_threads):
        # VP9 tile columns are expressed as log2(number of columns).
        # Tiles are kept at least approximately 256 px wide and bounded by
        # available CPU threads to avoid creating useless tiny tiles.
        possible_tiles = max(1, int(width) // 256)
        possible_tiles = min(possible_tiles, max(1, int(cpu_threads)))
        return min(6, max(0, int(math.floor(math.log2(possible_tiles)))))

    @staticmethod
    def _make_command(
        ffmpeg,
        output_path,
        audio_path,
        width,
        height,
        fps,
        frame_count,
        quality,
        depth,
        threads,
        tile_columns,
        include_parallel_flags=True,
        metadata_json="",
        metadata_parameters="",
    ):
        if depth == 10:
            raw_format, output_format = "rgba64le", "yuva420p10le"
        else:
            raw_format, output_format = "rgba", "yuva420p"

        filter_chain = (
            "pad=ceil(iw/2)*2:ceil(ih/2)*2:0:0:color=black@0,"
            "scale=iw:ih:in_range=pc:out_range=tv:out_color_matrix=bt709,"
            f"format={output_format}"
        )

        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel", "error",
            "-nostdin",
            "-y",
            "-f", "rawvideo",
            "-pixel_format", raw_format,
            "-video_size", f"{width}x{height}",
            "-framerate", f"{fps:.6f}",
            "-i", "pipe:0",
        ]

        if audio_path:
            command += ["-i", str(audio_path)]

        command += [
            "-map", "0:v:0",
        ]

        if audio_path:
            command += ["-map", "1:a:0"]

        command += ["-strict", "experimental"] if depth == 10 else []

        command += [
            "-vf", filter_chain,
            "-c:v", "libvpx-vp9",
            "-pix_fmt", output_format,
            "-crf", str(int(quality)),
            "-b:v", "0",
            "-deadline", "realtime",
            "-cpu-used", "8",
            "-threads", str(int(threads)),
            "-frame-parallel", "1",
            "-auto-alt-ref", "0",
            "-lag-in-frames", "0",
            "-color_range", "tv",
            "-colorspace", "bt709",
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-metadata:s:v:0", "alpha_mode=1",
            "-frames:v", str(int(frame_count)),
        ]

        if include_parallel_flags:
            command += [
                "-row-mt", "1",
                "-tile-columns", str(int(tile_columns)),
            ]

        if int(quality) == 0:
            command += ["-lossless", "1"]

        if audio_path:
            # Pad short audio with silence and cap the muxed output at the
            # exact video duration. Longer audio is therefore trimmed.
            command += [
                "-af", "apad",
                "-c:a", "libopus",
                "-b:a", "160k",
                "-vbr", "on",
                "-compression_level", "10",
                "-t", f"{frame_count / fps:.9f}",
            ]
        else:
            command += ["-an"]

        if metadata_json:
            # Matroska/WebM stores global tags in the container. Keep the
            # complete structured metadata and the human-readable A1111 text.
            command += [
                "-metadata", "comment=" + metadata_parameters,
                "-metadata", "description=" + metadata_parameters,
                "-metadata", "advAnimMetadata=" + metadata_json,
            ]

        command += ["-f", "webm", str(output_path)]
        return command

    @staticmethod
    def _run_encoder(command, frames, output_path):
        # Keep stderr in a temporary file so a long encode cannot block on a
        # full stderr pipe while the parent is still feeding raw frames.
        with tempfile.TemporaryFile(mode="w+b") as error_log:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=error_log,
            )
            write_error = None
            try:
                for frame in frames:
                    process.stdin.write(frame.tobytes())
                process.stdin.close()
            except OSError as exc:
                write_error = exc
                try:
                    process.stdin.close()
                except OSError:
                    pass
            except BaseException:
                # Do not leave a live encoder (or a locked temporary file)
                # behind if execution is interrupted.
                process.kill()
                process.wait()
                if process.stdin is not None:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
                raise

            return_code = process.wait()
            error_log.seek(0)
            stderr_text = error_log.read().decode("utf-8", errors="replace")

        if return_code != 0 or write_error is not None:
            try:
                Path(output_path).unlink(missing_ok=True)
            except OSError:
                pass
            details = stderr_text.strip()[-6000:]
            if write_error and not details:
                details = str(write_error)
            raise RuntimeError(
                "AdvWEBM: FFmpeg VP9 encoding failed "
                f"(exit code {return_code}).\n{details or 'No FFmpeg error text was returned.'}"
            )

    @staticmethod
    def _make_ui_preview(output_path):
        """
        Copy the finished WebM into ComfyUI's temp area and return the
        animated-video preview descriptor used by the frontend.

        ComfyUI's video preview is delivered through the `images` UI field
        with `animated=(True,)`; the filename itself remains a .webm file.
        """
        try:
            import folder_paths

            preview_dir = Path(folder_paths.get_temp_directory()) / "advwebm"
            preview_dir.mkdir(parents=True, exist_ok=True)
            preview_name = f"advwebm_preview_{uuid.uuid4().hex[:12]}.webm"
            preview_path = preview_dir / preview_name
            shutil.copy2(output_path, preview_path)
        except Exception as exc:
            print(
                f"[advAnim WEBM] Preview unavailable; saved file is intact: {exc}",
                flush=True,
            )
            return None

        return {
            "filename": preview_name,
            "subfolder": "advwebm",
            "type": "temp",
        }

    @staticmethod
    def _verify_alpha_metadata(output_path):
        ffprobe = os.environ.get("FFPROBE_BINARY", "").strip() or shutil.which("ffprobe")
        if not ffprobe:
            return

        result = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream_tags=alpha_mode",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(output_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"AdvWEBM: ffprobe could not verify the encoded WebM. {result.stderr.strip()}")
        if "1" not in (result.stdout or "").split():
            raise RuntimeError(
                "AdvWEBM: FFmpeg completed, but ffprobe did not find the WebM "
                "alpha_mode=1 marker. The output may not advertise transparency."
            )

    def encode(
        self,
        images,
        filename_prefix="AdvWEBM",
        fps=48.0,
        quality=30,
        bit_depth="auto",
        audio=None,
        metadata=None,
    ):
        try:
            fps = float(fps)
            if not math.isfinite(fps) or fps <= 0:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("AdvWEBM: FPS must be a positive number.")

        try:
            quality = int(quality)
        except (TypeError, ValueError, OverflowError):
            raise RuntimeError("AdvWEBM: Quality must be an integer from 0 to 63.")
        if quality < 0 or quality > 63:
            raise RuntimeError("AdvWEBM: Quality must be between 0 and 63.")

        ffmpeg = self._ffmpeg_path()
        pixel_formats = self._ffmpeg_encoder_info(ffmpeg)
        depth = self._select_depth(bit_depth, pixel_formats)

        normalized = self._normalize_image_batch(images)
        frame_count, height, width, _ = map(int, normalized.shape)

        threads = cpu_threads()
        tile_columns = self._tile_columns(width, threads)
        raw_frames = self._to_raw_frames(normalized, depth)
        del normalized
        meta = metadata_payload(metadata)
        meta_json = json.dumps(meta, ensure_ascii=False, separators=(",", ":")) if meta else ""
        meta_parameters = meta["parameters"] if meta else ""
        metadata_note = (
            f" | metadata: {len(meta['metadata'])} fields embedded"
            if meta else " | metadata: none supplied"
        )

        output_dir = output_directory()
        prefix = filename_prefix or "AdvWEBM"

        with numbered_output_path(output_dir, prefix, "webm") as output_path:
            with tempfile.TemporaryDirectory(prefix="advwebm_") as temp_dir:
                temp_output = Path(temp_dir) / "encoded.webm"
                audio_path = None
                if audio is not None:
                    candidate = Path(temp_dir) / "audio.wav"
                    if self._write_audio_wav(audio, candidate):
                        audio_path = candidate

                command_options = dict(
                    ffmpeg=ffmpeg,
                    output_path=temp_output,
                    audio_path=audio_path,
                    width=width,
                    height=height,
                    fps=fps,
                    frame_count=frame_count,
                    quality=quality,
                    depth=depth,
                    threads=threads,
                    tile_columns=tile_columns,
                    metadata_json=meta_json,
                    metadata_parameters=meta_parameters,
                )

                try:
                    self._run_encoder(self._make_command(**command_options), raw_frames, temp_output)
                except RuntimeError as exc:
                    message = str(exc).lower()
                    option_error = any(
                        token in message
                        for token in (
                            "row-mt", "tile-columns", "unrecognized option",
                            "error setting option", "not found",
                        )
                    )
                    if not option_error:
                        raise
                    fallback_command = self._make_command(
                        **command_options, include_parallel_flags=False
                    )
                    self._run_encoder(fallback_command, raw_frames, temp_output)

                if not temp_output.exists() or temp_output.stat().st_size == 0:
                    raise RuntimeError("AdvWEBM: Encoder completed without producing a WebM file.")
                self._verify_alpha_metadata(temp_output)
                atomic_install_file(temp_output, output_path)

        mode_label = f"{depth}-bit"
        audio_label = "with audio" if audio_path is not None else "without audio"
        message = (
            f"VP9 alpha | {mode_label} | {width}x{height} | "
            f"{frame_count} frames @ {fps:g} FPS | "
            f"quality {quality} | {threads} CPU threads | "
            f"{audio_label}{metadata_note}"
        )
        print(f"[AdvWEBM] {message}")

        preview_descriptor = self._make_ui_preview(output_path)

        ui_payload = {"text": [message]}
        if preview_descriptor is not None:
            # The ComfyUI frontend renders this WebM as an inline video preview
            # beneath the node's input widgets (including Bit Depth).
            ui_payload["images"] = [preview_descriptor]
            ui_payload["animated"] = (True,)

        return {"ui": ui_payload, "result": (True,)}
