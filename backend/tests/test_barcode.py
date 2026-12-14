"""Barcode detection, counting and session merge semantics."""
from __future__ import annotations

from snapshelf.barcode import (
    BarcodeHit,
    CountSessionStore,
    count_hits,
    merge_counts,
    read_hits,
)

from .conftest import make_product_photo


def test_detects_each_barcode_instance():
    photo = make_product_photo(n_barcodes=3)
    hits = read_hits(photo)
    values = sorted(h.value for h in hits)
    assert values == ["4006381333931"] * 3, f"expected 3 instances, got {values}"
    assert all(h.format for h in hits)
    assert all(h.rect and h.rect[2] > 0 and h.rect[3] > 0 for h in hits)


def test_single_barcode_count():
    hits = read_hits(make_product_photo(n_barcodes=1))
    assert count_hits(hits) == {"4006381333931": 1}


def test_no_barcode_returns_empty():
    photo = make_product_photo(n_barcodes=0)
    assert read_hits(photo) == []
    assert count_hits([]) == {}


def test_merge_counts_keeps_high_water_mark():
    # user pans away: barcode A leaves the frame, B doubles
    merged = merge_counts({"111": 2, "222": 1}, {"222": 2, "333": 1})
    assert merged == {"111": 2, "222": 2, "333": 1}
    # re-scanning the same frame never inflates
    assert merge_counts({"111": 3}, {"111": 1}) == {"111": 3}


def test_count_session_record_and_reset():
    store = CountSessionStore(ttl_s=10, clock=lambda: 0.0)
    assert store.record("s1", {"111": 1}) == {"111": 1}
    assert store.record("s1", {"111": 1}) == {"111": 1}  # same item re-scanned
    assert store.record("s1", {"111": 2}) == {"111": 2}
    assert store.record("s2", {"222": 5}) == {"222": 5}
    assert store.get("s1") == {"111": 2}
    store.reset("s1")
    assert store.get("s1") == {}


def test_count_session_ttl_sweep():
    ticks = [0.0]

    def clock():
        return ticks[0]

    store = CountSessionStore(ttl_s=10, clock=clock)
    store.record("old", {"111": 1})
    ticks[0] = 100.0  # far past ttl
    store.record("new", {"222": 1})
    assert store.snapshot() == {"new": {"222": 1}}


def test_hit_to_dict_roundtrip():
    hit = BarcodeHit(value="4006381333931", format="EAN_13", rect=(1, 2, 3, 4))
    assert hit.to_dict() == {
        "value": "4006381333931",
        "format": "EAN_13",
        "rect": (1, 2, 3, 4),
    }
