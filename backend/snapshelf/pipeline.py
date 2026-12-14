"""Scan pipeline: segment -> replace background -> read barcodes -> VLM draft."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from .background import BackgroundSpec, replace_background
from .barcode import BarcodeHit, count_hits, read_hits
from .catalog import CatalogDraft, draft_from_vlm
from .segmentation import Segmenter
from .vlm import OllamaVLM


@dataclass
class ScanResult:
    product_image: Image.Image
    original_size: tuple[int, int]
    draft: CatalogDraft
    counts: dict[str, int]  # barcode value -> instances in frame
    hits: list[BarcodeHit]
    quantity: int | None
    quantity_source: str | None  # "barcode" | "vlm" | None
    timings_ms: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_size": list(self.original_size),
            "draft": self.draft.to_dict(),
            "counts": self.counts,
            "hits": [h.to_dict() for h in self.hits],
            "quantity": self.quantity,
            "quantity_source": self.quantity_source,
            "timings_ms": {k: round(v, 1) for k, v in self.timings_ms.items()},
            "warnings": self.warnings,
        }


class Pipeline:
    def __init__(self, segmenter: Segmenter, vlm: OllamaVLM):
        self.segmenter = segmenter
        self.vlm = vlm

    def run(self, image: Image.Image, background: BackgroundSpec | None = None) -> ScanResult:
        spec = background or BackgroundSpec()
        warnings: list[str] = []
        timings: dict[str, float] = {}

        def timed(name: str):
            class _Timer:
                def __enter__(self):
                    self.t0 = time.perf_counter()
                    return self

                def __exit__(self, *exc):
                    timings[name] = (time.perf_counter() - self.t0) * 1000.0

            return _Timer()

        with timed("segment"):
            cutout = self.segmenter.cutout(image)
        with timed("background"):
            product_image = replace_background(cutout, spec)
        with timed("barcode"):
            hits = read_hits(image)
        with timed("vlm"):
            extraction = self.vlm.extract(image)
        if not extraction.ok:
            warnings.append(f"vlm_failed: {extraction.error}")

        ordered_barcodes = list(dict.fromkeys(h.value for h in hits))
        draft = draft_from_vlm(extraction.data, ordered_barcodes)
        counts = count_hits(hits)

        quantity, source = _resolve_quantity(draft, counts)
        return ScanResult(
            product_image=product_image,
            original_size=image.size,
            draft=draft,
            counts=counts,
            hits=hits,
            quantity=quantity,
            quantity_source=source,
            timings_ms=timings,
            warnings=warnings,
        )


def _resolve_quantity(
    draft: CatalogDraft, counts: dict[str, int]
) -> tuple[int | None, str | None]:
    """Barcode instances are the ground truth; the VLM count only fills the gap."""
    if draft.barcode and counts.get(draft.barcode):
        return counts[draft.barcode], "barcode"
    if draft.item_count:
        return draft.item_count, "vlm"
    return None, None
