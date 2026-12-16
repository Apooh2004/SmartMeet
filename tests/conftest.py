from __future__ import annotations

import os

import pytest

os.environ["DATABASE_URL"] = "sqlite:///./test_smartmeet.db"
os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-bytes-long"
os.environ["MCP_MODE"] = "local"
os.environ["MCP_API_KEY"] = "test-key"


@pytest.fixture(autouse=True)
def clear_rate_buckets():
    from app.core.middleware import _rate_buckets

    _rate_buckets.clear()
    yield
