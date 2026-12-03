"""Project a single virtual observer fixed at the original eye position."""

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


# Elliptical cloth surfaces in world coordinates: (Y, Z, horizontal radius, vertical radius).
# Both shoulders belong to the same body, centered at world X=0; image positions are derived.
GARMENT_SURFACES = ((0.275, -0.030, 0.170, 0.130), (0.142, -0.035, 0.190, 0.070))
ASSET = Path(__file__).with_name("assets") / "shoulder.png"
CLOTH_TILE = (0.052, 0.73, 0.328, 0.98)


@lru_cache(maxsize=1)
def _cloth() -> np.ndarray:
    with Image.open(ASSET) as asset:
        box = tuple(round(fraction * dim) for fraction, dim in zip(CLOTH_TILE, asset.size * 2))
        return np.asarray(asset.convert("RGB").crop(box), dtype=np.float32)


def _sample_cloth(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    texture = _cloth()
    height, width = texture.shape[:2]
    u = np.clip((x + 0.190) / 0.380, 0, 1) * (width - 1)
    v = np.clip((y - 0.072) / 0.333, 0, 1) * (height - 1)
    x0, y0 = u.astype(int), v.astype(int)
    x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
    du, dv = (u - x0)[:, None], (v - y0)[:, None]
    top = texture[y0, x0] * (1 - du) + texture[y0, x1] * du
    bottom = texture[y1, x0] * (1 - du) + texture[y1, x1] * du
    return top * (1 - dv) + bottom * dv


def render_observer(size: tuple[int, int], focal: float, *, x: float, up: float,
                    back: float, yaw: float) -> Image.Image:
    """Intersect target-camera rays with two world-space garment surfaces."""
    width, height = size
    screen_x = (np.arange(width, dtype=np.float32) - width / 2) / focal
    screen_y = (np.arange(height, dtype=np.float32)[:, None] - height / 2) / focal
    theta = np.deg2rad(yaw)
    cos, sin = np.cos(theta), np.sin(theta)
    ray_x, ray_z = cos * screen_x - sin, sin * screen_x + cos
    pixels = np.zeros((height, width, 4), dtype=np.float32)
    opacity = pixels[..., 3]
    for center_y, z, radius_x, radius_y in GARMENT_SURFACES:
        distance = (z + back) / ray_z
        world_x = x + distance * ray_x
        world_y = -up + distance * screen_y
        ellipse_y = (world_y - center_y) / radius_y
        radius = np.hypot(world_x / radius_x, ellipse_y)
        edge = (radius - 1) * min(radius_x, radius_y)
        # Cover fractional pixels at the projected boundary.
        alpha = np.clip(0.5 - edge / (2 * distance / focal), 0, 1)
        visible = alpha > opacity
        if not visible.any():
            continue
        visible_x = np.where(visible)[1]
        cloth = _sample_cloth(world_x[visible_x], world_y[visible])
        dome = np.sqrt(np.clip(1 - radius[visible] ** 2, 0, 1))
        shade = 0.8 + 0.24 * dome + 0.07 * np.clip(-ellipse_y[visible], 0, 1)
        pixels[..., :3][visible] = shade[:, None] * cloth
        opacity[visible] = alpha[visible]
    opacity *= 255
    return Image.fromarray(np.clip(np.rint(pixels), 0, 255).astype(np.uint8))
