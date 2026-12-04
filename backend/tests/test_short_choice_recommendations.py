import json
from typing import Any

import pytest
from test_agent_recommendations import fixture_place

from app.services.agent.evaluation import evaluate, summarize
from app.services.agent.recommendations import OllamaRecommender, RecommendationUnavailable


def test_short_codes_are_request_scoped_and_schema_constrained() -> None:
    first = fixture_place()
    second = first.model_copy(update={"source_id": "node/2", "name": "別施設"})

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        context = json.loads(body["messages"][1]["content"])
        assert [p["choice"] for p in context["places"]] == ["C01", "C02"]
        assert all("catalog_id" not in p for p in context["places"])
        assert first.catalog_id not in json.dumps(context)
        assert context["places"][0]["category"] == "博物館・美術館"
        schema = body["format"]["properties"]["suggestions"]["items"]
        assert schema["properties"]["choice"]["enum"] == ["C01", "C02"]
        output = {"suggestions": [{"choice": "C02"}, {"choice": "C99"}, {"choice": "C02"}]}
        return {"message": {"content": json.dumps(output)}}

    agent = OllamaRecommender(
        "http://localhost:11434", "fixture", request=request, selection_mode="short_code"
    )
    assert [item.place for item in agent.recommend("美術館", [first, second])] == [second]
    assert [item.place for item in agent.recommend("美術館", [second, first])] == [first]


def test_short_codes_refuse_persistent_ids_and_freeform_reasons() -> None:
    place = fixture_place()
    for output in (
        {"suggestions": [{"catalog_id": place.catalog_id}]},
        {"suggestions": [{"choice": "C01", "reason": "営業中"}]},
    ):
        agent = OllamaRecommender(
            "http://localhost:11434",
            "fixture",
            request=lambda *_, output=output: {"message": {"content": json.dumps(output)}},
            selection_mode="short_code",
        )
        with pytest.raises(RecommendationUnavailable):
            agent.recommend("旅行", [place])


def test_benchmark_counts_invalid_short_codes_before_filtering() -> None:
    result = {"suggestions": [{"choice": "C99"}, {"choice": "C01"}, {"choice": "C01"}]}
    trials = evaluate(
        "http://127.0.0.1:11434",
        "fixture",
        request=lambda *_: {"message": {"content": json.dumps(result)}},
        selection_mode="short_code",
    )
    called = [t for t in trials if t.inference_calls]
    assert len(called) == 7
    assert all(t.status == "raw_output_invalid" and t.returned == 1 for t in called)
    assert summarize(trials)["raw_unknown_ids"] == 7
    assert summarize(trials)["raw_duplicate_ids"] == 7
