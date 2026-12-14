"""HTTP API: scan, live counting, inventory sync, websocket, static host."""
from __future__ import annotations

import base64
import json

from fastapi.testclient import TestClient

from snapshelf.api import AppState, build_state, create_app
from snapshelf.config import Settings

from .conftest import EAN13, encode_jpeg_b64, encode_png, make_product_photo

CODE = EAN13 + "1"


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["commerce"] == "mock"
    assert isinstance(body["ollama_reachable"], bool)


def test_scan_returns_catalog_and_product_image(client):
    png = encode_png(make_product_photo(n_barcodes=3))
    res = client.post("/api/scan", files={"file": ("shot.png", png, "image/png")})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["product_image"].startswith("data:image/jpeg;base64,")
    assert body["draft"]["name"] == "Shelf Thing X-100"
    assert body["draft"]["barcode"] == CODE
    assert body["draft"]["barcode_source"] == "zxing"
    assert body["counts"] == {CODE: 3}
    assert body["quantity"] == 3
    assert body["quantity_source"] == "barcode"
    assert body["warnings"] == []
    # timings prove every stage ran
    assert set(body["timings_ms"]) == {"segment", "background", "barcode", "vlm"}


def test_scan_with_custom_background(client):
    png = encode_png(make_product_photo(n_barcodes=0))
    res = client.post(
        "/api/scan",
        files={"file": ("shot.png", png, "image/png")},
        data={"background": json.dumps({"type": "solid", "color": "#000000", "shadow": False})},
    )
    assert res.status_code == 200
    jpeg = base64.b64decode(res.json()["product_image"].split(",", 1)[1])
    from PIL import Image
    import io

    img = Image.open(io.BytesIO(jpeg))
    assert sum(img.getpixel((3, 3))) < 30


def test_scan_rejects_non_image(client):
    res = client.post("/api/scan", files={"file": ("bad.txt", b"not an image", "text/plain")})
    assert res.status_code == 400


def test_scan_rejects_bad_background_json(client):
    png = encode_png(make_product_photo(n_barcodes=0))
    res = client.post(
        "/api/scan",
        files={"file": ("shot.png", png, "image/png")},
        data={"background": "not-json"},
    )
    assert res.status_code == 400


def test_frames_count_and_max_merge(client):
    one = encode_jpeg_b64(make_product_photo(n_barcodes=1))
    three = encode_jpeg_b64(make_product_photo(n_barcodes=3))

    first = client.post("/api/frames", json={"image": one}).json()
    session = first["session_id"]
    assert first["counts"] == {CODE: 1}
    assert first["quantity"] == 1

    # re-scan of the same items must not inflate the count
    again = client.post("/api/frames", json={"image": one, "session_id": session}).json()
    assert again["counts"] == {CODE: 1}

    # more items enter the frame -> high-water mark rises
    more = client.post("/api/frames", json={"image": three, "session_id": session}).json()
    assert more["counts"] == {CODE: 3}
    assert more["quantity"] == 3

    # items leave the frame -> count retained
    back = client.post("/api/frames", json={"image": one, "session_id": session}).json()
    assert back["counts"] == {CODE: 3}

    reset = client.post(f"/api/frames/{session}/reset").json()
    assert reset["counts"] == {}


def test_frames_reject_invalid_base64(client):
    res = client.post("/api/frames", json={"image": "!!!not-base64!!!"})
    assert res.status_code == 400


def test_inventory_sync_and_list(client):
    draft = {
        "name": "Shelf Thing",
        "categories": ["home", "storage"],
        "brand": "SnapShelf",
        "price": 19.9,
        "barcode": CODE,
        "description": "A box.",
    }
    res = client.post("/api/inventory/sync", json={"draft": draft, "quantity": 5})
    assert res.status_code == 200, res.text
    product = res.json()["product"]
    assert product["quantity"] == 5
    assert product["title"] == "Shelf Thing"
    assert product["sku"] == CODE

    # upsert again with a new quantity: same product, no duplicate
    res2 = client.post("/api/inventory/sync", json={"draft": draft, "quantity": 12})
    assert res2.json()["product"]["id"] == product["id"]

    listing = client.get("/api/inventory").json()["products"]
    assert len(listing) == 1
    assert listing[0]["quantity"] == 12


def test_barcode_only_sync_keeps_catalog_fields(client):
    """Count-tab flow: full listing sync first, then {barcode, quantity} only."""
    full = {
        "name": "Shelf Thing",
        "categories": ["home", "storage"],
        "barcode": CODE,
        "price": 19.9,
    }
    client.post("/api/inventory/sync", json={"draft": full, "quantity": 3})
    res = client.post("/api/inventory/sync", json={"draft": {"barcode": CODE}, "quantity": 9})
    assert res.status_code == 200, res.text
    products = client.get("/api/inventory").json()["products"]
    assert len(products) == 1
    product = products[0]
    assert product["title"] == "Shelf Thing"
    assert product["categories"] == ["home", "storage"]
    assert product["price"] == 19.9
    assert product["quantity"] == 9


def test_sync_requires_barcode(client):
    res = client.post(
        "/api/inventory/sync", json={"draft": {"name": "No code"}, "quantity": 1}
    )
    assert res.status_code == 400
    assert "barcode" in res.json()["detail"]


def test_sync_rejects_negative_quantity(client):
    res = client.post(
        "/api/inventory/sync",
        json={"draft": {"barcode": CODE}, "quantity": -3},
    )
    assert res.status_code == 422


def test_websocket_snapshot_and_live_inventory_event(client):
    with client.websocket_connect("/ws") as ws:
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot"
        assert snapshot["products"] == []

        client.post(
            "/api/inventory/sync",
            json={"draft": {"name": "Live Thing", "barcode": CODE}, "quantity": 4},
        )
        event = ws.receive_json()
        assert event["type"] == "inventory"
        assert event["product"]["title"] == "Live Thing"
        assert event["product"]["quantity"] == 4


def test_websocket_broadcasts_count_events(client):
    image = encode_jpeg_b64(make_product_photo(n_barcodes=2))
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()  # snapshot
        client.post("/api/frames", json={"image": image, "session_id": "ws-test"})
        event = ws.receive_json()
        assert event["type"] == "count"
        assert event["session_id"] == "ws-test"
        assert event["counts"] == {CODE: 2}
        assert event["quantity"] == 2


def test_index_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "SnapShelf" in res.text
    assert res.headers["content-type"].startswith("text/html")


def test_build_state_rejects_unknown_commerce(tmp_path):
    bad = Settings(commerce="ebay", db_path=tmp_path / "x.sqlite3", static_dir=tmp_path)
    try:
        build_state(bad)
    except ValueError as exc:
        assert "ebay" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_build_state_mock_uses_settings(tmp_path):
    settings = Settings(commerce="mock", db_path=tmp_path / "m.sqlite3", static_dir=tmp_path)
    state = build_state(settings)
    assert state.settings.commerce == "mock"
    assert state.commerce.list_products() == []
