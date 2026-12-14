"""Catalog draft normalisation and VLM/barcode merge rules."""
from __future__ import annotations

from snapshelf.catalog import (
    draft_from_vlm,
    normalize_barcode,
    normalize_categories,
    normalize_item_count,
    normalize_price,
)


def test_categories_dedupe_preserve_order_and_cap():
    raw = [" Home ", "home", "kitchen", "", None, 42, "kitchen", "garden", "tools", "toys"]
    out = normalize_categories(raw)
    assert out == ["Home", "kitchen", "garden", "tools", "toys"]  # capped at 6


def test_categories_from_plain_string():
    assert normalize_categories("electronics") == ["electronics"]
    assert normalize_categories(None) == []


def test_price_parsing():
    assert normalize_price(19.9) == 19.9
    assert normalize_price("$19.90") == 19.9
    assert normalize_price("USD 12") == 12.0
    assert normalize_price("free") is None
    assert normalize_price(-5) is None
    assert normalize_price(True) is None


def test_item_count_parsing():
    assert normalize_item_count(3) == 3
    assert normalize_item_count("7") == 7
    assert normalize_item_count(0) is None
    assert normalize_item_count(-2) is None
    assert normalize_item_count(True) is None
    assert normalize_item_count("lots") is None


def test_barcode_normalization():
    assert normalize_barcode("4006381333931") == "4006381333931"
    assert normalize_barcode("40-06381-333931") == "4006381333931"
    assert normalize_barcode("123") is None
    assert normalize_barcode(None) is None


def test_zxing_barcode_wins_over_vlm_guess():
    draft = draft_from_vlm(
        {"name": "Widget", "barcode": "9999999999999", "categories": ["a"]},
        ["4006381333931"],
    )
    assert draft.barcode == "4006381333931"
    assert draft.barcode_source == "zxing"


def test_vlm_barcode_used_only_as_fallback():
    draft = draft_from_vlm({"name": "Widget", "barcode": "4006381333931"}, [])
    assert draft.barcode == "4006381333931"
    assert draft.barcode_source == "vlm"


def test_no_barcode_anywhere():
    draft = draft_from_vlm({"name": "Widget", "barcode": "not a code"}, [])
    assert draft.barcode is None
    assert draft.barcode_source is None


def test_draft_normalises_vlm_fields():
    draft = draft_from_vlm(
        {
            "name": "  Spaced   name  ",
            "categories": ["Kitchen", "kitchen", "  "],
            "price": "$4.50",
            "item_count": "2",
            "brand": None,
            "description": None,
        },
        [],
    )
    assert draft.name == "Spaced name"
    assert draft.categories == ["Kitchen"]
    assert draft.price == 4.5
    assert draft.item_count == 2
    assert draft.brand is None
    assert draft.description is None
    assert draft.to_dict()["source"] == "vlm"


def test_garbage_vlm_response_yields_empty_draft():
    draft = draft_from_vlm([], [])  # VLM returned a list, not an object
    assert draft.name is None
    assert draft.categories == []
    assert draft.price is None
