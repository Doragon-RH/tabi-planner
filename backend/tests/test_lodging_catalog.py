from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router
from app.services.places.catalog import PlaceCatalog
from app.services.places.fetch_osm_region import build_query
from app.services.places.import_catalog import convert


def test_lodging_search_is_separate_and_preserves_source() -> None:
    data = {
        "elements": [
            {
                "type": "node",
                "id": 100,
                "lat": 35.0,
                "lon": 135.0,
                "tags": {"name": "Fixture hotel", "tourism": "hotel"},
            },
            {
                "type": "node",
                "id": 101,
                "lat": 35.01,
                "lon": 135.0,
                "tags": {"name": "Fixture cafe", "amenity": "cafe"},
            },
            {
                "type": "way",
                "id": 102,
                "tags": {"name": "Unknown entrance", "tourism": "hostel"},
            },
        ]
    }
    records, skipped = convert(
        "osm", data, dataset_version="fixture", license_name="test-only", region="fixture"
    )
    assert skipped == {"needs_routing_point": 1}
    catalog = PlaceCatalog(records)
    app = FastAPI()
    app.include_router(create_places_router(catalog))
    client = TestClient(app)
    ordinary = client.get("/api/v1/places/search", params={"region": "fixture"})
    assert [p["catalog_id"] for p in ordinary.json()["places"]] == ["osm:node/101"]
    lodging = client.get("/api/v1/places/lodging", params={"region": "fixture"})
    assert lodging.status_code == 200
    places = lodging.json()["places"]
    assert len(places) == 1
    assert places[0]["catalog_id"] == "osm:node/100"
    assert places[0]["is_lodging"] is True
    assert places[0]["opening_hours"] is None
    assert places[0]["source_url"] == "https://www.openstreetmap.org/node/100"
    assert client.get("/api/v1/places/lodging").status_code == 422
    assert client.get("/api/v1/places/lodging", params={"region": "missing"}).json() == {
        "places": []
    }


def test_explicit_overture_hotel_is_separate() -> None:
    record = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [135, 35]},
        "properties": {
            "id": "fixture-hotel",
            "names": {"primary": "Fixture hotel"},
            "taxonomy": {"primary": "hotel"},
        },
    }
    records, skipped = convert(
        "overture",
        {"type": "FeatureCollection", "features": [record]},
        dataset_version="fixture",
        license_name="test-only",
        region="fixture",
    )
    assert not skipped
    assert records[0].is_lodging
    assert records[0].opening_hours is None
    assert PlaceCatalog(records).search("hotel") == []
    assert PlaceCatalog(records).search("hotel", lodging=True)[0].catalog_id == (
        "overture:fixture-hotel"
    )


def test_osm_query_includes_named_accommodation_nodes() -> None:
    query = build_query(35.70, 139.76, 35.71, 139.77)
    assert '["tourism"~"^(hotel|hostel|guest_house|motel)$"]' in query
