"""Background replacement compositing."""
from __future__ import annotations

from PIL import Image

from snapshelf.background import BackgroundSpec, replace_background


def cutout_box(size=(400, 300), box=(100, 60, 300, 240)) -> Image.Image:
    rgba = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(box[0], box[2]):
        for y in range(box[1], box[3]):
            rgba.putpixel((x, y), (220, 60, 30, 255))
    return rgba


def test_solid_background_fills_empty_area():
    spec = BackgroundSpec(type="solid", color="#102030", shadow=False)
    out = replace_background(cutout_box(), spec)
    assert out.size == (400, 300)
    assert out.mode == "RGB"
    assert out.getpixel((5, 5)) == (16, 32, 48)
    assert out.getpixel((395, 295)) == (16, 32, 48)


def test_foreground_survives_compositing():
    spec = BackgroundSpec(type="solid", color="#ffffff", shadow=False)
    out = replace_background(cutout_box(), spec)
    # centre of the cutout keeps the product colour
    r, g, b = out.getpixel((200, 150))
    assert r > 180 and g < 120 and b < 90, (r, g, b)


def test_gradient_top_and_bottom_differ():
    spec = BackgroundSpec(type="gradient", color="#ffffff", color_to="#000000", shadow=False)
    out = replace_background(cutout_box(), spec)
    top = out.getpixel((5, 3))
    bottom = out.getpixel((5, 296))
    assert top != bottom
    assert sum(top) > 700 and sum(bottom) < 40


def test_shadow_darkens_backdrop_near_product():
    with_shadow = replace_background(
        cutout_box(), BackgroundSpec(type="solid", color="#ffffff", shadow=True)
    )
    without = replace_background(
        cutout_box(), BackgroundSpec(type="solid", color="#ffffff", shadow=False)
    )
    # just below the box, shadow layer must be darker than plain white
    px_with = with_shadow.getpixel((200, 255))
    px_without = without.getpixel((200, 255))
    assert sum(px_with) < sum(px_without)


def test_from_dict_validation():
    spec = BackgroundSpec.from_dict({"type": "gradient", "color": "#ff0000", "shadow_blur": "9"})
    assert spec.type == "gradient"
    assert spec.color == "#ff0000"
    assert spec.shadow_blur == 9
    # invalid inputs degrade to safe defaults instead of raising
    bad = BackgroundSpec.from_dict({"type": "plasma", "color": "reddish", "shadow_blur": "x"})
    assert bad.type == "solid"
    assert bad.color == "#ffffff"
    assert bad.shadow_blur == 14
    assert BackgroundSpec.from_dict(None) == BackgroundSpec()


def test_opaque_input_is_accepted():
    rgb = Image.new("RGB", (50, 50), (10, 20, 30))
    out = replace_background(rgb.convert("RGBA"), BackgroundSpec(shadow=False))
    assert out.size == (50, 50)
