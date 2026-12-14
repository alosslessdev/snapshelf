"""Background replacement: composite the cutout onto a studio backdrop."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

_HEX = r"^#[0-9a-fA-F]{6}$"


def _parse_color(value: Any, fallback: str) -> tuple[int, int, int]:
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        try:
            return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
        except ValueError:
            pass
    r, g, b = _parse_color(fallback, "#ffffff")
    return (r, g, b)


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


@dataclass(frozen=True)
class BackgroundSpec:
    type: str = "solid"  # "solid" | "gradient"
    color: str = "#ffffff"
    color_to: str = "#e9edf2"
    shadow: bool = True
    shadow_blur: int = 14
    shadow_opacity: float = 0.35

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BackgroundSpec":
        if not isinstance(data, dict):
            return cls()
        kind = str(data.get("type", "solid")).lower()
        if kind not in {"solid", "gradient"}:
            kind = "solid"
        try:
            blur = int(data.get("shadow_blur", 14))
        except (TypeError, ValueError):
            blur = 14
        try:
            opacity = float(data.get("shadow_opacity", 0.35))
        except (TypeError, ValueError):
            opacity = 0.35
        return cls(
            type=kind,
            color=_hex(_parse_color(data.get("color"), "#ffffff")),
            color_to=_hex(_parse_color(data.get("color_to"), "#e9edf2")),
            shadow=bool(data.get("shadow", True)),
            shadow_blur=max(0, min(blur, 60)),
            shadow_opacity=max(0.0, min(opacity, 1.0)),
        )


def _backdrop(size: tuple[int, int], spec: BackgroundSpec) -> Image.Image:
    width, height = size
    top = _parse_color(spec.color, "#ffffff")
    if spec.type == "solid":
        return Image.new("RGB", size, top)
    bottom = _parse_color(spec.color_to, "#e9edf2")
    # Vertical lerp computed once per row (cheap, no per-pixel Python loop).
    rows = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    gradient = (
        np.array(top, dtype=np.float32)[None, None, :] * (1 - rows[:, :, None])
        + np.array(bottom, dtype=np.float32)[None, None, :] * rows[:, :, None]
    )
    strip = np.repeat(gradient.astype(np.uint8), width, axis=1)
    return Image.fromarray(strip, mode="RGB")


def replace_background(cutout: Image.Image, spec: BackgroundSpec | None = None) -> Image.Image:
    """Composite an RGBA cutout onto a backdrop with an optional soft shadow."""
    spec = spec or BackgroundSpec()
    if cutout.mode != "RGBA":
        cutout = cutout.convert("RGBA")
    size = cutout.size
    alpha = cutout.getchannel("A")
    backdrop = _backdrop(size, spec).convert("RGBA")

    if spec.shadow and spec.shadow_blur > 0 and spec.shadow_opacity > 0:
        blur = spec.shadow_blur
        shadow_alpha = alpha.filter(ImageFilter.GaussianBlur(blur))
        # Push the shadow down so it reads as a contact shadow under the item.
        shadow_alpha = shadow_alpha.transform(
            size,
            Image.AFFINE,
            (1, 0, 0, 0, 1, -max(1, round(blur * 0.4))),
            resample=Image.BILINEAR,
        )
        factor = spec.shadow_opacity * 255.0
        shadow_alpha = shadow_alpha.point(lambda a: int(a * factor / 255.0))
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow.putalpha(shadow_alpha)
        backdrop = Image.alpha_composite(backdrop, shadow)

    composed = Image.alpha_composite(backdrop, cutout)
    return composed.convert("RGB")
