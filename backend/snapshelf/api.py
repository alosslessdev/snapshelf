"""FastAPI application: scan pipeline, live barcode counting, inventory sync,
realtime WebSocket, and the mobile PWA static host."""
from __future__ import annotations

import asyncio
import base64
import binascii
import io
import json
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from .background import BackgroundSpec
from .barcode import CountSessionStore, count_hits, read_hits
from .catalog import CatalogDraft, draft_from_vlm
from .commerce import CommerceError, MockShopify, ShopifyAdmin
from .commerce.base import CommerceClient
from .config import Settings, settings as default_settings
from .events import Hub
from .pipeline import Pipeline
from .segmentation import Segmenter
from .vlm import OllamaVLM

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


@dataclass
class AppState:
    hub: Hub
    commerce: CommerceClient
    pipeline: Pipeline
    sessions: CountSessionStore
    vlm: OllamaVLM
    settings: Settings


def build_state(settings: Settings = default_settings) -> AppState:
    if settings.commerce == "mock":
        commerce: CommerceClient = MockShopify(settings.db_path)
    elif settings.commerce == "shopify":
        commerce = ShopifyAdmin(
            settings.shop_domain, settings.shop_token, settings.shop_api_version
        )
    else:
        raise ValueError(f"unknown SNAP_COMMERCE value: {settings.commerce!r}")
    vlm = OllamaVLM(settings.ollama_url, settings.ollama_model, settings.vlm_timeout_s)
    pipeline = Pipeline(Segmenter(settings.segment_model), vlm)
    return AppState(
        hub=Hub(),
        commerce=commerce,
        pipeline=pipeline,
        sessions=CountSessionStore(settings.session_ttl_s),
        vlm=vlm,
        settings=settings,
    )


# -- helpers -----------------------------------------------------------------


def decode_image(data: bytes) -> Image.Image:
    if not data:
        raise HTTPException(status_code=400, detail="empty upload")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="image larger than 25 MB")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail=f"not a readable image: {exc}") from exc
    # Phone photos carry EXIF orientation; honour it before detection.
    return ImageOps.exif_transpose(image).convert("RGB")


def decode_b64_image(value: str) -> Image.Image:
    payload = value.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        data = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="invalid base64 image") from exc
    return decode_image(data)


def image_data_url(image: Image.Image, quality: int = 90) -> str:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def draft_from_dict(data: dict[str, Any]) -> CatalogDraft:
    """Rebuild a draft from a client payload without trusting its shape."""
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="draft must be an object")
    return draft_from_vlm(
        {
            "name": data.get("name"),
            "categories": data.get("categories"),
            "description": data.get("description"),
            "brand": data.get("brand"),
            "price": data.get("price"),
            "barcode": data.get("barcode"),
            "item_count": data.get("item_count"),
        },
        [data["barcode"]] if isinstance(data.get("barcode"), str) else [],
    )


class FrameIn(BaseModel):
    image: str
    session_id: str | None = None


class SyncIn(BaseModel):
    draft: dict[str, Any]
    quantity: int = Field(ge=0, le=100_000)


# -- app ---------------------------------------------------------------------


def create_app(state: AppState | None = None) -> FastAPI:
    state = state or build_state()
    app = FastAPI(title="SnapShelf", version="1.0.0")
    app.state.snap = state

    @app.post("/api/scan")
    async def scan(
        file: UploadFile = File(...),
        background: str | None = Form(None),
    ) -> dict[str, Any]:
        data = await file.read()
        image = decode_image(data)
        spec = None
        if background:
            try:
                spec = BackgroundSpec.from_dict(json.loads(background))
            except json.JSONDecodeError as exc:
                raise HTTPException(status_code=400, detail="background must be JSON") from exc
        result = await run_in_threadpool(state.pipeline.run, image, spec)
        payload = result.to_dict()
        payload["product_image"] = image_data_url(result.product_image)
        return payload

    @app.post("/api/frames")
    async def frames(body: FrameIn) -> dict[str, Any]:
        image = decode_b64_image(body.image)
        hits = await run_in_threadpool(read_hits, image)
        frame_counts = count_hits(hits)
        session_id = body.session_id or uuid.uuid4().hex[:12]
        merged = state.sessions.record(session_id, frame_counts)
        quantity = sum(merged.values())
        state.hub.publish(
            {
                "type": "count",
                "session_id": session_id,
                "counts": merged,
                "quantity": quantity,
            }
        )
        return {
            "session_id": session_id,
            "frame_counts": frame_counts,
            "counts": merged,
            "quantity": quantity,
            "hits": [h.to_dict() for h in hits],
        }

    @app.post("/api/frames/{session_id}/reset")
    async def reset_counts(session_id: str) -> dict[str, Any]:
        state.sessions.reset(session_id)
        state.hub.publish(
            {"type": "count", "session_id": session_id, "counts": {}, "quantity": 0}
        )
        return {"session_id": session_id, "counts": {}, "quantity": 0}

    @app.post("/api/inventory/sync")
    async def sync(body: SyncIn) -> dict[str, Any]:
        draft = draft_from_dict(body.draft)
        if not draft.barcode:
            raise HTTPException(status_code=400, detail="a barcode is required to sync")
        try:
            product = await run_in_threadpool(state.commerce.upsert_product, draft)
            product = await run_in_threadpool(
                state.commerce.set_quantity, draft.barcode, body.quantity
            )
        except CommerceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        state.hub.publish(
            {"type": "inventory", "action": "upsert", "product": product.to_dict()}
        )
        return {"product": product.to_dict()}

    @app.get("/api/inventory")
    async def inventory() -> dict[str, Any]:
        products = await run_in_threadpool(state.commerce.list_products)
        return {"products": [p.to_dict() for p in products]}

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        ollama_up = False
        try:
            import httpx

            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{state.settings.ollama_url}/api/tags")
                ollama_up = response.status_code == 200
        except Exception:
            ollama_up = False
        return {
            "ok": True,
            "commerce": state.settings.commerce,
            "vlm_model": state.settings.ollama_model,
            "ollama_reachable": ollama_up,
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        hub = state.hub
        queue, unsubscribe = hub.subscribe()
        try:
            products = await run_in_threadpool(state.commerce.list_products)
            await ws.send_json(
                {
                    "type": "snapshot",
                    "products": [p.to_dict() for p in products],
                    "count_sessions": state.sessions.snapshot(),
                }
            )

            async def reader() -> None:
                while True:
                    await ws.receive_text()

            async def writer() -> None:
                while True:
                    event = await queue.get()
                    await ws.send_json(event)

            reader_task = asyncio.create_task(reader())
            writer_task = asyncio.create_task(writer())
            done, pending = await asyncio.wait(
                {reader_task, writer_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc is not None and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        except WebSocketDisconnect:
            pass
        finally:
            unsubscribe()

    static_dir = state.settings.static_dir
    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="mobile")
    return app
