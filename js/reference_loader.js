import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const style = document.createElement("style");
style.textContent = `
.dk-refs { display:flex; flex-direction:column; gap:7px; padding:6px; box-sizing:border-box;
    font:13px system-ui; color:#e4e9ef; background:#1b222a; border-radius:9px; overflow:hidden; }
.dk-refs .tools, .dk-refs .row { display:flex; align-items:center; gap:5px; }
.dk-refs button, .dk-refs select { color:inherit; border:0; border-radius:5px; background:#35414f;
    height:29px; min-width:26px; padding:0 6px; cursor:pointer; font:inherit; }
.dk-refs .tools > * { flex:1; min-width:0; }
.dk-refs .tools button:first-child { background:#176a63; }
.dk-refs button:hover, .dk-refs select:hover { background:#486173; }
.dk-refs button:disabled { opacity:.28; cursor:default; }
.dk-refs .items { overflow-y:auto; overscroll-behavior:contain; flex:1; min-height:0; }
.dk-refs .empty { display:grid; place-content:center; height:100%; text-align:center;
    border:1px dashed #536475; border-radius:6px; color:#b5c3d0; line-height:1.75; }
.dk-refs .row { background:#27313c; border-radius:6px; margin-bottom:5px; padding:5px; cursor:grab; }
.dk-refs .row.off { opacity:.55; }
.dk-refs .row.over { box-shadow:inset 0 0 0 2px #72d9c9; }
.dk-refs .row img { object-fit:contain; width:64px; height:60px; background:#14191e; border-radius:4px; }
.dk-refs .info { flex:1; min-width:0; }
.dk-refs .info > * { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.dk-refs .meta, .dk-refs .status { color:#b0c2d2; font-size:12px; }
.dk-refs .status { text-align:center; }
.dk-refs .toggle { color:#92e3d5; font-weight:600; }
.dk-refs .error { color:#ffb5a2; }
`;
document.head.append(style);

let localFiles = [];
const isUrl = value => /^https?:\/\//i.test(value);

function element(tag, parent, className = "", text = "") {
    const el = document.createElement(tag);
    el.className = className;
    el.textContent = text;
    parent?.append(el);
    return el;
}

function button(parent, text, title, action) {
    const el = element("button", parent, "", text);
    el.type = "button";
    el.title = title;
    el.setAttribute("aria-label", title);
    el.onclick = action;
    return el;
}

