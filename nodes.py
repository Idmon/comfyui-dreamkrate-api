import base64
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from io import BytesIO
from typing import Any
from urllib.parse import urlparse

import av
import numpy as np
import requests
import safetensors.torch
import torch
import torch.nn.functional as F
from PIL import Image, ImageOps, ImageSequence
from PIL.PngImagePlugin import PngInfo
from safetensors import safe_open

import comfy.sd
import comfy.utils
import folder_paths
import node_helpers
from comfy.cli_args import args
from .reference_chain import (
    ReferenceChainConditioning as OriginalReferenceChainConditioning,
    ReferenceChainConditioningBase64 as OriginalReferenceChainConditioningBase64,
)

try:
    import cv2
except Exception:
    cv2 = None

try:
    import comfy.model_management as model_management
except Exception:
    model_management = None

try:
    from tqdm import tqdm
except Exception:
    tqdm = None


CATEGORY = "DreamKrate API"
DOWNLOADER_CHOICES = ["auto", "aria2", "azcopy", "python"]
SOURCE_CHOICES = ["local", "url"]
RESIZE_MODE_CHOICES = ["Resize", "Total pixels", "Megapixel"]
RESIZE_DIRECTION_CHOICES = ["Downscale only", "Upscale only", "Both"]
UPSCALE_METHOD_CHOICES = ["lanczos", "nearest-exact", "bilinear", "area", "bicubic"]
PAD_METHOD_CHOICES = ["disabled", "pad", "pad_edge", "pad_edge_pixel", "crop", "pillarbox_blur", "total_pixels"]
PAD_ASPECT_RATIO_CHOICES = ["original", "1:1", "3:4", "4:3", "16:9", "9:16", "21:9"]
PAD_POSITION_CHOICES = ["center", "top", "bottom", "left", "right"]
CANVAS_FIT_METHODS = {"pad", "pad_edge", "pad_edge_pixel", "crop", "pillarbox_blur"}
RESIZE_DEVICE_CHOICES = ["cpu", "gpu"]
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif", ".avif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg"}
AUDIO_EXTENSIONS = {".mp3", ".wav"}
LATENT_EXTENSIONS = {".latent", ".safetensors"}
LORA_EXTENSIONS = {".safetensors", ".ckpt", ".pt", ".pt2", ".bin", ".pth", ".pkl", ".sft"}
_CACHE_HIT_RE = re.compile(r"\bHIT\b", re.I)


