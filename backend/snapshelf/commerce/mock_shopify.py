"""Mock Shopify backend.

Emulates the subset of the Shopify Admin API this app needs — product upsert
keyed on barcode (like Shopify's SKU/Barcode variant lookup) and inventory
level updates — backed by a local SQLite file so state survives restarts.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..catalog import CatalogDraft
from .base import CommerceError, Product

_SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    handle TEXT NOT NULL UNIQUE,
    description TEXT,
    brand TEXT,
    categories TEXT NOT NULL DEFAULT '[]',
    barcode TEXT UNIQUE,
    sku TEXT NOT NULL UNIQUE,
    price REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inventory (
    product_id INTEGER PRIMARY KEY REFERENCES products(id),
    quantity INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "product"
    return slug[:80]


def _row_to_product(row: sqlite3.Row) -> Product:
    return Product(
        id=row["id"],
        title=row["title"],
        handle=row["handle"],
        categories=json.loads(row["categories"]),
        description=row["description"],
        brand=row["brand"],
        barcode=row["barcode"],
        sku=row["sku"],
        price=row["price"],
        quantity=row["quantity"],
        updated_at=row["updated_at"],
    )


class MockShopify:
    """SQLite-backed stand-in for the Shopify Admin API."""

    def __init__(self, db_path: str | Path):
        self._path = str(db_path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self._path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    # -- Shopify-shaped operations ------------------------------------------

    def upsert_product(self, draft: CatalogDraft) -> Product:
        if not draft.barcode and not draft.name:
            raise CommerceError("product needs at least a name or a barcode")
        title = draft.name or f"Item {draft.barcode}"
        sku = _sku_for(draft)
        now = _now()
        with self._lock, self._db:
            existing = self._find_locked(draft.barcode, sku)
            if existing is None:
                handle = self._unique_handle_locked(_slugify(title))
                cursor = self._db.execute(
                    """INSERT INTO products
                       (title, handle, description, brand, categories, barcode, sku, price,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        title,
                        handle,
                        draft.description,
                        draft.brand,
                        json.dumps(draft.categories),
                        draft.barcode,
                        sku,
                        draft.price,
                        now,
                        now,
                    ),
                )
                product_id = int(cursor.lastrowid)
                self._db.execute(
                    "INSERT INTO inventory (product_id, quantity, updated_at) VALUES (?, 0, ?)",
                    (product_id, now),
                )
            else:
                product_id = existing["id"]
                # Barcode match means "same physical product": refresh only the
                # fields the draft actually carries (barcode-only syncs from the
                # count tab must not wipe the catalog data a scan produced).
                self._db.execute(
                    """UPDATE products SET
                       title = COALESCE(?, title),
                       description = COALESCE(?, description),
                       brand = COALESCE(?, brand),
                       categories = COALESCE(?, categories),
                       price = COALESCE(?, price),
                       updated_at = ?
                       WHERE id = ?""",
                    (
                        draft.name,
                        draft.description,
                        draft.brand,
                        json.dumps(draft.categories) if draft.categories else None,
                        draft.price,
                        now,
                        product_id,
                    ),
                )
        return self._load(product_id)

    def set_quantity(self, barcode: str, quantity: int) -> Product:
        if quantity < 0:
            raise CommerceError("quantity cannot be negative")
        with self._lock, self._db:
            row = self._db.execute(
                "SELECT id FROM products WHERE barcode = ?", (barcode,)
            ).fetchone()
            if row is None:
                raise CommerceError(f"no product with barcode {barcode}")
            product_id = int(row["id"])
            self._db.execute(
                "UPDATE inventory SET quantity = ?, updated_at = ? WHERE product_id = ?",
                (quantity, _now(), product_id),
            )
        return self._load(product_id)

    def list_products(self) -> list[Product]:
        with self._lock:
            rows = self._db.execute(
                """SELECT p.*, i.quantity FROM products p
                   JOIN inventory i ON i.product_id = p.id
                   ORDER BY p.updated_at DESC, p.id DESC"""
            ).fetchall()
        return [_row_to_product(r) for r in rows]

    def get_product_by_barcode(self, barcode: str) -> Product | None:
        with self._lock:
            row = self._db.execute(
                """SELECT p.*, i.quantity FROM products p
                   JOIN inventory i ON i.product_id = p.id WHERE p.barcode = ?""",
                (barcode,),
            ).fetchone()
        return _row_to_product(row) if row else None

    # -- internals -----------------------------------------------------------

    def _find_locked(self, barcode: str | None, sku: str) -> sqlite3.Row | None:
        if barcode:
            row = self._db.execute(
                "SELECT * FROM products WHERE barcode = ?", (barcode,)
            ).fetchone()
            if row is not None:
                return row
        return self._db.execute("SELECT * FROM products WHERE sku = ?", (sku,)).fetchone()

    def _unique_handle_locked(self, base: str) -> str:
        handle = base
        suffix = 2
        while self._db.execute(
            "SELECT 1 FROM products WHERE handle = ?", (handle,)
        ).fetchone():
            handle = f"{base}-{suffix}"
            suffix += 1
        return handle

    def _load(self, product_id: int) -> Product:
        with self._lock:
            row = self._db.execute(
                """SELECT p.*, i.quantity FROM products p
                   JOIN inventory i ON i.product_id = p.id WHERE p.id = ?""",
                (product_id,),
            ).fetchone()
        if row is None:
            raise CommerceError(f"product {product_id} disappeared")
        return _row_to_product(row)

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _sku_for(draft: CatalogDraft) -> str:
    if draft.barcode:
        return draft.barcode
    base = _slugify(draft.name or "item").upper().replace("-", "")
    return base[:40] or "ITEM"
