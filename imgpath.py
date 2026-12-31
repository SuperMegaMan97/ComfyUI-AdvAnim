"""Load naturally ordered still images, alpha-derived masks, generation metadata, and filenames."""
import asyncio
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageOps, UnidentifiedImageError

from .common import output_directory
from .metadata_parse import read_metadata

DEFAULT_PATH = "./outputs"
EXTENSIONS = {".png", ".webp", ".avif", ".jxl"}
MAX_METADATA = 16 * 1024**2
MAX_THUMBNAIL_SIZE = 768
# Thumbnails are CPU-only and serialized to limit decode memory.
_THUMBNAIL_LOCK = threading.BoundedSemaphore(1)


class _AnimatedImage(Exception):
    """A valid animated input is skipped, not silently loaded as frame zero."""


def _directory(value):
    value = str(value or DEFAULT_PATH).strip()
    # Use ComfyUI's configured output location, not the process working dir.
    if value.replace("\\", "/").rstrip("/") in ("./outputs", "outputs", "./output", "output"):
        return output_directory().resolve()
    path = Path(os.path.expandvars(value)).expanduser()
    if not path.is_absolute():
        try:
            import folder_paths
            root = Path(folder_paths.base_path)
        except (ImportError, AttributeError):
            root = Path.cwd()
        path = root / path
    return path.resolve()


def _natural_key(path):
    parts = tuple((1, int(p)) if p.isdigit() else (0, p.casefold())
                  for p in re.split(r"(\d+)", path.name))
    return parts, path.name.casefold(), path.name


def _files(value, allow_empty=False):
    directory = _directory(value)
    if directory.is_file():
        if directory.suffix.lower() not in EXTENSIONS:
            raise RuntimeError(f"Load Image Path: Unsupported image type: {directory.name}")
        return [directory]
    if not directory.is_dir():
        raise RuntimeError(f"Load Image Path: Folder or image file does not exist: {directory}")
    files = sorted((p for p in directory.iterdir()
                    if p.is_file() and not p.name.startswith(".")
                    and p.suffix.lower() in EXTENSIONS), key=_natural_key)
    if not files and not allow_empty:
        raise RuntimeError(
            f"Load Image Path: No PNG, WebP, AVIF or JXL files directly in {directory}. "
            "Check the selected server folder; subfolders are not scanned.")
    return files


def _browse_path(value, include_images=False, animation=False):
    """Browse directories and optionally candidate still images without modifying them."""
    from .animation import EXTENSIONS as ANIM_EXTENSIONS, is_animation
    extensions = ANIM_EXTENSIONS if animation else EXTENSIONS
    accepts = is_animation if animation else _is_still
    path = _directory(value)
    if path.is_file():
        if animation and not accepts(path):
            raise ValueError("Select a supported animation.")
        if path.suffix.lower() not in extensions:
            raise ValueError("Select a directory or a supported still-image file.")
        if include_images and not animation and not _is_still(path):
            raise ValueError("Animations are not accepted. Select a still image.")
        return {"path": str(path), "parent": str(path.parent), "directories": [],
                "images": [], "kind": "file", "is_output": False}
    if not path.is_dir():
        raise FileNotFoundError("Folder does not exist.")
    children, images = [], []
    candidate_count = 0
    has_jxl_info = None
    with os.scandir(path) as entries:
        for entry in entries:
            # Keep hidden/system entries out of the browse list. Explicit
            # paths remain usable, just as they are in the loader itself.
            if entry.name.startswith("."):
                continue
            try:
                candidate = Path(entry.path)
                if entry.is_dir():
                    children.append(candidate)
                elif entry.is_file() and candidate.suffix.lower() in extensions:
                    candidate_count += 1
                    if not include_images:
                        continue
                    # Without jxlinfo, defer JPEG XL animation validation until
                    # selection rather than decoding every JXL while browsing.
                    if candidate.suffix.lower() == ".jxl":
                        if has_jxl_info is None:
                            has_jxl_info = bool(_jxl_info_tool())
                        if not has_jxl_info:
                            images.append(candidate)
                            continue
                    if accepts(candidate):
                        images.append(candidate)
            except (OSError, ValueError, RuntimeError):
                continue
    children.sort(key=_natural_key)
    images.sort(key=_natural_key)
    return {
        "path": str(path),
        "parent": str(path.parent) if path.parent != path else None,
        "directories": [{"name": child.name, "path": str(child)} for child in children],
        "images": [{"name": image.name, "path": str(image)} for image in images],
        "kind": "directory",
        "candidate_count": candidate_count,
        "is_output": path == output_directory().resolve(),
    }


