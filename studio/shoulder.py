"""Compose the camera-projected observer over a viewport of the same composition."""

from io import BytesIO
from pathlib import Path

from PIL import Image


def with_observer(scene: Image.Image, observer: Image.Image) -> Image.Image:
    # Provider output dimensions can vary. Keep the observer at the projected
    # normalized viewport coordinates, using a resample to the returned canvas.
    layer = observer.convert("RGBA")
    if layer.size != scene.size:
        layer = layer.resize(scene.size, Image.Resampling.LANCZOS)
    result = Image.alpha_composite(scene.convert("RGBA"), layer)
    return result if scene.has_transparency_data else result.convert("RGB")


def png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def shoulder_png(result: Path, observer: Path) -> bytes:
    with Image.open(result) as scene, Image.open(observer) as layer:
        return png_bytes(with_observer(scene, layer))
