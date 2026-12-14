"""Catalog draft: normalised product data produced by the scan pipeline."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable

_MAX_NAME = 120
_MAX_CATEGORIES = 6
_MAX_DESCRIPTION = 1000


@dataclass
class CatalogDraft:
    name: str | None = None
    categories: list[str] = field(default_factory=list)
    description: str | None = None
    brand: str | None = None
    price: float | None = None
    barcode: str | None = None
    barcode_source: str | None = None  # "zxing" (authoritative) | "vlm" (fallback)
    item_count: int | None = None  # VLM estimate of identical items in frame
    source: str = "vlm"  # which extractor produced this draft

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_categories(raw: Iterable[Any] | str | None) -> list[str]:
    """Strip, dedupe (order-preserving), cap at _MAX_CATEGORIES."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    seen: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = re.sub(r"\s+", " ", item).strip().strip(",;:#")
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key not in {s.casefold() for s in seen}:
            seen.append(cleaned[:60])
        if len(seen) >= _MAX_CATEGORIES:
            break
    return seen


def normalize_price(raw: Any) -> float | None:
    """Accept 12.5, '12.5', '$12.50', 'USD 12.50'; reject anything unparseable."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        m = re.search(r"\d+(?:[.,]\d{1,2})?", raw.replace(",", ""))
        if not m:
            return None
        value = float(m.group(0))
    else:
        return None
    if value < 0 or value > 1_000_000:
        return None
    return round(value, 2)


def normalize_item_count(raw: Any) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= 10_000 else None


def clean_text(raw: Any, limit: int) -> str | None:
    if not isinstance(raw, str):
        return None
    text = re.sub(r"\s+", " ", raw).strip()
    if not text or text.lower() in {"null", "none", "unknown", "n/a"}:
        return None
    return text[:limit]


def normalize_barcode(raw: Any) -> str | None:
    """Digits-only barcode, 8..14 chars (UPC-A/EAN-8/EAN-13/ITF-14 lengths)."""
    if not isinstance(raw, str):
        return None
    digits = re.sub(r"\D", "", raw)
    return digits if 8 <= len(digits) <= 14 else None


def draft_from_vlm(vlm_data: dict[str, Any], zxing_barcodes: list[str]) -> CatalogDraft:
    """Merge VLM JSON with barcode-reader results.

    Barcode precedence: zxing detections win over the VLM's visual guess —
    the reader is exact, the VLM is not.
    """
    if not isinstance(vlm_data, dict):
        vlm_data = {}

    barcode: str | None = None
    source: str | None = None
    if zxing_barcodes:
        barcode = zxing_barcodes[0]
        source = "zxing"
    else:
        barcode = normalize_barcode(vlm_data.get("barcode"))
        source = "vlm" if barcode else None

    name = clean_text(vlm_data.get("name"), _MAX_NAME)
    return CatalogDraft(
        name=name,
        categories=normalize_categories(vlm_data.get("categories")),
        description=clean_text(vlm_data.get("description"), _MAX_DESCRIPTION),
        brand=clean_text(vlm_data.get("brand"), 60),
        price=normalize_price(vlm_data.get("price")),
        barcode=barcode,
        barcode_source=source,
        item_count=normalize_item_count(vlm_data.get("item_count")),
        source="vlm",
    )
