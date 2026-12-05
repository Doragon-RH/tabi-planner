import json
from typing import Any

import pytest

from app.services.agent.evaluation import evaluate, fixture, summarize
from app.services.agent.recommendations import OllamaRecommender, RecommendationUnavailable


def test_flat_schema_is_scoped_and_shortlist_bounded() -> None:
    catalog, _ = fixture()
    candidates = catalog.search(limit=50)

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        context = json.loads(body["messages"][1]["content"])
        assert [p["name"] for p in context["places"]] == ["青葉美術館"]
        schema = body["format"]["properties"]["choices"]
        assert schema == {
            "type": "array",
            "maxItems": 1,
            "items": {"type": "string", "enum": ["C01"]},
        }
        assert body["options"]["num_predict"] == 128
        return {"message": {"content": json.dumps({"choices": ["C01", "C99", "C01"]})}}

    engine = OllamaRecommender(
        "http://localhost:11434", "fixture", request=request, selection_mode="guarded_flat"
    )
    result = engine.recommend("青葉美術館に行きたい。他は不要。", candidates)
    assert [item.place.name for item in result] == ["青葉美術館"]


@pytest.mark.parametrize(
    "output",
    [
        {"suggestions": [{"choice": "C01"}]},
        {"choices": [{"choice": "C01"}]},
        {"choices": ["C01"], "reason": "営業中"},
    ],
)
def test_flat_response_refuses_wrong_shape(output: dict[str, Any]) -> None:
    catalog, _ = fixture()
    engine = OllamaRecommender(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {"message": {"content": json.dumps(output)}},
        selection_mode="guarded_flat",
    )
    with pytest.raises(RecommendationUnavailable):
        engine.recommend("旅行", catalog.search(limit=50))


def test_flat_benchmark_audits_duplicates_and_unknowns_before_filtering() -> None:
    trials = evaluate(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {"message": {"content": '{"choices":["C99","C01","C01"]}'}},
        selection_mode="guarded_flat",
    )
    summary = summarize(trials)
    assert summary["raw_unknown_ids"] == 7
    assert summary["raw_duplicate_ids"] == 7
    assert summary["model_case_passes"] == 0


def test_flat_empty_response_is_not_inference_failure() -> None:
    trials = evaluate(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {"message": {"content": '{"choices":[]}'}},
        selection_mode="guarded_flat",
    )
    by_case = {trial.case: trial for trial in trials}
    assert by_case["no_relevant"].status == "pass"
    assert by_case["category"].status == "relevance_mismatch"
