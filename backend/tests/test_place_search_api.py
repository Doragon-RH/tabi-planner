import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router
from app.services.places.catalog import CatalogPlace, PlaceCatalog


def test_search_returns_catalog_identity_and_source() -> None:
    place = CatalogPlace(
        source="osm",
        source_id="node/test",
        dataset_version="fixture",
        license="test-only",
        name="テスト施設",
        latitude=35,
        longitude=135,
        category="museum",
    )
    application = FastAPI()
    application.include_router(create_places_router(PlaceCatalog([place])))
    client = TestClient(application)
    response = client.get("/api/v1/places/search", params={"q": "テスト"})
    assert response.status_code == 200
    assert response.json()["places"][0]["catalog_id"] == "osm:node/test"
    assert response.json()["places"][0]["source"] == "osm"
    assert client.get("/api/v1/places/search", params={"q": "不存在"}).json() == {"places": []}
    assert client.get("/api/v1/places/search").status_code == 422


def test_unconfigured_catalog_is_not_an_empty_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PLACE_CATALOG_PATH", raising=False)
    # No synthetic fixture is automatically exposed as a real place.
    application = FastAPI()
    application.include_router(create_places_router())
    client = TestClient(application)
    response = client.get("/api/v1/places/search", params={"q": "美術館"})
    assert response.status_code == 503
