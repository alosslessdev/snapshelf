"""Product cutout via rembg (U^2-Net salient-object segmentation)."""
from __future__ import annotations

from functools import lru_cache

from PIL import Image

MAX_SIDE = 1600  # rembg resizes internally anyway; keep payloads bounded


@lru_cache(maxsize=4)
def _session(model: str):
    from rembg import new_session  # lazy: importing rembg is slow

    return new_session(model)


def _bound(image: Image.Image, max_side: int = MAX_SIDE) -> Image.Image:
    if max(image.size) <= max_side:
        return image
    scale = max_side / max(image.size)
    resized = image.resize(
        (round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS
    )
    return resized


class Segmenter:
    """Lazily loads the segmentation model on first use."""

    def __init__(self, model: str = "u2net"):
        self.model = model

    def cutout(self, image: Image.Image) -> Image.Image:
        """Return an RGBA image: foreground preserved, background transparent."""
        from rembg import remove  # lazy: importing rembg is slow

        rgb = _bound(image.convert("RGB"))
        result = remove(rgb, session=_session(self.model))
        if result.mode != "RGBA":
            result = result.convert("RGBA")
        if result.size != image.size:
            result = result.resize(image.size, Image.Resampling.LANCZOS)
        return result
