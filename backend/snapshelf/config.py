"""Runtime configuration for SnapShelf (env-driven, no secrets in code)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent.parent  # snapshelf/
BACKEND_DIR = PROJECT_DIR / "backend"


def _path(env: str, default: Path) -> Path:
    return Path(os.getenv(env, str(default)))


@dataclass(frozen=True)
class Settings:
    ollama_url: str = os.getenv("SNAP_OLLAMA_URL", "http://127.0.0.1:11434")
    ollama_model: str = os.getenv("SNAP_OLLAMA_MODEL", "qwen2.5vl:3b")
    vlm_timeout_s: float = float(os.getenv("SNAP_VLM_TIMEOUT", "180"))
    # "mock" = local SQLite Shopify emulator, "shopify" = real Admin REST API
    commerce: str = os.getenv("SNAP_COMMERCE", "mock").lower()
    db_path: Path = _path("SNAP_DB_PATH", PROJECT_DIR / "data" / "mock_shopify.sqlite3")
    static_dir: Path = _path("SNAP_STATIC_DIR", PROJECT_DIR / "mobile")
    segment_model: str = os.getenv("SNAP_SEGMENT_MODEL", "u2net")
    # count sessions older than this are dropped (seconds)
    session_ttl_s: float = float(os.getenv("SNAP_SESSION_TTL", "1800"))
    # real Shopify credentials (only used when SNAP_COMMERCE=shopify)
    shop_domain: str = os.getenv("SNAP_SHOPIFY_SHOP", "")  # e.g. my-store.myshopify.com
    shop_token: str = os.getenv("SNAP_SHOPIFY_TOKEN", "")
    shop_api_version: str = os.getenv("SNAP_SHOPIFY_API_VERSION", "2024-10")
    host: str = os.getenv("SNAP_HOST", "127.0.0.1")
    port: int = int(os.getenv("SNAP_PORT", "8000"))


settings = Settings()