def _is_url(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower().startswith(("http://", "https://"))


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _input_files(extensions: set[str] | None = None, content_types: list[str] | None = None) -> list[str]:
    input_dir = folder_paths.get_input_directory()
    if not os.path.isdir(input_dir):
        return [""]

    files: list[str] = []
    for root, _dirs, names in os.walk(input_dir):
        for name in names:
            full_path = os.path.join(root, name)
            if not os.path.isfile(full_path):
                continue
            rel_path = os.path.relpath(full_path, input_dir).replace(os.sep, "/")
            ext = os.path.splitext(name)[1].lower()
            if extensions is not None and ext not in extensions:
                continue
            files.append(rel_path)

    if content_types:
        filtered = set(folder_paths.filter_files_content_types(files, content_types))
        if extensions:
            files = [f for f in files if f in filtered or os.path.splitext(f)[1].lower() in extensions]
        else:
            files = [f for f in files if f in filtered]

    return [""] + sorted(files)


def _safe_ext_from_url(url: str, default: str, allowed_extensions: set[str] | None = None) -> str:
    path = urlparse(url).path
    ext = os.path.splitext(path)[1].lower()
    if ext and (allowed_extensions is None or ext in allowed_extensions):
        return ext
    return default


def _cache_dir(kind: str) -> str:
    path = os.path.join(folder_paths.get_input_directory(), "dreamkrate_api", kind)
    os.makedirs(path, exist_ok=True)
    return path


def _edge_is_hot(url: str, timeout: float = 2.0) -> bool:
    try:
        response = requests.head(url, timeout=timeout, allow_redirects=True)
        if int(response.headers.get("Age", "0")) > 0:
            return True
        x_cache = response.headers.get("X-Cache") or response.headers.get("X-FD-Cache-Type", "")
        return bool(_CACHE_HIT_RE.search(x_cache))
    except Exception:
        return False


def _detect_downloader(url: str, preference: str = "auto") -> str:
    if preference != "auto":
        return preference
    if _edge_is_hot(url):
        return "python"
    if shutil.which("aria2c"):
        return "aria2"
    return "python"


def _download_python(url: str, dest: str, timeout: float = 60.0) -> None:
    headers = {"User-Agent": "ComfyUI DreamKrate API/1.0"}
    with requests.get(url, stream=True, timeout=timeout, headers=headers) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        with open(dest, "wb") as file:
            if tqdm is not None and total > 0:
                with tqdm(desc=os.path.basename(dest), total=total, unit="iB", unit_scale=True) as bar:
                    for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                        if chunk:
                            file.write(chunk)
                            bar.update(len(chunk))
            else:
                for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                    if chunk:
                        file.write(chunk)


def _download_aria2(url: str, dest: str) -> None:
    subprocess.run(
        [
            "aria2c",
            "-x16",
            "-s16",
            "-k8M",
            "--file-allocation=none",
            "--retry-wait=1",
            "--max-tries=5",
            "-o",
            os.path.basename(dest),
            "-d",
            os.path.dirname(dest),
            url,
        ],
        check=True,
    )


def _download_azcopy(url: str, dest: str) -> None:
    tmp_dir = tempfile.mkdtemp(prefix="dreamkrate_azcopy_", dir=os.path.dirname(dest))
    try:
        subprocess.run(["azcopy", "copy", url, tmp_dir, "--overwrite=true"], check=True)
        entries = [f for f in os.listdir(tmp_dir) if os.path.isfile(os.path.join(tmp_dir, f))]
        if not entries:
            raise RuntimeError("azcopy completed but no file was created")
        os.replace(os.path.join(tmp_dir, entries[0]), dest)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _download_cached(
    url: str,
    kind: str,
    default_ext: str,
    allowed_extensions: set[str] | None,
    downloader: str = "auto",
    force_refresh: bool = False,
) -> tuple[str, float, str]:
    if not _is_url(url):
        raise ValueError(f"Expected a URL, got: {url}")

    ext = _safe_ext_from_url(url, default_ext, allowed_extensions)
    target = os.path.join(_cache_dir(kind), hashlib.sha256(url.encode("utf-8")).hexdigest() + ext)
    if force_refresh and os.path.exists(target):
        os.remove(target)
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target, 0.0, "cached"

    tmp_target = target + ".part"
    if os.path.exists(tmp_target):
        os.remove(tmp_target)

    tool = _detect_downloader(url, downloader)
    start = time.time()
    try:
        if tool == "aria2":
            if not shutil.which("aria2c"):
                tool = "python"
                _download_python(url, tmp_target)
            else:
                _download_aria2(url, tmp_target)
        elif tool == "azcopy":
            if not shutil.which("azcopy"):
                tool = "python"
                _download_python(url, tmp_target)
            else:
                _download_azcopy(url, tmp_target)
        else:
            tool = "python"
            _download_python(url, tmp_target)
    except Exception:
        if tool in {"aria2", "azcopy"}:
            if os.path.exists(tmp_target):
                os.remove(tmp_target)
            tool = "python"
            _download_python(url, tmp_target)
        else:
            raise

    os.replace(tmp_target, target)
    return target, time.time() - start, tool


def _resolve_input_path(source: str, local_value: str, url: str, kind: str, default_ext: str,
                        allowed_extensions: set[str] | None, downloader: str, force_refresh: bool) -> str:
    if source == "url":
        path, seconds, tool = _download_cached(url, kind, default_ext, allowed_extensions, downloader, force_refresh)
        print(f"[DreamKrate API] Downloaded {kind} with {tool} in {seconds:.2f}s: {os.path.basename(path)}")
        return path

    if not local_value:
        raise ValueError("Select a local file or switch source to url")
    return folder_paths.get_annotated_filepath(local_value)


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _intermediate_dtype_device() -> tuple[torch.dtype, torch.device | str]:
    if model_management is None:
        return torch.float32, "cpu"
    try:
        return model_management.intermediate_dtype(), model_management.intermediate_device()
    except Exception:
        return torch.float32, "cpu"


def _snap_dimension(value: int, divisible_by: int) -> int:
    if divisible_by <= 1:
        return max(1, value)
    return max(divisible_by, math.floor(value / divisible_by + 0.5) * divisible_by)


def _floor_dimension(value: int, divisible_by: int) -> int:
    if divisible_by <= 1 or value < divisible_by:
        return max(1, value)
    return value - value % divisible_by


def _ceil_dimension(value: int, divisible_by: int) -> int:
    if divisible_by <= 1:
        return max(1, value)
    return max(divisible_by, math.ceil(value / divisible_by) * divisible_by)


def _resize_target_dimensions(
    width: int,
    height: int,
    resize_mode: str,
    short_edge: int,
    resize_direction: str,
    total_pixels: int,
    megapixels: float,
    divisible_by: int,
) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        raise ValueError("Media dimensions could not be read")

    megapixel_limit = None
    if resize_mode == "Resize":
        target_short_edge = _snap_dimension(short_edge, divisible_by)
        scale = target_short_edge / min(width, height)
    elif resize_mode == "Total pixels":
        scale = math.sqrt(total_pixels / (width * height))
    elif resize_mode == "Megapixel":
        megapixel_limit = megapixels * 1_000_000
        scale = math.sqrt(megapixel_limit / (width * height))
    else:
        raise ValueError(f"Unknown resize mode: {resize_mode}")

    if resize_direction == "Downscale only" and scale >= 1:
        return width, height
    if resize_direction == "Upscale only" and scale <= 1:
        return width, height

    scaled_width = width * scale
    scaled_height = height * scale
    if resize_mode == "Megapixel" and resize_direction == "Downscale only":
        if divisible_by > 1:
            return (
                max(divisible_by, math.floor(scaled_width / divisible_by) * divisible_by),
                max(divisible_by, math.floor(scaled_height / divisible_by) * divisible_by),
            )
        return max(1, math.floor(scaled_width)), max(1, math.floor(scaled_height))

    new_width, new_height = round(scaled_width), round(scaled_height)
    return _snap_dimension(new_width, divisible_by), _snap_dimension(new_height, divisible_by)


def _parse_pad_color(value: str) -> tuple[float, float, float]:
    color = value.strip()
    hex_value = color[1:] if color.startswith("#") else color
    if len(hex_value) in {3, 6} and all(char in "0123456789abcdefABCDEF" for char in hex_value):
        if len(hex_value) == 3:
            hex_value = "".join(char * 2 for char in hex_value)
        return tuple(int(hex_value[index:index + 2], 16) / 255.0 for index in (0, 2, 4))

    try:
        channels = [float(channel.strip()) for channel in color.split(",")]
    except ValueError as exc:
        raise ValueError("pad_color must be a hex color or three comma-separated RGB values") from exc
    if len(channels) != 3:
        raise ValueError("pad_color must contain exactly three RGB channels")
    if all(0 <= channel <= 1 for channel in channels):
        return tuple(channels)
    if not all(0 <= channel <= 255 for channel in channels):
        raise ValueError("pad_color RGB channels must be between 0 and 255")
    return tuple(channel / 255.0 for channel in channels)


def _fit_target_dimensions(
    width: int,
    height: int,
    aspect_ratio: str,
    pad_method: str,
    divisible_by: int,
) -> tuple[int, int]:
    target_width, target_height = width, height
    if aspect_ratio != "original":
        ratio_width, ratio_height = (int(value) for value in aspect_ratio.split(":"))
        ratio = ratio_width / ratio_height
        if pad_method == "crop":
            if width / height > ratio:
                target_width = math.floor(height * ratio)
            else:
                target_height = math.floor(width / ratio)
        elif width / height > ratio:
            target_height = math.ceil(width / ratio)
        else:
            target_width = math.ceil(height * ratio)

    snap = _floor_dimension if pad_method == "crop" else _ceil_dimension
    return snap(target_width, divisible_by), snap(target_height, divisible_by)


def _resize_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    result = {
        "resize": False,
        "resize_direction": "Downscale only",
        "resize_mode": "Resize",
        "short_edge": 720,
        "total_pixels": 1000000,
        "megapixels": 1.0,
        "upscale_method": "lanczos",
        "pad_method": "disabled",
        "pad_aspect_ratio": "original",
        "pad_position": "center",
        "pad_color": (0.0, 0.0, 0.0),
        "divisible_by": 0,
        "device": "cpu",
    }
    if settings is not None:
        result.update(settings)
    return result


def _resize_compute_device(device: str, upscale_method: str) -> torch.device:
    if device == "cpu":
        return torch.device("cpu")
    if upscale_method == "lanczos":
        raise ValueError("Lanczos resizing is CPU-only; choose another method or set device to cpu")
    if model_management is None:
        raise RuntimeError("ComfyUI model management is required for GPU resizing")
    return model_management.get_torch_device()


def _upscale_image(image: torch.Tensor, width: int, height: int, method: str) -> torch.Tensor:
    if image.shape[2] == width and image.shape[1] == height:
        return image
    return comfy.utils.common_upscale(image.movedim(-1, 1), width, height, method, "disabled").movedim(1, -1)


def _upscale_mask(mask: torch.Tensor, width: int, height: int, method: str) -> torch.Tensor:
    if mask.shape[2] == width and mask.shape[1] == height:
        return mask
    if method == "lanczos":
        return comfy.utils.common_upscale(
            mask.unsqueeze(1).repeat(1, 3, 1, 1), width, height, method, "disabled"
        )[:, 0]
    return comfy.utils.common_upscale(mask.unsqueeze(1), width, height, method, "disabled").squeeze(1)


def _gaussian_blur(image: torch.Tensor, sigma: float) -> torch.Tensor:
    radius = max(1, int(3 * sigma))
    positions = torch.arange(-radius, radius + 1, device=image.device, dtype=image.dtype)
    kernel = torch.exp(-(positions * positions) / (2 * sigma * sigma))
    kernel /= kernel.sum()
    channels = image.shape[1]
    horizontal = kernel.view(1, 1, 1, -1).repeat(channels, 1, 1, 1)
    vertical = kernel.view(1, 1, -1, 1).repeat(channels, 1, 1, 1)
    image = F.pad(image, (radius, radius, 0, 0), mode="replicate")
    image = F.conv2d(image, horizontal, groups=channels)
    image = F.pad(image, (0, 0, radius, radius), mode="replicate")
    return F.conv2d(image, vertical, groups=channels)


def _pad_image(
    image: torch.Tensor,
    source: torch.Tensor,
    target_width: int,
    target_height: int,
    left: int,
    right: int,
    top: int,
    bottom: int,
    pad_method: str,
    pad_color: tuple[float, float, float],
) -> torch.Tensor:
    batch, height, width, channels = image.shape
    if pad_method == "pad_edge_pixel":
        return F.pad(image.movedim(-1, 1), (left, right, top, bottom), mode="replicate").movedim(1, -1)

    if pad_method == "pillarbox_blur":
        source_width, source_height = source.shape[2], source.shape[1]
        scale = max(target_width / source_width, target_height / source_height)
        background_width = max(target_width, round(source_width * scale))
        background_height = max(target_height, round(source_height * scale))
        background = _upscale_image(source, background_width, background_height, "bilinear")
        x = (background_width - target_width) // 2
        y = (background_height - target_height) // 2
        background = background[:, y:y + target_height, x:x + target_width]
        background = _gaussian_blur(background.movedim(-1, 1), max(1.0, 0.006 * min(target_width, target_height)))
        background = torch.clamp(background.movedim(1, -1) * 0.35, 0.0, 1.0)
        background[:, top:top + height, left:left + width] = image
        return background

    output = torch.empty(
        (batch, target_height, target_width, channels), dtype=image.dtype, device=image.device
    )
    if pad_method == "pad_edge":
        top_color = image[:, 0].mean(dim=1)
        bottom_color = image[:, -1].mean(dim=1)
        left_color = image[:, :, 0].mean(dim=1)
        right_color = image[:, :, -1].mean(dim=1)
        output[:] = image.mean(dim=(1, 2), keepdim=True)
        if top:
            output[:, :top] = top_color[:, None, None]
        if bottom:
            output[:, target_height - bottom:] = bottom_color[:, None, None]
        if left:
            output[:, top:top + height, :left] = left_color[:, None, None]
        if right:
            output[:, top:top + height, target_width - right:] = right_color[:, None, None]
    else:
        color = torch.tensor(pad_color, dtype=image.dtype, device=image.device)
        output[:] = color[:channels]
    output[:, top:top + height, left:left + width] = image
    return output


def _resize_media_tensor(
    image: torch.Tensor,
    mask: torch.Tensor | None,
    target_width: int,
    target_height: int,
    settings: dict[str, Any],
    content_width: int | None = None,
    content_height: int | None = None,
) -> tuple[torch.Tensor, torch.Tensor | None]:
    original_device = image.device
    source_height, source_width = image.shape[1], image.shape[2]
    method = settings["upscale_method"]
    pad_method = settings["pad_method"]
    compute_device = _resize_compute_device(settings["device"], method)
    image = image.to(compute_device)
    content_width = target_width if content_width is None else content_width
    content_height = target_height if content_height is None else content_height

    placeholder_mask = mask is not None and mask.shape[-2:] == (64, 64) and (source_height, source_width) != (64, 64)
    working_mask = None if placeholder_mask or mask is None else mask.to(compute_device)

    if pad_method in {"disabled", "total_pixels"}:
        output = _upscale_image(image, target_width, target_height, method)
        output_mask = None if working_mask is None else _upscale_mask(working_mask, target_width, target_height, method)
    elif pad_method == "crop":
        output = _upscale_image(image, content_width, content_height, method)
        if settings["pad_position"] == "left":
            x = 0
        elif settings["pad_position"] == "right":
            x = content_width - target_width
        else:
            x = (content_width - target_width) // 2
        if settings["pad_position"] == "top":
            y = 0
        elif settings["pad_position"] == "bottom":
            y = content_height - target_height
        else:
            y = (content_height - target_height) // 2
        output = output[:, y:y + target_height, x:x + target_width]
        if working_mask is None:
            output_mask = None
        else:
            output_mask = _upscale_mask(working_mask, content_width, content_height, method)
            output_mask = output_mask[:, y:y + target_height, x:x + target_width]
    else:
        resized = _upscale_image(image, content_width, content_height, method)
        extra_width = target_width - content_width
        extra_height = target_height - content_height
        if settings["pad_position"] == "left":
            left, right = 0, extra_width
        elif settings["pad_position"] == "right":
            left, right = extra_width, 0
        else:
            left = extra_width // 2
            right = extra_width - left
        if settings["pad_position"] == "top":
            top, bottom = 0, extra_height
        elif settings["pad_position"] == "bottom":
            top, bottom = extra_height, 0
        else:
            top = extra_height // 2
            bottom = extra_height - top
        if left or right or top or bottom:
            output = _pad_image(
                resized, image, target_width, target_height, left, right, top, bottom,
                pad_method, settings["pad_color"]
            )
        else:
            output = resized
        if working_mask is None:
            if left or right or top or bottom:
                content_mask = torch.zeros(
                    (image.shape[0], content_height, content_width), dtype=image.dtype, device=compute_device
                )
                output_mask = F.pad(content_mask, (left, right, top, bottom), value=1.0)
            else:
                output_mask = None
        else:
            content_mask = _upscale_mask(working_mask, content_width, content_height, method)
            output_mask = F.pad(content_mask, (left, right, top, bottom), mode="replicate")

    if output_mask is None and placeholder_mask:
        output_mask = mask
    return output.to(original_device), None if output_mask is None else output_mask.to(original_device)


def _pil_to_tensor_mask_icc(img: Image.Image) -> tuple[torch.Tensor, torch.Tensor, bytes | None]:
    dtype, device = _intermediate_dtype_device()
    icc_profile = img.info.get("icc_profile", None)
    output_images = []
    output_masks = []
    width = None
    height = None
    excluded_formats = {"MPO"}

    for frame in ImageSequence.Iterator(img):
        frame = node_helpers.pillow(ImageOps.exif_transpose, frame)
        if frame.mode == "I":
            frame = frame.point(lambda value: value * (1 / 255))
        image = frame.convert("RGB")

        if not output_images:
            width, height = image.size
        if image.size[0] != width or image.size[1] != height:
            continue

        image_np = np.array(image).astype(np.float32) / 255.0
        image_tensor = torch.from_numpy(image_np)[None,]
        if "A" in frame.getbands():
            mask_np = np.array(frame.getchannel("A")).astype(np.float32) / 255.0
            mask_tensor = 1.0 - torch.from_numpy(mask_np)
        else:
            mask_tensor = torch.zeros((64, 64), dtype=torch.float32, device="cpu")

        output_images.append(image_tensor.to(dtype=dtype))
        output_masks.append(mask_tensor.unsqueeze(0).to(dtype=dtype))

    if not output_images:
        raise ValueError("No valid image frames were loaded")

    if len(output_images) > 1 and img.format not in excluded_formats:
        output_image = torch.cat(output_images, dim=0)
        output_mask = torch.cat(output_masks, dim=0)
    else:
        output_image = output_images[0]
        output_mask = output_masks[0]

    return output_image.to(device=device, dtype=dtype), output_mask.to(device=device, dtype=dtype), icc_profile


def _validate_local_input(source: str, local_value: str, url: str, label: str) -> bool | str:
    if source == "url":
        if not _is_url(url):
            return f"Invalid {label} URL: {url}"
        return True
    if not local_value:
        return f"Select a local {label} file or switch source to url"
    if not folder_paths.exists_annotated_filepath(local_value):
        return f"Invalid {label} file: {local_value}"
    return True


class DreamKrateResizeSettings:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "upscale_method": (UPSCALE_METHOD_CHOICES, {"default": "lanczos"}),
                "divisible_by": ("INT", {"default": 0, "min": 0, "max": 512, "step": 1}),
                "pad_method": (PAD_METHOD_CHOICES, {"default": "disabled"}),
                "pad_color": (
                    "STRING",
                    {
                        "default": "0, 0, 0",
                        "multiline": False,
                        "tooltip": "Hex (#RRGGBB or #RGB) or comma-separated RGB values.",
                    },
                ),
                "device": (RESIZE_DEVICE_CHOICES, {"default": "cpu"}),
            },
            "optional": {
                "pad_aspect_ratio": (
                    PAD_ASPECT_RATIO_CHOICES,
                    {"default": "original", "tooltip": "Canvas aspect ratio used by padding or crop."},
                ),
                "pad_position": (
                    PAD_POSITION_CHOICES,
                    {"default": "center", "tooltip": "Image alignment inside the padded or cropped canvas."},
                ),
                "resize": ("BOOLEAN", {"default": False}),
                "resize_direction": (RESIZE_DIRECTION_CHOICES, {"default": "Downscale only"}),
                "resize_mode": (RESIZE_MODE_CHOICES, {"default": "Resize"}),
                "short_edge": ("INT", {"default": 720, "min": 1, "max": 16384, "step": 1}),
                "total_pixels": ("INT", {"default": 1000000, "min": 1, "max": 1000000000, "step": 1}),
                "megapixels": ("FLOAT", {"default": 1.0, "min": 0.001, "max": 1000.0, "step": 0.001}),
            },
        }

    CATEGORY = f"{CATEGORY}/settings"
    RETURN_TYPES = ("DREAMKRATE_RESIZE_SETTINGS",)
    RETURN_NAMES = ("settings",)
    FUNCTION = "build"

    def build(
        self,
        upscale_method,
        pad_method,
        pad_color,
        divisible_by,
        device,
        pad_aspect_ratio="original",
        pad_position="center",
        resize=False,
        resize_direction="Downscale only",
        resize_mode="Resize",
        short_edge=720,
        total_pixels=1000000,
        megapixels=1.0,
    ):
        return ({
            "resize": resize,
            "resize_direction": resize_direction,
            "resize_mode": resize_mode,
            "short_edge": short_edge,
            "total_pixels": total_pixels,
            "megapixels": megapixels,
            "upscale_method": upscale_method,
            "pad_method": pad_method,
            "pad_aspect_ratio": pad_aspect_ratio,
            "pad_position": pad_position,
            "pad_color": _parse_pad_color(pad_color),
            "divisible_by": divisible_by,
            "device": device,
        },)

    @classmethod
    def VALIDATE_INPUTS(cls, pad_color, **kwargs):
        try:
            _parse_pad_color(pad_color)
        except ValueError as exc:
            return str(exc)
        return True


