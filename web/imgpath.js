import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const DEFAULT_PATH = "./outputs";
const PICKER_TILE_SIZE = 168;
const PICKER_THUMB_SIZE = 384;
const NODE_THUMB_SIZE = 768;
// Sort thumbnails by filename, not thumbnail completion order or locale.
const imageNameCollator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
function compareImageNames(a, b) {
    return imageNameCollator.compare(a.name, b.name) ||
        (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
}

const isSequential = (value) => value === true || value === "true" || value === 1 || value === "1";

function jsonPost(body, signal) {
    return {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body), ...(signal ? { signal } : {}),
    };
}

function imageFilePath(value, animation) {
    if (animation) return /\.(?:webp|avif|webm|mp4|mkv|mov)$/i.test(String(value ?? ""));
    return /\.(?:png|webp|avif|jxl)$/i.test(String(value ?? ""));
}

function fileName(path) {
    return String(path ?? "").split(/[\\/]/).pop() ?? "";
}

function parentPath(path) {
    const value = String(path ?? "");
    const i = Math.max(value.lastIndexOf("/"), value.lastIndexOf("\\"));
    if (i < 0) return ".";
    if (i === 0 || (i === 2 && value[1] === ":")) return value.slice(0, i + 1);
    return value.slice(0, i);
}

// Preview-only request. Abort stale requests and release every object URL;
// paths stay on ComfyUI's own server rather than being exposed through a GET.
function thumbnailController(image, size, animation = false, onDimensions = null) {
    let current = "", generation = 0, controller = null, url = null;
    function clear() {
        ++generation;
        controller?.abort();
        controller = null;
        if (url) URL.revokeObjectURL(url);
        url = null;
        image.removeAttribute("src");
        image.style.visibility = "hidden";
        image.title = "";
        onDimensions?.("");
        current = "";
    }
    async function show(path, title = fileName(path), force = false) {
        if (!force && path === current) return;
        clear();
        if (!imageFilePath(path, animation)) return;
        current = path;
        image.title = title;
        const token = generation;
        const aborter = typeof AbortController === "function" ? new AbortController() : null;
        controller = aborter;
        try {
            const response = await api.fetchApi("/advanim/image_path/thumbnail",
                jsonPost({ path, size, animation }, aborter?.signal));
            if (!response.ok) throw new Error("Preview unavailable");
            const blob = await response.blob();
            if (token !== generation) return;
            url = URL.createObjectURL(blob);
            image.src = url;
            image.style.visibility = "visible";
            const width = Number(response.headers.get("X-AdvAnim-Width"));
            const height = Number(response.headers.get("X-AdvAnim-Height"));
            onDimensions?.(Number.isInteger(width) && width > 0 && Number.isInteger(height) && height > 0
                ? `${width} × ${height}` : "");
        } catch {
            if (token === generation) {
                image.title = title + " (preview unavailable)";
                current = ""; // Allow a subsequent selection to retry.
            }
        } finally {
            if (token === generation) controller = null;
        }
    }
    image.draggable = false;
    image.alt = "";
    image.style.visibility = "hidden";
    return { show, clear };
}

