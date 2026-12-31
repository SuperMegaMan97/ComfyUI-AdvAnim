"""Read generation metadata and expose a single selected value to workflows."""
import json
import math
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from .metadata import _mapping, _ALIASES

FIELDS = ("+Prompt", "-Prompt", "Size", "Seed", "Steps", "CFG", "Model",
          "Lora Stack", "Sampler", "Scheduler")

_LABELS = {
    "positive prompt": "prompt", "+prompt": "prompt", "-prompt": "negative_prompt",
    "negative prompt": "negative_prompt", "cfg scale": "cfg_scale",
    "schedule type": "scheduler", "schedule": "scheduler", "model name": "model",
    "model hash": "model_hash", "lora stack": "loras", "lora_stack": "loras",
    "clip skip": "clip_skip", "image size": "size", "sampler name": "sampler",
}
for _field, _aliases in _ALIASES.items():
    for _alias in _aliases:
        _LABELS.setdefault(_alias.replace("_", " "), _field)
        _LABELS.setdefault(_alias, _field)
_LABELS.update(width="width", height="height")

# A1111 parameters are on their own line, following the positive and negative text.
_PARAM = re.compile(r'(?:^|,\s*)([\w +\-]+):\s*')
_TAG = re.compile(r"<\s*lora\s*:\s*([^<>]+)>", re.I)


def _key(key):
    return _LABELS.get(str(key).strip().lower())


def parse_parameters(text):
    text = text.strip()
    if not text:
        return {}
    lines = text.splitlines()
    data = {}
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        matches = list(_PARAM.finditer(line))
        if not matches or _key(matches[0][1]) not in (
            "steps", "seed", "size", "sampler", "cfg_scale", "model", "scheduler"
        ):
            continue
        for j, match in enumerate(matches):
            key = _key(match[1])
            if key:
                end = matches[j+1].start() if j+1 < len(matches) else len(line)
                data[key] = line[match.end():end].strip().strip('"')
        lines = lines[:i]
        break
    parts = re.split(r"(?im)^\s*Negative prompt:\s*", "\n".join(lines), maxsplit=1)
    if parts[0].strip():
        data["prompt"] = parts[0].strip()
    if len(parts) == 2:
        data["negative_prompt"] = parts[1].strip()
    return data


