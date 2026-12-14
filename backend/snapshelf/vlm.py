"""VLM catalog extraction via a local Ollama vision model.

The VLM returns strict JSON (Ollama `format: json`) describing the product:
name, categories, description, brand, price, barcode and item_count.
Barcode digits here are only a fallback — zxing readings are authoritative.
"""
from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from PIL import Image

PROMPT = """\
You are the cataloguing engine of an ecommerce listing tool.
Analyze the product photo and reply with ONE JSON object, no prose, with exactly these keys:

{
  "name": short product title as it should appear in a store (string),
  "categories": 2 to 5 short category strings (array of strings),
  "description": one or two sentence marketing description (string),
  "brand": brand name or null (string or null),
  "price": suggested retail price as a number in USD or null (number or null),
  "barcode": the digits of any barcode visible in the image or null (string or null),
  "item_count": number of identical physical items visible in the image (integer or null)
}

Rules:
- If an element is not visible, use null (or an empty array for categories).
- item_count counts separate identical units, e.g. three identical boxes = 3.
- Categories are lowercase nouns like "electronics", "kitchen", "apparel".
"""

_MAX_IMAGE_SIDE = 1024


@dataclass
class VLMExtraction:
    data: dict[str, Any] = field(default_factory=dict)
    raw: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.data)


def _encode(image: Image.Image) -> str:
    if max(image.size) > _MAX_IMAGE_SIDE:
        scale = _MAX_IMAGE_SIDE / max(image.size)
        image = image.resize(
            (round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS
        )
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class OllamaVLM:
    """Talks to the Ollama /api/chat endpoint with an image attachment."""

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_s: float = 180.0,
        client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._client = client or httpx.Client(timeout=timeout_s)

    def extract(self, image: Image.Image) -> VLMExtraction:
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {
                    "role": "user",
                    "content": PROMPT,
                    "images": [_encode(image)],
                }
            ],
        }
        try:
            response = self._client.post(
                f"{self.base_url}/api/chat", json=payload, timeout=self.timeout_s
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            detail = _short(exc.response.text)
            return VLMExtraction(error=f"ollama_http_{exc.response.status_code}: {detail}")
        except (httpx.HTTPError, ValueError) as exc:
            return VLMExtraction(error=f"ollama_unreachable: {type(exc).__name__}: {exc}")

        content = (body.get("message") or {}).get("content", "")
        if isinstance(content, list):  # some models stream content blocks
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return parse_vlm_content(content)


def parse_vlm_content(content: str) -> VLMExtraction:
    """Parse the model's reply into a dict; tolerate prose around the JSON."""
    if not isinstance(content, str) or not content.strip():
        return VLMExtraction(error="vlm_empty_response")
    text = content.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return VLMExtraction(raw=text, error="vlm_no_json")
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return VLMExtraction(raw=text, error="vlm_invalid_json")
    if not isinstance(data, dict):
        return VLMExtraction(raw=text, error="vlm_not_an_object")
    return VLMExtraction(data=data, raw=text)


def _short(text: str, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", text).strip()[:limit]
