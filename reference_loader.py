import json
import math
import os
from dataclasses import dataclass
from urllib.parse import urlparse

import numpy as np
import torch
from PIL import Image, ImageOps

import folder_paths
import node_helpers
from comfy_api.latest import io

from .nodes import CATEGORY, IMAGE_EXTENSIONS, _download_cached, _file_sha256, _is_url


ReferenceSettings = io.Custom("DREAMKRATE_REFERENCE_SETTINGS")


def _sources(references):
    entries = json.loads(references)
    if not isinstance(entries, list):
        raise ValueError("References must be a JSON array of input filenames or URLs.")
    sources = []
    for i, entry in enumerate(entries, 1):
        if isinstance(entry, dict) and entry.get("enabled") is False:
            continue
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError(f"Reference {i} needs an input filename or URL.")
        entry = entry.strip()
        if _is_url(entry):
            if not urlparse(entry).hostname:
                raise ValueError(f"Invalid URL for reference {i}.")
            sources.append(entry)
        else:
            path = folder_paths.get_annotated_filepath(entry)
            if not folder_paths.is_within_directory(folder_paths.get_input_directory(), path) or not os.path.isfile(path):
                raise ValueError(f"Reference {i} is missing from ComfyUI/input: {entry}")
            sources.append(path)
    if not sources:
        raise ValueError("Add or enable at least one reference image.")
    return sources


def _dimensions(path):
    with node_helpers.pillow(Image.open, path) as image:
        if image.getexif().get(274) in (5, 6, 7, 8):
            return image.height, image.width
        return image.size


def _load_still(path, size):
    with node_helpers.pillow(Image.open, path) as image:
        image = node_helpers.pillow(ImageOps.exif_transpose, image)
        if image.mode == "I":
            image = image.point(lambda x: x / 255)
        image = image.convert("RGB")
        if image.size != size:
            image = image.resize(size, Image.Resampling.LANCZOS)
        return torch.from_numpy(np.array(image, dtype=np.float32)).div_(255).unsqueeze(0)


class DreamKrateReferenceLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="DreamKrateReferenceLoader",
            display_name="Reference Loader",
            category=f"{CATEGORY}/loaders",
            description="Load ordered stills. Connect images to Apply Reference Images or select one with Get Item From List (index 0 is first).",
            inputs=[
                io.String.Input("references", default="[]", dynamic_prompts=False),
                io.Autogrow.Input("settings", template=io.Autogrow.TemplatePrefix(
                    ReferenceSettings.Input("settings", optional=True), prefix="settings", min=0, max=100,
                ), optional=True),
            ],
            outputs=[io.Image.Output("images", is_output_list=True)],
        )

    @classmethod
    def fingerprint_inputs(cls, references, **kwargs):
        return [s if _is_url(s) else _file_sha256(s) for s in _sources(references)]

    @classmethod
    def execute(cls, references, settings=None):
        sources = _sources(references)
        paths = [
            _download_cached(s, "images", ".png", IMAGE_EXTENSIONS, downloader="python")[0] if _is_url(s) else s
            for s in sources
        ]
        sizes = [_dimensions(path) for path in paths]
        for key in sorted(settings or {}, key=lambda k: int(k.removeprefix("settings"))):
            sizes = settings[key].target_sizes(sizes)
        images = [_load_still(path, size) for path, size in zip(paths, sizes, strict=True)]
        return io.NodeOutput(images, ui={"reference_sizes": sizes})


