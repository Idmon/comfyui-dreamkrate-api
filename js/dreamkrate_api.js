import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const BUTTON_HEIGHT = 26;
const SLOT_PADDING = 8;
const REMOVE_BUTTON_SIZE = 16;
const IMAGE_HEIGHT = 190;
const IMAGE_FILENAME_HEIGHT = 20;
const IMAGE_DIMENSIONS_HEIGHT = 16;
const DROP_ZONE_HEIGHT = 70;
const LORA_ROW_HEIGHT = 34;
const LORA_HEADER_HEIGHT = 22;

function isUrl(value) {
    return typeof value === "string" && (value.startsWith("http://") || value.startsWith("https://"));
}

function parseJsonList(value) {
    try {
        const parsed = typeof value === "string" ? JSON.parse(value || "[]") : value;
        return Array.isArray(parsed) ? parsed : [];
    } catch (_err) {
        return [];
    }
}

function truncateText(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) {
        return text;
    }
    const ellipsis = "...";
    let result = String(text);
    while (result.length > 0 && ctx.measureText(ellipsis + result).width > maxWidth) {
        result = result.slice(1);
    }
    return ellipsis + result;
}

function drawButton(ctx, x, y, width, height, label, hovered = false, accent = false) {
    ctx.fillStyle = hovered ? (accent ? "#24382b" : "#333333") : (accent ? "#1d2c22" : "#252525");
    ctx.beginPath();
    ctx.roundRect(x, y, width, height, 4);
    ctx.fill();
    ctx.strokeStyle = accent ? "#3d6a46" : "#454545";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = accent ? "#94d39c" : "#d0d0d0";
    ctx.font = "12px Arial";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x + width / 2, y + height / 2);
}

function findWidgetByName(node, name) {
    return node.widgets?.find((widget) => widget.name === name);
}

function onWidgetValueChanged(widget, callback) {
    if (!widget || widget.__dreamkrateValueWatcherWrapped) {
        return;
    }

    let owner = widget;
    let descriptor = null;
    while (owner && !descriptor) {
        descriptor = Object.getOwnPropertyDescriptor(owner, "value");
        owner = Object.getPrototypeOf(owner);
    }

    if (descriptor && descriptor.configurable === false) {
        return;
    }

    let currentValue = descriptor && "value" in descriptor ? descriptor.value : widget.value;
    Object.defineProperty(widget, "value", {
        configurable: true,
        enumerable: true,
        get() {
            return descriptor?.get ? descriptor.get.call(widget) : currentValue;
        },
        set(value) {
            const previousValue = descriptor?.get ? descriptor.get.call(widget) : currentValue;
            if (descriptor?.set) {
                descriptor.set.call(widget, value);
            } else {
                currentValue = value;
            }
            const nextValue = descriptor?.get ? descriptor.get.call(widget) : currentValue;
            if (nextValue !== previousValue) {
                callback();
            }
        },
    });
    widget.__dreamkrateValueWatcherWrapped = true;
}

function setWidgetVisible(node, widget, visible) {
    if (!node || !widget) {
        return;
    }
    if (widget.__dreamkrateVisible === visible) {
        return;
    }
    if (!widget.__dreamkrateOriginal) {
        widget.__dreamkrateOriginal = {
            type: widget.type,
            computeSize: widget.computeSize,
            draw: widget.draw,
        };
    }

    widget.type = visible ? widget.__dreamkrateOriginal.type : "dreamkrateHidden";
    widget.computeSize = visible ? widget.__dreamkrateOriginal.computeSize : () => [0, -4];
    widget.draw = visible ? widget.__dreamkrateOriginal.draw : () => {};
    widget.__dreamkrateVisible = visible;

    for (const linkedWidget of widget.linkedWidgets || []) {
        if (linkedWidget !== widget) {
            setWidgetVisible(node, linkedWidget, visible);
        }
    }
}

function refreshNodeSize(node) {
    if (!node?.computeSize || !node?.setSize) {
        node?.setDirtyCanvas?.(true, true);
        return;
    }
    const computed = node.computeSize();
    const width = Math.max(node.size?.[0] || 0, computed[0] || 0);
    const height = Math.max(120, computed[1] || 0);
    node.setSize([width, height]);
    node.setDirtyCanvas(true, true);
}

