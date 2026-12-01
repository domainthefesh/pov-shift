"""Forward-project an RGB frame into a translated camera with the same orientation."""

import numpy as np
from PIL import Image


def reproject(
    image: Image.Image, near: np.ndarray, *, right: float, back: float
) -> tuple[Image.Image, Image.Image]:
    """Return an RGBA draft and an L mask (255 = missing) at the input size."""
    width, height = image.size
    near = np.asarray(near, dtype=np.float32)
    if near.shape != (height, width) or not np.isfinite(near).all():
        raise ValueError("深度图尺寸须与图像一致，且所有数值都应有限。")
    if near.min() < 0 or near.max() > 1:
        raise ValueError("相对近度须在 0 到 1 之间，越近数值越大。")

    # Relative inverse depth has no metric scale. Give its far end a finite distance.
    inverse_z = 0.25 + 0.75 * near
    scale = 1.0 + back * inverse_z
    if not np.isfinite(right) or not np.isfinite(scale).all() or scale.min() <= 0:
        raise ValueError("相机位移无效，或有像素位于目标相机后方。")
    y, x = np.ogrid[:height, :width]
    cx, cy = (width - 1) / 2, (height - 1) / 2
    focal = width * 0.9
    tx = np.rint(cx + (x - cx - focal * right * inverse_z) / scale).astype(np.int32)
    ty = np.rint(cy + (y - cy) / scale).astype(np.int32)
    inside = (tx >= 0) & (tx < width) & (ty >= 0) & (ty < height)
    source = np.flatnonzero(inside)
    target = ty[inside] * width + tx[inside]

    # For each target pixel keep the closest source, including at occlusion boundaries.
    nearest_first = np.argsort(-inverse_z[inside], kind="stable")
    destinations, first = np.unique(target[nearest_first], return_index=True)
    visible = source[nearest_first[first]]
    rgba = np.zeros((height * width, 4), dtype=np.uint8)
    rgba[destinations, :3] = np.asarray(image.convert("RGB")).reshape(-1, 3)[visible]
    rgba[destinations, 3] = 255
    rgba = rgba.reshape(height, width, 4)
    return Image.fromarray(rgba), Image.fromarray(255 - rgba[:, :, 3])
