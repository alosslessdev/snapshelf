"""Mock Shopify backend semantics: upsert by barcode, inventory, persistence."""
from __future__ import annotations

import pytest

from snapshelf.catalog import CatalogDraft
from snapshelf.commerce.base import CommerceError
from snapshelf.commerce.mock_shopify import MockShopify


def draft(**overrides) -> CatalogDraft:
    base = dict(
        name="Shelf Thing",
        categories=["home", "storage"],
        description="A box.",
        brand="SnapShelf",
        price=19.9,
        barcode="4006381333931",
    )
    base.update(overrides)
    return CatalogDraft(**base)


def test_upsert_creates_product_with_zero_inventory(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    product = shop.upsert_product(draft())
    assert product.id > 0
    assert product.quantity == 0
    assert product.handle == "shelf-thing"
    assert product.sku == "4006381333931"
    assert product.categories == ["home", "storage"]
    shop.close()


def test_upsert_same_barcode_updates_not_duplicates(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    first = shop.upsert_product(draft())
    second = shop.upsert_product(draft(name="Shelf Thing v2", price=24.5))
    assert second.id == first.id
    assert second.title == "Shelf Thing v2"
    assert second.price == 24.5
    assert len(shop.list_products()) == 1
    shop.close()


def test_set_quantity_and_list(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    shop.upsert_product(draft())
    updated = shop.set_quantity("4006381333931", 12)
    assert updated.quantity == 12
    products = shop.list_products()
    assert len(products) == 1
    assert products[0].quantity == 12
    assert products[0].updated_at
    shop.close()


def test_set_quantity_rejects_unknown_barcode_and_negative(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    with pytest.raises(CommerceError, match="no product with barcode"):
        shop.set_quantity("0000000000000", 1)
    shop.upsert_product(draft())
    with pytest.raises(CommerceError, match="negative"):
        shop.set_quantity("4006381333931", -1)
    shop.close()


def test_upsert_requires_identity(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    with pytest.raises(CommerceError):
        shop.upsert_product(CatalogDraft())
    shop.close()


def test_distinct_barcodes_create_distinct_products(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    shop.upsert_product(draft())
    shop.upsert_product(
        draft(barcode="5901234123457", name="Other Thing", price=9.0)
    )
    assert len(shop.list_products()) == 2
    shop.close()


def test_state_survives_restart(tmp_path):
    path = tmp_path / "s.sqlite3"
    shop1 = MockShopify(path)
    shop1.upsert_product(draft())
    shop1.set_quantity("4006381333931", 7)
    shop1.close()

    shop2 = MockShopify(path)
    product = shop2.get_product_by_barcode("4006381333931")
    assert product is not None
    assert product.quantity == 7
    assert product.title == "Shelf Thing"
    shop2.close()


def test_get_by_barcode_miss_returns_none(tmp_path):
    shop = MockShopify(tmp_path / "s.sqlite3")
    assert shop.get_product_by_barcode("4006381333931") is None
    shop.close()


def test_barcode_only_upsert_preserves_catalog_fields(tmp_path):
    """Count-tab syncs send {barcode} + quantity only — they must not blank
    out the title/categories a scan produced."""
    shop = MockShopify(tmp_path / "s.sqlite3")
    shop.upsert_product(draft())
    shop.set_quantity("4006381333931", 5)

    shop.upsert_product(CatalogDraft(barcode="4006381333931"))
    product = shop.get_product_by_barcode("4006381333931")
    assert product.title == "Shelf Thing"
    assert product.categories == ["home", "storage"]
    assert product.description == "A box."
    assert product.brand == "SnapShelf"
    assert product.price == 19.9
    assert product.quantity == 5  # upsert never touches stock
    assert len(shop.list_products()) == 1
    shop.close()