class DreamKrateLoadImageICC:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (SOURCE_CHOICES, {"default": "local"}),
                "local_image": (_input_files(IMAGE_EXTENSIONS, ["image"]), {"image_upload": True}),
                "url": ("STRING", {"default": "", "multiline": False}),
                "resize": ("BOOLEAN", {"default": False}),
                "resize_direction": (RESIZE_DIRECTION_CHOICES, {"default": "Downscale only"}),
                "resize_mode": (RESIZE_MODE_CHOICES, {"default": "Resize"}),
                "short_edge": ("INT", {"default": 720, "min": 1, "max": 16384, "step": 1}),
                "total_pixels": ("INT", {"default": 1000000, "min": 1, "max": 1000000000, "step": 1}),
                "megapixels": ("FLOAT", {"default": 1.0, "min": 0.001, "max": 1000.0, "step": 0.001}),
                "downloader": (DOWNLOADER_CHOICES, {"default": "auto"}),
                "force_refresh": ("BOOLEAN", {"default": False}),
            },
            "optional": {
                "advanced_settings": ("DREAMKRATE_RESIZE_SETTINGS",),
            },
        }

    CATEGORY = f"{CATEGORY}/loaders"
    RETURN_TYPES = ("IMAGE", "MASK", "ICC_PROFILE")
    RETURN_NAMES = ("image", "mask", "icc_profile")
    FUNCTION = "load_image"

    def load_image(
        self,
        source,
        local_image,
        url,
        resize=False,
        resize_direction="Downscale only",
        resize_mode="Resize",
        short_edge=720,
        total_pixels=1000000,
        megapixels=1.0,
        downloader="auto",
        force_refresh=False,
        advanced_settings=None,
    ):
        image_path = _resolve_input_path(
            source, local_image, url, "images", ".png", IMAGE_EXTENSIONS, downloader, force_refresh
        )
        img = node_helpers.pillow(Image.open, image_path)
        image, mask, icc_profile = _pil_to_tensor_mask_icc(img)
        settings = _resize_settings(advanced_settings)
        if advanced_settings is not None:
            resize = settings["resize"]
            resize_direction = settings["resize_direction"]
            resize_mode = settings["resize_mode"]
            short_edge = settings["short_edge"]
            total_pixels = settings["total_pixels"]
            megapixels = settings["megapixels"]
        fit_canvas = settings["pad_method"] in CANVAS_FIT_METHODS
        if resize or fit_canvas:
            content_width, content_height = image.shape[2], image.shape[1]
            if resize:
                content_width, content_height = _resize_target_dimensions(
                    content_width, content_height, resize_mode, short_edge, resize_direction,
                    total_pixels, megapixels, settings["divisible_by"]
                )
            target_width, target_height = content_width, content_height
            if fit_canvas:
                target_width, target_height = _fit_target_dimensions(
                    content_width, content_height, settings["pad_aspect_ratio"],
                    settings["pad_method"], settings["divisible_by"]
                )
            image, mask = _resize_media_tensor(
                image, mask, target_width, target_height, settings, content_width, content_height
            )
        return image, mask, icc_profile

    @classmethod
    def IS_CHANGED(cls, source, local_image, url, **kwargs):
        if source == "url":
            return str(time.time()) if kwargs.get("force_refresh") else hashlib.sha256(url.encode("utf-8")).hexdigest()
        image_path = folder_paths.get_annotated_filepath(local_image)
        return _file_sha256(image_path) if os.path.exists(image_path) else ""

    @classmethod
    def VALIDATE_INPUTS(cls, source, local_image, url, downloader="auto", force_refresh=False):
        return _validate_local_input(source, local_image, url, "image")


