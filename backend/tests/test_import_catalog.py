from app.services.places.import_catalog import convert


def test_osm_nodes_keep_identity_and_missing_hours() -> None:
    nodes = {
        "elements": [
            {
                "type": "node",
                "id": 1,
                "lat": 35,
                "lon": 135,
                "tags": {"name": "Fixture cafe", "amenity": "cafe"},
            },
            {
                "type": "way",
                "id": 2,
                "center": {"lat": 35, "lon": 135},
                "tags": {"name": "Fixture park", "leisure": "park"},
            },
        ]
    }
    places, skipped = convert(
        "osm", nodes, dataset_version="test", license_name="test-only", region="fixture"
    )
    assert places[0].catalog_id == "osm:node/1"
    assert places[0].category == "restaurant"
    assert places[0].opening_hours is None
    assert skipped == {"needs_routing_point": 1}


def test_overture_uses_current_taxonomy_and_keeps_source_id() -> None:
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [135, 35]},
        "properties": {
            "id": "fixture-id",
            "names": {"primary": "Fixture restaurant"},
            "basic_category": "casual_eatery",
            "taxonomy": {"hierarchy": ["food_and_drink", "restaurant"]},
        },
    }
    places, skipped = convert(
        "overture",
        {"type": "FeatureCollection", "features": [feature, feature]},
        dataset_version="test",
        license_name="test-only",
        region="fixture",
    )
    assert places[0].catalog_id == "overture:fixture-id"
    assert places[0].latitude == 35
    assert places[0].longitude == 135
    assert places[0].category == "restaurant"
    assert skipped == {"invalid": 1}


def test_osm_import_rejects_nonpositive_ids_and_coerced_coordinates() -> None:
    good = {
        "type": "node",
        "id": 1,
        "lat": 35,
        "lon": 135,
        "tags": {"name": "Fixture cafe", "amenity": "cafe"},
    }
    places, skipped = convert(
        "osm",
        {
            "elements": [
                good,
                {**good, "id": 0},
                {**good, "id": -1},
                {**good, "id": 2, "lat": True},
                {**good, "id": 3, "lon": "135"},
            ]
        },
        dataset_version="test",
        license_name="test-only",
        region="fixture",
    )
    assert [place.catalog_id for place in places] == ["osm:node/1"]
    assert skipped == {"invalid": 4}


def test_overture_import_rejects_non_numeric_geometry() -> None:
    feature = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [135, False]},
        "properties": {
            "id": "fixture-id",
            "names": {"primary": "Fixture restaurant"},
            "basic_category": "restaurant",
        },
    }
    places, skipped = convert(
        "overture",
        {"type": "FeatureCollection", "features": [feature]},
        dataset_version="test",
        license_name="test-only",
        region="fixture",
    )
    assert places == []
    assert skipped == {"invalid": 1}