def read_metadata(value):
    """Accept the LM dictionary, advAnim JSON wrapper or A1111 parameter text."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return {}
        if value.startswith(("{", "[")):
            try:
                decoded = json.loads(value)
            except ValueError:
                return read_metadata(parse_parameters(value))
            return read_metadata(decoded)
        return read_metadata(parse_parameters(value))
    if not isinstance(value, Mapping):
        value = _mapping(value)
    data = {}
    params = value.get("parameters")
    if isinstance(params, str):
        data.update(parse_parameters(params))
    for key, item in value.items():
        field = _key(key)
        if field and item is not None and item != "":
            data[field] = item
    for key in ("metadata", "generation_metadata", "overrides"):
        nested = value.get(key)
        if isinstance(nested, Mapping):
            data.update(read_metadata(nested))
    # LM's metadata dictionary uses numeric generation settings. Convert
    # valid values while retaining malformed fields for the parser to report.
    for key, minimum in (("seed", 0), ("steps", 1)):
        if key in data:
            try:
                data[key] = _integer(data[key], minimum, 2**64 - 1 if key == "seed" else None)
            except (ValueError, TypeError, OverflowError):
                pass
    if "cfg_scale" in data:
        try:
            data["cfg_scale"] = _finite(data["cfg_scale"])
        except (ValueError, TypeError, OverflowError):
            pass
    if not data.get("loras"):
        tags = []
        for field in ("prompt", "negative_prompt"):
            if isinstance(data.get(field), str):
                tags.extend(_TAG.findall(data[field]))
        if tags:
            data["loras"] = " ".join(f"<lora:{tag}>" for tag in tags)
    return data


def _finite(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not finite")
    return number


def _integer(value, minimum, maximum=None):
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer")
    # Integer seed precision must not pass through a float.
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        try:
            exact = Decimal(value.strip())
            if not exact.is_finite() or exact != exact.to_integral_value():
                raise ValueError("not an integer")
            if maximum is not None and exact > maximum or exact < minimum:
                raise ValueError("outside valid range")
            number = int(exact)
        except InvalidOperation as exc:
            raise ValueError("not an integer") from exc
    else:
        number = _finite(value)
        if not number.is_integer():
            raise ValueError("not an integer")
        number = int(number)
    if number < minimum or (maximum is not None and number > maximum):
        raise ValueError("outside valid range")
    return number


def _dimensions(data):
    size = data.get("size")
    if isinstance(size, Mapping):
        size = (size.get("width"), size.get("height"))
    if isinstance(size, str):
        match = re.fullmatch(r"\s*(\d+)\s*[xX×*,]\s*(\d+)\s*", size)
        if match:
            size = match.groups()
        else:
            try:
                size = json.loads(size)
            except ValueError:
                size = None
    if isinstance(size, Mapping):
        size = (size.get("width"), size.get("height"))
    if isinstance(size, (tuple, list)) and len(size) == 2:
        try:
            return _integer(size[0], 1), _integer(size[1], 1)
        except (ValueError, TypeError, OverflowError):
            pass
    return _integer(data.get("width"), 1), _integer(data.get("height"), 1)


def _file_key(name):
    return str(name).strip().replace("\\", "/").casefold()


def _stem(name):
    return re.sub(r"\.(?:safetensors|ckpt|pt|pth|bin|gguf|sft)$", "", _file_key(name))


def _resolve_file(name, categories):
    """Use the exact relative path first, or a unique filename/stem match."""
    name = re.sub(r"\s+\[[0-9a-fA-F]{6,64}\]$", "", str(name).strip())
    if not name:
        raise ValueError("missing filename")
    try:
        import folder_paths
    except ImportError:
        return name
    candidates = []
    for category in categories:
        try:
            candidates.extend(folder_paths.get_filename_list(category))
        except KeyError:
            pass
    candidates = list(dict.fromkeys(candidates))
    key = _file_key(name)
    for match in (
        lambda x: _file_key(x) == key,
        lambda x: _stem(x) == _stem(key),
        lambda x: _file_key(x).rsplit("/", 1)[-1] == key.rsplit("/", 1)[-1],
        lambda x: _stem(x).rsplit("/", 1)[-1] == _stem(key).rsplit("/", 1)[-1],
    ):
        found = [x for x in candidates if match(x)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise ValueError(f"ambiguous local filename: {name}")
    raise ValueError(f"local file not found: {name}")


def _tag_entry(body):
    parts = [part.strip() for part in body.split(":")]
    # Split weights from the right, allowing a Windows drive/path colon.
    weights = []
    while len(parts) > 1 and len(weights) < 2:
        try:
            weights.insert(0, _finite(parts[-1]))
        except (ValueError, TypeError, OverflowError):
            break
        parts.pop()
    name = ":".join(parts).strip()
    if not name or len(parts) > 1 and not re.match(r"^[A-Za-z]:[/\\]", name):
        raise ValueError("malformed LoRA tag")
    model = weights[0] if weights else 1.0
    clip = weights[1] if len(weights) == 2 else model
    return name, model, clip


def _lora_entries(value):
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return
        if value.startswith(("[", "{")):
            try:
                yield from _lora_entries(json.loads(value))
                return
            except ValueError:
                pass
        tags = _TAG.findall(value)
        if tags:
            for tag in tags:
                try:
                    yield _tag_entry(tag)
                except (ValueError, TypeError):
                    print(f"[advAnim Metadata Parse] Ignoring invalid LoRA tag: {tag}")
            return
        # Also accept bare name:weight or a comma/newline-separated list.
        for item in re.split(r"[,\n]+", value):
            if item.strip() and not any(c in item for c in "<>"):
                try:
                    yield _tag_entry(item)
                except (ValueError, TypeError):
                    print(f"[advAnim Metadata Parse] Ignoring invalid LoRA: {item}")
    elif isinstance(value, Mapping):
        if value.get("active") is False:
            return
        name = next((value.get(k) for k in ("name", "lora_name", "path", "lora_path", "filename")
                     if value.get(k)), None)
        if name:
            model = value.get("model_strength", value.get("strength_model", value.get("strength", value.get("weight", 1))))
            clip = value.get("clip_strength", value.get("strength_clip", value.get("clipStrength", model)))
            yield name, model, clip
        else:
            for name, weights in value.items():
                if isinstance(weights, (tuple, list)):
                    yield (name, *weights[:2])
                elif isinstance(weights, (int, float)):
                    yield name, weights, weights
    elif isinstance(value, (list, tuple)):
        if (len(value) in (2, 3, 4) and isinstance(value[0], str)
                and not value[0].lstrip().startswith("<")):
            try:
                _finite(value[1])
            except (TypeError, ValueError, OverflowError):
                if any(not isinstance(item, str) for item in value[1:]):
                    return
            else:
                yield (value[0], *value[1:3])
                return
        for item in value:
            yield from _lora_entries(item)


def _lora_stack(data):
    # Embedded explicit LoRA stack is authoritative; prompt tags are a fallback.
    explicit = list(_lora_entries(data.get("loras")))
    if not explicit:
        explicit = list(_lora_entries(" ".join(
            f"<lora:{tag}>" for field in ("prompt", "negative_prompt")
            for tag in _TAG.findall(str(data.get(field, ""))))))
    stack = []
    for entry in explicit:
        try:
            name = _resolve_file(entry[0], ("loras",))
            model = _finite(entry[1]) if len(entry) > 1 else 1.0
            clip = _finite(entry[2]) if len(entry) > 2 else model
            stack.append((name, model, clip))
        except (ValueError, TypeError, OverflowError) as exc:
            print(f"[advAnim Metadata Parse] Skipping LoRA {entry!r}: {exc}")
    return stack


def _choice(value, kind):
    raw = str(value or "").strip()
    name = re.sub(r"[\s-]+", "_", raw.casefold())
    if kind == "sampler":
        if name == "ddim":
            name = "euler"
        name = name.replace("dpm++", "dpmpp").replace("dpm2", "dpm_2")
        name = name.replace("dpmpp", "dpmpp_", 1) if re.match(r"dpmpp\d", name) else name
        # A1111 combines sampler and scheduler in one name.
        for suffix in ("_karras", "_exponential", "_sgm_uniform", "_simple", "_normal",
                       "_uniform", "_beta", "_linear_quadratic"):
            if name.endswith(suffix):
                name = name[:-len(suffix)]
                break
        name = {"euler_a": "euler_ancestral", "dpm_2_a": "dpm_2_ancestral",
                "dpmpp_2s_a": "dpmpp_2s_ancestral"}.get(name, name)
    else:
        name = {"automatic": "normal", "auto": "normal", "uniform": "sgm_uniform"}.get(name, name)
    if not name:
        raise ValueError(f"missing {kind}")
    try:
        from comfy.samplers import KSampler
        choices = KSampler.SAMPLERS if kind == "sampler" else KSampler.SCHEDULERS
    except ImportError:
        return name
    if name not in choices:
        raise ValueError(f"unsupported {kind}: {raw}")
    return name


def _scheduler(data):
    if data.get("scheduler"):
        return _choice(data["scheduler"], "scheduler")
    raw = re.sub(r"[\s-]+", "_", str(data.get("sampler", "")).casefold())
    for suffix in ("karras", "exponential", "sgm_uniform", "simple", "normal",
                   "uniform", "beta", "linear_quadratic"):
        if raw.endswith("_" + suffix):
            return _choice(suffix, "scheduler")
    # A1111's unqualified sampler normally implies the default schedule.
    if raw:
        return _choice("normal", "scheduler")
    raise ValueError("missing scheduler")


class AdvAnimMetadataParse:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "metadata": ("METADATA", {"display_name": "Metadata", "forceInput": True}),
            "field": (list(FIELDS), {"default": FIELDS[0], "display_name": "Metadata to Export"}),
        }}

    # Dynamic frontend sockets use the same slot indices as this backend.
    # Wildcard is needed for metadata-dependent types and native dropdown inputs.
    RETURN_TYPES = ("*", "INT")
    RETURN_NAMES = ("+Prompt", "Height")
    FUNCTION = "parse"
    CATEGORY = "advAnim"
    DESCRIPTION = "Extract one generation setting from Metadata. Size outputs Width and Height."

    def parse(self, metadata, field="+Prompt"):
        data = read_metadata(metadata)
        try:
            if field == "Size":
                return _dimensions(data)
            if field in ("+Prompt", "-Prompt"):
                value = data.get("prompt" if field == "+Prompt" else "negative_prompt") or ""
                if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
                    value = "\n".join(value)
                if not isinstance(value, str):
                    raise ValueError("prompt must be text")
                # LoRAs are exported separately; do not feed A1111 directives into CLIP.
                value = _TAG.sub("", value).strip()
            elif field == "Seed":
                value = _integer(data.get("seed"), 0, 2**64 - 1)
            elif field == "Steps":
                value = _integer(data.get("steps"), 1)
            elif field == "CFG":
                value = _finite(data.get("cfg_scale"))
                if value < 0:
                    raise ValueError("CFG cannot be negative")
            elif field == "Model":
                value = _resolve_file(data.get("model") or "", ("checkpoints", "diffusion_models", "unet"))
            elif field == "Lora Stack":
                value = _lora_stack(data)
            elif field == "Sampler":
                value = _choice(data.get("sampler"), "sampler")
            elif field == "Scheduler":
                value = _scheduler(data)
            else:
                raise ValueError("unknown metadata selection")
            return value, None
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"advAnim Metadata Parse: cannot export {field}: {exc}") from exc