class DreamKrateSaveImageICC:
    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"
        self.prefix_append = ""
        self.compress_level = 4

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"tooltip": "The images to save."}),
                "icc_profile": ("ICC_PROFILE", {"tooltip": "The ICC profile to write into the PNG."}),
                "filename_prefix": (
                    "STRING",
                    {
                        "default": "DreamKrate",
                        "tooltip": "Prefix for the saved file. ComfyUI date and node format tokens are supported.",
                    },
                ),
            },
            "hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"},
        }

    RETURN_TYPES = ()
    FUNCTION = "save_images"
    OUTPUT_NODE = True
    CATEGORY = f"{CATEGORY}/image"

    def save_images(self, images, icc_profile=None, filename_prefix="DreamKrate", prompt=None, extra_pnginfo=None):
        filename_prefix += self.prefix_append
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[0]
        )
        results = []
        extra_save_args = {}
        if icc_profile is not None:
            extra_save_args["icc_profile"] = icc_profile

        for batch_number, image in enumerate(images):
            image_np = 255.0 * image.cpu().numpy()
            img = Image.fromarray(np.clip(image_np, 0, 255).astype(np.uint8))
            metadata = None
            if not args.disable_metadata:
                metadata = PngInfo()
                if prompt is not None:
                    metadata.add_text("prompt", json.dumps(prompt))
                if extra_pnginfo is not None:
                    for key in extra_pnginfo:
                        metadata.add_text(key, json.dumps(extra_pnginfo[key]))

            filename_with_batch_num = filename.replace("%batch_num%", str(batch_number))
            file = f"{filename_with_batch_num}_{counter:05}_.png"
            img.save(
                os.path.join(full_output_folder, file),
                pnginfo=metadata,
                compress_level=self.compress_level,
                **extra_save_args,
            )
            results.append({"filename": file, "subfolder": subfolder, "type": self.type})
            counter += 1

        return {"ui": {"images": results}}