function isLocalUploadWidget(widget) {
    const name = String(widget?.name || "");
    const value = String(widget?.value || "");
    const label = String(widget?.label || "");
    const widgetType = widget?.__dreamkrateOriginal?.type || widget?.type;
    return widgetType === "button" && (
        /choose .*upload/i.test(name) ||
        /choose .*upload/i.test(label) ||
        value === "image" ||
        value === "video"
    );
}

function updateSourceVisibility(node) {
    const sourceWidget = findWidgetByName(node, "source");
    if (!sourceWidget) {
        return;
    }
    const showUrlControls = sourceWidget.value === "url";
    for (const widgetName of ["url", "downloader", "force_refresh"]) {
        setWidgetVisible(node, findWidgetByName(node, widgetName), showUrlControls);
    }
    for (const widget of node.widgets || []) {
        const name = String(widget.name || "");
        if (name.startsWith("local_") || isLocalUploadWidget(widget)) {
            setWidgetVisible(node, widget, !showUrlControls);
        }
    }
    refreshNodeSize(node);
}

function installSourceVisibilityUi(nodeType) {
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
        const result = onNodeCreated?.apply(this, arguments);
        const sourceWidget = findWidgetByName(this, "source");
        if (sourceWidget && !sourceWidget.__dreamkrateSourceCallbackWrapped) {
            const originalCallback = sourceWidget.callback;
            sourceWidget.callback = (...args) => {
                const callbackResult = originalCallback?.apply(sourceWidget, args);
                updateSourceVisibility(this);
                return callbackResult;
            };
            sourceWidget.__dreamkrateSourceCallbackWrapped = true;
        }
        updateSourceVisibility(this);
        return result;
    };

    const onConfigure = nodeType.prototype.configure;
    nodeType.prototype.configure = function () {
        const result = onConfigure?.apply(this, arguments);
        updateSourceVisibility(this);
        return result;
    };
}

function updateAdvancedSettingsVisibility(node) {
    const resizeWidget = findWidgetByName(node, "resize");
    if (!resizeWidget) {
        return;
    }
    const resizeEnabled = Boolean(resizeWidget.value);
    const resizeMode = findWidgetByName(node, "resize_mode")?.value || "Resize";
    setWidgetVisible(node, findWidgetByName(node, "resize_direction"), resizeEnabled);
    setWidgetVisible(node, findWidgetByName(node, "resize_mode"), resizeEnabled);
    setWidgetVisible(node, findWidgetByName(node, "short_edge"), resizeEnabled && resizeMode === "Resize");
    setWidgetVisible(node, findWidgetByName(node, "total_pixels"), resizeEnabled && resizeMode === "Total pixels");
    setWidgetVisible(node, findWidgetByName(node, "megapixels"), resizeEnabled && resizeMode === "Megapixel");
    const padMethod = findWidgetByName(node, "pad_method")?.value || "disabled";
    const fitCanvas = ["pad", "pad_edge", "pad_edge_pixel", "crop", "pillarbox_blur"].includes(padMethod);
    setWidgetVisible(node, findWidgetByName(node, "pad_aspect_ratio"), fitCanvas);
    setWidgetVisible(node, findWidgetByName(node, "pad_position"), fitCanvas);
    setWidgetVisible(node, findWidgetByName(node, "pad_color"), padMethod === "pad");
    refreshNodeSize(node);
}

