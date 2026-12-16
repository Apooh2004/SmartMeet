import pytest
from fastapi.testclient import TestClient

from app.database.connection import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def test_mcp_server_unavailable_is_reported(client: TestClient, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "mcp_mode", "remote")
    monkeypatch.setattr(settings, "mcp_server_url", "http://127.0.0.1:9/sse")
    monkeypatch.setattr(settings, "mcp_timeout_seconds", 0.2)

    r = client.post(
        "/api/auth/register",
        json={"name": "Remote", "email": "remote@example.com", "password": "password123"},
    )
    assert r.status_code == 201
    user = r.json()

    conv = client.post("/api/conversations", headers={"X-User-Id": str(user["id"])}).json()
    reply = client.post(
        f"/api/conversations/{conv['id']}/messages",
        headers={"X-User-Id": str(user["id"])},
        json={"content": "show my appointments"},
    ).json()
    print("REPLY", reply)
    assert reply["tool_used"] == "list_appointments"
    assert reply["tool_result"]["error"]["code"] in {"mcp_unavailable", "mcp_tool_error"}