function editPath(current, onSave, single = false, animation = false) {
    // Browse the ComfyUI server's filesystem, rather than attempting to open
    // a client OS picker (which cannot return server-side absolute paths).
    const dialog = document.createElement("dialog");
    dialog.className = "advanim-folder-dialog";
    Object.assign(dialog.style, {
        color: "var(--input-text, #ddd)", background: "var(--comfy-menu-bg, #222)",
        border: "1px solid var(--border-color, #666)", borderRadius: "8px",
        padding: "20px", width: single ? "min(820px, 90vw)" : "min(620px, 90vw)", maxWidth: "90vw",
        boxSizing: "border-box", boxShadow: "0 12px 36px #0008",
    });
    const heading = document.createElement("h3");
    heading.textContent = animation ? "Select Animation" : single ? "Select Image" : "Select Image Folder";
    Object.assign(heading.style, { margin: "0 0 16px", fontSize: "18px", fontWeight: "600" });
    const bar = document.createElement("div");
    Object.assign(bar.style, { display: "flex", alignItems: "center", gap: "6px" });
    const up = document.createElement("button");
    up.type = "button";
    up.className = "advanim-folder-button advanim-folder-up";
    up.textContent = "↑";
    up.title = "Parent folder";
    up.setAttribute("aria-label", "Go to parent folder");
    up.disabled = true;
    const input = document.createElement("input");
    input.type = "text";
    input.value = current || DEFAULT_PATH;
    input.spellcheck = false;
    input.autocomplete = "off";
    input.setAttribute("aria-label", single ? "Image or folder path" : "Folder path");
    input.title = single ? "Enter an image or folder path and press Enter" : "Enter a folder path and press Enter";
    Object.assign(input.style, {
        display: "block", flex: "1", minWidth: "0", boxSizing: "border-box",
        padding: "8px", background: "var(--comfy-input-bg, #333)",
        color: "var(--input-text, #ddd)", border: "1px solid var(--border-color, #666)",
        borderRadius: "4px",
    });
    bar.append(up, input);
    const list = document.createElement("div");
    list.setAttribute("aria-label", single ? "Folders and images" : "Subfolders");
    Object.assign(list.style, {
        display: single ? "grid" : "flex", flexDirection: "column",
        gridTemplateColumns: single ? `repeat(auto-fill, minmax(min(100%, ${PICKER_TILE_SIZE + 12}px), 1fr))` : "",
        gridAutoFlow: single ? "row" : "", direction: single ? "ltr" : "",
        alignContent: single ? "start" : "", gap: single ? "6px" : "3px",
        height: single ? "min(560px, 65vh)" : "min(320px, 45vh)",
        overflowY: "auto", margin: "12px 0 8px",
        background: "var(--comfy-input-bg, #222)", border: "1px solid var(--border-color, #555)",
        borderRadius: "5px", padding: "6px", boxSizing: "border-box",
    });
    const status = document.createElement("div");
    status.setAttribute("role", "status");
    Object.assign(status.style, { fontSize: "12px", margin: "5px 0 14px", minHeight: "18px" });
    const controls = document.createElement("div");
    Object.assign(controls.style, { display: "flex", justifyContent: "flex-end", gap: "8px" });
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "advanim-folder-button";
    cancel.textContent = "Cancel";
    cancel.addEventListener("click", () => dialog.close());
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "advanim-folder-button advanim-folder-accept";
    accept.textContent = "Select Folder";
    controls.append(cancel);
    if (!single) controls.append(accept);
    // Scope these styles to this dialog, including focus and disabled states.
    const styles = document.createElement("style");
    styles.textContent = `
        .advanim-folder-dialog::backdrop { background: #0007; }
        .advanim-folder-dialog .advanim-folder-button {
            appearance: none;
            box-sizing: border-box;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            min-height: 36px;
            padding: 7px 15px;
            border: 1px solid var(--border-color, #727272);
            border-radius: 6px;
            color: var(--input-text, #ddd);
            background: var(--comfy-input-bg, #303030);
            background-image: linear-gradient(#ffffff12, #00000012);
            box-shadow: inset 0 1px 0 #ffffff20, 0 2px 3px #0003;
            font: inherit;
            font-weight: 500;
            white-space: nowrap;
            cursor: pointer;
            transition: color 120ms ease, border-color 120ms ease,
                        background-color 120ms ease, box-shadow 120ms ease;
        }
        .advanim-folder-dialog .advanim-folder-up {
            flex: 0 0 36px;
            width: 36px;
            padding: 0;
            font-size: 20px;
            line-height: 1;
        }
        .advanim-folder-dialog .advanim-folder-accept {
            font-weight: 600;
        }
        .advanim-folder-dialog .advanim-folder-button:hover:not(:disabled) {
            color: #4098e8;
            border-color: #4098e8;
            background-image: linear-gradient(#4098e81c, #4098e80b);
            box-shadow: inset 0 1px 0 #ffffff25, 0 2px 5px #0004;
        }
        .advanim-folder-dialog .advanim-folder-button:active:not(:disabled) {
            box-shadow: inset 0 2px 4px #0005;
            transform: translateY(1px);
        }
        .advanim-folder-dialog .advanim-folder-button:disabled {
            opacity: .4;
            cursor: default;
            box-shadow: none;
        }
        .advanim-folder-dialog .advanim-folder-entry {
            background: transparent;
            color: inherit;
        }
        .advanim-folder-dialog .advanim-folder-entry:hover {
            color: #4098e8;
            background: #4098e81c;
        }
        .advanim-folder-dialog .advanim-image-tile:hover {
            border-color: #4098e8 !important;
        }
        .advanim-folder-dialog button:focus-visible,
        .advanim-folder-dialog input:focus-visible {
            outline: 2px solid #4098e8;
            outline-offset: 2px;
        }
        @media (prefers-reduced-motion: reduce) {
            .advanim-folder-dialog .advanim-folder-button { transition: none; }
        }
    `;
    dialog.append(heading, bar, list, status, controls, styles);

    let selected = null;
    let requestId = 0;
    let manual = false;
    let closed = false;
    let browseRequest = null;
    const pickerPreviews = new Map();
    const observer = typeof IntersectionObserver === "function"
        ? new IntersectionObserver((entries) => {
            for (const item of entries) {
                const tile = pickerPreviews.get(item.target);
                if (item.isIntersecting) tile?.load();
                // Keep only the visible area (plus the scroll buffer) in RAM.
                else tile?.preview.clear();
            }
        }, { root: list, rootMargin: "160px" }) : null;
    function clearPickerPreviews() {
        observer?.disconnect();
        for (const item of pickerPreviews.values()) item.preview.clear();
        pickerPreviews.clear();
    }

    function message(text) {
        status.textContent = text;
    }

    async function navigate(path, chooseImage = false) {
        const value = String(path || "").trim();
        if (!value) return false;
        const id = ++requestId;
        browseRequest?.abort();
        const request = typeof AbortController === "function" ? new AbortController() : null;
        browseRequest = request;
        const keepGrid = single && chooseImage;
        if (!keepGrid) {
            selected = null;
            manual = false;
            up.disabled = true;
            accept.disabled = true;
            input.value = value;
            clearPickerPreviews();
            list.replaceChildren();
        }
        message(keepGrid ? "Loading image…" :
            (single ? "Loading images and folders…" : "Loading folders…"));
        try {
            const response = await api.fetchApi("/advanim/image_path/browse",
                jsonPost({ path: value, include_images: single, animation }, request?.signal));
            let data;
            try {
                data = await response.json();
            } catch {
                // Older/back-end-disabled installs can still accept a typed path.
                throw new Error("Directory browser is unavailable.");
            }
            if (closed || id !== requestId) return false;
            if (!response.ok) {
                if (!data?.error || response.status === 405 || response.status === 501) {
                    throw new Error("Directory browser is unavailable.");
                }
                message(data.error);
                return false;
            }
            if (!Array.isArray(data.directories) || typeof data.path !== "string") {
                throw new Error("Invalid directory browser response.");
            }
            if (single && data.kind === "file") {
                // Selection is the action: validate the still on the server,
                // then write its path and close, with no second click.
                onSave(data.path);
                dialog.close();
                return true;
            }
            if (!single && data.kind === "file" && data.parent) return navigate(data.parent);
            if (keepGrid) return navigate(data.path);
            selected = data;
            input.value = data.path;
            up.disabled = !data.parent;
            accept.disabled = data.kind !== "directory";
            accept.textContent = "Select Folder";
            const addEntry = (item, isFolder) => {
                const entry = document.createElement("button");
                entry.type = "button";
                entry.className = "advanim-folder-entry" + (isFolder ? "" : " advanim-image-tile");
                entry.title = isFolder ? item.path : item.name;
                Object.assign(entry.style, {
                    cursor: "pointer", borderRadius: "4px",
                    overflowWrap: "anywhere", whiteSpace: "pre-wrap",
                });
                if (isFolder) {
                    entry.textContent = "▸  " + item.name;
                    Object.assign(entry.style, {
                        textAlign: "left", padding: "6px 9px", border: "0",
                        ...(single ? { gridColumn: "1 / -1" } : {}),
                    });
                } else {
                    const thumb = document.createElement("img");
                    entry.setAttribute("aria-label", item.name);
                    Object.assign(entry.style, {
                        display: "flex", alignItems: "center", justifyContent: "center",
                        padding: "4px", border: "1px solid transparent",
                        minWidth: "0", height: `${PICKER_TILE_SIZE + 10}px`, boxSizing: "border-box",
                    });
                    Object.assign(thumb.style, {
                        width: `${PICKER_TILE_SIZE}px`, height: `${PICKER_TILE_SIZE}px`, objectFit: "contain",
                        maxWidth: "100%", flexShrink: "0",
                        borderRadius: "4px", background: "#5554",
                    });
                    const preview = thumbnailController(thumb, PICKER_THUMB_SIZE, animation);
                    entry.appendChild(thumb);
                    const load = () => { void preview.show(item.path, item.name); };
                    pickerPreviews.set(entry, { preview, load });
                    if (observer) observer.observe(entry);
                    else load();
                }
                entry.addEventListener("click", () => navigate(item.path, !isFolder));
                list.appendChild(entry);
            };
            for (const dir of data.directories) addEntry(dir, true);
            if (single) for (const image of [...(data.images ?? [])].sort(compareImageNames)) addEntry(image, false);
            message(animation ? (data.images?.length ? "Choose an animation or open a subfolder." :
                "No supported animations in this folder.") : single ? (data.images?.length ? "Choose an image or open a subfolder." :
                "No supported still images in this folder.")
                : (Number.isInteger(data.candidate_count)
                    ? data.candidate_count + " supported image file(s) in this folder." +
                        (data.candidate_count === 0 && data.directories.length ? " Select a subfolder if needed." : "")
                    : (data.directories.length ? "Select a subfolder, or use this folder." :
                        "No subfolders. You can select this folder.")));
            return true;
        } catch (error) {
            if (closed || id !== requestId) return false;
            manual = true;
            if (single && chooseImage && imageFilePath(value, animation)) {
                // The manual-path fallback remains available on Enter if
                // the browser endpoint is unavailable. Execution still
                // validates the selected file.
                onSave(value);
                dialog.close();
                return true;
            }
            accept.disabled = false;
            accept.textContent = "Use Path";
            message(single ? "Image browsing unavailable. Enter the full image path and press Enter." : "Folder browsing unavailable. You can enter the server path manually.");
            return true;
        } finally {
            if (browseRequest === request) browseRequest = null;
        }
    }

    up.addEventListener("click", () => { if (selected?.parent) navigate(selected.parent); });
    input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            navigate(input.value, single && imageFilePath(input.value.trim(), animation));
        }
    });
    input.addEventListener("input", () => {
        accept.disabled = false;
    });
    let counting = false;
    accept.addEventListener("click", async () => {
        if (single || counting) return;
        if (!input.value.trim()) return;
        counting = true;
        if (!manual && (!selected || selected.path !== input.value.trim())) {
            const ok = await navigate(input.value);
            if (!ok || closed || !dialog.open) {
                counting = false;
                return;
            }
        }
        let path;
        if (manual) {
            path = input.value.trim();
        } else if (selected) {
            if (selected.kind !== "directory") {
                counting = false;
                return;
            }
            // Persist the actual folder confirmed by the server. The initial
            // untouched default remains "./outputs", but an explicit selection
            // must never silently resolve to a different configured output.
            path = selected.path;
        } else {
            counting = false;
            return;
        }

        // Ask the same still-image inspector used by Sequential Run, not
        // the browser's extension-only candidate count. Do not freeze the
        // actual queue snapshot here: Run still checks the folder afresh.
        accept.disabled = input.disabled = up.disabled = true;
        list.inert = true;
        message("Checking viable images…");
        const request = typeof AbortController === "function" ? new AbortController() : null;
        browseRequest = request;
        let countMessage;
        try {
            const response = await api.fetchApi("/advanim/image_path/snapshot",
                jsonPost({ path, allow_empty: true }, request?.signal));
            const data = await response.json();
            if (!response.ok || !Array.isArray(data.files)) {
                throw new Error(data?.error || "Unable to count viable images.");
            }
            const count = data.files.length;
            countMessage = count + " viable image" + (count === 1 ? "" : "s") + " loaded.";
        } catch (error) {
            if (closed || !dialog.open) return;
            if (!manual) {
                message(error.message || "Unable to count viable images.");
                counting = false;
                accept.disabled = input.disabled = false;
                up.disabled = !selected?.parent;
                list.inert = false;
                return;
            }
            // Keep the existing manual-path fallback on older backends.
            countMessage = "Image path loaded. Viable image count unavailable.";
        } finally {
            if (browseRequest === request) browseRequest = null;
        }
        if (closed || !dialog.open) return;
        onSave(path);

        // Replace the picker with its confirmation window, reusing exactly
        // the same button class, hover/press/focus effects and backdrop.
        clearPickerPreviews();
        dialog.style.width = "min(420px, 90vw)";
        heading.textContent = countMessage;
        heading.style.textAlign = "center";
        heading.setAttribute("role", "status");
        const ok = document.createElement("button");
        ok.type = "button";
        ok.className = "advanim-folder-button advanim-folder-accept";
        ok.textContent = "OK";
        ok.addEventListener("click", () => dialog.close());
        controls.replaceChildren(ok);
        controls.style.justifyContent = "center";
        dialog.replaceChildren(heading, controls, styles);
        ok.focus();
    });
    dialog.addEventListener("close", () => {
        closed = true;
        ++requestId;
        browseRequest?.abort();
        browseRequest = null;
        clearPickerPreviews();
        dialog.remove();
    }, { once: true });
    document.body.appendChild(dialog);
    dialog.showModal();
    navigate(input.value);
}

