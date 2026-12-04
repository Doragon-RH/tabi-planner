import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.recommendations import create_recommendations_router
from app.services.agent.recommendations import OllamaRecommender
from app.services.places.catalog import CatalogPlace, PlaceCatalog


def test_recommendation_only_returns_catalog_matches() -> None:
    place = CatalogPlace(
        source="osm",
        source_id="node/test",
        dataset_version="fixture",
        license="test-only",
        name="テスト施設",
        latitude=35,
        longitude=135,
        region="テスト市",
    )

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        return {
            "message": {
                "content": json.dumps(
                    {
                        "suggestions": [
                            {"catalog_id": place.catalog_id},
                            {"catalog_id": "unknown"},
                        ]
                    }
                )
            }
        }

    model = OllamaRecommender("http://localhost:11434", "fixture", request=request)
    app = FastAPI()
    app.include_router(create_recommendations_router(lambda: PlaceCatalog([place]), lambda: model))
    client = TestClient(app)
    response = client.post("/recommend", json={"interests": "自然", "region": "テスト市"})
    assert response.status_code == 200
    assert len(response.json()["suggestions"]) == 1
    assert response.json()["suggestions"][0]["catalog_id"] == place.catalog_id
    assert response.json()["suggestions"][0]["opening_hours"] is None
    assert response.json()["suggestions"][0]["source_url"] is None
    assert "具体的な希望との一致は未確認" in response.json()["suggestions"][0]["reason"]
    excluded = client.post(
        "/recommend", json={"region": "テスト市", "excluded_ids": [place.catalog_id]}
    )
    assert excluded.json() == {"suggestions": []}
    assert client.post("/recommend", json={}).status_code == 422
    empty = client.post("/recommend", json={"region": "存在しない地域"})
    assert empty.json() == {"suggestions": []}
