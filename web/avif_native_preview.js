import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// Keep the original script filename so upgrades do not leave a second AVIF
// extension behind. All exporters now share one size-independent DOM widget.
const previews = {
    advAnim_PreviewAnim: { label: "Animation", key: "anim_preview", dynamic: true },
    advAnim_AVIF: { label: "AVIF", key: "avif_preview" },
    advAnim_WEBP: { label: "WebP", key: "webp_preview" },
    advAnim_WEBM: { label: "WebM", key: "webm_preview", video: true },
    advAnim_JXL: { label: "JPEG XL", key: "jxl_preview" },
};

app.registerExtension({
    name: "advAnim.AVIFNativeImagePreview",

    beforeRegisterNodeDef(nodeType, nodeData) {
        const config = previews[nodeData.name];
        if (!config) return;

        const originalCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = originalCreated?.apply(this, arguments);
            if (this._advAnimPreview || !this.addDOMWidget) return result;

            const root = document.createElement("div");
            Object.assign(root.style, {
                position: "relative", width: "100%", height: "100%",
                minWidth: "0", minHeight: "0", maxWidth: "100%",
                overflow: "hidden", contain: "size layout paint",
                boxSizing: "border-box", borderRadius: "6px",
                backgroundColor: "#777",
                backgroundImage:
                    "linear-gradient(45deg,#aaa 25%,transparent 25%)," +
                    "linear-gradient(-45deg,#aaa 25%,transparent 25%)," +
                    "linear-gradient(45deg,transparent 75%,#aaa 75%)," +
                    "linear-gradient(-45deg,transparent 75%,#aaa 75%)",
                backgroundSize: "16px 16px",
                backgroundPosition: "0 0,0 8px,8px -8px,-8px 0",
            });

            this._advAnimPreview = root;
            const widget = this.addDOMWidget(config.label + " Preview", "div", root, {
                serialize: false,
                hideOnZoom: false,
                getMinHeight: () => 60,
                // Percentage sizing lets the preview occupy the remaining node
                // height rather than imposing the previous image's height.
                getHeight: () => "100%",
            });
            if (widget) widget.serialize = false;
            return result;
        };

        const originalExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            const result = originalExecuted?.apply(this, arguments);
            const root = this._advAnimPreview;
            if (!root) return result;
            const previous = root.firstElementChild;
            if (previous) {
                previous.removeAttribute("src");
                previous.load?.();
                previous.remove();
            }

            const raw = message?.[config.key];
            const descriptor = Array.isArray(raw) ? raw[0] : raw;
            if (!descriptor?.filename) return result;
            const video = config.dynamic ? descriptor.video : config.video;
            const media = document.createElement(video ? "video" : "img");
            if (video) {
                media.controls = media.autoplay = media.loop = media.muted = media.playsInline = true;
            } else {
                media.alt = config.label + " preview";
                media.draggable = false;
            }
            Object.assign(media.style, {
                position: "absolute", inset: "0", width: "100%", height: "100%",
                minWidth: "0", minHeight: "0", objectFit: "contain",
            });
            root.appendChild(media);
            const params = new URLSearchParams({
                filename: descriptor.filename,
                subfolder: descriptor.subfolder || "",
                type: descriptor.type || "output",
                t: String(Date.now()),
            });
            media.title = descriptor.note || config.label + " preview";
            media.src = api.fileURL(`/view?${params.toString()}`);
            media.style.display = "block";
            return result;
        };
    },
});
