"""Real Shopify Admin REST API client.

Uses product lookup by barcode, product create/update, and the
inventory_levels/set endpoint (resolving the first active location once).
Credentials come from env: SNAP_SHOPIFY_SHOP + SNAP_SHOPIFY_TOKEN.

Request shaping is covered by tests with a mocked transport; a live run needs
real store credentials.
"""
from __future__ import annotations

from typing import Any

import httpx

from ..catalog import CatalogDraft
from .base import CommerceError, Product
from .mock_shopify import _slugify


class ShopifyAdmin:
    def __init__(
        self,
        domain: str,
        token: str,
        api_version: str = "2024-10",
        client: httpx.Client | None = None,
        timeout_s: float = 30.0,
    ):
        if not domain or not token:
            raise CommerceError(
                "SNAP_COMMERCE=shopify requires SNAP_SHOPIFY_SHOP and SNAP_SHOPIFY_TOKEN"
            )
        self.base_url = f"https://{domain.strip('/')}/admin/api/{api_version}"
        self._client = client or httpx.Client(timeout=timeout_s)
        self._headers = {
            "X-Shopify-Access-Token": token,
            "Content-Type": "application/json",
        }
        self._location_id: int | None = None

    # -- HTTP ---------------------------------------------------------------

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        try:
            response = self._client.request(
                method, f"{self.base_url}{path}", json=payload, headers=self._headers
            )
        except httpx.HTTPError as exc:
            raise CommerceError(f"shopify transport error: {exc}") from exc
        if response.status_code == 401:
            raise CommerceError("shopify rejected the access token (401)")
        if response.status_code >= 400:
            raise CommerceError(
                f"shopify {method} {path} failed ({response.status_code}): "
                f"{response.text[:300]}"
            )
        if not response.content:
            return {}
        body = response.json()
        if isinstance(body, dict) and body.get("errors"):
            raise CommerceError(f"shopify errors: {str(body['errors'])[:300]}")
        return body if isinstance(body, dict) else {}

    # -- CommerceClient ------------------------------------------------------

    def upsert_product(self, draft: CatalogDraft) -> Product:
        if not draft.barcode and not draft.name:
            raise CommerceError("product needs at least a name or a barcode")
        existing = self._find_by_barcode(draft.barcode) if draft.barcode else None
        # PATCH semantics: only fields the draft carries are sent, so a
        # barcode-only sync cannot blank out an existing listing.
        product_body: dict[str, Any] = {}
        if draft.name:
            product_body["title"] = draft.name
        if draft.description is not None:
            product_body["body_html"] = draft.description
        if draft.brand:
            product_body["vendor"] = draft.brand
        if draft.categories:
            product_body["product_type"] = draft.categories[0]
            product_body["tags"] = ", ".join(draft.categories)

        if existing is None:
            title = draft.name or f"Item {draft.barcode}"
            product_body["title"] = title
            product_body["handle"] = _slugify(title)
            product_body["variants"] = [
                {
                    "sku": draft.barcode or product_body["handle"].upper()[:40],
                    "barcode": draft.barcode or "",
                    "price": f"{draft.price:.2f}" if draft.price else "0.00",
                }
            ]
            body = self._request("POST", "/products.json", {"product": product_body})
            product_id = int(body["product"]["id"])
        else:
            product_id = int(existing["id"])
            if draft.price is not None and existing.get("variants"):
                product_body["variants"] = [
                    {"id": existing["variants"][0]["id"], "price": f"{draft.price:.2f}"}
                ]
            if product_body:
                self._request("PUT", f"/products/{product_id}.json", {"product": product_body})
        return self._read_product(product_id)

    def set_quantity(self, barcode: str, quantity: int) -> Product:
        if quantity < 0:
            raise CommerceError("quantity cannot be negative")
        product = self._find_by_barcode(barcode)
        if product is None:
            raise CommerceError(f"no shopify product with barcode {barcode}")
        variant = product.get("variants", [{}])[0]
        inventory_item_id = variant.get("inventory_item_id")
        if inventory_item_id is None:
            raise CommerceError("variant has no inventory_item_id")
        self._request(
            "POST",
            "/inventory_levels/set.json",
            {
                "location_id": self._location_id_or_fetch(),
                "inventory_item_id": inventory_item_id,
                "available": quantity,
            },
        )
        return self._read_product(int(product["id"])) or _raise_missing(barcode)

    def list_products(self) -> list[Product]:
        body = self._request("GET", "/products.json?limit=250")
        products = []
        for raw in body.get("products", []):
            products.append(_from_shopify_product(raw))
        return products

    def get_product_by_barcode(self, barcode: str) -> Product | None:
        raw = self._find_by_barcode(barcode)
        return _from_shopify_product(raw) if raw else None

    # -- helpers -------------------------------------------------------------

    def _find_by_barcode(self, barcode: str) -> dict | None:
        body = self._request("GET", f"/products.json?barcode={barcode}&limit=1")
        products = body.get("products", [])
        return products[0] if products else None

    def _read_product(self, product_id: int) -> Product:
        body = self._request("GET", f"/products/{product_id}.json")
        product = body.get("product")
        if not product:
            raise CommerceError(f"shopify returned no product {product_id}")
        return _from_shopify_product(product)

    def _location_id_or_fetch(self) -> int:
        if self._location_id is not None:
            return self._location_id
        body = self._request("GET", "/locations.json?limit=1")
        locations = [loc for loc in body.get("locations", []) if loc.get("active")]
        if not locations:
            raise CommerceError("shop has no active location for inventory updates")
        self._location_id = int(locations[0]["id"])
        return self._location_id


def _raise_missing(barcode: str) -> Product:
    raise CommerceError(f"no shopify product with barcode {barcode}")


def _from_shopify_product(raw: dict) -> Product:
    variants = raw.get("variants") or [{}]
    variant = variants[0]
    quantity = variant.get("inventory_quantity")
    if quantity is None:
        quantity = 0
    tags = raw.get("tags") or ""
    return Product(
        id=int(raw.get("id", 0)),
        title=raw.get("title", ""),
        handle=raw.get("handle", ""),
        categories=[t.strip() for t in tags.split(",") if t.strip()],
        description=raw.get("body_html") or None,
        brand=raw.get("vendor") or None,
        barcode=variant.get("barcode") or None,
        sku=variant.get("sku") or "",
        price=float(variant["price"]) if variant.get("price") else None,
        quantity=int(quantity),
        updated_at=raw.get("updated_at", ""),
    )
