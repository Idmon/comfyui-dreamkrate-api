# comfyui-dreamkrate-api

DreamKrate API node pack for ComfyUI.

## Nodes

- Load Image (ICC, Local or URL)
- Save Image (ICC)
- Preview Image (ICC)
- Load Latent (Local or URL)
- Load Video (Local or URL)
- Load Audio (Local or URL)
- Advanced Settings
- Power LoRA Loader (Local or URL)
- Reference Loader
- Ideogram V4.6 Reference Settings
- Apply Reference Images
- Reference Chain Conditioning
- Reference Chain Conditioning (Base64)

## API-friendly inputs

Image, video, audio, latent, and LoRA loading all support internal ComfyUI files and remote HTTP/HTTPS URLs. The audio loader accepts MP3 and WAV files. Reference Chain Conditioning is copied from ComfyUI-ReferenceChain and keeps its existing local-image, URL-image, upload, paste, and drag-drop behavior.

The loader nodes use a consistent source pattern:

- `source`: `local` or `url`
- `local_*`: internal ComfyUI file selector
- `url`: external URL used when `source` is `url`
- `downloader`: `auto`, `aria2`, `azcopy`, or `python`
- `force_refresh`: redownloads remote files instead of reusing the cache

Remote files are cached under `ComfyUI/input/dreamkrate_api/`.

Connect Advanced Settings to configure resizing and padding without cluttering the image and video loaders. It supports resizing by short edge, total pixel count, or megapixel limit; downscale-only, upscale-only, and bidirectional resize directions; canvas ratios of `1:1`, `3:4`, `4:3`, `16:9`, `9:16`, and `21:9`; placement, padding color, dimension divisibility, interpolation, and resize device. Padding works independently or after resizing.

## Reference Loader

Open `examples/Ideogram 4.6 - Reference Loader.json`. Add multiple files, select an existing input, drop files, paste an image with the node selected, or paste one or more HTTP(S) URLs into **+ URL**. Drag rows or use the arrows. Clicking a number toggles that row. Enabled images are numbered in order. Each file contributes its first frame, corrected for EXIF orientation.

Connect **images** to **Apply Reference Images** with positive conditioning and a VAE for a single sampling pass. This is a ComfyUI list of independent IMAGE tensors, so ordinary nodes run once for each item.

Extra references are optional. Leave the loader empty or disable every row to keep the incoming conditioning, including any original edit image. API prompts can omit `references` or send `"references": "[]"`.

For separate connections, wire **images** to the built-in **Get Item From List** node under **Utilities**. Use index 0 for the first enabled image, 1 for the second, and so on. Duplicate the selector for each position you need. Indices follow the enabled order and must exist when the workflow runs.

Each loader accepts one optional **settings** connection. Leave it disconnected to keep original dimensions. Use a separate loader for each model that needs different preprocessing. Older workflows keep the first connected settings node when opened. Ideogram V4.6 uses a 32 px grid, up to 16,384 tokens per image and 20,480 total by default. **Lead priority** reserves 40% for the first image and shares the remainder equally. **Equal** splits across every enabled row. **Custom** uses relative shares for positions 1–5, with one share per additional image. Small sources release unused tokens. Grid rounding may leave tokens unused. These settings control resolution only.

### API example

Send `references` as a JSON-encoded string. Local names are relative to ComfyUI/input. Remote URLs use the pack's image cache. Omit the settings link for unprocessed images. For older API prompts, rename `settings.settings0` to `settings` and remove any additional settings links.

```json
{
  "1": {
    "class_type": "DreamKrateReferenceLoader",
    "inputs": {
      "references": "[\"lead.png\",\"https://example.com/guide.png\"]",
      "settings": ["2", 0]
    }
  },
  "2": {
    "class_type": "DreamKrateIdeogram46ReferenceSettings",
    "inputs": {"total_tokens": 20480, "split": "Lead priority", "split.lead_percent": 40}
  }
}
```

Output 0 is the ordered list. An API selector for its first image is `{"class_type":"GetItemFromList","inputs":{"list":["1",0],"index":0}}`. Disabled entries are stored as `{"src":"guide.png","enabled":false}`.

## Power LoRA JSON contract

The Power LoRA widget serializes to the `loras` input as a JSON array. API callers can send the same JSON directly:

```json
[
  {
    "on": true,
    "source": "local",
    "lora": "my-style.safetensors",
    "strength": 1.0,
    "strength_clip": 1.0
  },
  {
    "on": true,
    "source": "url",
    "url": "https://example.com/my-remote-lora.safetensors",
    "strength": 0.8,
    "strength_clip": 0.8
  }
]
```

## Attribution

This pack includes adapted behavior and UI ideas from MIT-licensed node packs already present in this ComfyUI installation:

- ComfyUI-ICC-nodes
- ComfyUI-load-from-url
- rgthree-comfy
- ComfyUI-ReferenceChain

See `licenses/NOTICE.md`.
