"""VLM extraction: JSON parsing robustness and the Ollama request shape."""
from __future__ import annotations

import json

import httpx
import pytest

from snapshelf.vlm import OllamaVLM, PROMPT, parse_vlm_content

from .conftest import make_product_photo


def test_parses_clean_json():
    out = parse_vlm_content('{"name": "Widget", "categories": ["a"]}')
    assert out.ok
    assert out.data["name"] == "Widget"


def test_parses_json_wrapped_in_prose():
    out = parse_vlm_content('Sure! Here is the JSON:\n{"name": "Widget"}\nHope that helps.')
    assert out.ok
    assert out.data == {"name": "Widget"}


@pytest.mark.parametrize(
    "content,error",
    [
        ("", "vlm_empty_response"),
        ("   ", "vlm_empty_response"),
        ("no json here at all", "vlm_no_json"),
        ("{broken json", "vlm_no_json"),
        ("[1, 2, 3]", "vlm_not_an_object"),
    ],
)
def test_rejects_bad_content(content, error):
    out = parse_vlm_content(content)
    assert not out.ok
    assert out.error == error


def _client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ollama_request_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["payload"] = json.loads(request.content)
        content = json.dumps({"name": "Widget", "categories": ["tools"]})
        return httpx.Response(200, json={"message": {"content": content}})

    vlm = OllamaVLM("http://127.0.0.1:11434", "qwen2.5vl:3b", client=_client_with(handler))
    result = vlm.extract(make_product_photo(n_barcodes=0))

    assert result.ok
    assert result.data["name"] == "Widget"
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    payload = seen["payload"]
    assert payload["model"] == "qwen2.5vl:3b"
    assert payload["stream"] is False
    assert payload["format"] == "json"
    message = payload["messages"][0]
    assert message["role"] == "user"
    assert message["content"] == PROMPT
    assert len(message["images"]) == 1
    assert len(message["images"][0]) > 1000  # base64 JPEG payload


def test_ollama_http_error_is_reported_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="model is loading")

    vlm = OllamaVLM("http://x", "m", client=_client_with(handler))
    result = vlm.extract(make_product_photo(n_barcodes=0))
    assert not result.ok
    assert result.error.startswith("ollama_http_500")


def test_ollama_unreachable_is_reported_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    vlm = OllamaVLM("http://x", "m", client=_client_with(handler))
    result = vlm.extract(make_product_photo(n_barcodes=0))
    assert not result.ok
    assert result.error.startswith("ollama_unreachable")