def _request_path(body, default=DEFAULT_PATH):
    value = body.get("path", default) if isinstance(body, dict) else None
    return value if (isinstance(value, str) and value.strip()
                     and len(value) <= 32768 and "\x00" not in value) else None


def _register_path_browser():
    """Register read-only folder, snapshot and thumbnail routes."""
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        # Importing the exporter for tests or standalone use needs no server.
        return
    server = getattr(PromptServer, "instance", None)
    if server is None:
        return
    # Wait asynchronously rather than occupying server worker threads for
    # thumbnails that are queued behind a decode.
    thumbnail_slots = asyncio.Semaphore(1)

    @server.routes.post("/advanim/image_path/browse")
    async def browse(request):
        # JSON POST is same-origin via ComfyUI's own API client. No arbitrary
        # file reads, writes, previews, or execution are exposed by this route.
        if request.content_type != "application/json":
            return web.json_response({"error": "Expected JSON."}, status=415)
        try:
            body = await request.json()
            value = _request_path(body)
            if value is None:
                return web.json_response({"error": "Invalid directory path."}, status=400)
            animation = body.get("animation") is True
            result = await asyncio.to_thread(_browse_path, value,
                                             animation or body.get("include_images") is True, animation)
            return web.json_response(result)
        except FileNotFoundError:
            return web.json_response({"error": "Folder does not exist."}, status=404)
        except PermissionError:
            return web.json_response({"error": "This folder is not accessible."}, status=403)
        except (ValueError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except (OSError, TypeError):
            return web.json_response({"error": "Unable to open this path."}, status=400)

    @server.routes.post("/advanim/image_path/snapshot")
    async def snapshot(request):
        # Snapshot filenames only; previews use the separate thumbnail route.
        if request.content_type != "application/json":
            return web.json_response({"error": "Expected JSON."}, status=415)
        try:
            body = await request.json()
            value = _request_path(body)
            if value is None:
                return web.json_response({"error": "Invalid image path."}, status=400)
            result = await asyncio.to_thread(_snapshot, value, body.get("allow_empty") is True)
            return web.json_response(result)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    @server.routes.post("/advanim/image_path/thumbnail")
    async def thumbnail(request):
        # Only decoded thumbnails are returned, never original
        # bytes, metadata or arbitrary files. Use same-origin JSON POST.
        if request.content_type != "application/json":
            return web.json_response({"error": "Expected JSON."}, status=415)
        try:
            body = await request.json()
            value = _request_path(body, None)
            if value is None:
                return web.json_response({"error": "Invalid image path."}, status=400)
            size = body.get("size", 384)
            if type(size) is not int or not 32 <= size <= MAX_THUMBNAIL_SIZE:
                return web.json_response({"error": "Invalid thumbnail size."}, status=400)
            async with thumbnail_slots:
                # A scrolled-away or closed picker may have cancelled the
                # HTTP request while it was waiting for the decode slot.
                if hasattr(request, "transport"):
                    transport = request.transport
                    if transport is None or transport.is_closing():
                        return web.Response(status=499)
                data, width, height = await asyncio.to_thread(
                    _thumbnail, value, size, body.get("animation") is True)
            return web.Response(body=data, content_type="image/png",
                                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                         "X-AdvAnim-Width": str(width), "X-AdvAnim-Height": str(height)})
        except (OSError, ValueError, RuntimeError, _AnimatedImage, Image.DecompressionBombError):
            return web.json_response({"error": "Image preview unavailable."}, status=400)

