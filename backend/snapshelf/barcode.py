"""Barcode detection and per-SKU item counting (zxing-cpp).

Counting model: every physical barcode instance in a frame is one item.
Re-scanning the same frame must not inflate counts, so sessions merge with
max-per-barcode (see CountSessionStore).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import zxingcpp
from PIL import Image


@dataclass(frozen=True)
class BarcodeHit:
    value: str
    format: str
    rect: tuple[int, int, int, int] | None  # x, y, w, h

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "format": self.format, "rect": self.rect}


def _format_name(fmt: Any) -> str:
    name = getattr(fmt, "name", None)
    if name:
        return str(name)
    text = str(fmt)
    return text.rsplit(".", 1)[-1]


def _rect(result: Any) -> tuple[int, int, int, int] | None:
    try:
        pos = result.position
        xs = [pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x]
        ys = [pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))
    except Exception:
        return None


def read_hits(image: Image.Image, max_codes: int = 64) -> list[BarcodeHit]:
    """Detect every barcode instance in the frame."""
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    results = zxingcpp.read_barcodes(
        image,
        try_rotate=True,
        try_downscale=True,
        try_denoise=True,
    )[:max_codes]
    hits: list[BarcodeHit] = []
    for res in results:
        value = (res.text or "").strip()
        if not value:
            continue
        hits.append(BarcodeHit(value=value, format=_format_name(res.format), rect=_rect(res)))
    return hits


def count_hits(hits: Iterable[BarcodeHit]) -> dict[str, int]:
    """Instances of each barcode value in one frame."""
    return dict(Counter(h.value for h in hits))


def merge_counts(existing: Mapping[str, int], incoming: Mapping[str, int]) -> dict[str, int]:
    """Max-merge: re-scanning the same items keeps the high-water mark.

    A barcode absent from the new frame is retained (the user panned away).
    """
    merged = dict(existing)
    for value, count in incoming.items():
        if count > merged.get(value, 0):
            merged[value] = count
    return merged


class CountSessionStore:
    """Per-scan-session counts, merged max-per-barcode across frames."""

    def __init__(self, ttl_s: float = 1800.0, clock=None):
        self._ttl_s = ttl_s
        self._clock = clock or (lambda: __import__("time").monotonic())
        self._sessions: dict[str, tuple[float, dict[str, int]]] = {}

    def record(self, session_id: str, incoming: Mapping[str, int]) -> dict[str, int]:
        self._sweep()
        _, existing = self._sessions.get(session_id, (0.0, {}))
        merged = merge_counts(existing, incoming)
        self._sessions[session_id] = (self._clock(), merged)
        return dict(merged)

    def get(self, session_id: str) -> dict[str, int]:
        entry = self._sessions.get(session_id)
        return dict(entry[1]) if entry else {}

    def reset(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def snapshot(self) -> dict[str, dict[str, int]]:
        self._sweep()
        return {sid: dict(counts) for sid, (_, counts) in self._sessions.items()}

    def _sweep(self) -> None:
        now = self._clock()
        expired = [sid for sid, (seen, _) in self._sessions.items() if now - seen > self._ttl_s]
        for sid in expired:
            del self._sessions[sid]
