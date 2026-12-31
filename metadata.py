"""Metadata serialization for advAnim exporters and LoRA Manager."""
import json
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path

try:
    import piexif  # type: ignore
except Exception:  # Pillow fallback is used if piexif is not installed.
    piexif = None

_ALIASES = {
    "prompt": ("prompt", "positive", "positive_prompt"),
    "negative_prompt": ("negative_prompt", "negative"),
    "seed": ("seed",),
    "steps": ("steps",),
    "cfg_scale": ("cfg_scale", "cfg", "guidance_scale"),
    "sampler": ("sampler", "sampler_name"),
    "scheduler": ("scheduler",),
    "model": ("model", "model_name", "checkpoint_name", "unet_name"),
    "loras": ("loras", "lora", "lora_tags"),
    "size": ("size", "image_size"),
    "clip_skip": ("clip_skip",),
    "additional_data": ("additional_data",),
}


def _plain(value):
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    for attr in ("name", "sampler_name", "model_name", "filename", "label"):
        candidate = getattr(value, attr, None)
        if isinstance(candidate, (str, int, float)):
            return str(candidate)
    cached = getattr(value, "cached_patcher_init", None)
    if isinstance(cached, Mapping):
        for key in ("ckpt_name", "unet_name", "model_name", "name"):
            if cached.get(key):
                return str(cached[key])
    return str(value)


def _mapping(metadata):
    if metadata is None:
        return {}
    for _ in range(3):
        if isinstance(metadata, (tuple, list)) and len(metadata) == 1:
            metadata = metadata[0]
        else:
            break
    if isinstance(metadata, Mapping):
        raw = dict(metadata)
    else:
        raw = {}
        for attr in ("metadata", "data", "values", "payload"):
            candidate = getattr(metadata, attr, None)
            if isinstance(candidate, Mapping):
                raw = dict(candidate)
                break
        if not raw:
            for method_name in ("to_dict", "dict", "model_dump"):
                method = getattr(metadata, method_name, None)
                if callable(method):
                    try:
                        candidate = method()
                        if isinstance(candidate, Mapping):
                            raw = dict(candidate)
                            break
                    except Exception:
                        pass
        if not raw:
            try:
                raw = vars(metadata)
            except Exception:
                try:
                    raw = dict(metadata)
                except Exception:
                    return {}
    for key in ("metadata", "overrides", "generation_metadata"):
        nested = raw.get(key)
        if isinstance(nested, Mapping):
            raw = dict(nested)
            break
    return raw


def _first(raw, aliases):
    for key in aliases:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _string(value):
    value = _plain(value)
    if isinstance(value, list):
        return " ".join(str(x) for x in value if x is not None).strip()
    if isinstance(value, dict):
        for key in ("name", "sampler_name", "model_name", "value", "text"):
            if value.get(key):
                return str(value[key]).strip()
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value or "").strip()


def normalize_metadata(metadata):
    raw = _mapping(metadata)
    normalized = {}
    for field, aliases in _ALIASES.items():
        value = _first(raw, aliases)
        if value is None:
            continue
        if field in ("prompt", "negative_prompt", "sampler", "scheduler", "model", "loras", "size", "additional_data"):
            if field == "loras" and isinstance(value, (list, tuple, Mapping)):
                # The loader can recover real stack tuples or JSON lists.
                # Serialize their separate weights as LM-style prompt tags.
                from .metadata_parse import _lora_entries, _finite
                tags = []
                for entry in _lora_entries(value):
                    try:
                        model = _finite(entry[1]) if len(entry) > 1 else 1.0
                        clip = _finite(entry[2]) if len(entry) > 2 else model
                        tags.append(f"<lora:{entry[0]}:{model}:{clip}>")
                    except (ValueError, TypeError, OverflowError):
                        continue
                value = " ".join(tags)
            elif field == "size" and isinstance(value, (list, tuple, Mapping)):
                from .metadata_parse import _dimensions
                try:
                    width, height = _dimensions({"size": value})
                    value = f"{width}x{height}"
                except (ValueError, TypeError, OverflowError):
                    continue
            value = _string(value)
            if not value:
                continue
            # MetadataOverwriteLM already converts DDIM to ComfyUI's euler representation.
            if field == "sampler" and value.lower() == "ddim":
                value = "euler"
            normalized[field] = value
        elif field in ("seed", "steps"):
            try:
                value = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if value > 0 or (field == "seed" and value == 0):
                normalized[field] = value
        elif field == "cfg_scale":
            try:
                value = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if value >= 0 and math.isfinite(value):
                normalized[field] = value
        elif field == "clip_skip":
            try:
                value = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if value != -25:
                normalized[field] = value
    if "size" not in normalized:
        try:
            width, height = int(raw.get("width")), int(raw.get("height"))
        except (TypeError, ValueError, OverflowError):
            width = height = 0
        if width > 0 and height > 0:
            normalized["size"] = f"{width}x{height}"
    return normalized


def _lora_tags(value):
    """Return valid A1111 <lora:...> tags from the metadata loras field."""
    if not value:
        return []
    return re.findall(r"<lora:[^<>]+>", str(value), flags=re.IGNORECASE)


