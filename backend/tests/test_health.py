from pathlib import Path
from uuid import uuid4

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


@pytest.mark.parametrize(
    "bad",
    [
        "*",
        "https://*.example.test",
        "https://app.example.test/",
        "https://app.example.test/path",
        "https://user@app.example.test",
        "https://app.example.test?x=1",
        "http://app.example.test",
        "https://localhost",
        "https://127.0.0.1",
        "https://APP.example.test",
        "https://app.example.test:443",
    ],
)
def test_nonlocal_cors_rejects_ambiguous_or_unsafe_origins(bad: str) -> None:
    with pytest.raises(ValueError):
        Settings("production", (bad,))


def test_cloud_run_requires_explicit_nonlocal_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K_SERVICE", "fixture")
    monkeypatch.delenv("APP_ENV", raising=False)
    with pytest.raises(ValueError, match="Cloud Run"):
        Settings.from_env()
    monkeypatch.setenv("APP_ENV", "local")
    with pytest.raises(ValueError, match="Cloud Run"):
        Settings.from_env()
    monkeypatch.setenv("APP_ENV", "preview")
    monkeypatch.setenv("CORS_ORIGINS", "https://preview.example.test")
    assert Settings.from_env() == Settings("preview", ("https://preview.example.test",))


@pytest.mark.parametrize("environment", ["preview", "production"])
def test_hosted_app_cannot_inherit_local_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    # Explicit effective settings win even when the process env still says local.
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_OPTIMIZATION_DB", str(tmp_path / "jobs.sqlite"))
    monkeypatch.setenv("LOCAL_TEST_GRANTS_DB", str(tmp_path / "grants.sqlite"))

    def unexpected(*_: object) -> None:
        raise AssertionError("Hosted app must not initialize a local inference engine")

    monkeypatch.setattr("app.api.recommendations.OllamaRecommender", unexpected)
    with TestClient(create_app(Settings(environment, ("https://app.example.test",)))) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get(f"/api/v1/trips/{uuid4()}/optimization-jobs").status_code == 404
        result = client.post("/api/v1/places/recommend", json={"interests": "自然"})
        assert result.status_code == 503
        assert result.json()["detail"] == "Recommendations are not enabled for public use"
        route = client.post(
            "/api/v1/routing/route",
            json={
                "origin": {"latitude": 35, "longitude": 135},
                "destination": {"latitude": 35.1, "longitude": 135},
                "transport": "car",
                "departure": "2027-04-01T09:00:00+09:00",
            },
        )
        assert route.status_code == 404
    assert list(tmp_path.iterdir()) == []


def test_unknown_environment_fails_closed() -> None:
    with pytest.raises(ValueError, match="APP_ENV"):
        Settings("prodution", ())
