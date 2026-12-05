import json
from typing import Any

import pytest

from app.services.agent.evaluation import Case, evaluate, evaluate_case, fixture, summarize
from app.services.agent.recommendations import OllamaRecommender, RecommendationUnavailable
from app.services.places.catalog import PlaceCatalog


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


def test_large_shortlist_is_bounded_after_gating_and_explicit_name_prioritized() -> None:
    catalog, _ = fixture()
    template = catalog.search(limit=50)[0]
    records = [
        template.model_copy(
            update={
                "source_id": f"fixture/{i}",
                "name": f"検証食堂{i:02}",
                "category": "restaurant",
            }
        )
        for i in range(1, 49)
    ]
    named = records[-1]
    seen = []

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        context = json.loads(body["messages"][1]["content"])
        seen.append(len(context["places"]))
        assert len(body["format"]["properties"]["choices"]["items"]["enum"]) == 12
        return {"message": {"content": '{"choices":["C01","C13"]}'}}

    engine = OllamaRecommender(
        "http://localhost:11434", "fixture", request=request, selection_mode="guarded_flat"
    )
    # Ambiguous quotations retain the full lexical shortlist before the model cap.
    result = engine.recommend(f"「{named.name}」", records)
    assert [item.place.catalog_id for item in result] == [named.catalog_id]
    trial = evaluate_case(
        PlaceCatalog(records),
        Case("large", "食事したい", frozenset(p.catalog_id for p in records)),
        1,
        "http://localhost:11434",
        "fixture",
        60,
        request,
        "guarded_flat",
    )
    assert seen == [12, 12]
    assert trial.shortlisted == 48
    assert trial.model_candidates == trial.model_relevant_available == 12
    assert trial.raw_unknown_ids == 1 and trial.status == "raw_output_invalid"
