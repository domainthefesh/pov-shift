"""Shared entry point for the desktop preview and future model adapters."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from PIL import Image, ImageOps

from .geometry import reproject


Shoulder = Literal["left", "right"]
MAX_EDGE = 960


@dataclass
class CameraDraft:
    source: Image.Image
    shoulder: Shoulder
    warped: Image.Image
    holes: Image.Image


@dataclass
class Preview:
    draft: CameraDraft
    edited: Image.Image | None


def demo_depth(image: Image.Image) -> np.ndarray:
    """A visible near-ground/far-horizon assumption for testing, independent of content."""
    width, height = image.size
    rows = np.linspace(0.0, 1.0, height, dtype=np.float32)
    return np.broadcast_to(rows[:, None], (height, width))


def run_preview(
    image: Image.Image,
    shoulder: Shoulder = "right",
    *,
    estimate_depth: Callable[[Image.Image], np.ndarray] = demo_depth,
    edit: Callable[[CameraDraft], Image.Image] | None = None,
) -> Preview:
    if shoulder not in ("left", "right"):
        raise ValueError("请选择左肩或右肩机位。")
    source = ImageOps.exif_transpose(image)
    source.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    if source.has_transparency_data:
        foreground = source.convert("RGBA")
        source = Image.new("RGB", source.size, "white")
        source.paste(foreground, mask=foreground.getchannel("A"))
    else:
        source = source.convert("RGB")
    warped, holes = reproject(
        source, estimate_depth(source),
        right=0.14 if shoulder == "right" else -0.14, back=0.22,
    )
    draft = CameraDraft(source, shoulder, warped, holes)
    edited = None
    if edit is not None:
        edited = edit(draft)
        if not isinstance(edited, Image.Image) or edited.size != source.size:
            raise ValueError("补全结果须为与机位草图同尺寸的图像。")
    return Preview(draft, edited)
