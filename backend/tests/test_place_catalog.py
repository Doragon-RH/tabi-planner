import pytest
from pydantic import ValidationError

from app.services.places.catalog import CatalogPlace, PlaceCatalog


def fixture_place(**overrides: object) -> CatalogPlace:
    data: dict[str, object] = {
        "source": "osm",
        "source_id": "node/1",
        "dataset_version": "synthetic-test",
        "license": "test-only",
        "name": "テスト ＣＡＦＥ",
        "latitude": 35.0,
        "longitude": 135.0,
        "category": "restaurant",
        "region": "テスト市",
    }
    return CatalogPlace.model_validate(data | overrides)


def test_search_normalizes_and_preserves_provenance() -> None:
    place = fixture_place()
    catalog = PlaceCatalog([place])
    results = catalog.search("テスト cafe", region="テスト市", category="restaurant")
    assert len(results) == 1
    assert results[0].catalog_id == "osm:node/1"
    assert results[0].dataset_version == "synthetic-test"
    assert results[0].opening_hours is None


def test_catalog_does_not_merge_different_sources_by_name() -> None:
    records = [fixture_place(), fixture_place(source="overture", source_id="fixture-1")]
    catalog = PlaceCatalog(records)
    assert len(catalog.search("cafe")) == 2
    assert catalog.get("unknown") is None


def test_duplicate_source_id_and_invalid_location_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        PlaceCatalog([fixture_place(), fixture_place()])
    with pytest.raises(ValidationError):
        fixture_place(latitude=91)


def test_filter_limit_and_order() -> None:
    catalog = PlaceCatalog(
        [
            fixture_place(source_id="b", name="cafe"),
            fixture_place(source_id="a", name="cafe branch"),
        ]
    )
    assert [place.catalog_id for place in catalog.search("cafe", limit=1)] == ["osm:b"]
    assert catalog.search("cafe", category="park") == []
    with pytest.raises(ValueError):
        catalog.search(limit=101)


def test_results_do_not_mutate_catalog() -> None:
    catalog = PlaceCatalog([fixture_place()])
    result = catalog.search()[0]
    result.name = "changed"
    original = catalog.get(result.catalog_id)
    assert original is not None
    assert original.name == "テスト ＣＡＦＥ"
