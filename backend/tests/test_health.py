import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_health() -> None:
    client = TestClient(create_app(Settings("local", ("http://localhost:3000",))))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "tabi-planner-backend"}


def test_cors() -> None:
    client = TestClient(create_app(Settings("local", ("http://localhost:3000",))))
    response = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    denied = client.get("/health", headers={"Origin": "https://unknown.example"})
    assert "access-control-allow-origin" not in denied.headers


def test_nonlocal_docs_disabled() -> None:
    client = TestClient(create_app(Settings("production", ())))
    assert client.get("/docs").status_code == 404


def test_wildcard_cors_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "*")
    with pytest.raises(ValueError):
        Settings.from_env()
