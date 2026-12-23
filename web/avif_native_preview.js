import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
    name: "advAnim.AVIFNativeImagePreview",

    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "advAnim_AVIF") return;

        const originalCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = originalCreated?.apply(this, arguments);
            if (this._advAnimAvifPreviewImage || !this.addDOMWidget) return result;

            const root = document.createElement("div");
            root.style.width = "100%";
            root.style.minHeight = "150px";
            root.style.display = "flex";
            root.style.alignItems = "center";
            root.style.justifyContent = "center";
            root.style.overflow = "hidden";
            root.style.borderRadius = "6px";
            root.style.backgroundColor = "#777";
            root.style.backgroundImage =
                "linear-gradient(45deg,#aaa 25%,transparent 25%)," +
                "linear-gradient(-45deg,#aaa 25%,transparent 25%)," +
                "linear-gradient(45deg,transparent 75%,#aaa 75%)," +
                "linear-gradient(-45deg,transparent 75%,#aaa 75%)";
            root.style.backgroundSize = "16px 16px";
            root.style.backgroundPosition =
                "0 0,0 8px,8px -8px,-8px 0";

            const img = document.createElement("img");
            img.alt = "AVIF preview";
            img.style.display = "block";
            img.style.maxWidth = "100%";
            img.style.maxHeight = "360px";
            img.style.width = "auto";
            img.style.height = "auto";
            img.style.objectFit = "contain";
            img.style.imageRendering = "auto";
            root.appendChild(img);

            this._advAnimAvifPreviewImage = img;

            const widget = this.addDOMWidget("AVIF Preview", "div", root, {
                serialize: false,
                hideOnZoom: false,
                getMinHeight: () => 150,
                getMaxHeight: () => 380,
            });
            if (widget) widget.serialize = false;
            return result;
        };

        const originalExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (message) {
            originalExecuted?.apply(this, arguments);

            const image = this._advAnimAvifPreviewImage;
            if (!image) return;

            const raw = message?.avif_preview;
            const descriptor = Array.isArray(raw) ? raw[0] : raw;
            if (!descriptor?.filename) {
                image.removeAttribute("src");
                image.style.display = "none";
                return;
            }

            const params = new URLSearchParams({
                filename: descriptor.filename,
                subfolder: descriptor.subfolder || "",
                type: descriptor.type || "output",
                t: String(Date.now()),
            });

            // fileURL preserves ComfyUI's configured API base path/proxy prefix.
            image.src = api.fileURL(`/view?${params.toString()}`);
            image.style.display = "block";
        };
    },
});
