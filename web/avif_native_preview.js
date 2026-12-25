import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// Keep the original script filename so upgrades do not leave a second AVIF
// extension behind. All exporters now share one size-independent DOM widget.
const previews = {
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

            const media = document.createElement(config.video ? "video" : "img");
            if (config.video) {
                media.controls = true;
                media.autoplay = true;
                media.loop = true;
                media.muted = true;
                media.playsInline = true;
            } else {
                media.alt = config.label + " preview";
                media.draggable = false;
            }
            // Absolute positioning removes the intrinsic image/video dimensions
            // from the parent's size calculation. Only ComfyUI's allocated
            // widget rectangle controls the preview, even after loading.
            Object.assign(media.style, {
                position: "absolute", inset: "0", width: "100%", height: "100%",
                minWidth: "0", minHeight: "0", maxWidth: "100%", maxHeight: "100%",
                objectFit: "contain", imageRendering: "auto", display: "none",
            });
            root.appendChild(media);
            this._advAnimPreview = media;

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
            const media = this._advAnimPreview;
            if (!media) return result;

            const raw = message?.[config.key];
            const descriptor = Array.isArray(raw) ? raw[0] : raw;
            if (!descriptor?.filename) {
                media.removeAttribute("src");
                if (config.video) media.load();
                media.style.display = "none";
                return result;
            }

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
