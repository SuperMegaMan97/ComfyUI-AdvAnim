import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "advAnim_Counter";
const DEFAULT_TITLE = "advAnim Counter";

let queueRemaining = null;
let isExecuting = false;
let resetTimer = null;
let resetInProgress = false;
const activeSequentialRuns = new Set();

function nodesOf(graph) {
    return graph?.nodes ?? graph?._nodes ?? [];
}

function findExecutionNode(graph, executionId) {
    if (!graph || executionId == null) return null;
    let currentGraph = graph;
    let found = null;

    // ComfyUI execution IDs are colon-separated paths through nested subgraphs.
    for (const part of String(executionId).split(":")) {
        const id = /^\d+$/.test(part) ? Number(part) : part;
        found = currentGraph.getNodeById?.(id) ??
            nodesOf(currentGraph).find((node) => String(node.id) === String(part));
        if (!found) return null;
        currentGraph = found.subgraph;
    }
    return found;
}

function walkGraph(graph, callback, seen = new Set()) {
    for (const node of nodesOf(graph)) {
        if (seen.has(node)) continue;
        seen.add(node);
        callback(node);
        if (node.subgraph) walkGraph(node.subgraph, callback, seen);
    }
}

function startValue(node) {
    const widget = node.widgets?.find((item) => item.name === "start_number");
    const value = Number(widget?.value ?? 0);
    return Number.isFinite(value) ? Math.trunc(value) : 0;
}

function updateDisplay(node, value) {
    const number = Math.trunc(Number(value));
    if (!Number.isFinite(number)) return;
    node._advAnimCounterValue = number;
    // The real title includes the counter so collapsed sizing is handled by
    // LiteGraph itself, even if the custom canvas hook is unavailable.
    node.title = `${node._advAnimCounterBaseTitle || DEFAULT_TITLE} #${number}`;
    node.setDirtyCanvas?.(true, true);
    app.canvas?.setDirty?.(true, true);
}

// Decorate the native title at its actual text position. This is confined
// to a Counter's synchronous draw call; it never changes the title, node
// geometry, or other nodes' text rendering.
const styledCanvases = new WeakSet();