function installAdvancedSettingsUi(nodeType) {
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
        const result = onNodeCreated?.apply(this, arguments);
        const resizeWidget = findWidgetByName(this, "resize");
        const resizeModeWidget = findWidgetByName(this, "resize_mode");
        const padMethodWidget = findWidgetByName(this, "pad_method");
        if (resizeWidget && !resizeWidget.__dreamkrateResizeCallbackWrapped) {
            const originalCallback = resizeWidget.callback;
            resizeWidget.callback = (...args) => {
                const callbackResult = originalCallback?.apply(resizeWidget, args);
                updateAdvancedSettingsVisibility(this);
                return callbackResult;
            };
            resizeWidget.__dreamkrateResizeCallbackWrapped = true;
        }
        if (resizeModeWidget && !resizeModeWidget.__dreamkrateResizeModeCallbackWrapped) {
            const originalCallback = resizeModeWidget.callback;
            resizeModeWidget.callback = (...args) => {
                const callbackResult = originalCallback?.apply(resizeModeWidget, args);
                updateAdvancedSettingsVisibility(this);
                return callbackResult;
            };
            resizeModeWidget.__dreamkrateResizeModeCallbackWrapped = true;
        }
        if (padMethodWidget && !padMethodWidget.__dreamkratePadMethodCallbackWrapped) {
            const originalCallback = padMethodWidget.callback;
            padMethodWidget.callback = (...args) => {
                const callbackResult = originalCallback?.apply(padMethodWidget, args);
                updateAdvancedSettingsVisibility(this);
                return callbackResult;
            };
            padMethodWidget.__dreamkratePadMethodCallbackWrapped = true;
        }
        updateAdvancedSettingsVisibility(this);
        return result;
    };

    const onConfigure = nodeType.prototype.configure;
    nodeType.prototype.configure = function () {
        const result = onConfigure?.apply(this, arguments);
        updateAdvancedSettingsVisibility(this);
        return result;
    };
}

function hideLegacyResizeWidgets(node) {
    for (const widgetName of ["resize", "resize_direction", "resize_mode", "short_edge", "total_pixels", "megapixels"]) {
        setWidgetVisible(node, findWidgetByName(node, widgetName), false);
    }
    refreshNodeSize(node);
}

function installCleanLoaderUi(nodeType) {
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
        const result = onNodeCreated?.apply(this, arguments);
        hideLegacyResizeWidgets(this);
        return result;
    };

    const onConfigure = nodeType.prototype.configure;
    nodeType.prototype.configure = function () {
        const result = onConfigure?.apply(this, arguments);
        hideLegacyResizeWidgets(this);
        return result;
    };
}

function getLoadImagePreviewState(node) {
    const source = findWidgetByName(node, "source")?.value;
    if (!source) {
        return null;
    }

    const url = String(findWidgetByName(node, "url")?.value || "").trim();
    const localImage = findWidgetByName(node, "local_image")?.value || "";
    const label = source === "url" ? url : localImage;
    const src = source === "url"
        ? (isUrl(url) ? url : "")
        : (localImage ? `/view?filename=${encodeURIComponent(localImage)}&type=input` : "");
    return {
        key: `${source}|${url}|${localImage}`,
        source,
        src,
        label,
    };
}

function clearBuiltInLoadImagePreview(node) {
    if (node) {
        node.imgs = [];
    }
}

function getLoadImagePreviewWidget(node) {
    return node.widgets?.find((widget) => widget.name === "dreamkrate_preview");
}

function ensureLoadImageWidgetOrder(node) {
    if (!node?.widgets) {
        return;
    }

    let previewWidget = getLoadImagePreviewWidget(node);
    if (!previewWidget) {
        previewWidget = new DreamKrateLoadImagePreviewWidget(node);
    }

    node.widgets = node.widgets.filter((widget) => widget !== previewWidget);
    const uploadIndex = node.widgets.findIndex(isLocalUploadWidget);
    if (uploadIndex >= 0) {
        node.widgets.splice(uploadIndex, 0, previewWidget);
    } else {
        node.widgets.push(previewWidget);
    }
}

function syncLoadImagePreview(node, force = false) {
    clearBuiltInLoadImagePreview(node);
    getLoadImagePreviewWidget(node)?.sync(force);
}

function scheduleLoadImagePreviewRefresh(node) {
    if (!node) {
        return;
    }
    for (const delay of [0, 50, 150, 400, 1000]) {
        setTimeout(() => syncLoadImagePreview(node, true), delay);
    }
}

function refreshLoadImageUi(node) {
    updateSourceVisibility(node);
    syncLoadImagePreview(node);
}

class DreamKrateLoadImagePreviewWidget {
    constructor(node) {
        this.node = node;
        this.name = "dreamkrate_preview";
        this.type = "custom";
        this.options = { serialize: false };
        this.cache = { key: "", src: "", img: null, width: 0, height: 0, loading: false, error: false };
    }

    get value() {
        return "";
    }

    set value(_value) {
        this.sync(true);
    }