// ComfyUI's canvas reserves space around DOM widgets; 25px was not enough
// to display the actual control on every frontend. Allocate the full row,
// then give the child its own fixed height rather than 100% of a tiny parent.
const ROW_HEIGHT = 48;
const CONTROL_HEIGHT = "28px";
const PROMPT_GRAY = "#a0a0a0";
const IMAGE_BLUE = "#64a6ff";
const MASK_GREEN = "#81c784";
const MASK_SLOT = 1;
const PROMPT_SLOT = 2;
const PROMPT_NAME = "Metadata";
const FILENAME_NAME = "Filename(s)";

// Keep whole trailing directories where possible. Budget 20 path characters,
// plus the ellipsis marker, to match the requested abbreviated path example.
function shortPath(value) {
    const path = Array.from(value);
    const limit = 20;
    if (path.length <= limit) return value;
    const suffix = path.slice(-limit);
    const separator = suffix.findIndex((ch) => ch === "/" || ch === "\\");
    // If the last component alone exceeds the budget, keep its visible end.
    // Ignore a trailing separator when searching for a useful component.
    if (separator >= 0 && separator < suffix.length - 1) {
        return "..." + suffix.slice(separator).join("");
    }
    return "..." + suffix.join("");
}

function rowWidget(node, inputName, type, control, options, caption = null) {
    const rowHeight = ROW_HEIGHT + (caption ? 20 : 0);
    const root = document.createElement("div");
    Object.assign(root.style, {
        width: "100%", minWidth: "0", minHeight: "30px",
        boxSizing: "border-box", display: "flex", alignItems: "center",
        justifyContent: "center", overflow: "visible",
        flexDirection: caption ? "column" : "row", gap: caption ? "4px" : "0",
    });
    root.style.setProperty("--comfy-widget-min-height", rowHeight + "px");
    Object.assign(control.style, {
        width: "100%", height: CONTROL_HEIGHT, minHeight: CONTROL_HEIGHT,
        minWidth: "0", boxSizing: "border-box", flexShrink: "0",
    });
    root.appendChild(control);
    if (caption) root.appendChild(caption);
    const widget = node.addDOMWidget(inputName, type, root, {
        ...options, getMinHeight: () => rowHeight,
        getHeight: () => rowHeight, getMaxHeight: () => rowHeight + 4,
        hideOnZoom: false,
    });
    widget.serialize = true;
    return widget;
}

