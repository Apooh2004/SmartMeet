from __future__ import annotations

import socket
from urllib.parse import urlparse

from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import settings
from app.database.connection import SessionLocal

router = APIRouter(tags=["health"])


def _database_status() -> dict:
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "online", "type": "sqlite" if settings.database_url.startswith("sqlite") else "postgresql"}
    except Exception as exc:
        return {"status": "offline", "type": "unknown", "error": type(exc).__name__}
    finally:
        db.close()


def _mcp_status() -> dict:
    if settings.mcp_mode == "local":
        return {"status": "local", "mode": "local"}

    parsed = urlparse(settings.mcp_server_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=1):
            return {"status": "online", "mode": "remote", "url": settings.mcp_server_url}
    except OSError:
        return {"status": "offline", "mode": "remote", "url": settings.mcp_server_url}


@router.get("/health")
def health():
    database = _database_status()
    mcp = _mcp_status()
    status = "ok" if database["status"] == "online" else "degraded"
    return {
        "status": status,
        "service": settings.app_name,
        "environment": settings.app_env,
        "database": database,
        "agent": {"status": "online", "mode": settings.mcp_mode},
        "mcp": mcp,
    }