def _comment(value):
    if isinstance(value, str):
        return value.strip("\x00 \r\n\t")
    if not isinstance(value, (bytes, bytearray)):
        return ""
    data = bytes(value)
    if data.startswith(b"UNICODE\0"):
        data = data[8:]
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16", errors="replace").strip("\x00 \r\n\t")
        # advAnim and many generators use UTF-16BE; also recognize common LE.
        even_zero = data[::2].count(0)
        odd_zero = data[1::2].count(0)
        encoding = "utf-16-le" if odd_zero > even_zero else "utf-16-be"
        return data.decode(encoding, errors="replace").strip("\x00 \r\n\t")
    if data.startswith(b"ASCII\0\0\0"):
        data = data[8:]
    elif data.startswith(b"JIS\0\0\0\0\0"):
        return data[8:].decode("shift_jis", errors="replace").strip("\x00 \r\n\t")
    elif data.startswith(b"\0" * 8):
        data = data[8:]
    return data.decode("utf-8", errors="replace").strip("\x00 \r\n\t")


def _graph_metadata(graph):
    """Recover generation values from standard ComfyUI API prompt graphs."""
    if not isinstance(graph, dict):
        return {}
    graph = {str(k): v for k, v in graph.items()
             if isinstance(v, dict) and isinstance(v.get("inputs"), dict)}
    if not graph:
        return {}

    def trace(value, visited):
        if isinstance(value, str):
            return [value.strip()] if value.strip() else []
        if not (isinstance(value, (list, tuple)) and len(value) == 2
                and isinstance(value[1], int)):
            return []
        node_id = str(value[0])
        if node_id in visited or node_id not in graph:
            return []
        visited = visited | {node_id}
        inputs = graph[node_id]["inputs"]
        # Prompt-bearing fields and positive/conditioning chains only. Never
        # follow the negative conditioning, model, CLIP, image or latent inputs.
        result = []
        for key, item in inputs.items():
            k = str(key).casefold()
            if k in ("text", "prompt", "positive", "positive_prompt", "text_g",
                     "text_l", "text_t5", "clip_l", "clip_g", "t5xxl", "string", "value"):
                result.extend(trace(item, visited))
            elif k.startswith("conditioning") or k in ("condition", "guider"):
                result.extend(trace(item, visited))
        return result

    def linked(value):
        if isinstance(value, (tuple, list)) and len(value) == 2 and isinstance(value[1], int):
            return graph.get(str(value[0]), {}).get("inputs", {})
        return {}

    samplers = [node["inputs"] for node in graph.values()
                if "positive" in node["inputs"] and
                any(key in node["inputs"] for key in ("steps", "sampler_name", "seed", "noise_seed"))]
    # A single metadata record represents one generation stage. Do not mix
    # settings from unrelated samplers when the workflow has several.
    if len(samplers) != 1:
        positive = []
        for node in graph.values():
            inputs = node["inputs"]
            for key in ("positive", "positive_prompt"):
                if key in inputs:
                    positive.extend(trace(inputs[key], set()))
        return {"prompt": "\n".join(dict.fromkeys(positive))} if positive else {}
    inputs = samplers[0]
    data = {}
    for key, field in (("positive", "prompt"), ("negative", "negative_prompt")):
        texts = trace(inputs.get(key), set())
        if texts:
            data[field] = "\n".join(dict.fromkeys(texts))
    for key, field in (("seed", "seed"), ("noise_seed", "seed"), ("steps", "steps"),
                       ("cfg", "cfg_scale"), ("sampler_name", "sampler"), ("scheduler", "scheduler")):
        value = inputs.get(key)
        if isinstance(value, (int, float, str)):
            data[field] = value
        elif isinstance(value, list):
            source = linked(value)
            for name in (key, "value"):
                if isinstance(source.get(name), (int, float, str)):
                    data[field] = source[name]
                    break
    latent = linked(inputs.get("latent_image"))
    if isinstance(latent.get("width"), int) and isinstance(latent.get("height"), int):
        data["size"] = f"{latent['width']}x{latent['height']}"
    model = inputs.get("model")
    loras, seen = [], set()
    while isinstance(model, (list, tuple)) and len(model) == 2 and str(model[0]) not in seen:
        seen.add(str(model[0]))
        source = linked(model)
        for name in ("ckpt_name", "unet_name", "model_name"):
            if isinstance(source.get(name), str):
                data["model"] = source[name]
                break
        if isinstance(source.get("lora_name"), str):
            strength = source.get("strength_model", 1.0)
            loras.append([source["lora_name"], strength, source.get("strength_clip", strength)])
        model = source.get("model")
    if loras:
        data["loras"] = list(reversed(loras))
    return data


