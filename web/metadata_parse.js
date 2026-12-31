import { app } from "../../scripts/app.js";

const NODE = "advAnim_MetadataParse";
const TYPES = {
    "+Prompt": "STRING",
    "-Prompt": "STRING",
    Size: "INT",
    Seed: "INT",
    Steps: "INT",
    CFG: "FLOAT",
    Model: "*",
    "Lora Stack": "LORA_STACK",
    Sampler: "*",
    Scheduler: "*",
};

function syncOutputs(node, changing = false) {
    const widget = node.widgets?.find(w => w.name === "field");
    if (!widget) return;
    const field = Object.hasOwn(TYPES, widget.value) ? widget.value : "+Prompt";
    const name = field === "Size" ? "Width" : field;
    const type = TYPES[field];

    if (!node.outputs?.[0]) node.addOutput(name, type);
    const output = node.outputs[0];
    // Changing types must not leave an incompatible downstream connection.
    // Even wildcard dropdowns can have distinct semantics, so disconnect on
    // every selection change except same type/same semantic value.
    if (changing && (output.type !== type ||
        (type === "*" && output.name !== name))) {
        node.disconnectOutput?.(0);
    }
    output.name = name;
    output.label = name;
    output.type = type;

    if (field === "Size") {
        if (!node.outputs[1]) node.addOutput("Height", "INT");
        node.outputs[1].name = "Height";
        node.outputs[1].label = "Height";
        node.outputs[1].type = "INT";
    } else if (node.outputs.length > 1) {
        node.removeOutput(1);
    }
    const minimum = node.computeSize?.();
    if (minimum && node.size) {
        node.setSize?.([Math.max(node.size[0], minimum[0]), Math.max(node.size[1], minimum[1])]);
    }
    node.setDirtyCanvas?.(true, true);
    if (changing) node.graph?.change?.();
}

app.registerExtension({
    name: "advAnim.MetadataParse",
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name === "advAnim_SmartScale") {
            // Older saved workflows may restore just the original result slot.
            const configured = nodeType.prototype.onConfigure;
            nodeType.prototype.onConfigure = function (...args) {
                const result = configured?.apply(this, args);
                queueMicrotask(() => {
                    if (!this.outputs?.[0]) return;
                    if (!this.outputs[1]) this.addOutput("Width", "INT");
                    if (!this.outputs[2]) this.addOutput("Height", "INT");
                    const minimum = this.computeSize?.();
                    if (minimum && this.size) this.setSize?.([
                        Math.max(this.size[0], minimum[0]), Math.max(this.size[1], minimum[1])
                    ]);
                    this.setDirtyCanvas?.(true, true);
                });
                return result;
            };
            return;
        }
        if (nodeData.name !== NODE) return;
        const proto = nodeType.prototype;
        const created = proto.onNodeCreated;
        proto.onNodeCreated = function (...args) {
            const result = created?.apply(this, args);
            const widget = this.widgets?.find(w => w.name === "field");
            if (widget) {
                const previous = widget.callback;
                const node = this;
                widget.callback = function (...params) {
                    const value = previous?.apply(this, params);
                    syncOutputs(node, true);
                    return value;
                };
            }
            syncOutputs(this);
            return result;
        };

        const configured = proto.onConfigure;
        proto.onConfigure = function (...args) {
            const result = configured?.apply(this, args);
            // Saved widget values and links are restored during configure.
            queueMicrotask(() => syncOutputs(this));
            return result;
        };
    },
});