class DreamKratePreviewImageICC(DreamKrateSaveImageICC):
    def __init__(self):
        self.output_dir = folder_paths.get_temp_directory()
        self.type = "temp"
        self.prefix_append = "_temp_" + "".join(random.choice("abcdefghijklmnopqrstupvxyz") for _ in range(5))
        self.compress_level = 1

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "icc_profile": ("ICC_PROFILE", {"tooltip": "The ICC profile to write into the preview PNG."}),
            },
            "hidden": {"prompt": "PROMPT", "extra_pnginfo": "EXTRA_PNGINFO"},
        }


class DreamKrateLoadLatent:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (SOURCE_CHOICES, {"default": "local"}),
                "local_latent": (_input_files(LATENT_EXTENSIONS),),
                "url": ("STRING", {"default": "", "multiline": False}),
                "downloader": (DOWNLOADER_CHOICES, {"default": "auto"}),
                "force_refresh": ("BOOLEAN", {"default": False}),
                "respect_scaling_header": ("BOOLEAN", {"default": True}),
            }
        }

    CATEGORY = f"{CATEGORY}/loaders"
    RETURN_TYPES = ("LATENT",)
    FUNCTION = "load"

    def _read_metadata(self, path: str) -> dict[str, str]:
        try:
            with safe_open(path, framework="pt", device="cpu") as file:
                return file.metadata() or {}
        except Exception:
            return {}

    def _load_latent_from_path(self, latent_path: str, respect_scaling_header: bool = True):
        data = safetensors.torch.load_file(latent_path, device="cpu")
        multiplier = 1.0
        if respect_scaling_header and "latent_format_version_0" not in data:
            multiplier = 1.0 / 0.18215

        if "latent_tensor" in data:
            samples_tensor = data["latent_tensor"].float() * multiplier
        else:
            tensor_keys = [key for key, tensor in data.items() if isinstance(tensor, torch.Tensor) and tensor.ndim == 4]
            if not tensor_keys:
                raise RuntimeError("No latent_tensor or suitable 4D tensor was found in the latent file")
            samples_tensor = data[tensor_keys[0]].float() * multiplier

        state_info = {}
        prefix = "state_info__"
        for key, tensor in data.items():
            if isinstance(tensor, torch.Tensor) and key.startswith(prefix):
                state_info[key[len(prefix):]] = tensor

        metadata = self._read_metadata(latent_path)
        if "state_info_json" in metadata:
            try:
                for key, value in json.loads(metadata["state_info_json"]).items():
                    state_info.setdefault(key, value)
            except Exception:
                pass

        samples = {"samples": samples_tensor}
        if state_info:
            samples["state_info"] = state_info
        return samples

    def load(self, source, local_latent, url, downloader="auto", force_refresh=False, respect_scaling_header=True):
        latent_path = _resolve_input_path(
            source, local_latent, url, "latents", ".latent", LATENT_EXTENSIONS, downloader, force_refresh
        )
        return (self._load_latent_from_path(latent_path, respect_scaling_header),)

    @classmethod
    def IS_CHANGED(cls, source, local_latent, url, downloader="auto", force_refresh=False, respect_scaling_header=True):
        if source == "url":
            return str(time.time()) if force_refresh else hashlib.sha256(url.encode("utf-8")).hexdigest()
        latent_path = folder_paths.get_annotated_filepath(local_latent)
        return _file_sha256(latent_path) if os.path.exists(latent_path) else ""

    @classmethod
    def VALIDATE_INPUTS(cls, source, local_latent, url, downloader="auto", force_refresh=False, respect_scaling_header=True):
        return _validate_local_input(source, local_latent, url, "latent")