def _structured(value):
    if isinstance(value, (str, bytes, bytearray)):
        value = _comment(value)
        if not value:
            return {}
        if value.startswith("prompt:") and value[7:].lstrip().startswith("{"):
            value = value[7:].lstrip()
        if value.startswith(("{", "[")):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                return read_metadata(value)
        else:
            return read_metadata(value)
    if not isinstance(value, dict):
        return {}
    return read_metadata(value) or _graph_metadata(value)


def _merge_metadata(target, source):
    # Prefer explicit structured generation metadata, then fill missing fields
    # from alternative EXIF/XMP/PNG sources without replacing valid zeroes.
    for key, value in source.items():
        if key not in target or target[key] is None or target[key] == "":
            target[key] = value
    return target


def _xmp_metadata(data):
    if not data:
        return {}
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes) or len(data) > MAX_METADATA:
        return {}
    try:
        root = ET.fromstring(data.rstrip(b"\0"))
    except (ET.ParseError, ValueError):
        return {}
    items = {}
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1].casefold()
        text = "".join(element.itertext()).strip()
        if text:
            items.setdefault(name, text)
        for key, value in element.attrib.items():
            items.setdefault(key.rsplit("}", 1)[-1].casefold(), value)
    result = {}
    for key in ("json", "parameters", "description"):
        _merge_metadata(result, _structured(items.get(key, "")))
    _merge_metadata(result, read_metadata(items))
    return result


def _exif_metadata(exif):
    if not exif:
        return {}
    try:
        comment = exif.get_ifd(34665).get(37510) or exif.get(37510)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        comment = exif.get(37510)
    return _merge_metadata(_structured(comment), _structured(exif.get(270)))


def _exif_from_bytes(data):
    if not data:
        return {}
    try:
        exif = Image.Exif()
        exif.load(data if data.startswith(b"Exif\0\0") else b"Exif\0\0" + data)
        return _exif_metadata(exif)
    except Exception:
        return {}


def _raw_profile(value):
    # djxl can emit ImageMagick-style "Raw profile type exif/xmp" PNG text.
    if not isinstance(value, str):
        return b""
    lines = value.strip().splitlines()
    if len(lines) < 3:
        return b""
    try:
        count = int(lines[1].strip())
        if not 0 <= count <= MAX_METADATA:
            return b""
        result = bytes.fromhex("".join(lines[2:]))
        return result if len(result) == count else b""
    except (ValueError, TypeError):
        return b""


def _image_metadata(image):
    info = image.info
    result = {}
    # Explicit generation fields take precedence over a workflow graph.
    for key in ("metadata", "generation_metadata", "parameters"):
        _merge_metadata(result, _structured(info.get(key, "")))
    for key in ("xmp", "XML:com.adobe.xmp", "Raw profile type xmp"):
        value = info.get(key)
        if key.startswith("Raw"):
            value = _raw_profile(value)
        _merge_metadata(result, _xmp_metadata(value))
    try:
        _merge_metadata(result, _exif_metadata(image.getexif()))
    except Exception:
        pass
    for key in ("exif", "Raw profile type exif"):
        value = info.get(key)
        if key.startswith("Raw"):
            value = _raw_profile(value)
        _merge_metadata(result, _exif_from_bytes(value))
    _merge_metadata(result, read_metadata({key: info[key] for key in
        ("positive_prompt", "positive", "negative_prompt", "negative") if key in info}))
    _merge_metadata(result, _structured(info.get("prompt", "")))
    return result


