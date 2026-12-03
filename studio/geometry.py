"""Reusable shoulder projection and mask-based composition for the Studio."""
import math

import numpy as np
from PIL import Image, ImageOps

from pov3d import heuristic_near, rasterize


MAX_EDGE = 1600
SHOULDER_DIRECTION = {"right": 1, "left": -1}


def project(source: Image.Image, preset: str) -> tuple[Image.Image, Image.Image]:
    """Render the preset camera move and return projected RGB plus an L-mode hole mask."""
    if preset not in SHOULDER_DIRECTION:
        raise ValueError("几何重投影支持右肩后方和左肩后方机位。")
    if not isinstance(source, Image.Image) or not all(source.size):
        raise ValueError("请选择有效的原图。")
    image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    width, height = image.size
    direction = SHOULDER_DIRECTION[preset]
    focal = 0.90 * width
    warped, holes = rasterize(
        np.asarray(image), heuristic_near(width, height), focal, focal,
        width / 2, height / 2, right=0.14 * direction, up=0.05, back=0.24,
        depth_strength=0.85, yaw_deg=5.0 * direction,
    )
    _interpolate_raster_gaps(warped, holes)
    return Image.fromarray(warped), Image.fromarray(holes.astype(np.uint8) * 255)


def _interpolate_raster_gaps(warped: np.ndarray, holes: np.ndarray) -> None:
    """Resolve one-pixel gaps bounded by similar, valid samples along one axis."""
    horizontal = ~holes[1:-1, :-2] & ~holes[1:-1, 2:]
    vertical = ~holes[:-2, 1:-1] & ~holes[2:, 1:-1]
    rows, cols = np.nonzero(holes[1:-1, 1:-1] & (horizontal | vertical))
    can_use_horizontal = horizontal[rows, cols]
    can_use_vertical = vertical[rows, cols]
    rows, cols = rows + 1, cols + 1
    left = warped[rows, cols - 1].astype(np.int16)
    right = warped[rows, cols + 1].astype(np.int16)
    above = warped[rows - 1, cols].astype(np.int16)
    below = warped[rows + 1, cols].astype(np.int16)
    horizontal_error = np.where(can_use_horizontal, np.abs(left - right).max(axis=1), 256)
    vertical_error = np.where(can_use_vertical, np.abs(above - below).max(axis=1), 256)
    # Leave gaps across sharp edges for model-based completion.
    eligible = np.minimum(horizontal_error, vertical_error) <= 48
    use_horizontal = horizontal_error[eligible] <= vertical_error[eligible]
    interpolated = np.where(
        use_horizontal[:, None], left[eligible] + right[eligible], above[eligible] + below[eligible],
    )
    rows, cols = rows[eligible], cols[eligible]
    warped[rows, cols] = (interpolated + 1) // 2
    holes[rows, cols] = False


def merge(projected: Image.Image, mask: Image.Image, filled: Image.Image) -> Image.Image:
    """Copy model-generated content into holes while keeping all projected pixels intact."""
    if not all(isinstance(image, Image.Image) and all(image.size)
               for image in (projected, mask, filled)):
        raise ValueError("投影图、蒙版或模型输出不是有效图像。")
    if projected.mode != "RGB" or mask.mode != "L" or mask.size != projected.size:
        raise ValueError("投影图和蒙版格式或尺寸不匹配。")
    if any(mask.histogram()[1:255]):
        raise ValueError("蒙版须将缺失像素标为白色，其他像素标为黑色。")
    if filled.size != projected.size:
        if not math.isclose(filled.width / filled.height, projected.width / projected.height, rel_tol=0.01):
            raise ValueError("补图画幅发生改变，无法与原投影对齐。")
        filled = filled.resize(projected.size, Image.Resampling.LANCZOS)
    return Image.composite(filled.convert("RGB"), projected, mask)
