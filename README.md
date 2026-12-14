# SnapShelf

Mobile-first web app that turns a shelf photo into a live ecommerce listing:

1. **Segment** the item out of the photo (rembg / U²-Net) and **replace the background**
   (white, studio gradient, warm, dark — with an optional contact shadow).
2. **Extract catalog data** with a local VLM (qwen2.5vl via Ollama): name, categories,
   description, brand, price, barcode, item count.
3. **Count units by barcode** — zxing-cpp reads *every* barcode instance in the frame;
   a live counting session keeps the high-water mark per barcode, so re-scanning never
   double-counts.
4. **Sync inventory to Shopify in real time** — a WebSocket broadcasts every upsert,
   so open devices see stock change instantly. The default backend is a local
   **mock Shopify** (SQLite, Admin-API-shaped); `SNAP_COMMERCE=shopify` switches to the
   real Admin REST API.

```
photo ─┬─ segmentation ─ background replace ─▶ product shot
       ├─ zxing barcode reader ──────────────▶ per-SKU unit counts ─┐
       └─ VLM (Ollama) ──────────────────────▶ catalog draft ───────┤
                                                                    ▼
                                        inventory sync ─▶ mock/real Shopify
                                                                    │
                                        WebSocket ◀─────────────────┘
                                                                    ▼
                                        mobile PWA (scan / count / inventory)
```

## Layout

```
snapshelf/
├── backend/
│   ├── snapshelf/
│   │   ├── api.py            FastAPI: /api/scan, /api/frames, /api/inventory/sync, /ws
│   │   ├── pipeline.py       segment → background → barcodes → VLM merge
│   │   ├── segmentation.py   rembg cutout
│   │   ├── background.py     backdrop compositing + shadow
│   │   ├── barcode.py        zxing detection, counting, session merge
│   │   ├── vlm.py            Ollama vision chat → strict JSON
│   │   ├── catalog.py        draft normalisation & precedence rules
│   │   ├── events.py         realtime event hub (thread-safe publish)
│   │   └── commerce/
│   │       ├── mock_shopify.py   SQLite Admin-API emulator (default)
│   │       └── shopify_admin.py  real Shopify Admin REST client
│   └── tests/                74 tests: pipeline, counting, API, WS, both backends
├── mobile/                   dependency-free PWA (Scan / Count / Inventory tabs)
└── history/                  session-archive.zip — full build transcript + HTML viewer
```

## Run

```bash
cd snapshelf
uv venv --python /usr/bin/python3 --system-site-packages .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt
# local VLM (once):
ollama pull qwen2.5vl:3b

.venv/bin/python -m uvicorn snapshelf.main:app --app-dir backend --port 8010
# open http://127.0.0.1:8010 on the phone or desktop
```

Tests: `cd backend && ../.venv/bin/python -m pytest`

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/scan` | multipart photo (+ optional `background` JSON) → product shot dataURL, catalog draft, barcode counts, quantity |
| POST | `/api/frames` | `{image: b64, session_id?}` → fast barcode-only count, max-merged per session |
| POST | `/api/frames/{id}/reset` | clear a counting session |
| POST | `/api/inventory/sync` | `{draft, quantity}` → upsert product + set stock, broadcast |
| GET | `/api/inventory` | current products + stock |
| GET | `/api/health` | backend/model status |
| WS | `/ws` | `snapshot`, `inventory`, `count` events |

## Configuration (env)

| Variable | Default | Meaning |
|---|---|---|
| `SNAP_COMMERCE` | `mock` | `mock` (local SQLite) or `shopify` |
| `SNAP_SHOPIFY_SHOP` / `SNAP_SHOPIFY_TOKEN` | – | real store credentials (required for `shopify`) |
| `SNAP_OLLAMA_URL` / `SNAP_OLLAMA_MODEL` | `127.0.0.1:11434` / `qwen2.5vl:3b` | VLM endpoint |
| `SNAP_DB_PATH` | `data/mock_shopify.sqlite3` | mock store database |
| `SNAP_SEGMENT_MODEL` | `u2net` | rembg model |

## Counting rules

- Every barcode instance detected in a frame = one unit of that SKU.
- Sessions merge with `max` per barcode: re-scanning the same items never inflates
  the count; items leaving the frame don't decrease it; `reset` starts over.
- Quantity precedence for a listing: barcode instances → VLM `item_count` → manual
  entry in the form (never silently guessed).
- Barcode precedence: zxing reading wins over the VLM's visual guess.