function markChanged(node) {
    node.setDirtyCanvas?.(true, true);
    node.graph?.change?.();
}

function inputPreview(node, animation) {
    const previewBox = document.createElement("div");
    Object.assign(previewBox.style, {
        display: "flex", flexDirection: "column", width: "100%", height: "100%",
        minWidth: "0", minHeight: "0", maxWidth: "100%", maxHeight: "100%",
        overflow: "hidden", contain: "size layout paint", boxSizing: "border-box",
    });
    const mediaBox = document.createElement("div");
    Object.assign(mediaBox.style, {
        position: "relative", flex: "1 1 0", minWidth: "0", minHeight: "0",
        overflow: "hidden", borderRadius: "5px", background: "#7774",
    });
    const previewImage = document.createElement("img");
    Object.assign(previewImage.style, {
        position: "absolute", inset: "0", width: "100%", height: "100%",
        minWidth: "0", minHeight: "0", maxWidth: "100%", maxHeight: "100%",
        objectFit: "contain",
    });
    const dimensions = document.createElement("div");
    Object.assign(dimensions.style, {
        flexShrink: "0", textAlign: "center", fontSize: "11px", lineHeight: "16px",
        color: "var(--input-text, #ccc)", whiteSpace: "nowrap", display: "none",
    });
    mediaBox.appendChild(previewImage);
    previewBox.append(mediaBox, dimensions);
    const preview = thumbnailController(previewImage, NODE_THUMB_SIZE, animation, (text) => {
        dimensions.textContent = text;
        dimensions.style.display = text ? "block" : "none";
    });
    node._advAnimShowInputPreview = (path, name, force = false) => {
        if (path) void preview.show(path, name || fileName(path), force);
        else preview.clear();
    };
    node._advAnimClearInputPreview = () => preview.clear();
    return { preview, previewBox };
}

function attachPreview(node, previewBox) {
    // This is a display-only widget, not an extra API input.
    // A percentage height consumes the room remaining below
    // fixed controls, without locking in the decoded image size.
    const imageWidget = node.addDOMWidget("advAnim Input Preview", "div", previewBox, {
        serialize: false, hideOnZoom: false,
        getMinHeight: () => 60,
        getHeight: () => "100%",
    });
    if (imageWidget) imageWidget.serialize = false;
}

function sequentialMode(node) {
    const widget = node.widgets?.find((item) => item.name === "list_mode");
    return isSequential(widget?.value);
}

function syncOutputs(node) {
    if (!node.outputs?.[0]) return;
    const animation = node.type === "advAnim_LoadAnimation" || node.comfyClass === "advAnim_LoadAnimation";
    if (animation) {
        const names = { start_frame: "Start Frame", end_frame: "End Frame", frameskip: "Frameskip" };
        for (const widget of node.widgets ?? []) {
            if (names[widget.name]) widget.label = names[widget.name];
        }
    }
    const sequential = !animation && sequentialMode(node);
    const circle = globalThis.LiteGraph?.CIRCLE_SHAPE ?? 3;
    const definitions = animation ? [
        ["Images", "IMAGE", IMAGE_BLUE],
        ["Masks", "MASK", MASK_GREEN],
        ["Audio", "AUDIO", "#b28ada"],
        ["Metadata", "METADATA", PROMPT_GRAY],
        ["Filename", "STRING", PROMPT_GRAY],
        ["Image Count", "INT", "#7cb9a1"],
    ] : [
        [sequential ? "Image(s)" : "Image", "IMAGE", IMAGE_BLUE],
        [sequential ? "Mask(s)" : "Mask", "MASK", MASK_GREEN],
        ["Metadata", "METADATA", PROMPT_GRAY],
        [sequential ? FILENAME_NAME : "Filename", "STRING", PROMPT_GRAY],
    ];
    for (const [i, [name, type, color]] of definitions.entries()) {
        if (!node.outputs[i] && typeof node.addOutput === "function") {
            node.addOutput(name, type, { shape: circle });
        }
        const output = node.outputs[i];
        if (!output) continue;
        // The former prompt output is now METADATA, not a string. Old
        // prompt-only links must be rewired through Metadata Parse.
        if (type === "METADATA" && output.type === "STRING") {
            node.disconnectOutput?.(i);
            output.type = type;
        }
        if (output.type !== type) continue;
        output.name = name;
        output.label = name;
        output.shape = circle;
        output.color_on = color;
        output.color_off = color;
    }
    node._advAnimRefreshPath?.();
    node.setDirtyCanvas?.(true, true);
}

function ensureNodeSize(node) {
    // Saved workflows can still contain the old, undersized node rectangle.
    // Grow only if required; never shrink a user's resized node.
    const minimum = node.computeSize?.();
    const current = node.size;
    if (!minimum || !current || typeof node.setSize !== "function") return;
    const width = Math.max(current[0], minimum[0]);
    const height = Math.max(current[1], minimum[1]);
    if (Number.isFinite(width) && Number.isFinite(height) &&
        (width !== current[0] || height !== current[1])) {
        node.setSize([width, height]);
    }
}

