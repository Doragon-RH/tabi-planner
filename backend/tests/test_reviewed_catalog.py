import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.places.catalog import CatalogPlace
from app.services.places.snapshot import load_catalog, load_reviewed_catalog


def record(**overrides: object) -> CatalogPlace:
    data = {
        "source": "osm",
        "source_id": "node/123",
        "dataset_version": "2026-12-01T00:00:00Z",
        "license": "ODbL-1.0",
        "region": "台東区",
        "name": "合成試験の施設名",
        "latitude": 35.71,
        "longitude": 139.77,
        "category": "museum",
    }
    return CatalogPlace.model_validate(data | overrides)


def write(path: Path, *records: CatalogPlace) -> str:
    raw = json.dumps([item.model_dump(mode="json") for item in records]).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize(
    "overrides",
    [
        {"license": "test-only"},
        {"dataset_version": "synthetic-2026"},
        {"source_id": "node/fixture"},
        {"source_id": "node/0"},
        {"region": ""},
        {"source": "overture", "license": "unknown"},
    ],
)
def test_hosted_rejects_unreviewable_catalog_even_with_matching_digest(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    path = tmp_path / "catalog.json"
    digest = write(path, record(**overrides))
    assert len(load_catalog(str(path)).search()) == 1
    with pytest.raises(ValueError):
        load_reviewed_catalog(str(path), digest)


def test_reviewed_snapshot_is_pinned_and_results_are_copies(tmp_path: Path) -> None:
    path = tmp_path / "catalog.json"
    digest = write(path, record())
    catalog = load_reviewed_catalog(str(path), digest)
    result = catalog.search()[0]
    result.name = "modified"
    assert catalog.get(result.catalog_id) == record()
    next_digest = write(path, record(name="new"))
    assert next_digest != digest
    assert load_reviewed_catalog(str(path), digest).search()[0].name == record().name
    assert load_reviewed_catalog(str(path), next_digest).search()[0].name == "new"
    with pytest.raises(ValueError, match="digest mismatch"):
        load_catalog(str(path), expected_sha256=digest)


@pytest.mark.parametrize("environment", ["preview", "production"])
def test_hosted_api_requires_explicit_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    path = tmp_path / "catalog.json"
    digest = write(path, record())
    monkeypatch.setenv("PLACE_CATALOG_PATH", str(path))
    monkeypatch.delenv("PLACE_CATALOG_SHA256", raising=False)
    route = "/api/v1/places/search"
    with TestClient(create_app(Settings(environment, ()))) as client:
        assert client.get(route, params={"q": "施設"}).status_code == 503
    monkeypatch.setenv("PLACE_CATALOG_SHA256", "0" * 64)
    with TestClient(create_app(Settings(environment, ()))) as client:
        assert client.get(route, params={"q": "施設"}).status_code == 503
    monkeypatch.setenv("PLACE_CATALOG_SHA256", digest)
    with TestClient(create_app(Settings(environment, ()))) as client:
        response = client.get(route, params={"q": "施設"})
        assert response.status_code == 200
        assert response.json()["places"][0]["catalog_id"] == "osm:node/123"
        # Runtime environment changes cannot silently select an unreviewed snapshot.
        monkeypatch.delenv("PLACE_CATALOG_SHA256")
        assert client.get(route, params={"q": "施設"}).status_code == 200