function install(node) {
    const root = element("div", null, "dk-refs");
    const tools = element("div", root, "tools");
    const list = element("div", root, "items");
    const status = element("div", root, "status");
    let entries = [];
    let dragged = null;
    let pending = Promise.resolve();
    let uploading = 0;

    function change(next) {
        node.graph?.beforeChange();
        entries = next;
        render();
        node.graph?.afterChange();
        node.setDirtyCanvas(true, true);
    }

    function move(from, to) {
        if (from === to || to < 0 || to >= entries.length) return;
        const next = [...entries];
        next.splice(to, 0, ...next.splice(from, 1));
        change(next);
    }

    function render() {
        const scroll = list.scrollTop;
        list.replaceChildren();
        let count = 0;
        entries.forEach((value, i) => {
            const on = typeof value === "string";
            const src = on ? value : value.src;
            const row = element("div", list, on ? "row" : "row off");
            row.draggable = true;
            row.ondragstart = e => {
                dragged = i;
                e.dataTransfer.effectAllowed = "move";
                e.dataTransfer.setData("text/plain", String(i));
                e.stopPropagation();
            };
            row.ondragend = () => { dragged = null; };
            row.ondragover = e => {
                if (dragged !== null) {
                    e.preventDefault();
                    row.classList.add("over");
                }
            };
            row.ondragleave = () => row.classList.remove("over");
            row.ondrop = e => {
                if (dragged === null) return;
                e.preventDefault();
                e.stopPropagation();
                row.classList.remove("over");
                move(dragged, i);
                dragged = null;
            };
            button(row, on ? String(++count) : "–", on ? "Disable reference" : "Enable reference", () => {
                const next = [...entries];
                next[i] = on ? {src, enabled:false} : src;
                change(next);
            }).className = "toggle";
            const img = element("img", row);
            img.draggable = false;
            img.referrerPolicy = "no-referrer";
            const info = element("div", row, "info");
            const path = isUrl(src) ? src.split(/[?#]/)[0] : src;
            element("div", info, "", path.split("/").pop() || path).title = path;
            const meta = element("div", info, "meta", isUrl(src) ? "URL" : "Input");
            img.onload = () => { meta.textContent = img.naturalWidth + " × " + img.naturalHeight; };
            img.onerror = () => { meta.textContent = "Preview unavailable"; meta.classList.add("error"); };
            const last = src.lastIndexOf("/");
            img.src = isUrl(src) ? src : api.apiURL("/view?" + new URLSearchParams({
                type:"input", filename:src.slice(last + 1), subfolder:src.slice(0, Math.max(last, 0))
            }));
            button(row, "↑", "Move up", () => move(i, i-1)).disabled = !i;
            button(row, "↓", "Move down", () => move(i, i+1)).disabled = i === entries.length-1;
            button(row, "×", "Remove reference", () => change(entries.filter((_, j) => i !== j)));
        });
        if (!entries.length) element("div", list, "empty", "Drop images here or select this node and paste");
        list.scrollTop = scroll;
        status.classList.remove("error");
        status.textContent = count + " active  ·  Drag to reorder  ·  Click a number to toggle";
    }

    function upload(files) {
        const images = Array.from(files).filter(f => f.type.startsWith("image/"));
        if (!images.length) return false;
        uploading++;
        pending = pending.then(async () => {
            for (const file of images) {
                status.textContent = "Uploading " + file.name + "…";
                const data = new FormData();
                data.append("image", file, file.name);
                data.append("type", "input");
                const response = await api.fetchApi("/upload/image", {method:"POST", body:data});
                if (!response.ok) throw new Error("Upload failed for " + file.name);
                const {name, subfolder} = await response.json();
                const src = subfolder ? subfolder + "/" + name : name;
                if (!localFiles.includes(src)) localFiles.push(src);
                change([...entries, src]);
                list.scrollTop = list.scrollHeight;
            }
        }).catch(error => {
            status.textContent = error.message;
            status.classList.add("error");
        }).finally(() => uploading--);
        return true;
    }

    const picker = document.createElement("input");
    picker.type = "file";
    picker.multiple = true;
    picker.accept = "image/*";
    picker.onchange = () => { upload(picker.files); picker.value = ""; };
    button(tools, "+ Files", "Upload one or more files", () => picker.click());
    const select = element("select", tools);
    select.title = "Add from ComfyUI input";
    function refresh() {
        select.replaceChildren(new Option("+ Local", ""));
        for (const file of localFiles) if (file) select.add(new Option(file, file));
    }
    refresh();
    select.onpointerdown = refresh;
    select.onchange = () => {
        if (select.value) change([...entries, select.value]);
        select.value = "";
    };
    button(tools, "+ URL", "Add image URLs", () => {
        const input = window.prompt("Paste one or more image URLs separated by spaces");
        if (!input?.trim()) return;
        const urls = input.trim().split(/\s+/);
        if (!urls.every(url => isUrl(url) && URL.canParse(url))) {
            status.textContent = "Use an HTTP or HTTPS image URL.";
            status.classList.add("error");
            return;
        }
        change([...entries, ...urls]);
    });

    root.ondragover = e => { e.preventDefault(); e.stopPropagation(); };
    root.ondrop = e => {
        e.preventDefault();
        e.stopPropagation();
        upload(e.dataTransfer.files);
    };
    root.onwheel = e => e.stopPropagation();
    node.onDragOver = e => e.dataTransfer?.types.includes("Files");
    node.onDragDrop = e => upload(e.dataTransfer.files);
    node.previewMediaType = "image";
    node.pasteFiles = upload;

    const index = node.widgets.findIndex(w => w.name === "references");
    if (index >= 0) node.widgets.splice(index, 1);
    const widget = node.addDOMWidget("references", "dk-references", root, {
        serialize:true,
        getMinHeight:() => 210,
        getValue:() => JSON.stringify(entries),
        setValue:value => {
            entries = JSON.parse(value || "[]");
            render();
        }
    });
    widget.serializeValue = () => {
        if (uploading) return pending.then(() => JSON.stringify(entries));
        return JSON.stringify(entries);
    };
    render();
    node.setSize([420, 600]);
    const executed = node.onExecuted;
    node.onExecuted = function(message) {
        executed?.apply(this, arguments);
        const sizes = message.reference_sizes;
        if (!sizes) return;
        const rows = list.querySelectorAll(".row:not(.off) .meta");
        if (rows.length !== sizes.length) return;
        sizes.forEach(([w, h], i) => {
            rows[i].textContent = "Last run · " + w + " × " + h;
        });
    };
}

app.registerExtension({
    name:"dreamkrate.ReferenceLoader",
    beforeConfigureGraph(graph) {
        // Preserve the first connected settings link from workflows with auto-growing inputs.
        const removed = new Set();
        for (const node of graph.nodes ?? []) {
            if (node.type !== "DreamKrateReferenceLoader") continue;
            const inputs = node.inputs ?? [];
            const start = inputs.findIndex(i => i.name === "settings" && i.type === "COMFY_AUTOGROW_V3");
            if (start < 0) continue;
            const sockets = inputs.filter(i => i.name.startsWith("settings."));
            const links = sockets.map(i => i.link).filter(id => id != null);
            const first = links.shift() ?? null;
            for (const id of links) removed.add(id);
            inputs.splice(start, 1 + sockets.length, {
                name: "settings", type: "DREAMKRATE_REFERENCE_SETTINGS", shape: 7, link: first
            });
            if (first == null) continue;
            const link = graph.links.find(l => (l.id ?? l[0]) === first);
            if (Array.isArray(link)) link[4] = start;
            else if (link) link.target_slot = start;
        }
        if (!removed.size) return;
        graph.links = graph.links.filter(l => !removed.has(l.id ?? l[0]));
        for (const node of graph.nodes) {
            for (const output of node.outputs ?? []) {
                if (output.links) output.links = output.links.filter(id => !removed.has(id));
            }
        }
    },
    beforeRegisterNodeDef(nodeType, data) {
        if (data.name === "DreamKrateLoadImageICC") {
            localFiles = [...data.input.required.local_image[0]];
        }
        if (data.name !== "DreamKrateReferenceLoader") return;
        // Older workflows serialized one extra socket per reference.
        const configured = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function(...args) {
            const result = configured?.apply(this, args);
            while (this.outputs.length > 1 && !this.outputs.at(-1).links?.length) {
                this.removeOutput(this.outputs.length - 1);
            }
            return result;
        };
        const created = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function(...args) {
            const result = created?.apply(this, args);
            install(this);
            return result;
        };
    }
});