class DreamKrateLoadVideo:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (SOURCE_CHOICES, {"default": "local"}),
                "local_video": (_input_files(VIDEO_EXTENSIONS, ["video"]), {"video_upload": True}),
                "url": ("STRING", {"default": "", "multiline": False}),
                "force_fps": ("INT", {"default": 0, "min": 0, "max": 240, "step": 1}),
                "resize": ("BOOLEAN", {"default": False}),
                "resize_direction": (RESIZE_DIRECTION_CHOICES, {"default": "Downscale only"}),
                "resize_mode": (RESIZE_MODE_CHOICES, {"default": "Resize"}),
                "short_edge": ("INT", {"default": 720, "min": 1, "max": 16384, "step": 1}),
                "total_pixels": ("INT", {"default": 1000000, "min": 1, "max": 1000000000, "step": 1}),
                "megapixels": ("FLOAT", {"default": 1.0, "min": 0.001, "max": 1000.0, "step": 0.001}),
                "frame_load_cap": ("INT", {"default": 0, "min": 0, "max": 1000000, "step": 1}),
                "skip_first_frames": ("INT", {"default": 0, "min": 0, "max": 1000000, "step": 1}),
                "select_every_nth": ("INT", {"default": 1, "min": 1, "max": 1000000, "step": 1}),
                "downloader": (DOWNLOADER_CHOICES, {"default": "auto"}),
                "force_refresh": ("BOOLEAN", {"default": False}),
            },
            "optional": {
                "advanced_settings": ("DREAMKRATE_RESIZE_SETTINGS",),
            },
        }

    CATEGORY = f"{CATEGORY}/loaders"
    RETURN_TYPES = ("IMAGE", "INT", "VHS_VIDEOINFO")
    RETURN_NAMES = ("frames", "frame_count", "video_info")
    FUNCTION = "load_video"

    def load_video(
        self,
        source,
        local_video,
        url,
        force_fps,
        resize,
        resize_direction,
        resize_mode,
        short_edge,
        total_pixels,
        megapixels,
        frame_load_cap,
        skip_first_frames,
        select_every_nth,
        downloader="auto",
        force_refresh=False,
        advanced_settings=None,
    ):
        if cv2 is None:
            raise RuntimeError("opencv-python is required to load video files")

        video_path = _resolve_input_path(
            source, local_video, url, "videos", ".mp4", VIDEO_EXTENSIONS, downloader, force_refresh
        )
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            raise ValueError(f"Could not open video: {video_path}")

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if width <= 0 or height <= 0:
            cap.release()
            raise ValueError("Video dimensions could not be read")
        duration = total_frames / fps if fps else 0
        settings = _resize_settings(advanced_settings)
        if advanced_settings is not None:
            resize = settings["resize"]
            resize_direction = settings["resize_direction"]
            resize_mode = settings["resize_mode"]
            short_edge = settings["short_edge"]
            total_pixels = settings["total_pixels"]
            megapixels = settings["megapixels"]
        if resize:
            content_width, content_height = _resize_target_dimensions(
                width, height, resize_mode, short_edge, resize_direction,
                total_pixels, megapixels, settings["divisible_by"]
            )
        else:
            content_width, content_height = width, height
        fit_canvas = settings["pad_method"] in CANVAS_FIT_METHODS
        if fit_canvas:
            new_width, new_height = _fit_target_dimensions(
                content_width, content_height, settings["pad_aspect_ratio"],
                settings["pad_method"], settings["divisible_by"]
            )
        else:
            new_width, new_height = content_width, content_height

        auto_stride = 1
        if fps and force_fps > 0 and fps > force_fps:
            auto_stride = max(1, int(round(fps / force_fps)))
        stride = max(1, select_every_nth, auto_stride)
        loaded_fps = fps / stride if fps else 0

        frames = []
        source_index = -1
        loaded_count = 0
        dtype, device = _intermediate_dtype_device()

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            source_index += 1
            if source_index < skip_first_frames:
                continue
            if (source_index - skip_first_frames) % stride != 0:
                continue

            frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            frame_tensor = torch.from_numpy(frame).float().unsqueeze(0) / 255.0
            if resize or fit_canvas:
                frame_tensor, _ = _resize_media_tensor(
                    frame_tensor, None, new_width, new_height, settings, content_width, content_height
                )
            frames.append(frame_tensor[0])
            loaded_count += 1

            if frame_load_cap > 0 and loaded_count >= frame_load_cap:
                break

        cap.release()
        if not frames:
            raise ValueError("No frames were loaded from the video")

        frame_tensor = torch.stack(frames).to(device=device, dtype=dtype)
        loaded_duration = loaded_count / loaded_fps if loaded_fps else 0
        video_info = {
            "source_fps": fps,
            "source_frame_count": total_frames,
            "source_duration": duration,
            "source_width": width,
            "source_height": height,
            "loaded_fps": loaded_fps,
            "loaded_frame_count": loaded_count,
            "loaded_duration": loaded_duration,
            "loaded_width": new_width,
            "loaded_height": new_height,
            "source_path": video_path,
        }
        return frame_tensor, loaded_count, video_info

    @classmethod
    def IS_CHANGED(cls, source, local_video, url, **kwargs):
        if source == "url":
            return str(time.time()) if kwargs.get("force_refresh") else hashlib.sha256(url.encode("utf-8")).hexdigest()
        video_path = folder_paths.get_annotated_filepath(local_video)
        return _file_sha256(video_path) if os.path.exists(video_path) else ""

    @classmethod
    def VALIDATE_INPUTS(cls, source, local_video, url, **kwargs):
        return _validate_local_input(source, local_video, url, "video")