def _jxl_metadata(path):
    """Read JPEG XL container metadata without reading the codestream into RAM."""
    xmp, exif = [], []
    with path.open("rb") as f:
        if f.read(12) != b"\x00\x00\x00\x0cJXL \r\n\x87\n":
            return {}
        end = path.stat().st_size
        while f.tell() + 8 <= end:
            start = f.tell()
            size, kind = struct.unpack(">I4s", f.read(8))
            header = 8
            if size == 1:
                raw = f.read(8)
                if len(raw) != 8:
                    break
                size = struct.unpack(">Q", raw)[0]
                header = 16
            elif size == 0:
                size = end - start
            if size < header or start + size > end:
                break
            if kind in (b"xml ", b"Exif") and size - header <= MAX_METADATA:
                payload = f.read(size - header)
                if kind == b"xml ":
                    xmp.append(payload)
                elif len(payload) >= 4:
                    offset = struct.unpack(">I", payload[:4])[0]
                    if offset <= len(payload) - 4:
                        exif.append(payload[4 + offset:])
            f.seek(start + size)
    result = {}
    for data in xmp:
        _merge_metadata(result, _xmp_metadata(data))
    for data in exif:
        _merge_metadata(result, _exif_from_bytes(data))
    return result


def _tool(name, env, sibling_env=None):
    configured = os.environ.get(env, "").strip()
    sibling = os.environ.get(sibling_env, "").strip() if sibling_env else ""
    exe = name + (".exe" if os.name == "nt" else "")
    candidates = [configured, shutil.which(name), Path(sys.prefix) / "Scripts" / exe,
                  Path(sys.prefix) / "bin" / exe, Path(__file__).with_name(exe)]
    if sibling:
        candidates.insert(1, Path(sibling).expanduser().parent / exe)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return None


def _run_decoder(command):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, errors="replace", check=False,
                            env=dict(os.environ, LC_ALL="C", LANG="C"))
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "Decoder failed")[-2000:])
    return result.stdout + "\n" + result.stderr


def _animated(image):
    return (getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1
            or (image.format == "PNG" and "loop" in image.info))


def _require_still(image):
    if _animated(image):
        raise _AnimatedImage()


def _color_mode(image):
    return ("RGBA" if any(b.upper() == "A" for b in image.getbands())
            or "transparency" in image.info else "RGB")


def _pixels(image, metadata_enabled):
    _require_still(image)
    # Fully load before reading metadata (some PNG metadata occurs after IDAT).
    image.load()
    metadata = _image_metadata(image) if metadata_enabled else {}
    oriented = ImageOps.exif_transpose(image)
    arr = np.array(oriented.convert(_color_mode(oriented)), dtype=np.float32)
    arr /= 255.0
    return torch.from_numpy(arr).unsqueeze(0), metadata


def _avif_sequence(path):
    # AVIF sequences use the 'avis' compatible brand. This also prevents
    # still-only AVIF plugins from silently accepting an animated first frame.
    with path.open("rb") as f:
        header = f.read(8)
        if len(header) != 8:
            return False
        size, kind = struct.unpack(">I4s", header)
        if kind != b"ftyp" or not 16 <= size <= 65536:
            return False
        brands = f.read(size - 8)
        return brands[:4] == b"avis" or any(
            brands[i:i+4] == b"avis" for i in range(8, len(brands), 4))


def _has_avif_codec():
    Image.init()
    if ".avif" in Image.registered_extensions():
        return True
    try:
        import pillow_avif  # noqa: F401 - register optional codec
    except ImportError:
        return False
    return ".avif" in Image.registered_extensions()


def _jxl_info_tool():
    return _tool("jxlinfo", "JXLINFO", "DJXL") or _tool("jxlinfo", "JXLINFO", "CJXL")