function scheduleSync(node) {
    // During construction/deserialization, widgets may be restored before the
    // outputs and links. Wait until the graph finishes configuring this node.
    if (node._advAnimImgPathSyncPending) return;
    node._advAnimImgPathSyncPending = true;
    queueMicrotask(() => {
        node._advAnimImgPathSyncPending = false;
        syncOutputs(node);
        ensureNodeSize(node);
    });
}

// Insert the new mask slot into older saved workflows BEFORE links are
// restored. Preserve a connected old prompt as slot 2 instead of letting it
// accidentally connect to the new MASK slot. Handles both workflow link formats.
function migrateMaskSlot(graphData) {
    if (!graphData || typeof graphData !== "object") return;
    const oldPromptNodes = new Set();
    for (const node of graphData.nodes ?? []) {
        if (node.type !== "advAnim_LoadImagePath" || !Array.isArray(node.outputs)) continue;
        const outputs = node.outputs;
        if (outputs[1]?.type === "MASK") continue;
        if (outputs.length === 1 || (outputs.length === 2 && outputs[1]?.type === "STRING")) {
            if (outputs[1]?.type === "STRING") {
                oldPromptNodes.add(String(node.id));
                outputs[1].name = PROMPT_NAME;
                outputs[1].label = PROMPT_NAME;
                if ("slot_index" in outputs[1]) outputs[1].slot_index = PROMPT_SLOT;
            }
            outputs.splice(MASK_SLOT, 0, {
                name: "Mask(s)", type: "MASK", links: null,
                shape: 3, slot_index: MASK_SLOT,
            });
        }
    }
    const movePromptLink = (link) => {
        if (Array.isArray(link)) {
            if (oldPromptNodes.has(String(link[1])) && link[2] === 1) link[2] = PROMPT_SLOT;
        } else if (link && oldPromptNodes.has(String(link.origin_id)) && link.origin_slot === 1) {
            link.origin_slot = PROMPT_SLOT;
        }
    };
    for (const link of graphData.links ?? []) movePromptLink(link);
    for (const link of graphData.floatingLinks ?? []) movePromptLink(link);
    for (const subgraph of graphData.definitions?.subgraphs ?? []) migrateMaskSlot(subgraph);
}

// One explicit Run starts a sequence. Use the native prompt queue, not a
// recursive call from a Python executor node. The compiled prompt is frozen
// so edits to the canvas cannot change subsequent jobs.
const outputClasses = new Set();
const activeSequences = new Map();
const snooze = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function notifyCounterSequence(active, key) {
    // Let advAnim Counter defer its queue-idle reset across the small gaps
    // between sequential image jobs, when ComfyUI's pending queue is empty.
    window.dispatchEvent(new CustomEvent("advanim:sequential-state", {
        detail: { active: !!active, key: String(key) },
    }));
}

function sequenceNodes(output, options) {
    if (!output || typeof output !== "object") return [];
    const keys = Object.keys(output);
    const scoped = Array.isArray(options) ? options : options?.partialExecutionTargets;
    const roots = Array.isArray(scoped) && scoped.length
        ? scoped.map(String)
        : keys.filter((key) => outputClasses.has(output[key]?.class_type));
    const reachable = new Set();
    const parents = (node) => Object.values(node?.inputs ?? {})
        .filter((v) => Array.isArray(v) && v.length === 2 &&
            typeof v[1] === "number" && Object.hasOwn(output, String(v[0])))
        .map((v) => String(v[0]));
    const stack = roots.length ? [...roots] : keys.flatMap((key) => parents(output[key]));
    while (stack.length) {
        const id = stack.pop();
        if (reachable.has(id) || !Object.hasOwn(output, id)) continue;
        reachable.add(id);
        stack.push(...parents(output[id]));
    }
    return keys.filter((id) => reachable.has(id) &&
        output[id]?.class_type === "advAnim_LoadImagePath" &&
        isSequential(output[id]?.inputs?.list_mode));
}

function findExecutionNode(root, id) {
    let graph = root;
    let node;
    // ComfyUI uses colon-separated execution IDs for nested subgraphs.
    for (const part of String(id).split(":")) {
        node = graph?.getNodeById?.(part) ??
            (/^\d+$/.test(part) ? graph?.getNodeById?.(Number(part)) : null);
        if (!node) return null;
        graph = node.subgraph;
    }
    return node ?? null;
}

// Follow-up jobs use the proven direct queue path. Some frontend versions
// ignore their "executed" events because only the initial Run is registered to
// the workflow. Mirror only UI data for this exact job and originating canvas;
// never submit another workflow or change its widgets to refresh a preview.
function refreshSequenceOutput(root, id, output) {
    if (!output || typeof output !== "object" ||
        (app.rootGraph ?? app.graph) !== root) return;
    const node = findExecutionNode(root, id);
    if (!node) return;
    try {
        const previous = app.nodeOutputs?.[id];
        if (previous && JSON.stringify(previous) === JSON.stringify(output)) return;
        if (app.nodeOutputs) app.nodeOutputs[id] = output;
        node.onExecuted?.(output);
        node.setDirtyCanvas?.(true, true);
        app.canvas?.setDirty?.(true, true);
    } catch (error) {
        // A third-party preview callback must never stop image processing.
        console.warn("[advAnim Load Image(s)] Could not refresh node output:", error);
    }
}

// Best-effort outline for the classic canvas renderer. This does not alter
// ComfyUI's native execution store, node colors, graph data or queue state.
// Restore the exact original drawing hooks when a node/job finishes.
function clearSequenceOutline(job) {
    if (!job?.outline) return;
    for (const { node, previous, draw, owned } of job.outline) {
        if (node.onDrawForeground === draw) {
            if (owned) node.onDrawForeground = previous;
            else delete node.onDrawForeground;
        }
        node.setDirtyCanvas?.(true, true);
    }
    job.outline = null;
    job.outlineId = null;
    app.canvas?.setDirty?.(true, true);
}