class DreamKrateLoadAudio:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (SOURCE_CHOICES, {"default": "local"}),
                "local_audio": (_input_files(AUDIO_EXTENSIONS, ["audio"]), {"audio_upload": True}),
                "url": ("STRING", {"default": "", "multiline": False}),
                "downloader": (DOWNLOADER_CHOICES, {"default": "auto"}),
                "force_refresh": ("BOOLEAN", {"default": False}),
            }
        }

    CATEGORY = f"{CATEGORY}/loaders"
    RETURN_TYPES = ("AUDIO",)
    RETURN_NAMES = ("audio",)
    FUNCTION = "load_audio"

    def load_audio(self, source, local_audio, url, downloader="auto", force_refresh=False):
        audio_path = _resolve_input_path(
            source, local_audio, url, "audio", ".mp3", AUDIO_EXTENSIONS, downloader, force_refresh
        )

        with av.open(audio_path) as container:
            if not container.streams.audio:
                raise ValueError("No audio stream was found in the file")

            stream = container.streams.audio[0]
            sample_rate = stream.codec_context.sample_rate
            channel_count = stream.channels
            frames = []
            for frame in container.decode(streams=stream.index):
                waveform = torch.from_numpy(frame.to_ndarray())
                if waveform.shape[0] != channel_count:
                    waveform = waveform.view(-1, channel_count).t()
                frames.append(waveform)

        if not frames:
            raise ValueError("No audio frames were decoded from the file")

        waveform = torch.cat(frames, dim=1)
        if not waveform.dtype.is_floating_point:
            if waveform.dtype == torch.int16:
                waveform = waveform.float() / (2 ** 15)
            elif waveform.dtype == torch.int32:
                waveform = waveform.float() / (2 ** 31)
            else:
                raise ValueError(f"Unsupported audio sample format: {waveform.dtype}")
        else:
            waveform = waveform.float()

        return ({"waveform": waveform.unsqueeze(0), "sample_rate": sample_rate},)

    @classmethod
    def IS_CHANGED(cls, source, local_audio, url, downloader="auto", force_refresh=False):
        if source == "url":
            return str(time.time()) if force_refresh else hashlib.sha256(url.encode("utf-8")).hexdigest()
        audio_path = folder_paths.get_annotated_filepath(local_audio)
        return _file_sha256(audio_path) if os.path.exists(audio_path) else ""

    @classmethod
    def VALIDATE_INPUTS(cls, source, local_audio, url, downloader="auto", force_refresh=False):
        return _validate_local_input(source, local_audio, url, "audio")


def _get_lora_by_filename(file_path: str, lora_paths: list[str] | None = None) -> str | None:
    lora_paths = lora_paths if lora_paths is not None else folder_paths.get_filename_list("loras")
    if file_path in lora_paths:
        return file_path

    lora_paths_no_ext = [os.path.splitext(path)[0] for path in lora_paths]
    if file_path in lora_paths_no_ext:
        return lora_paths[lora_paths_no_ext.index(file_path)]

    file_path_no_ext = os.path.splitext(file_path)[0]
    if file_path_no_ext in lora_paths_no_ext:
        return lora_paths[lora_paths_no_ext.index(file_path_no_ext)]

    filenames_only = [os.path.basename(path) for path in lora_paths]
    if file_path in filenames_only:
        return lora_paths[filenames_only.index(file_path)]

    file_name = os.path.basename(file_path)
    if file_name in filenames_only:
        return lora_paths[filenames_only.index(file_name)]

    filenames_no_ext = [os.path.splitext(os.path.basename(path))[0] for path in lora_paths]
    if file_path in filenames_no_ext:
        return lora_paths[filenames_no_ext.index(file_path)]

    file_name_no_ext = os.path.splitext(file_name)[0]
    if file_name_no_ext in filenames_no_ext:
        return lora_paths[filenames_no_ext.index(file_name_no_ext)]

    for index, lora_path in enumerate(lora_paths):
        if file_path in lora_path:
            return lora_paths[index]
    return None