    computeSize() {
        const state = getLoadImagePreviewState(this.node);
        if (!state?.src) {
            return [this.node?.size?.[0] || 280, 0];
        }
        return [
            this.node?.size?.[0] || 280,
            IMAGE_FILENAME_HEIGHT + IMAGE_HEIGHT + IMAGE_DIMENSIONS_HEIGHT + SLOT_PADDING * 2,
        ];
    }

    updateNodeSize() {
        refreshNodeSize(this.node);
    }

    sync(force = false) {
        clearBuiltInLoadImagePreview(this.node);
        const state = getLoadImagePreviewState(this.node);
        if (!state?.src) {
            if (this.cache.src) {
                this.cache = { key: "", src: "", img: null, width: 0, height: 0, loading: false, error: false };
                this.updateNodeSize();
            }
            return;
        }

        if (!force && this.cache.key === state.key && (this.cache.loading || this.cache.img || this.cache.error)) {
            return;
        }

        const img = new Image();
        this.cache = {
            key: state.key,
            src: state.src,
            label: state.label,
            source: state.source,
            img,
            width: 0,
            height: 0,
            loading: true,
            error: false,
        };
        img.onload = () => {
            if (this.cache.key !== state.key || this.cache.src !== state.src) {
                return;
            }
            this.cache = {
                ...this.cache,
                img,
                width: img.naturalWidth || img.width || 0,
                height: img.naturalHeight || img.height || 0,
                loading: false,
                error: false,
            };
            this.updateNodeSize();
        };
        img.onerror = () => {
            if (this.cache.key !== state.key || this.cache.src !== state.src) {
                return;
            }
            this.cache = {
                ...this.cache,
                img: null,
                width: 0,
                height: 0,
                loading: false,
                error: true,
            };
            this.node?.setDirtyCanvas(true, true);
        };
        img.src = state.src;
        this.updateNodeSize();
    }

    draw(ctx, node, widgetWidth, y) {
        clearBuiltInLoadImagePreview(node);
        const state = getLoadImagePreviewState(node);
        if (!state?.src) {
            return;
        }
        this.sync();

        const margin = 15;
        const x = margin;
        const width = widgetWidth - margin * 2;
        const filenameY = y + SLOT_PADDING;
        const imageY = filenameY + IMAGE_FILENAME_HEIGHT;
        const dimY = imageY + IMAGE_HEIGHT;
        const entryIsUrl = state.source === "url";
        const cached = this.cache.src === state.src ? this.cache : null;
        const img = cached?.img;
        const imgWidth = cached?.width || 0;
        const imgHeight = cached?.height || 0;

        ctx.save();

        ctx.fillStyle = entryIsUrl ? "#1e2a23" : "#232323";
        ctx.beginPath();
        ctx.roundRect(x, filenameY, width, IMAGE_FILENAME_HEIGHT, [4, 4, 0, 0]);
        ctx.fill();
        ctx.strokeStyle = entryIsUrl ? "#2a5a3a" : "#3a3a3a";
        ctx.lineWidth = 1;
        ctx.stroke();

        ctx.fillStyle = entryIsUrl ? "#66bb6a" : "#cccccc";
        ctx.font = "11px Arial";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        const label = `${entryIsUrl ? "URL " : ""}${state.label || state.src}`;
        ctx.fillText(truncateText(ctx, label, width - 16), x + 8, filenameY + IMAGE_FILENAME_HEIGHT / 2);

        ctx.fillStyle = "#1a1a1a";
        ctx.fillRect(x, imageY, width, IMAGE_HEIGHT);

        if (cached?.error) {
            ctx.fillStyle = "#442222";
            ctx.font = "12px Arial";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText("Failed to load image", x + width / 2, imageY + IMAGE_HEIGHT / 2);
        } else if (img && img.complete && imgWidth > 0 && imgHeight > 0) {
            const imgAspect = imgWidth / imgHeight;
            const areaAspect = width / IMAGE_HEIGHT;
            let drawW;
            let drawH;
            let drawX;
            let drawY;

            if (imgAspect > areaAspect) {
                drawW = width;
                drawH = width / imgAspect;
                drawX = x;
                drawY = imageY + (IMAGE_HEIGHT - drawH) / 2;
            } else {
                drawH = IMAGE_HEIGHT;
                drawW = IMAGE_HEIGHT * imgAspect;
                drawX = x + (width - drawW) / 2;
                drawY = imageY;
            }
            ctx.drawImage(img, drawX, drawY, drawW, drawH);
        } else {
            ctx.fillStyle = "#333333";
            ctx.font = "12px Arial";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText("Loading...", x + width / 2, imageY + IMAGE_HEIGHT / 2);
        }

        ctx.fillStyle = "#1a1a1a";
        ctx.beginPath();
        ctx.roundRect(x, dimY, width, IMAGE_DIMENSIONS_HEIGHT, [0, 0, 4, 4]);
        ctx.fill();
        if (imgWidth > 0 && imgHeight > 0) {
            ctx.fillStyle = "#888888";
            ctx.font = "10px Arial";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(`${imgWidth} x ${imgHeight}`, x + width / 2, dimY + IMAGE_DIMENSIONS_HEIGHT / 2);
        }

        ctx.restore();
    }
}

