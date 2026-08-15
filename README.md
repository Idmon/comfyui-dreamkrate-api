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
