"""Shared fixtures: synthetic product photos, fake segmenter/VLM, app state."""
from __future__ import annotations

import io
from pathlib import Path

import barcode as pybarcode
import pytest
from PIL import Image, ImageDraw
from barcode.writer import ImageWriter

from snapshelf.api import AppState, create_app
from snapshelf.background import BackgroundSpec
from snapshelf.commerce.mock_shopify import MockShopify
from snapshelf.config import Settings
from snapshelf.events import Hub
from snapshelf.barcode import CountSessionStore
from snapshelf.pipeline import Pipeline
from snapshelf.vlm import VLMExtraction

EAN13 = "400638133393"  # python-barcode computes the check digit -> ...931


def make_barcode_image(value: str = EAN13, module_width: float = 0.35) -> Image.Image:
    code = pybarcode.get("ean13", value, writer=ImageWriter())
    buffer = io.BytesIO()
    code.write(
        buffer,
        options={"module_width": module_width, "quiet_zone": 4, "font_size": 10, "text_distance": 2},
    )
    return Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")


def make_product_photo(n_barcodes: int = 1, value: str = EAN13) -> Image.Image:
    """Synthetic shelf photo: product box on a textured background + n barcodes."""
    width, height = 960, 720
    photo = Image.new("RGB", (width, height), (214, 222, 232))
    draw = ImageDraw.Draw(photo)
    # textured backdrop so segmentation has a real boundary to find
    for y in range(0, height, 24):
        draw.rectangle([0, y, width, y + 11], fill=(206, 214, 226))

    # the product: a bright box with a label band
    box = (280, 140, 680, 520)
    draw.rectangle(box, fill=(232, 122, 46), outline=(146, 74, 18), width=6)
    draw.rectangle([300, 170, 660, 260], fill=(255, 244, 230), outline=(146, 74, 18), width=3)
    draw.text((330, 195), "SNAP SHELF THING", fill=(40, 24, 8))
    draw.text((330, 225), "model X-100", fill=(90, 60, 30))

    # barcodes on white labels below the product
    if n_barcodes:
        code = make_barcode_image(value)
        scale = 260 / code.width
        code = code.resize((260, int(code.height * scale)))
        gap = 20
        total = n_barcodes * code.width + (n_barcodes - 1) * gap
        x0 = (width - total) // 2
        y = 560
        for i in range(n_barcodes):
            label = Image.new("RGB", (code.width + 24, code.height + 16), "white")
            label.paste(code, (12, 8))
            photo.paste(label, (x0 + i * (code.width + gap), y))
    return photo


def encode_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def encode_jpeg_b64(image: Image.Image) -> str:
    import base64

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class FakeSegmenter:
    """Cuts out the central box region — deterministic, no model download."""

    def __init__(self, box=(260, 120, 700, 540)):
        self.box = box
        self.model = "fake"

    def cutout(self, image: Image.Image) -> Image.Image:
        rgba = image.convert("RGBA")
        mask = Image.new("L", image.size, 0)
        ImageDraw.Draw(mask).rectangle(self.box, fill=255)
        rgba.putalpha(mask)
        return rgba


class FakeVLM:
    def __init__(self, data: dict | None = None, error: str | None = None):
        self._extraction = VLMExtraction(data=data or {}, error=error)
        self.calls = 0

    def extract(self, image: Image.Image) -> VLMExtraction:
        self.calls += 1
        return self._extraction


VLM_DATA = {
    "name": "Shelf Thing X-100",
    "categories": ["home", "storage", "home"],
    "description": "A sturdy box for shelf things.",
    "brand": "SnapShelf",
    "price": "$19.90",
    "barcode": None,
    "item_count": 3,
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "shop.sqlite3",
        static_dir=Path(__file__).resolve().parent.parent.parent / "mobile",
        commerce="mock",
    )


@pytest.fixture
def state(settings: Settings) -> AppState:
    vlm = FakeVLM(dict(VLM_DATA))
    return AppState(
        hub=Hub(),
        commerce=MockShopify(settings.db_path),
        pipeline=Pipeline(FakeSegmenter(), vlm),
        sessions=CountSessionStore(settings.session_ttl_s),
        vlm=vlm,
        settings=settings,
    )


@pytest.fixture
def client(state: AppState):
    from fastapi.testclient import TestClient

    with TestClient(create_app(state)) as test_client:
        yield test_client