function installLoadImagePreviewUi(nodeType) {
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
        const result = onNodeCreated?.apply(this, arguments);
        clearBuiltInLoadImagePreview(this);
        ensureLoadImageWidgetOrder(this);
        for (const widgetName of ["source", "url", "local_image"]) {
            const widget = findWidgetByName(this, widgetName);
            if (!widget || widget.__dreamkratePreviewCallbackWrapped) {
                continue;
            }
            const originalCallback = widget.callback;
            widget.callback = (...args) => {
                const callbackResult = originalCallback?.apply(widget, args);
                refreshLoadImageUi(this);
                scheduleLoadImagePreviewRefresh(this);
                return callbackResult;
            };
            onWidgetValueChanged(widget, () => {
                refreshLoadImageUi(this);
                scheduleLoadImagePreviewRefresh(this);
            });
            widget.__dreamkratePreviewCallbackWrapped = true;
        }
        ensureLoadImageWidgetOrder(this);
        if (!this.__dreamkratePreviewDrawWrapped) {
            const originalOnDrawForeground = this.onDrawForeground;
            this.onDrawForeground = function () {
                syncLoadImagePreview(this);
                const drawResult = originalOnDrawForeground?.apply(this, arguments);
                syncLoadImagePreview(this);
                return drawResult;
            };
            const originalOnDrawBackground = this.onDrawBackground;
            this.onDrawBackground = function () {
                syncLoadImagePreview(this);
                const drawResult = originalOnDrawBackground?.apply(this, arguments);
                syncLoadImagePreview(this);
                return drawResult;
            };
            this.__dreamkratePreviewDrawWrapped = true;
        }
        refreshLoadImageUi(this);
        scheduleLoadImagePreviewRefresh(this);
        return result;
    };

    const onConfigure = nodeType.prototype.configure;
    nodeType.prototype.configure = function () {
        const result = onConfigure?.apply(this, arguments);
        ensureLoadImageWidgetOrder(this);
        refreshLoadImageUi(this);
        scheduleLoadImagePreviewRefresh(this);
        return result;
    };

    const onNodeConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
        const result = onNodeConfigure?.apply(this, arguments);
        ensureLoadImageWidgetOrder(this);
        refreshLoadImageUi(this);
        scheduleLoadImagePreviewRefresh(this);
        return result;
    };

    const onAdded = nodeType.prototype.onAdded;
    nodeType.prototype.onAdded = function () {
        const result = onAdded?.apply(this, arguments);
        ensureLoadImageWidgetOrder(this);
        refreshLoadImageUi(this);
        scheduleLoadImagePreviewRefresh(this);
        return result;
    };
}

class DreamKrateLoraListWidget {
    constructor(node, inputName, inputData) {
        this.node = node;
        this.name = inputName;
        this.type = "custom";
        this.options = { serialize: true };
        this.loraOptions = inputData?.[1]?.loras || [];
        this.hover = null;
        this._entries = parseJsonList(inputData?.[1]?.default || "[]").map((entry) => this.normalizeEntry(entry));
    }

    get value() {
        return JSON.stringify(this._entries);
    }

    set value(value) {
        this._entries = parseJsonList(value).map((entry) => this.normalizeEntry(entry));
        this.updateNodeSize();
        this.node?.setDirtyCanvas(true, true);
    }