def _fit_grid(width, height, budget):
    # Work in 32 px tiles. Cap both axes before rounding so even a small share fits.
    x = min(width, 256, 6 * height, math.floor(math.sqrt(budget * width / height)))
    y = min(height, 256, 6 * width, math.floor(math.sqrt(budget * height / width)))
    x = max(8, min(x, 6 * y, budget // 8))
    y = max(8, min(y, 6 * x, budget // x))
    return x, y


def _divide_tiles(demand, weights, total):
    # Redistribute excess from small sources, retaining at least one 8 x 8 grid per image.
    if sum(demand) <= total:
        return demand
    # Find the largest common multiplier that fits the budget after clamping.
    low, high = 0.0, float(total)
    for _ in range(40):
        scale = (low + high) / 2
        if sum(min(d, max(64, w * scale)) for d, w in zip(demand, weights)) <= total:
            low = scale
        else:
            high = scale
    return [min(d, max(64, int(w * low + 1e-7))) for d, w in zip(demand, weights)]


@dataclass(frozen=True)
class Ideogram46Budget:
    total: int
    split: dict

    def target_sizes(self, sizes):
        if len(sizes) * 64 > self.total:
            raise ValueError("Each reference needs at least 64 tokens. Increase the budget or disable some images.")
        grids = [(max(8, w // 32), max(8, h // 32)) for w, h in sizes]
        demand = [min(16384, w * h) for w, h in grids]
        mode = self.split["split"]
        result = []
        remaining = self.total
        if mode == "Lead priority":
            reserve = self.total * self.split["lead_percent"] // 100
            lead = min(16384, self.total - 64 * (len(grids) - 1), max(reserve, self.total - sum(demand[1:])))
            result.append(_fit_grid(*grids.pop(0), lead))
            remaining -= math.prod(result[0])
            demand.pop(0)
        weights = [self.split.get(f"image_{i+1}", 1) if mode == "Custom" else 1 for i in range(len(grids))]
        budgets = _divide_tiles(demand, weights, remaining)
        result.extend(_fit_grid(w, h, cap) for (w, h), cap in zip(grids, budgets))
        return [(w * 32, h * 32) for w, h in result]


class DreamKrateIdeogram46ReferenceSettings(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="DreamKrateIdeogram46ReferenceSettings",
            display_name="Ideogram V4.6 Reference Settings",
            category=f"{CATEGORY}/loaders",
            description="Split a reference resolution budget across enabled images. Custom weights control the first five. Additional references use one share each. Each token covers 32 × 32 pixels.",
            inputs=[
                io.Int.Input("total_tokens", default=20480, min=2048, max=20480, step=256),
                io.DynamicCombo.Input("split", options=[
                    io.DynamicCombo.Option("Lead priority", [
                        io.Int.Input("lead_percent", default=40, min=5, max=85,
                                     tooltip="Reserve this percentage for image 1. Small guides release unused tokens."),
                    ]),
                    io.DynamicCombo.Option("Equal", []),
                    io.DynamicCombo.Option("Custom", [
                        io.Int.Input(f"image_{i}", default=1, min=1, max=100,
                                     tooltip="Relative share by position. A value of 2 requests twice as many tokens as 1.")
                        for i in range(1, 6)
                    ]),
                ]),
            ],
            outputs=[ReferenceSettings.Output("settings")],
        )

    @classmethod
    def execute(cls, total_tokens, split):
        return io.NodeOutput(Ideogram46Budget(total_tokens, split))


class DreamKrateApplyReferenceImages(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="DreamKrateApplyReferenceImages",
            display_name="Apply Reference Images",
            category=f"{CATEGORY}/conditioning",
            description="Encode the full image list in order at its prepared resolutions for a single sampling pass.",
            is_input_list=True,
            inputs=[io.Conditioning.Input("positive"), io.Vae.Input("vae"), io.Image.Input("images")],
            outputs=[io.Conditioning.Output("conditioning")],
        )

    @classmethod
    def execute(cls, positive, vae, images):
        if len(positive) != 1 or len(vae) != 1:
            raise ValueError("Connect a single conditioning and VAE for the reference list.")
        latents = [vae[0].encode(image[..., :3]) for image in images]
        return io.NodeOutput(node_helpers.conditioning_set_values(positive[0], {"reference_latents": latents}, append=True))