function drawNumberBadge(ctx, nativeFill, title, x, y, maxWidth, node) {
    const suffix = title.match(/#-?\d+$/)?.[0];
    if (!suffix || !Number.isFinite(x) || !Number.isFinite(y)) return;

    const prefix = title.slice(0, -suffix.length);
    const total = ctx.measureText(title).width;
    const before = ctx.measureText(prefix).width;
    const metrics = ctx.measureText(suffix);
    const width = metrics.width;
    if (!(total > 0 && width > 0)) return;
    // If LiteGraph compressed the title, leave the native rendering alone.
    if (Number.isFinite(maxWidth) && maxWidth < total) return;

    const rtl = ctx.direction === "rtl";
    const align = ctx.textAlign;
    const left = align === "center" ? x - total / 2 :
        (align === "right" || (align === "end" && !rtl) ||
         (align === "start" && rtl)) ? x - total : x;
    const bx = left + before;
    const ascent = metrics.actualBoundingBoxAscent;
    const descent = metrics.actualBoundingBoxDescent;
    if (!Number.isFinite(ascent) || !Number.isFinite(descent)) return;
    const top = y - ascent - 3;
    const height = ascent + descent + 6;
    if (!(height > 0)) return;

    const collapsed = node.flags?.collapsed;
    const nodeWidth = collapsed
        ? (node._collapsed_width ?? node.collapsedWidth)
        : node.size?.[0];
    // Never paint beyond the native title bar in a very narrow node.
    if (Number.isFinite(nodeWidth) && bx + width + 2 > nodeWidth) return;

    ctx.save();
    try {
        ctx.shadowColor = "transparent";
        ctx.fillStyle = "#393939";
        // A separate Path2D leaves the renderer's own canvas path intact.
        const path = new Path2D();
        if (typeof path.roundRect === "function") {
            path.roundRect(bx - 2, top, width + 4, height, 4);
        } else {
            path.rect(bx - 2, top, width + 4, height);
        }
        ctx.fill(path);
        ctx.fillStyle = "#ffffff";
        ctx.textAlign = "left";
        nativeFill.call(ctx, suffix, bx, y);
    } finally {
        ctx.restore();
    }
}

function installCanvasBadge(canvas = app.canvas) {
    if (!canvas || styledCanvases.has(canvas)) return;
    const original = canvas.drawNode;
    if (typeof original !== "function") return;
    const wrapped = function (node, ctx, ...args) {
        if ((node?.type !== NODE_TYPE && node?.comfyClass !== NODE_TYPE) ||
            !ctx || typeof ctx.fillText !== "function") {
            return original.call(this, node, ctx, ...args);
        }

        const nativeFill = ctx.fillText;
        const ownDescriptor = Object.getOwnPropertyDescriptor(ctx, "fillText");
        let decorated = false;
        const decorate = function (text, x, y, maxWidth) {
            // The genuine title is always painted first. The styling is
            // optional, so an unsupported browser still shows the number.
            const result = nativeFill.apply(this, arguments);
            if (!decorated && text === node.title && typeof text === "string") {
                decorated = true;
                try {
                    drawNumberBadge(this, nativeFill, text, x, y, maxWidth, node);
                } catch {
                    // A cosmetic feature must never interrupt canvas drawing.
                }
            }
            return result;
        };

        try {
            ctx.fillText = decorate;
        } catch {
            return original.call(this, node, ctx, ...args);
        }
        try {
            return original.call(this, node, ctx, ...args);
        } finally {
            if (ctx.fillText === decorate) {
                if (ownDescriptor) Object.defineProperty(ctx, "fillText", ownDescriptor);
                else delete ctx.fillText;
            }
        }
    };
    try {
        canvas.drawNode = wrapped;
        if (canvas.drawNode === wrapped) styledCanvases.add(canvas);
    } catch {
        // Non-classic or otherwise unsupported renderer: keep the title.
    }
}

function installTitleBadge(node) {
    installCanvasBadge();
    if (node._advAnimCounterTitleHook) return;
    node._advAnimCounterTitleHook = true;
    node._advAnimCounterBaseTitle = DEFAULT_TITLE;
    updateDisplay(node, node._advAnimCounterValue ?? startValue(node));
}

function resetVisibleCounters() {
    walkGraph(app.rootGraph ?? app.graph, (node) => {
        if (node.type === NODE_TYPE || node.comfyClass === NODE_TYPE) {
            updateDisplay(node, startValue(node));
        }
    });
}

function notifySequential(active, key) {
    const id = String(key ?? "");
    if (!id) return;
    if (active) activeSequentialRuns.add(id);
    else activeSequentialRuns.delete(id);
    if (activeSequentialRuns.size) clearTimeout(resetTimer);
    else scheduleQueueReset();
}

async function confirmQueueIdle() {
    try {
        const response = await api.fetchApi("/queue");
        if (!response.ok) return false;
        const queue = await response.json();
        const running = Array.isArray(queue?.queue_running) ? queue.queue_running.length : 0;
        const pending = Array.isArray(queue?.queue_pending) ? queue.queue_pending.length : 0;
        queueRemaining = pending;
        isExecuting = running > 0;
        return running === 0 && pending === 0;
    } catch {
        return queueRemaining === 0 && !isExecuting;
    }
}

function scheduleQueueReset() {
    if (queueRemaining !== 0 || isExecuting || activeSequentialRuns.size || resetInProgress) return;
    clearTimeout(resetTimer);
    resetTimer = setTimeout(async () => {
        if (queueRemaining !== 0 || isExecuting || activeSequentialRuns.size || resetInProgress) return;
        if (!(await confirmQueueIdle())) return;
        resetInProgress = true;
        try {
            const response = await api.fetchApi("/advanim/counter/reset", { method: "POST" });
            if (response.ok && (await response.json()).reset && !isExecuting && !activeSequentialRuns.size) {
                resetVisibleCounters();
            }
        } catch (error) {
            console.warn("[advAnim Counter] Queue-idle reset failed:", error);
        } finally {
            resetInProgress = false;
        }
    }, 1800);
}

function installEvents() {
    if (api._advAnimCounterEventsInstalled) return;
    api._advAnimCounterEventsInstalled = true;

    window.addEventListener("advanim:sequential-state", (event) => {
        notifySequential(event.detail?.active, event.detail?.key);
    });

    api.addEventListener?.("execution_start", () => {
        isExecuting = true;
        clearTimeout(resetTimer);
    });

    api.addEventListener?.("executed", ({ detail }) => {
        if (!detail) return;
        // Use `node` (the execution ID), not `display_node` (the outer
        // subgraph display node). This is critical for Counter nodes inside
        // nested subgraphs.
        const executionId = detail.node ?? detail.display_node;
        const node = findExecutionNode(app.rootGraph ?? app.graph, executionId);
        if (!node || (node.type !== NODE_TYPE && node.comfyClass !== NODE_TYPE)) return;

        const raw = detail.output?.counter;
        const value = Array.isArray(raw) ? Number(raw[0]) : Number(raw);
        if (Number.isFinite(value)) updateDisplay(node, value);
    });

    api.addEventListener?.("status", ({ detail }) => {
        const info = detail?.exec_info;
        const remaining = info && Object.hasOwn(info, "queue_remaining")
            ? info.queue_remaining
            : detail && Object.hasOwn(detail, "queue_remaining")
                ? detail.queue_remaining : undefined;
        if (remaining !== undefined && remaining !== null && Number.isFinite(Number(remaining))) {
            queueRemaining = Number(remaining);
            if (queueRemaining > 0) clearTimeout(resetTimer);
            else scheduleQueueReset();
        }
    });

    for (const type of ["execution_success", "execution_error", "execution_interrupted"]) {
        api.addEventListener?.(type, () => {
            isExecuting = false;
            // Queue status can lag behind the completion event. Re-check the
            // authoritative queue endpoint before resetting any counter.
            setTimeout(async () => {
                await confirmQueueIdle();
                scheduleQueueReset();
            }, 250);
        });
    }
}

app.registerExtension({
    name: "advAnim.Counter",
    setup() {
        installEvents();
        installCanvasBadge();
    },
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;
        const proto = nodeType.prototype;

        const previousCreated = proto.onNodeCreated;
        proto.onNodeCreated = function (...args) {
            const result = previousCreated?.apply(this, args);
            this._advAnimCounterBaseTitle = DEFAULT_TITLE;
            this._advAnimCounterValue = startValue(this);
            installTitleBadge(this);
            return result;
        };

        const previousConfigure = proto.onConfigure;
        proto.onConfigure = function (...args) {
            const result = previousConfigure?.apply(this, args);
            this._advAnimCounterBaseTitle = DEFAULT_TITLE;
            updateDisplay(this, startValue(this));
            installTitleBadge(this);
            return result;
        };
    },
});