    normalizeEntry(entry = {}) {
        const source = entry.source === "url" || isUrl(entry.url || entry.lora) ? "url" : "local";
        return {
            on: entry.on !== false,
            source,
            lora: entry.lora || entry.name || "",
            url: entry.url || (source === "url" ? entry.lora || "" : ""),
            strength: Number(entry.strength ?? entry.strength_model ?? 1),
            strength_clip: entry.strength_clip ?? entry.strengthTwo ?? null,
        };
    }

    computeSize() {
        const height = LORA_HEADER_HEIGHT + this._entries.length * LORA_ROW_HEIGHT + BUTTON_HEIGHT * 2 + SLOT_PADDING * 4;
        return [this.node?.size?.[0] || 280, height];
    }

    updateNodeSize() {
        if (!this.node) {
            return;
        }
        this.node.size[1] = Math.max(170, 120 + this.computeSize()[1]);
        this.node.setDirtyCanvas(true, true);
    }

    addLocal(lora = "") {
        this._entries.push(this.normalizeEntry({ source: "local", lora, strength: 1 }));
        this.updateNodeSize();
    }

    addUrl(url = "") {
        this._entries.push(this.normalizeEntry({ source: "url", url, lora: url, strength: 1 }));
        this.updateNodeSize();
    }

    removeEntry(index) {
        this._entries.splice(index, 1);
        this.updateNodeSize();
    }

    chooseLocal(event, index = null) {
        const typedItem = {
            content: "Type filename...",
            callback: () => {
                const current = index === null ? "" : this._entries[index]?.lora || "";
                const value = window.prompt("LoRA filename", current);
                if (!value) {
                    return;
                }
                if (index === null) {
                    this.addLocal(value.trim());
                } else {
                    this._entries[index].source = "local";
                    this._entries[index].lora = value.trim();
                    this.node?.setDirtyCanvas(true, true);
                }
            },
        };
        const items = [typedItem];
        const maxItems = 600;
        for (const lora of this.loraOptions.slice(0, maxItems)) {
            items.push({
                content: lora,
                callback: () => {
                    if (index === null) {
                        this.addLocal(lora);
                    } else {
                        this._entries[index].source = "local";
                        this._entries[index].lora = lora;
                        this.node?.setDirtyCanvas(true, true);
                    }
                },
            });
        }
        if (this.loraOptions.length > maxItems) {
            items.push(null, { content: `Showing first ${maxItems}. Use Type filename for the rest.`, disabled: true });
        }
        new LiteGraph.ContextMenu(items, { event });
    }

    promptUrl(index = null) {
        const current = index === null ? "" : this._entries[index]?.url || this._entries[index]?.lora || "";
        const value = window.prompt("LoRA URL", current);
        if (!value || !isUrl(value.trim())) {
            return;
        }
        if (index === null) {
            this.addUrl(value.trim());
        } else {
            this._entries[index].source = "url";
            this._entries[index].url = value.trim();
            this._entries[index].lora = value.trim();
            this.node?.setDirtyCanvas(true, true);
        }
    }

    promptStrength(index, key) {
        const current = this._entries[index][key] ?? this._entries[index].strength ?? 1;
        const value = window.prompt(key === "strength_clip" ? "CLIP strength" : "Model strength", current);
        if (value === null || value === "") {
            return;
        }
        const next = Number(value);
        if (!Number.isNaN(next)) {
            this._entries[index][key] = next;
            this.node?.setDirtyCanvas(true, true);
        }
    }