def _load_avif(path, metadata_enabled, reader=_pixels):
    if _avif_sequence(path):
        raise _AnimatedImage()
    _has_avif_codec()
    try:
        with Image.open(path) as image:
            if image.format != "AVIF":
                raise RuntimeError("File is not AVIF.")
            return reader(image, metadata_enabled)
    except UnidentifiedImageError:
        decoder = _tool("avifdec", "AVIFDEC", "AVIFENC")
        if not decoder:
            raise RuntimeError("AVIF decoding requires AVIF-enabled Pillow, pillow-avif-plugin, "
                               "or avifdec on PATH (AVIFDEC environment variable).")
        with tempfile.TemporaryDirectory(prefix="advanim_avif_") as tmp:
            output = Path(tmp) / "decoded.png"
            log = _run_decoder([decoder, str(path), str(output)])
            if re.search(r"image sequence|\b(?:[2-9]|[1-9]\d+) frames\b", log, re.I):
                raise _AnimatedImage()
            with Image.open(output) as image:
                return reader(image, metadata_enabled)


def _load_jxl(path, metadata_enabled, reader=_pixels):
    decoder = _tool("djxl", "DJXL", "CJXL")
    if not decoder:
        raise RuntimeError("JPEG XL decoding requires libjxl's djxl on PATH, or DJXL set to its full path.")
    info = _jxl_info_tool()
    if info:
        try:
            log = _run_decoder([info, str(path)])
        except RuntimeError:
            log = ""  # Let djxl report the authoritative decoding error.
        if re.search(r"JPEG XL animation|animation length|\bframe:.*duration:", log, re.I):
            raise _AnimatedImage()
    # .png is the documented portable option; older djxl builds produce
    # numbered files for animations and newer ones may produce APNG.
    with tempfile.TemporaryDirectory(prefix="advanim_jxl_") as tmp:
        output = Path(tmp) / "decoded.png"
        log = _run_decoder([decoder, str(path), str(output)])
        files = sorted(Path(tmp).glob("*.png"))
        if len(files) > 1 or (files and not output.is_file()) or re.search(
                r"JPEG XL animation|animation length", log, re.I):
            raise _AnimatedImage()
        if not output.is_file():
            raise RuntimeError("djxl did not create a PNG.")
        with Image.open(output) as image:
            tensor, metadata = reader(image, metadata_enabled)
        if metadata_enabled:
            # The original JXL is authoritative, especially for advAnim's
            # uncompressed EXIF/XMP boxes. Decoded PNG is a fallback.
            metadata = _merge_metadata(_jxl_metadata(path), metadata)
        return tensor, metadata


def _load_still(path, metadata_enabled, reader=_pixels):
    suffix = path.suffix.lower()
    if suffix == ".jxl":
        return _load_jxl(path, metadata_enabled, reader)
    if suffix == ".avif":
        return _load_avif(path, metadata_enabled, reader)
    with Image.open(path) as image:
        if image.format != {".png": "PNG", ".webp": "WEBP"}[suffix]:
            raise RuntimeError(f"Incorrect file type: expected {suffix}.")
        return reader(image, metadata_enabled)


def _thumbnail(value, size=384, animation=False):
    path = _directory(value)
    if animation:
        from .animation import first_frame
        with _THUMBNAIL_LOCK:
            return render_thumbnail(first_frame(path), size)
    if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Select a supported still image.")

    def render(image, _):
        _require_still(image)
        return render_thumbnail(image, size), ""

    with _THUMBNAIL_LOCK:
        data, _ = _load_still(path, False, render)
        return data


def render_thumbnail(image, size):
    oriented = ImageOps.exif_transpose(image)
    width, height = oriented.size
    oriented.thumbnail((size, size), Image.Resampling.LANCZOS)
    converted = oriented.convert(_color_mode(oriented))
    converted.info.clear()
    buffer = io.BytesIO()
    converted.save(buffer, format="PNG")
    return buffer.getvalue(), width, height


