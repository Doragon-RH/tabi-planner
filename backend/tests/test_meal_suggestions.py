from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router
from app.services.places.catalog import CatalogPlace, PlaceCatalog


def test_optional_meals_are_ranked_and_do_not_duplicate_existing_places() -> None:
    def place(
        identity: str, lat: float, *, region: str = "fixture", category: str = "restaurant"
    ) -> CatalogPlace:
        return CatalogPlace.model_validate(
            {
                "source": "osm",
                "source_id": identity,
                "dataset_version": "fixture",
                "license": "test-only",
                "name": identity,
                "latitude": lat,
                "longitude": 135,
                "category": category,
                "region": region,
            }
        )

    catalog = PlaceCatalog(
        [
            place("node/1", 35.2),
            place("node/2", 35.01),
            place("node/3", 35.001),
            place("node/4", 35.002),
            place("node/5", 35.01),
            place("node/6", 35.003, region="other"),
            place("node/7", 35.004, category="museum"),
        ]
    )
    app = FastAPI()
    app.include_router(create_places_router(catalog))
    client = TestClient(app)
    path = "/api/v1/places/meal-suggestions"
    response = client.post(
        path,
        json={
            "region": "fixture",
            "anchors": [{"latitude": 35, "longitude": 135}],
            "excluded_ids": ["osm:node/3"],
            "excluded_points": [{"latitude": 35.002, "longitude": 135}],
        },
    )
    assert response.status_code == 200
    suggestions = response.json()["suggestions"]
    assert [x["place"]["catalog_id"] for x in suggestions] == ["osm:node/2", "osm:node/1"]
    assert suggestions[0]["straight_line_km"] < suggestions[1]["straight_line_km"]
    assert suggestions[0]["place"]["opening_hours"] is None
    assert suggestions[0]["place"]["license"] == "test-only"
    assert client.post(path, json={"region": " "}).status_code == 422
    assert client.post(path, json={"region": "missing"}).json() == {"suggestions": []}
    no_anchor = client.post(path, json={"region": "fixture"}).json()["suggestions"]
    assert no_anchor[0]["straight_line_km"] is None
    assert (
        client.post(
            path, json={"region": "fixture", "anchors": [{"latitude": 91, "longitude": 135}]}
        ).status_code
        == 422
    )