function showSequenceOutline(job, id) {
    if (id == null) { clearSequenceOutline(job); return; }
    const key = String(id);
    if (job.outlineId === key) return;
    clearSequenceOutline(job);
    if ((app.rootGraph ?? app.graph) !== job.root) return;
    const parts = key.split(":");
    // If the active node is in a subgraph, its visible containing node can
    // also be outlined when viewing the parent graph.
    const nodes = parts.map((_, i) => findExecutionNode(job.root, parts.slice(0, i + 1).join(":"))).filter(Boolean);
    job.outline = [];
    job.outlineId = key;
    for (const node of nodes) {
        const previous = node.onDrawForeground;
        const owned = Object.hasOwn(node, "onDrawForeground");
        const draw = function (ctx, ...args) {
            const result = previous?.call(this, ctx, ...args);
            if ((app.rootGraph ?? app.graph) !== job.root || job.outlineId !== key ||
                !ctx?.strokeRect || !this.size || (app.runningNodeId != null && String(app.runningNodeId) === String(this.id))) return result;
            const title = globalThis.LiteGraph?.NODE_TITLE_HEIGHT ?? 30;
            const collapsed = !!this.flags?.collapsed;
            const width = collapsed ? (this._collapsed_width || this.size[0]) : this.size[0];
            const height = collapsed ? 0 : this.size[1];
            ctx.save();
            try {
                ctx.strokeStyle = "#39e75f";
                ctx.lineWidth = 2.5;
                ctx.strokeRect(-2, -title - 2, width + 4, height + title + 4);
            } finally { ctx.restore(); }
            return result;
        };
        node.onDrawForeground = draw;
        job.outline.push({ node, previous, draw, owned });
        node.setDirtyCanvas?.(true, true);
    }
    app.canvas?.setDirty?.(true, true);
}

function refreshSequenceHistory(root, entry) {
    for (const [id, output] of Object.entries(entry?.outputs ?? {})) {
        refreshSequenceOutput(root, id, output);
    }
}

async function queueJson(path, options) {
    // Bound status reads so a failed/stalled connection cannot leave a
    // sequence permanently locked. Snapshot inspection may take much longer.
    const polling = path === "/queue" || path.startsWith("/history/");
    const signal = polling && typeof AbortSignal !== "undefined" &&
        typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(20000) : undefined;
    const response = await api.fetchApi(path, signal ? { ...options, signal } : options);
    let body;
    try { body = await response.json(); }
    catch { throw new Error("ComfyUI returned an invalid response for " + path); }
    if (!response.ok) throw new Error(body?.error?.message ?? body?.error ?? "Request failed: " + path);
    return body;
}

function queueHasId(entries, id) {
    return Array.isArray(entries) && entries.some((item) =>
        String(Array.isArray(item) ? item[1] : item?.prompt_id) === String(id));
}

async function waitForSequenceJob(promptId, onRunning) {
    let missing = 0;
    let started = false;
    for (;;) {
        const history = await queueJson("/history/" + encodeURIComponent(promptId));
        const entry = history?.[promptId];
        if (entry?.status) {
            if (!started) { started = true; onRunning(); }
            const status = entry.status;
            const messages = Array.isArray(status.messages) ? status.messages : [];
            const failure = messages.find((v) => v?.[0] === "execution_error" ||
                v?.[0] === "execution_interrupted");
            if (failure || status.status_str === "error" || status.completed === false) {
                throw new Error(failure?.[1]?.exception_message ??
                    "Workflow failed or was interrupted. Remaining images were not queued.");
            }
            if (status.completed === true && (status.status_str === "success" ||
                messages.some((v) => v?.[0] === "execution_success"))) return entry;
            throw new Error("Couldn't confirm workflow success. Remaining images were not queued.");
        }
        const queue = await queueJson("/queue");
        if (queueHasId(queue?.queue_running, promptId)) {
            if (!started) { started = true; onRunning(); }
            missing = 0;
        } else if (queueHasId(queue?.queue_pending, promptId)) {
            missing = 0;
        } else if (++missing >= 3) {
            // Check multiple times to avoid the gap between completion and
            // history finalization. A deleted pending job should stop the run.
            throw new Error("The workflow was removed from the queue. Sequence stopped.");
        }
        await snooze(1000);
    }
}

function sequenceError(error) {
    const detail = error?.message ?? String(error);
    console.warn("[advAnim Load Image(s)] " + detail);
    const toast = app.extensionManager?.toast;
    toast?.add?.({ severity: "warn", summary: "advAnim Sequential stopped", detail, life: 8000 });
}