class DreamKratePowerLoraLoader:
    def __init__(self):
        self.loaded_lora: tuple[str, dict[str, Any], dict[str, Any] | None] | None = None

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "loras": (
                    "STRING",
                    {
                        "default": "[]",
                        "multiline": False,
                        "dreamkrate_lora_list": True,
                        "loras": folder_paths.get_filename_list("loras"),
                    },
                ),
                "downloader": (DOWNLOADER_CHOICES, {"default": "auto"}),
                "force_refresh": ("BOOLEAN", {"default": False}),
            },
            "optional": {
                "clip": ("CLIP",),
            },
        }

    CATEGORY = f"{CATEGORY}/loaders"
    RETURN_TYPES = ("MODEL", "CLIP")
    RETURN_NAMES = ("model", "clip")
    FUNCTION = "load_loras"

    def _parse_loras(self, loras: Any, kwargs: dict[str, Any]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if isinstance(loras, str):
            try:
                parsed = json.loads(loras) if loras.strip() else []
            except json.JSONDecodeError:
                parsed = []
        else:
            parsed = loras
        if isinstance(parsed, list):
            entries.extend([item for item in parsed if isinstance(item, dict)])
        elif isinstance(parsed, dict):
            entries.append(parsed)

        for key, value in kwargs.items():
            if key.lower().startswith("lora_") and isinstance(value, dict):
                entries.append(value)
        return entries

    def _lora_path_from_entry(self, entry: dict[str, Any], downloader: str, force_refresh: bool) -> tuple[str, str]:
        lora_value = str(entry.get("lora") or entry.get("name") or "").strip()
        url_value = str(entry.get("url") or "").strip()
        source = str(entry.get("source") or ("url" if _is_url(url_value or lora_value) else "local")).lower()

        if source == "url":
            url = url_value or lora_value
            path, seconds, tool = _download_cached(url, "loras", ".safetensors", LORA_EXTENSIONS, downloader, force_refresh)
            print(f"[DreamKrate Power LoRA] Downloaded LoRA with {tool} in {seconds:.2f}s: {os.path.basename(path)}")
            return path, url

        found = _get_lora_by_filename(lora_value)
        if found is None:
            raise FileNotFoundError(f"LoRA not found: {lora_value}")
        return folder_paths.get_full_path_or_raise("loras", found), found

    def _load_lora_file(self, path: str):
        if self.loaded_lora is not None and self.loaded_lora[0] == path:
            return self.loaded_lora[1], self.loaded_lora[2]
        lora, metadata = comfy.utils.load_torch_file(path, safe_load=True, return_metadata=True)
        self.loaded_lora = (path, lora, metadata)
        return lora, metadata

    def load_loras(self, model, clip=None, loras="[]", downloader="auto", force_refresh=False, **kwargs):
        entries = self._parse_loras(loras, kwargs)
        for entry in entries:
            if not _as_bool(entry.get("on", True)):
                continue

            strength_model = _as_float(entry.get("strength_model", entry.get("strength", 1.0)), 1.0)
            strength_clip_raw = entry.get("strength_clip", entry.get("strengthTwo", None))
            strength_clip = _as_float(strength_clip_raw, strength_model) if strength_clip_raw is not None else strength_model
            if clip is None:
                strength_clip = 0.0
            if strength_model == 0 and strength_clip == 0:
                continue

            path, label = self._lora_path_from_entry(entry, downloader, force_refresh)
            lora, metadata = self._load_lora_file(path)
            try:
                model, clip = comfy.sd.load_lora_for_models(
                    model, clip, lora, strength_model, strength_clip, lora_metadata=metadata
                )
            except TypeError:
                model, clip = comfy.sd.load_lora_for_models(model, clip, lora, strength_model, strength_clip)
            print(f"[DreamKrate Power LoRA] Applied {label} ({strength_model}, {strength_clip})")

        return model, clip

    @classmethod
    def VALIDATE_INPUTS(cls, loras, downloader="auto", force_refresh=False, **kwargs):
        try:
            parsed = json.loads(loras) if isinstance(loras, str) and loras.strip() else []
        except json.JSONDecodeError as exc:
            return f"Invalid LoRA JSON: {exc}"
        if not isinstance(parsed, list):
            return "LoRA list must be a JSON array"

        for entry in parsed:
            if not isinstance(entry, dict) or not _as_bool(entry.get("on", True)):
                continue
            lora_value = str(entry.get("lora") or entry.get("name") or "").strip()
            url_value = str(entry.get("url") or "").strip()
            source = str(entry.get("source") or ("url" if _is_url(url_value or lora_value) else "local")).lower()
            if source == "url":
                if not _is_url(url_value or lora_value):
                    return f"Invalid LoRA URL: {url_value or lora_value}"
            elif _get_lora_by_filename(lora_value) is None:
                return f"LoRA not found: {lora_value}"
        return True



NODE_CLASS_MAPPINGS = {
    "DreamKrateResizeSettings": DreamKrateResizeSettings,
    "DreamKrateLoadImageICC": DreamKrateLoadImageICC,
    "DreamKrateSaveImageICC": DreamKrateSaveImageICC,
    "DreamKratePreviewImageICC": DreamKratePreviewImageICC,
    "DreamKrateLoadLatent": DreamKrateLoadLatent,
    "DreamKrateLoadVideo": DreamKrateLoadVideo,
    "DreamKrateLoadAudio": DreamKrateLoadAudio,
    "DreamKratePowerLoraLoader": DreamKratePowerLoraLoader,
    "DreamKrateReferenceChainConditioning": OriginalReferenceChainConditioning,
    "DreamKrateReferenceChainConditioningBase64": OriginalReferenceChainConditioningBase64,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "DreamKrateResizeSettings": "Advanced Settings",
    "DreamKrateLoadImageICC": "Load Image (ICC, Local or URL)",
    "DreamKrateSaveImageICC": "Save Image (ICC)",
    "DreamKratePreviewImageICC": "Preview Image (ICC)",
    "DreamKrateLoadLatent": "Load Latent (Local or URL)",
    "DreamKrateLoadVideo": "Load Video (Local or URL)",
    "DreamKrateLoadAudio": "Load Audio (Local or URL)",
    "DreamKratePowerLoraLoader": "Power LoRA Loader (Local or URL)",
    "DreamKrateReferenceChainConditioning": "Reference Chain Conditioning",
    "DreamKrateReferenceChainConditioningBase64": "Reference Chain Conditioning (Base64)",
}