    draw(ctx, node, widgetWidth, y) {
        const margin = 15;
        const x = margin;
        const width = widgetWidth - margin * 2;
        let currentY = y + SLOT_PADDING;
        this._hitAreas = [];

        ctx.save();
        ctx.font = "11px Arial";
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillStyle = "#888888";
        ctx.fillText("source", x + 42, currentY + LORA_HEADER_HEIGHT / 2);
        ctx.fillText("LoRA", x + 95, currentY + LORA_HEADER_HEIGHT / 2);
        ctx.textAlign = "right";
        ctx.fillText("model", x + width - 82, currentY + LORA_HEADER_HEIGHT / 2);
        ctx.fillText("clip", x + width - 36, currentY + LORA_HEADER_HEIGHT / 2);
        currentY += LORA_HEADER_HEIGHT;

        for (let index = 0; index < this._entries.length; index++) {
            const entry = this._entries[index];
            const rowY = currentY + index * LORA_ROW_HEIGHT;
            const isRemote = entry.source === "url";
            ctx.fillStyle = isRemote ? "#1d2c22" : "#232323";
            ctx.beginPath();
            ctx.roundRect(x, rowY, width, LORA_ROW_HEIGHT - 3, 5);
            ctx.fill();
            ctx.strokeStyle = isRemote ? "#3d6a46" : "#3a3a3a";
            ctx.stroke();

            const midY = rowY + (LORA_ROW_HEIGHT - 3) / 2;
            const toggleX = x + 7;
            const toggleSize = 16;
            ctx.fillStyle = entry.on ? "#6fbf73" : "#555555";
            ctx.beginPath();
            ctx.roundRect(toggleX, midY - toggleSize / 2, toggleSize, toggleSize, 3);
            ctx.fill();

            const sourceX = x + 31;
            const sourceW = 52;
            ctx.fillStyle = isRemote ? "#27492f" : "#303030";
            ctx.beginPath();
            ctx.roundRect(sourceX, midY - 10, sourceW, 20, 4);
            ctx.fill();
            ctx.fillStyle = isRemote ? "#a6e2ae" : "#d0d0d0";
            ctx.textAlign = "center";
            ctx.font = "11px Arial";
            ctx.fillText(isRemote ? "URL" : "local", sourceX + sourceW / 2, midY);

            const removeX = x + width - REMOVE_BUTTON_SIZE - 6;
            const strengthClipX = removeX - 45;
            const strengthModelX = strengthClipX - 48;
            const nameX = sourceX + sourceW + 8;
            const nameW = strengthModelX - nameX - 10;
            ctx.fillStyle = entry.on ? (isRemote ? "#c8e6cc" : "#d5d5d5") : "#777777";
            ctx.textAlign = "left";
            const label = isRemote ? (entry.url || entry.lora || "remote LoRA") : (entry.lora || "select LoRA");
            ctx.fillText(truncateText(ctx, label, Math.max(20, nameW)), nameX, midY);

            ctx.textAlign = "center";
            ctx.fillStyle = "#dedede";
            ctx.fillText(Number(entry.strength ?? 1).toFixed(2), strengthModelX + 20, midY);
            const clipStrength = entry.strength_clip === null || entry.strength_clip === undefined
                ? entry.strength
                : entry.strength_clip;
            ctx.fillText(Number(clipStrength ?? 1).toFixed(2), strengthClipX + 20, midY);

            ctx.strokeStyle = this.hover?.index === index && this.hover?.part === "remove" ? "#ffffff" : "#888888";
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.moveTo(removeX + 4, midY - 4);
            ctx.lineTo(removeX + REMOVE_BUTTON_SIZE - 4, midY + 4);
            ctx.moveTo(removeX + REMOVE_BUTTON_SIZE - 4, midY - 4);
            ctx.lineTo(removeX + 4, midY + 4);
            ctx.stroke();

            this._hitAreas.push(
                { index, part: "toggle", x: toggleX, y: midY - toggleSize / 2, w: toggleSize, h: toggleSize },
                { index, part: "source", x: sourceX, y: midY - 10, w: sourceW, h: 20 },
                { index, part: "name", x: nameX, y: rowY, w: nameW, h: LORA_ROW_HEIGHT },
                { index, part: "strength", x: strengthModelX, y: rowY, w: 42, h: LORA_ROW_HEIGHT },
                { index, part: "strength_clip", x: strengthClipX, y: rowY, w: 42, h: LORA_ROW_HEIGHT },
                { index, part: "remove", x: removeX, y: midY - REMOVE_BUTTON_SIZE / 2, w: REMOVE_BUTTON_SIZE, h: REMOVE_BUTTON_SIZE },
            );
        }

        const buttonsY = currentY + this._entries.length * LORA_ROW_HEIGHT + SLOT_PADDING;
        const gap = SLOT_PADDING;
        const half = (width - gap) / 2;
        drawButton(ctx, x, buttonsY, half, BUTTON_HEIGHT, "add local LoRA", this.hover?.part === "add_local");
        drawButton(ctx, x + half + gap, buttonsY, half, BUTTON_HEIGHT, "add URL LoRA", this.hover?.part === "add_url", true);

        ctx.restore();

        this._addLocal = { x, y: buttonsY, w: half, h: BUTTON_HEIGHT };
        this._addUrl = { x: x + half + gap, y: buttonsY, w: half, h: BUTTON_HEIGHT };
    }