function installSequenceQueue() {
    if (typeof api.queuePrompt !== "function" || api._advAnimSequentialInstalled) return;
    api._advAnimSequentialInstalled = true;
    const nativeQueue = api.queuePrompt;
    const followups = new Map();
    // Some older API clients emit only a node ID for "executing"; bind those
    // events to the last explicitly identified execution_start. Never infer a
    // job from the selected tab or highlight another workflow's progress.
    let executingPrompt = null;
    function handleOutline(job, id) {
        try { showSequenceOutline(job, id); }
        catch (error) { console.warn("[advAnim Load Image(s)] Outline unavailable:", error); }
    }
    api.addEventListener?.("execution_start", ({ detail }) => {
        if (executingPrompt != null) handleOutline(followups.get(executingPrompt) ?? {}, null);
        executingPrompt = detail?.prompt_id == null ? null : String(detail.prompt_id);
    });
    api.addEventListener?.("executing", ({ detail }) => {
        const promptId = detail?.prompt_id == null ? executingPrompt : String(detail.prompt_id);
        const job = followups.get(promptId);
        if (!job) return;
        const id = detail && typeof detail === "object" ? detail.display_node ?? detail.node : detail;
        handleOutline(job, id);
    });
    api.addEventListener?.("progress", ({ detail }) => {
        const job = followups.get(String(detail?.prompt_id));
        if (job && detail?.node != null) handleOutline(job, detail.display_node ?? detail.node);
    });
    for (const type of ["execution_success", "execution_error", "execution_interrupted"]) {
        api.addEventListener?.(type, ({ detail }) => {
            const id = detail?.prompt_id == null ? executingPrompt : String(detail.prompt_id);
            const job = followups.get(id);
            if (job) handleOutline(job, null);
            if (executingPrompt === id) executingPrompt = null;
        });
    }
    api.addEventListener?.("executed", (event) => {
        const detail = event?.detail;
        const job = followups.get(String(detail?.prompt_id));
        if (!job || !detail.output || typeof detail.output !== "object") return;
        // Allow the frontend's own listener to run first; this also avoids
        // invoking onExecuted twice on versions that already handle the job.
        queueMicrotask(() => {
            if (followups.get(String(detail.prompt_id)) !== job) return;
            const id = String(detail.display_node ?? detail.node);
            let output = detail.output;
            const previous = job.outputs.get(id);
            if (detail.merge && previous) {
                output = { ...previous };
                for (const [key, value] of Object.entries(detail.output)) {
                    output[key] = Array.isArray(previous[key]) && Array.isArray(value)
                        ? [...previous[key], ...value] : value;
                }
            }
            job.outputs.set(id, output);
            refreshSequenceOutput(job.root, id, output);
        });
    });
    api.queuePrompt = async function (number, prompt, ...args) {
        const ids = sequenceNodes(prompt?.output, args[0]);
        if (!ids.length) return nativeQueue.call(this, number, prompt, ...args);
        if (ids.length !== 1) throw new Error(
            "advAnim Sequential: use one connected Sequential loader per workflow.");
        const id = ids[0];
        const path = prompt.output[id].inputs.image_path;
        if (typeof path !== "string") throw new Error(
            "advAnim Sequential requires a directory or image path entered in the node.");
        // Scope the controller to the workflow and loader. ComfyUI and other
        // extensions can issue overlapping queue calls (including the next
        // native Run notification before the previous history check returns).
        // Coalesce them instead of failing the prompt or scheduling duplicates.
        const key = JSON.stringify([prompt.workflow?.id ?? (app.rootGraph ?? app.graph)?.id ?? "", id]);
        const existing = activeSequences.get(key);
        if (existing) {
            console.info("[advAnim Load Image(s)] Ignoring a duplicate Run for the active sequence.");
            return existing.acceptance;
        }
        const receiver = this;
        const root = app.rootGraph ?? app.graph;
        const state = { display: findExecutionNode(root, id)?._advAnimSequenceDisplay, acceptance: null };
        activeSequences.set(key, state);
        notifyCounterSequence(true, key);
        const update = (count, name = "", running = true, file = "") =>
            state.display?.(count, name, running, file);
        function reset() {
            if (activeSequences.get(key) !== state) return;
            activeSequences.delete(key);
            notifyCounterSequence(false, key);
            update(0, "", false);
        }
        async function start() {
            try {
                update(0);
                const base = JSON.parse(JSON.stringify(prompt));
                const snapshot = await queueJson("/advanim/image_path/snapshot", jsonPost({ path }));
                const files = snapshot?.files;
                if (!Array.isArray(files) || !files.length || files.some(
                    (file) => typeof file?.path !== "string" || typeof file?.name !== "string")) {
                    throw new Error("No still images were found for Sequential mode.");
                }
                console.info("[advAnim Load Image(s)] Sequential: " + files.length +
                    " image(s), " + (snapshot.skipped ?? 0) + " animation(s) skipped.");
                async function enqueue(index, priority) {
                    const job = JSON.parse(JSON.stringify(base));
                    job.output[id].inputs.image_path = files[index].path;
                    // These are individual-image jobs, not directory requests.
                    // Single mode prevents a continuation from recursively
                    // starting a new sequence in another queue wrapper.
                    job.output[id].inputs.list_mode = false;
                    const result = await nativeQueue.call(receiver, priority, job, ...args);
                    if (!result?.prompt_id) throw new Error("ComfyUI did not accept the queued image.");
                    return result;
                }
                const first = await enqueue(0, number);
                void (async () => {
                    try {
                        let result = first;
                        for (let i = 0; i < files.length; i++) {
                            if (i > 0) {
                                state.acceptance = enqueue(i, 0);
                                result = await state.acceptance;
                            }
                            const jobId = String(result.prompt_id);
                            if (i > 0) followups.set(jobId, { root, outputs: new Map() });
                            try {
                                const history = await waitForSequenceJob(result.prompt_id, () =>
                                    update(i + 1, files[i].name, true, files[i].path));
                                // History is an authoritative final fallback for
                                // output events dropped before the API response.
                                if (i > 0) refreshSequenceHistory(root, history);
                            } finally {
                                try { clearSequenceOutline(followups.get(jobId)); }
                                catch (error) { console.warn("[advAnim Load Image(s)] Outline cleanup:", error); }
                                followups.delete(jobId);
                            }
                        }
                    } catch (error) {
                        sequenceError(error);
                    } finally {
                        reset();
                    }
                })();
                return first;
            } catch (error) {
                reset();
                throw error;
            }
        }
        // Publish the promise even while the snapshot/first submission is in
        // progress, so duplicate Run calls can safely share that response.
        state.acceptance = start();
        return state.acceptance;
    };
}

