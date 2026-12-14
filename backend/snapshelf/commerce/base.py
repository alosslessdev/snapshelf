"""Commerce backends: a mock Shopify emulator and the real Admin API client."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Protocol, runtime_checkable

from ..catalog import CatalogDraft


@dataclass
class Product:
    id: int
    title: str
    handle: str
    categories: list[str]
    description: str | None
    brand: str | None
    barcode: str | None
    sku: str
    price: float | None
    quantity: int
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CommerceError(RuntimeError):
    """Backend rejected the operation (validation, auth, transport)."""


@runtime_checkable
class CommerceClient(Protocol):
    def upsert_product(self, draft: CatalogDraft) -> Product: ...

    def set_quantity(self, barcode: str, quantity: int) -> Product: ...

    def list_products(self) -> list[Product]: ...

    def get_product_by_barcode(self, barcode: str) -> Product | None: ...