    hitTest(mouseX, mouseY) {
        for (const area of this._hitAreas || []) {
            if (mouseX >= area.x && mouseX <= area.x + area.w && mouseY >= area.y && mouseY <= area.y + area.h) {
                return area;
            }
        }
        if (
            this._addLocal &&
            mouseX >= this._addLocal.x &&
            mouseX <= this._addLocal.x + this._addLocal.w &&
            mouseY >= this._addLocal.y &&
            mouseY <= this._addLocal.y + this._addLocal.h
        ) {
            return { index: -1, part: "add_local" };
        }
        if (
            this._addUrl &&
            mouseX >= this._addUrl.x &&
            mouseX <= this._addUrl.x + this._addUrl.w &&
            mouseY >= this._addUrl.y &&
            mouseY <= this._addUrl.y + this._addUrl.h
        ) {
            return { index: -1, part: "add_url" };
        }
        return null;
    }

    mouse(event, pos, node) {
        const hit = this.hitTest(pos[0], pos[1]);
        if (event.type === "pointermove") {
            const changed = JSON.stringify(hit) !== JSON.stringify(this.hover);
            this.hover = hit;
            if (changed) {
                node.setDirtyCanvas(true, true);
            }
            return false;
        }
        if (event.type !== "pointerdown" || !hit) {
            return false;
        }

        const index = hit.index;
        if (hit.part === "add_local") {
            this.chooseLocal(event, null);
        } else if (hit.part === "add_url") {
            this.promptUrl(null);
        } else if (hit.part === "toggle") {
            this._entries[index].on = !this._entries[index].on;
        } else if (hit.part === "source") {
            this._entries[index].source = this._entries[index].source === "url" ? "local" : "url";
        } else if (hit.part === "name") {
            if (this._entries[index].source === "url") {
                this.promptUrl(index);
            } else {
                this.chooseLocal(event, index);
            }
        } else if (hit.part === "strength") {
            this.promptStrength(index, "strength");
        } else if (hit.part === "strength_clip") {
            this.promptStrength(index, "strength_clip");
        } else if (hit.part === "remove") {
            this.removeEntry(index);
        }
        node.setDirtyCanvas(true, true);
        return true;
    }

    serializeValue() {
        return this.value;
    }
}

function replaceWidget(node, widgetName, replacement) {
    const widget = node.widgets?.find((item) => item.name === widgetName);
    if (!widget) {
        return null;
    }
    const index = node.widgets.indexOf(widget);
    replacement.value = widget.value;
    node.widgets[index] = replacement;
    replacement.updateNodeSize?.();
    return replacement;
}

function installLoraUi(nodeType, nodeData) {
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
        const result = onNodeCreated?.apply(this, arguments);
        replaceWidget(this, "loras", new DreamKrateLoraListWidget(this, "loras", nodeData.input?.required?.loras));
        return result;
    };
}

app.registerExtension({
    name: "dreamkrate.api",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        const requiredInputs = nodeData.input?.required || {};
        if (
            nodeData.name?.startsWith("DreamKrate") &&
            requiredInputs.source &&
            requiredInputs.url &&
            requiredInputs.downloader &&
            requiredInputs.force_refresh
        ) {
            installSourceVisibilityUi(nodeType);
        }
        if (nodeData.name === "DreamKrateLoadImageICC") {
            installLoadImagePreviewUi(nodeType);
        }
        if (nodeData.name === "DreamKrateResizeSettings") {
            installAdvancedSettingsUi(nodeType);
        }
        if (nodeData.name === "DreamKrateLoadImageICC" || nodeData.name === "DreamKrateLoadVideo") {
            installCleanLoaderUi(nodeType);
        }
        if (nodeData.name === "DreamKratePowerLoraLoader") {
            installLoraUi(nodeType, nodeData);
        }
    },
});
