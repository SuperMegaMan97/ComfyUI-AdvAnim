"""Per-node counter for ComfyUI workflow executions."""
from __future__ import annotations

import threading

# One state per workflow and full execution-node path, not per object instance.
# Store only the latest job token and value; no growing history of prompts.
_COUNTERS: dict[tuple[str, str], tuple[object, int, int]] = {}
_LOCK = threading.RLock()


def reset_counters() -> None:
    """Reset all node counters; next execution returns each node's Start Number."""
    with _LOCK:
        _COUNTERS.clear()


def _job_token(dynprompt):
    """Use the actual execution context, with a fallback for older ComfyUI."""
    try:
        from comfy_execution.utils import get_executing_context
        context = get_executing_context()
        if context is not None and getattr(context, "prompt_id", None):
            return ("prompt", str(context.prompt_id))
    except ImportError:
        pass
    if dynprompt is not None:
        return ("dynamic", dynprompt)
    raise RuntimeError("advAnim Counter: no ComfyUI execution context available.")


def _register_reset_route() -> None:
    try:
        from aiohttp import web
        from server import PromptServer
    except ImportError:
        return

    server = getattr(PromptServer, "instance", None)
    if server is None or getattr(server, "_advanim_counter_route_registered", False):
        return

    @server.routes.post("/advanim/counter/reset")
    async def reset_counter_route(request):
        # Check on the server too: a new job may have arrived since the
        # browser checked /queue.
        queue = getattr(server, "prompt_queue", None)
        if queue is not None and queue.get_tasks_remaining() != 0:
            return web.json_response({"reset": False})
        reset_counters()
        return web.json_response({"reset": True})

    server._advanim_counter_route_registered = True


class AdvAnimCounter:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "start_number": ("INT", {
                    "default": 0,
                    "min": -2147483648,
                    "max": 2147483647,
                    "step": 1,
                    "display_name": "Start Number",
                }),
            },
            # UNIQUE_ID is ComfyUI's execution path, including nested subgraphs.
            "hidden": {
                "unique_id": "UNIQUE_ID",
                "dynprompt": "DYNPROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("INT",)
    RETURN_NAMES = ("Counter #",)
    FUNCTION = "count"
    CATEGORY = "advAnim"
    DESCRIPTION = (
        "Returns a per-node counter value. Increments once for each workflow "
        "execution and resets to Start Number when the complete queue becomes idle."
    )

    @classmethod
    def IS_CHANGED(cls, start_number=0, unique_id=None, dynprompt=None, extra_pnginfo=None):
        # A counter must execute on every queued workflow run, even when inputs
        # are otherwise identical.
        return float("nan")

    def count(self, start_number=0, unique_id=None, dynprompt=None, extra_pnginfo=None):
        if unique_id is None or str(unique_id).strip() == "":
            raise RuntimeError(
                "advAnim Counter: ComfyUI did not provide UNIQUE_ID. "
                "Update ComfyUI and ensure the node is inside a valid workflow/subgraph."
            )

        node_id = str(unique_id)
        start = int(start_number)
        workflow = (extra_pnginfo or {}).get("workflow") or {}
        key = (str(workflow.get("id") or ""), node_id)
        token = _job_token(dynprompt)

        with _LOCK:
            previous = _COUNTERS.get(key)
            if previous is not None and previous[0] == token:
                # List mapping, repeated calls and subgraph expansions can
                # invoke this function several times for the same prompt.
                value = previous[2]
            else:
                value = start if previous is None or previous[1] != start else previous[2] + 1
                _COUNTERS[key] = (token, start, value)
                print(f"[advAnim Counter] node={node_id} value={value}", flush=True)

        return {"ui": {"counter": [value]}, "result": (value,)}


_register_reset_route()