def _is_still(path):
    """Inspect frame metadata without retaining full decoded images."""
    suffix = path.suffix.lower()
    if suffix == ".jxl":
        info = _jxl_info_tool()
        if info:
            try:
                log = _run_decoder([info, str(path)])
                return not bool(re.search(
                    r"JPEG XL animation|animation length|\bframe:.*duration:", log, re.I))
            except RuntimeError:
                pass
        # Older installations without jxlinfo can determine animation status
        # only from their decoder. Release this transient image immediately.
        def inspect(image, _):
            _require_still(image)
            image.load()  # Validate decoded pixels without constructing a tensor.
            return None, ""

        try:
            _load_jxl(path, False, inspect)
            return True
        except _AnimatedImage:
            return False
    if suffix == ".avif":
        if _avif_sequence(path):
            return False
        # Also inspect Pillow's frame metadata when a codec is available.
        # A decoder-only installation can rely on the AVIF sequence brand.
        if _has_avif_codec():
            with Image.open(path) as image:
                if image.format != "AVIF":
                    raise RuntimeError("File is not AVIF.")
                return not _animated(image)
        return True
    with Image.open(path) as image:
        if image.format != {".png": "PNG", ".webp": "WEBP"}[suffix]:
            raise RuntimeError(f"Incorrect file type: expected {suffix}.")
        return not _animated(image)


def _snapshot(value, allow_empty=False):
    files = []
    skipped = 0
    for path in _files(value, allow_empty=allow_empty):
        try:
            if not _is_still(path):
                skipped += 1
                continue
        except Exception as exc:
            raise RuntimeError(f"Unable to inspect {path.name}: {exc}") from exc
        files.append({"path": str(path.absolute()), "name": path.name})
    if not files and not allow_empty:
        raise RuntimeError("Load Image Path: No still images found (animations were skipped).")
    return {"files": files, "skipped": skipped}


def _alpha_mask(image):
    _, height, width, channels = image.shape
    # Match ComfyUI Load Image: transparent is white, opaque is black.
    # RGB-only images get a full-size empty mask.
    return (1.0 - image[..., 3]) if channels == 4 else torch.zeros(
        (image.shape[0], height, width), dtype=torch.float32, device="cpu")


class AdvLoadImagePath:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "image_path": ("ADVANIM_IMAGE_PATH", {
                "default": DEFAULT_PATH, "display_name": "Load Image Path",
                "tooltip": "Accepts PNG, WEBP, AVIF, JXL",
            }),
            "list_mode": ("ADVANIM_LIST_MODE", {
                "default": False, "display_name": "Mode",
                "tooltip": "Sequential processes a folder; Single loads one still image.",
            }),
        }}

    RETURN_TYPES = ("IMAGE", "MASK", "METADATA", "STRING")
    RETURN_NAMES = ("Image(s)", "Mask(s)", "Metadata", "Filename(s)")
    INPUT_IS_LIST = False
    OUTPUT_IS_LIST = (False, False, False, False)
    FUNCTION = "load"
    CATEGORY = "advAnim"
    DESCRIPTION = (
        "Load still PNG, WebP, AVIF and JPEG XL files in natural filename order. "
        "Sequential queues one entire workflow per image, mask, generation metadata and filename. "
        "Single loads one still image, its mask, generation metadata and filename without extension."
    )

    @classmethod
    def IS_CHANGED(cls, image_path=DEFAULT_PATH, list_mode=False):
        # Both modes load fresh inputs each run. Sequential jobs are submitted
        # as Single internally so a continuation cannot recursively requeue.
        return float("nan")

    def load(self, image_path=DEFAULT_PATH, list_mode=False):
        # Preserve the legacy input key for saved graphs: true is Sequential,
        # false is Single. Each queued job always processes exactly one file.
        path = _directory(image_path)
        if not path.is_file():
            if list_mode:
                raise RuntimeError(
                    "advAnim Load Image(s): Sequential requires one file per job. "
                    "Press Run in the refreshed ComfyUI browser to queue the folder.")
            raise RuntimeError("advAnim Load Image(s): Select one still image with Load Image.")
        if path.suffix.lower() not in EXTENSIONS:
            raise RuntimeError(f"Load Image: Unsupported image type: {path.name}")
        try:
            image, metadata = _load_still(path, True)
        except _AnimatedImage as exc:
            raise RuntimeError(f"Load Image: Animated input is not supported: {path.name}") from exc
        except Exception as exc:
            raise RuntimeError(f"Load Image: Failed to load {path.name}: {exc}") from exc
        print(f"[advAnim Load Image(s)] Loaded: {path.name}", flush=True)
        return image, _alpha_mask(image), metadata, path.stem


_register_path_browser()