app.registerExtension({
    name: "advAnim.LoadImagePath",
    beforeConfigureGraph(graphData) { migrateMaskSlot(graphData); },
    setup() { installSequenceQueue(); },
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.output_node) outputClasses.add(nodeData.name);
        if (nodeData.name === "advAnim_PreviewAnim") {
            const previous = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function (...args) {
                const result = previous?.apply(this, args);
                const input = this.inputs?.find(item => item.name === "images");
                if (input) input.label = "Image(s)";
                return result;
            };
            return;
        }
        if (!["advAnim_LoadImagePath", "advAnim_LoadAnimation"].includes(nodeData.name)) return;
        const proto = nodeType.prototype;
        const removed = proto.onRemoved;
        proto.onRemoved = function (...args) {
            this._advAnimClearInputPreview?.();
            this._advAnimShowInputPreview = undefined;
            return removed?.apply(this, args);
        };
        for (const hook of ["onNodeCreated", "onConfigure", "onConnectionsChange"]) {
            const previous = proto[hook];
            proto[hook] = function (...args) {
                const result = previous?.apply(this, args);
                scheduleSync(this);
                return result;
            };
        }
    },
    getCustomWidgets() {
        return {
            ADVANIM_IMAGE_PATH(node, inputName, inputData) {
                const animation = inputName === "animation_path";
                const initial = inputData?.[1]?.default || DEFAULT_PATH;
                const button = document.createElement("button");
                button.type = "button";
                node._advAnimPathButton = button;
                Object.assign(button.style, {
                    display: "block", overflow: "hidden", textOverflow: "ellipsis",
                    whiteSpace: "nowrap", cursor: "pointer",
                    background: "var(--comfy-input-bg, #222)",
                    color: "var(--input-text, #ddd)",
                    border: "1px solid var(--border-color, #555)",
                    borderRadius: "5px", fontSize: "12px", padding: "0 8px",
                });
                const caption = document.createElement("div");
                Object.assign(caption.style, {
                    width: "100%", minWidth: "0", maxWidth: "100%",
                    fontSize: "11px", lineHeight: "16px", fontWeight: "normal",
                    textAlign: "center", whiteSpace: "nowrap",
                    overflow: "hidden", textOverflow: "ellipsis",
                    color: "var(--input-text, #ddd)", flexShrink: "0",
                });
                let lastFolder = null;
                let lastImage = null;
                function refreshPath() {
                    const path = button.dataset.path || DEFAULT_PATH;
                    const sequential = !animation && sequentialMode(node);
                    button.textContent = animation ? "Load Animation" : sequential ? "Load Image Path" : "Load Image";
                    button.title = animation ? inputData?.[1]?.tooltip || "" : "Accepts PNG, WEBP, AVIF, JXL";
                    caption.textContent = sequential ? shortPath(path) :
                        (imageFilePath(path, animation) ? fileName(path) : "");
                    caption.title = path;
                    if (!sequential) node._advAnimShowInputPreview?.(imageFilePath(path, animation) ? path : "");
                }
                const setPath = (value) => {
                    const next = String(value || DEFAULT_PATH);
                    if (!animation && next !== button.dataset.path && sequentialMode(node)) {
                        node._advAnimClearInputPreview?.();
                    }
                    button.dataset.path = next;
                    refreshPath();
                };
                node._advAnimRefreshPath = refreshPath;
                setPath(initial);
                const widget = rowWidget(node, inputName, "ADVANIM_IMAGE_PATH", button, {
                    getValue: () => button.dataset.path,
                    setValue: setPath,
                }, caption);
                if (animation) {
                    attachPreview(node, inputPreview(node, true).previewBox);
                    refreshPath();
                } else node._advAnimSwitchPathMode = (toSequential) => {
                    const path = button.dataset.path || DEFAULT_PATH;
                    if (toSequential) {
                        if (imageFilePath(path, animation)) {
                            lastImage = path;
                            widget.value = lastFolder ?? parentPath(path);
                        }
                    } else {
                        lastFolder = imageFilePath(path, animation) ? parentPath(path) : path;
                        if (lastImage) widget.value = lastImage;
                    }
                };
                button.addEventListener("click", (event) => {
                    event.stopPropagation();
                    if (button.disabled) return;
                    const single = animation || !sequentialMode(node);
                    const current = button.dataset.path;
                    // Reopen the image's containing folder so thumbnails of
                    // its neighbors are visible immediately.
                    editPath(single && imageFilePath(current, animation) ? parentPath(current) : current, (path) => {
                        widget.value = path;
                        if (single) lastImage = path;
                        else lastFolder = path;
                        markChanged(node);
                    }, single, animation);
                });
                return { widget };
            },
            ADVANIM_LIST_MODE(node, inputName, inputData) {
                const control = document.createElement("button");
                control.type = "button";
                control.setAttribute("role", "switch");
                control.title = "Sequential processes a folder; Single loads one still image.";
                Object.assign(control.style, {
                    display: "flex", alignItems: "center", justifyContent: "space-between",
                    padding: "0 9px", cursor: "pointer", textAlign: "right",
                    background: "var(--comfy-input-bg, #222)",
                    color: "var(--input-text, #ddd)",
                    border: "1px solid var(--border-color, #555)",
                    borderRadius: "5px", fontSize: "12px",
                });
                const label = document.createElement("span");
                const counter = document.createElement("span");
                const labelGroup = document.createElement("span");
                Object.assign(labelGroup.style, { display: "flex", alignItems: "center", gap: "6px", minWidth: "0" });
                Object.assign(counter.style, {
                    color: "#fff", background: "#393939", borderRadius: "4px",
                    padding: "2px 7px", minWidth: "15px", textAlign: "center",
                    fontVariantNumeric: "tabular-nums", fontSize: "12px",
                });
                counter.textContent = "0";
                labelGroup.append(label, counter);
                const track = document.createElement("span");
                const thumb = document.createElement("span");
                Object.assign(track.style, {
                    width: "30px", height: "16px", borderRadius: "9px",
                    position: "relative", display: "inline-block", flexShrink: "0",
                });
                Object.assign(thumb.style, {
                    position: "absolute", top: "2px", width: "12px", height: "12px",
                    borderRadius: "50%", background: "#eee",
                });
                track.appendChild(thumb);
                control.append(labelGroup, track);
                // Shared preview area for Single and Sequential, no intrinsic
                // image dimensions in the node layout. Keep the most recently
                // processed image visible after the sequence resets.
                const { preview, previewBox } = inputPreview(node, false);
                let mode = isSequential(inputData?.[1]?.default);
                let runningSequence = false;
                node._advAnimSequenceDisplay = (count, name, running, path = "") => {
                    counter.textContent = String(count);
                    if (running && !runningSequence) preview.clear();
                    if (running && count > 0 && path) void preview.show(path, name, true);
                    runningSequence = running;
                    control.disabled = running;
                    if (node._advAnimPathButton) node._advAnimPathButton.disabled = running;
                    node.setDirtyCanvas?.(true, true);
                };
                const setMode = (value) => {
                    const next = isSequential(value);
                    if (next !== mode) preview.clear();
                    mode = next;
                    label.textContent = mode ? "Sequential" : "Single";
                    counter.style.display = mode ? "inline-block" : "none";
                    if (!runningSequence) node._advAnimSequenceDisplay(0, "", false);
                    if (!mode) {
                        const path = node._advAnimPathButton?.dataset.path;
                        node._advAnimShowInputPreview(path, fileName(path));
                    }
                    control.setAttribute("aria-checked", String(mode));
                    control.setAttribute("aria-label", mode ? "Sequential" : "Single");
                    track.style.background = mode ? "#386eaa" : "#555";
                    thumb.style.left = mode ? "16px" : "2px";
                    scheduleSync(node);
                };
                setMode(mode);
                const widget = rowWidget(node, inputName, "ADVANIM_LIST_MODE", control, {
                    getValue: () => mode, setValue: setMode,
                });
                attachPreview(node, previewBox);
                control.addEventListener("click", (event) => {
                    event.stopPropagation();
                    if (control.disabled) return;
                    node._advAnimSwitchPathMode?.(!mode);
                    widget.value = !mode;
                    node._advAnimRefreshPath?.();
                    markChanged(node);
                });
                return { widget };
            },
        };
    },
});
