import json

import pytest

from app.services.places.fetch_osm_region import build_query, inspect_export
from app.services.places.import_catalog import convert, import_report


def test_query_is_bounded_to_named_nodes() -> None:
    query = build_query(35.70, 139.76, 35.71, 139.77)
    assert "[timeout:20]" in query
    assert 'node["name"]' in query
    assert 'node["name:ja"]' in query
    assert "35.7000000,139.7600000,35.7100000,139.7700000" in query
    assert "out body;" in query
    with pytest.raises(ValueError):
        build_query(35, 139, 36, 140)
    with pytest.raises(ValueError):
        build_query(float("nan"), 139, 36, 140)


def test_partial_export_and_missing_provenance_are_rejected() -> None:
    with pytest.raises(ValueError):
        inspect_export(b'{"elements":[],"remark":"timeout"}')
    with pytest.raises(ValueError):
        inspect_export(b'{"elements":[]}')
    raw = json.dumps(
        {
            "elements": [],
            "osm3s": {"timestamp_osm_base": "fixture", "copyright": "fixture"},
        }
    ).encode()
    assert inspect_export(raw)["dataset_version"] == "fixture"


def test_report_retains_source_and_checks_search_without_inventing_hours() -> None:
    data = {
        "elements": [
            {
                "type": "node",
                "id": 123,
                "lat": 35,
                "lon": 135,
                "tags": {"name": "Fixture cafe", "amenity": "cafe", "opening_hours": " "},
            },
            {
                "type": "node",
                "id": 124,
                "lat": 35,
                "lon": 135.01,
                "tags": {"name": "Fixture museum", "tourism": "museum", "opening_hours": "24/7"},
            },
        ]
    }
    records, skipped = convert(
        "osm", data, dataset_version="fixture", license_name="test-only", region="fixture"
    )
    raw = json.dumps(data).encode()
    encoded = json.dumps([p.model_dump(mode="json") for p in records]).encode()
    report = import_report(
        records,
        skipped,
        raw,
        encoded,
        source="osm",
        dataset_version="fixture",
        license_name="test-only",
        region="fixture",
        expectations=[("cafe", "osm:node/123"), ("museum", "wrong-id")],
    )
    assert report["accepted"] == 2
    assert report["opening_hours_present"] == 1
    assert report["opening_hours_unknown"] == 1
    assert report["categories"] == {"museum": 1, "restaurant": 1}
    assert len(report["input_sha256"]) == 64
    assert report["search_checks"][0]["passed"] is True
    assert report["search_checks"][1]["passed"] is False
    assert records[0].source_url == "https://www.openstreetmap.org/node/123"
