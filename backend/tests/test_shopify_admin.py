"""Real Shopify Admin adapter: request shape verified against a mock transport."""
from __future__ import annotations

import json

import httpx
import pytest

from snapshelf.catalog import CatalogDraft
from snapshelf.commerce.base import CommerceError
from snapshelf.commerce.shopify_admin import ShopifyAdmin


def make_client(handler, **kwargs) -> tuple[ShopifyAdmin, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def tracking(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(tracking))
    return ShopifyAdmin(
        "demo-store.myshopify.com", "shpat_secret123", client=client, **kwargs
    ), seen


def draft() -> CatalogDraft:
    return CatalogDraft(
        name="Shelf Thing",
        categories=["home", "storage"],
        description="A box.",
        brand="SnapShelf",
        price=19.9,
        barcode="4006381333931",
    )


PRODUCT_PAYLOAD = {
    "product": {
        "id": 77,
        "title": "Shelf Thing",
        "handle": "shelf-thing",
        "body_html": "A box.",
        "vendor": "SnapShelf",
        "product_type": "home",
        "tags": "home, storage",
        "updated_at": "2026-12-14T00:00:00Z",
        "variants": [
            {
                "id": 900,
                "sku": "4006381333931",
                "barcode": "4006381333931",
                "price": "19.90",
                "inventory_item_id": 555,
                "inventory_quantity": 0,
            }
        ],
    }
}


def test_missing_credentials_raise():
    with pytest.raises(CommerceError, match="SNAP_SHOPIFY"):
        ShopifyAdmin("", "")


def test_create_product_request_shape():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and "products.json" in path:
            return httpx.Response(200, json={"products": []})
        if request.method == "POST" and path.endswith("/products.json"):
            return httpx.Response(201, json={"product": {"id": 77}})
        if request.method == "GET" and path.endswith("/products/77.json"):
            return httpx.Response(200, json=PRODUCT_PAYLOAD)
        return httpx.Response(404, text="unexpected")

    shop, seen = make_client(handler)
    product = shop.upsert_product(draft())

    assert product.id == 77
    assert product.quantity == 0

    create = next(r for r in seen if r.method == "POST" and r.url.path.endswith("/products.json"))
    assert str(create.url).startswith(
        "https://demo-store.myshopify.com/admin/api/2024-10/products.json"
    )
    assert create.headers["X-Shopify-Access-Token"] == "shpat_secret123"
    body = json.loads(create.content)
    assert body["product"]["title"] == "Shelf Thing"
    assert body["product"]["vendor"] == "SnapShelf"
    assert body["product"]["tags"] == "home, storage"
    variant = body["product"]["variants"][0]
    assert variant["barcode"] == "4006381333931"
    assert variant["sku"] == "4006381333931"
    assert variant["price"] == "19.90"


def test_set_quantity_request_shape():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        query = str(request.url)
        if request.method == "GET" and "products.json" in path and "barcode=" in query:
            return httpx.Response(200, json={"products": [PRODUCT_PAYLOAD["product"]]})
        if request.method == "GET" and path.endswith("/locations.json"):
            return httpx.Response(
                200, json={"locations": [{"id": 4242, "active": True}]}
            )
        if request.method == "POST" and path.endswith("/inventory_levels/set.json"):
            return httpx.Response(200, json={"inventory_levels": []})
        if request.method == "GET" and path.endswith("/products/77.json"):
            return httpx.Response(200, json=PRODUCT_PAYLOAD)
        return httpx.Response(404, text=f"unexpected {request.method} {path}")

    shop, seen = make_client(handler)
    product = shop.set_quantity("4006381333931", 12)
    assert product.id == 77

    set_call = next(
        r for r in seen if r.url.path.endswith("/inventory_levels/set.json")
    )
    body = json.loads(set_call.content)
    assert body == {
        "location_id": 4242,
        "inventory_item_id": 555,
        "available": 12,
    }
    # location resolved once and reused
    locations = [r for r in seen if r.url.path.endswith("/locations.json")]
    assert len(locations) == 1
    shop.set_quantity("4006381333931", 3)
    assert len([r for r in seen if r.url.path.endswith("/locations.json")]) == 1


def test_auth_failure_maps_to_commerce_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Unauthorized")

    shop, _ = make_client(handler)
    with pytest.raises(CommerceError, match="access token"):
        shop.upsert_product(draft())


def test_shopify_errors_body_maps_to_commerce_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"errors": {"title": ["can't be blank"]}})

    shop, _ = make_client(handler)
    with pytest.raises(CommerceError, match="can't be blank"):
        shop.upsert_product(draft())


def test_list_products_maps_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"products": [PRODUCT_PAYLOAD["product"]]})

    shop, _ = make_client(handler)
    products = shop.list_products()
    assert len(products) == 1
    p = products[0]
    assert p.title == "Shelf Thing"
    assert p.barcode == "4006381333931"
    assert p.categories == ["home", "storage"]
    assert p.price == 19.9
    assert p.quantity == 0


def _existing_product_handler():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and "products.json" in path:
            return httpx.Response(200, json={"products": [PRODUCT_PAYLOAD["product"]]})
        if request.method == "PUT" and path.endswith("/products/77.json"):
            return httpx.Response(200, json=PRODUCT_PAYLOAD)
        if request.method == "GET" and path.endswith("/products/77.json"):
            return httpx.Response(200, json=PRODUCT_PAYLOAD)
        return httpx.Response(404, text=f"unexpected {request.method} {path}")

    return handler


def test_barcode_only_update_sends_no_product_put():
    """A count-tab sync (barcode + quantity) must not rewrite the listing."""
    shop, seen = make_client(_existing_product_handler())
    product = shop.upsert_product(CatalogDraft(barcode="4006381333931"))
    assert product.id == 77
    assert not any(r.method == "PUT" for r in seen)


def test_partial_update_sends_only_provided_fields():
    shop, seen = make_client(_existing_product_handler())
    shop.upsert_product(CatalogDraft(barcode="4006381333931", price=25.0))
    puts = [r for r in seen if r.method == "PUT"]
    assert len(puts) == 1
    body = json.loads(puts[0].content)
    # only the variant price goes out: no title/body_html/vendor/tags blanking
    assert body == {"product": {"variants": [{"id": 900, "price": "25.00"}]}}


def test_full_update_sends_catalog_fields():
    shop, seen = make_client(_existing_product_handler())
    shop.upsert_product(draft())
    puts = [r for r in seen if r.method == "PUT"]
    assert len(puts) == 1
    body = json.loads(puts[0].content)["product"]
    assert body["title"] == "Shelf Thing"
    assert body["vendor"] == "SnapShelf"
    assert body["tags"] == "home, storage"
    assert body["body_html"] == "A box."
    assert "handle" not in body  # handle only set on create
