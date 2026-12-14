"""Pipeline integration: segmentation + background + barcode + VLM merge."""
from __future__ import annotations

from snapshelf.background import BackgroundSpec
from snapshelf.pipeline import Pipeline, _resolve_quantity
from snapshelf.catalog import CatalogDraft

from .conftest import EAN13, FakeSegmenter, FakeVLM, VLM_DATA, make_product_photo

CODE = EAN13 + "1"  # with check digit


def make_pipeline(vlm: FakeVLM, **kwargs) -> Pipeline:
    return Pipeline(FakeSegmenter(**kwargs), vlm)


def test_full_pipeline_counts_barcode_instances():
    pipeline = make_pipeline(FakeVLM(dict(VLM_DATA)))
    photo = make_product_photo(n_barcodes=3)
    result = pipeline.run(photo)

    assert result.counts == {CODE: 3}
    assert result.quantity == 3
    assert result.quantity_source == "barcode"
    assert result.draft.name == "Shelf Thing X-100"
    assert result.draft.categories == ["home", "storage"]
    assert result.draft.price == 19.9
    assert result.draft.barcode == CODE
    assert result.draft.barcode_source == "zxing"
    assert result.warnings == []
    assert result.product_image.size == photo.size
    assert set(result.timings_ms) == {"segment", "background", "barcode", "vlm"}


def test_product_image_gets_replaced_background():
    pipeline = make_pipeline(FakeVLM(dict(VLM_DATA)))
    photo = make_product_photo(n_barcodes=1)
    spec = BackgroundSpec(type="solid", color="#000000", shadow=False)
    result = pipeline.run(photo, spec)
    corner = result.product_image.getpixel((3, 3))
    assert sum(corner) < 30, corner


def test_vlm_failure_still_yields_barcode_listing():
    pipeline = make_pipeline(FakeVLM(error="ollama_unreachable: down"))
    result = pipeline.run(make_product_photo(n_barcodes=2))
    assert any(w.startswith("vlm_failed") for w in result.warnings)
    assert result.draft.name is None
    assert result.counts == {CODE: 2}
    assert result.quantity == 2
    assert result.quantity_source == "barcode"


def test_vlm_item_count_used_when_no_barcode():
    vlm = FakeVLM(dict(VLM_DATA, item_count=4))
    result = make_pipeline(vlm).run(make_product_photo(n_barcodes=0))
    assert result.counts == {}
    assert result.quantity == 4
    assert result.quantity_source == "vlm"


def test_quantity_unknown_when_nothing_available():
    vlm = FakeVLM(dict(VLM_DATA, item_count=None))
    result = make_pipeline(vlm).run(make_product_photo(n_barcodes=0))
    assert result.quantity is None
    assert result.quantity_source is None


def test_resolve_quantity_prefers_barcode_over_vlm():
    draft = CatalogDraft(barcode=CODE, item_count=9)
    assert _resolve_quantity(draft, {CODE: 2}) == (2, "barcode")
    assert _resolve_quantity(draft, {}) == (9, "vlm")
    assert _resolve_quantity(CatalogDraft(), {}) == (None, None)


def test_scan_result_to_dict_is_json_friendly():
    import json

    result = make_pipeline(FakeVLM(dict(VLM_DATA))).run(make_product_photo(n_barcodes=1))
    payload = result.to_dict()
    json.dumps(payload)  # must not raise
    assert payload["quantity"] == 1
    assert payload["draft"]["barcode"] == CODE
