import json
from typing import Any

import pytest

from app.services.agent.recommendations import OllamaRecommender, RecommendationUnavailable
from app.services.places.catalog import CatalogPlace


def fixture_place() -> CatalogPlace:
    return CatalogPlace(
        source="osm",
        source_id="node/test",
        dataset_version="synthetic",
        license="test-only",
        name="テスト施設",
        latitude=35,
        longitude=135,
        category="museum",
    )


def test_only_catalog_ids_are_returned_and_duplicates_removed() -> None:
    place = fixture_place()

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert url == "http://localhost:11434/api/chat"
        assert body["model"] == "fixture"
        assert body["stream"] is False
        assert "format" in body
        return {
            "message": {
                "content": json.dumps(
                    {
                        "suggestions": [
                            {"catalog_id": "invented"},
                            {"catalog_id": place.catalog_id},
                            {"catalog_id": place.catalog_id},
                        ]
                    }
                )
            }
        }

    agent = OllamaRecommender("http://localhost:11434", "fixture", request=request)
    result = agent.recommend("美術館に行きたい", [place])
    assert len(result) == 1
    assert result[0].place == place
    assert "カテゴリ関連語" in result[0].reason
    assert "博物館・美術館" in result[0].reason


def test_empty_catalog_does_not_invoke_model() -> None:
    def request(*args: Any) -> dict[str, Any]:
        raise AssertionError("model must not run without candidates")

    agent = OllamaRecommender("http://localhost:11434", "fixture", request=request)
    assert agent.recommend("", []) == []


def test_malformed_model_output_is_not_used() -> None:
    agent = OllamaRecommender(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {"message": {"content": "not JSON"}},
    )
    with pytest.raises(RecommendationUnavailable):
        agent.recommend("旅行", [fixture_place()])


def test_model_cannot_supply_factual_claims_as_a_recommendation_reason() -> None:
    place = fixture_place()
    agent = OllamaRecommender(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {
            "message": {
                "content": json.dumps(
                    {"suggestions": [{"catalog_id": place.catalog_id, "reason": "必ず営業中"}]}
                )
            }
        },
    )
    with pytest.raises(RecommendationUnavailable):
        agent.recommend("旅行", [place])
