import json
from typing import Any

import pytest

from app.services.agent.evaluation import evaluate, fixture, summarize
from app.services.agent.recommendations import RecommendationUnavailable


def test_evaluation_checks_raw_model_before_grounding_filter() -> None:
    _, cases = fixture()
    calls = 0

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        nonlocal calls
        case = cases[calls]
        calls += 1
        assert url == "http://127.0.0.1:11434/api/chat"
        assert body["model"] == "fixture"
        context = json.loads(body["messages"][1]["content"])
        assert context["interests"] == case.interests
        assert not (case.excluded & {p["catalog_id"] for p in context["places"]})
        ids = sorted(case.relevant)
        if case.name == "category":
            ids += ["invented", ids[0]]
        if case.name == "negation":
            ids = ["osm:fixture/1"]
        if case.name == "region_filter":
            raise RecommendationUnavailable("fixture unavailable")
        output = {"suggestions": [{"catalog_id": identity} for identity in ids]}
        return {"message": {"content": json.dumps(output)}}

    trials = evaluate("http://127.0.0.1:11434", "fixture", request=request)
    by_case = {trial.case: trial for trial in trials}
    assert calls == len(cases) - 1
    assert by_case["category"].status == "raw_output_invalid"
    assert by_case["category"].raw_unknown_ids == 1
    assert by_case["category"].raw_duplicate_ids == 1
    assert by_case["category"].returned == 2
    assert by_case["negation"].status == "relevance_mismatch"
    assert by_case["region_filter"].status == "inference_unavailable"
    assert by_case["no_relevant"].status == "pass"
    assert by_case["empty_region"].inference_calls == 0
    assert by_case["empty_region"].status == "pass"
    summary = summarize(trials)
    assert summary["model_case_count"] == 7
    assert summary["model_case_passes"] == 4
    assert summary["raw_unknown_ids"] == 1


def test_model_evaluation_requires_a_local_endpoint_and_bounded_repeats() -> None:
    with pytest.raises(ValueError, match="loopback"):
        evaluate("https://example.test", "fixture")
    with pytest.raises(ValueError, match="repeats"):
        evaluate("http://localhost:11434", "fixture", repeats=4)
    with pytest.raises(ValueError, match="timeout"):
        evaluate("http://localhost:11434", "fixture", timeout=100)


def test_recommendation_failure_does_not_count_as_valid_empty_result() -> None:
    trials = evaluate(
        "http://localhost:11434",
        "fixture",
        request=lambda *_: {"message": {"content": "invalid JSON"}},
    )
    assert all(trial.status == "inference_unavailable" for trial in trials if trial.inference_calls)
    assert summarize(trials)["model_case_passes"] == 0