def parameters_string(metadata):
    """Build the exact A1111/Forge field names consumed by LM's parser."""
    data = normalize_metadata(metadata)
    prompt = data.get("prompt", "")
    negative = data.get("negative_prompt", "")

    # LoRA Manager's parse_parameters() extracts LoRAs from prompt directives;
    # it does not consume a standalone `Loras:` parameter. Append missing tags
    # to the positive prompt so the parser can recover both names and weights.
    existing = set(_lora_tags(prompt) + _lora_tags(negative))
    additions = [
        tag for tag in dict.fromkeys(_lora_tags(data.get("loras", "")))
        if tag not in existing
    ]
    if additions:
        prompt = (prompt + " " if prompt else "") + " ".join(additions)

    lines = []
    if prompt:
        lines.append(prompt)
    if negative:
        lines.append("Negative prompt: " + negative)

    params = []
    for key, label in (
        ("steps", "Steps"),
        ("sampler", "Sampler"),
        ("cfg_scale", "CFG scale"),
        ("seed", "Seed"),
        ("size", "Size"),
        ("model", "Model"),
        ("clip_skip", "Clip skip"),
    ):
        if key in data:
            params.append(f"{label}: {data[key]}")

    # Keep custom fields after Clip skip, as MetadataOverwriteLM documents.
    if data.get("additional_data"):
        params.append(data["additional_data"])
    if data.get("scheduler"):
        # This exact label is required by generation_metadata.parse_parameters().
        params.append("Schedule type: " + data["scheduler"])

    if params:
        lines.append(", ".join(params))
    return "\n".join(lines)


def metadata_payload(metadata):
    data = normalize_metadata(metadata)
    if not data:
        return None
    params = parameters_string(data)
    return {"format": "advanim-lora-manager-v4", "metadata": data, "parameters": params, **data}


def metadata_json(metadata):
    payload = metadata_payload(metadata)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if payload else ""


def _xmp_xml(metadata):
    payload = metadata_payload(metadata)
    if not payload:
        return b""
    xmp_ns = "adobe:ns:meta/"
    rdf_ns = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    dc_ns = "http://purl.org/dc/elements/1.1/"
    adv_ns = "https://openai.com/advanim/metadata/1.0/"
    ET.register_namespace("x", xmp_ns)
    ET.register_namespace("rdf", rdf_ns)
    ET.register_namespace("dc", dc_ns)
    ET.register_namespace("advanim", adv_ns)
    root = ET.Element(f"{{{xmp_ns}}}xmpmeta")
    rdf = ET.SubElement(root, f"{{{rdf_ns}}}RDF")
    desc = ET.SubElement(rdf, f"{{{rdf_ns}}}Description")
    desc.set(f"{{{rdf_ns}}}about", "")
    ET.SubElement(desc, f"{{{dc_ns}}}description").text = payload["parameters"]
    ET.SubElement(desc, f"{{{adv_ns}}}parameters").text = payload["parameters"]
    ET.SubElement(desc, f"{{{adv_ns}}}json").text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    for key, value in payload["metadata"].items():
        ET.SubElement(desc, f"{{{adv_ns}}}{key}").text = str(value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_xmp(metadata, path):
    packet = _xmp_xml(metadata)
    if packet:
        Path(path).write_bytes(packet)
        return True
    return False


def xmp_packet(metadata):
    return _xmp_xml(metadata)


def exif_bytes(metadata):
    """Serialize EXIF UserComment exactly as LoRA Manager's reader expects."""
    payload = metadata_payload(metadata)
    if not payload:
        return b""
    parameters = payload["parameters"]
    prompt = payload["metadata"].get("prompt", "")
    # The source reader's _decode_user_comment() checks the 8-byte UNICODE\0
    # identifier and then decodes the remaining payload as UTF-16 big-endian.
    user_comment = b"UNICODE\0" + parameters.encode("utf-16be")

    if piexif is not None:
        exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "Interop": {}, "1st": {}}
        if prompt:
            # EXIF ImageDescription (tag 270) is an ASCII-typed field.
            # piexif requires bytes here; passing a Python str raises:
            # ValueError: "dump" got wrong type of exif value.
            # The complete, Unicode-preserving prompt is also stored in the
            # UTF-16BE UserComment below, so keep this compatibility field
            # standards-compliant without risking the main metadata payload.
            exif_dict["0th"][piexif.ImageIFD.ImageDescription] = prompt.encode(
                "ascii", errors="replace"
            )
        exif_dict["Exif"][piexif.ExifIFD.UserComment] = user_comment
        return piexif.dump(exif_dict)

    # Pillow fallback keeps advAnim usable even when piexif is not installed.
    from PIL import Image
    exif = Image.Exif()
    if prompt:
        # Match the ASCII EXIF ImageDescription representation used above.
        exif[270] = prompt.encode("ascii", errors="replace")
    exif_ifd = exif.get_ifd(34665)  # Exif IFD pointer
    exif_ifd[37510] = user_comment  # Exif UserComment (not a 0th-IFD tag)
    return exif.tobytes()


def webp_exif(metadata):
    return exif_bytes(metadata)
