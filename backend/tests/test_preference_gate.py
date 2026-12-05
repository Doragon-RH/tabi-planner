import json
from typing import Any

from app.services.agent.evaluation import evaluate, fixture, summarize
from app.services.agent.preference_gate import narrowed_candidates
from app.services.agent.recommendations import OllamaRecommender
from app.services.places.catalog import CatalogPlace


def records() -> list[CatalogPlace]:
    catalog, _ = fixture()
    return catalog.search(limit=50)


def names(query: str) -> set[str]:
    return {p.name for p in narrowed_candidates(query, records())}


def test_gate_keeps_only_positive_categories_and_excludes_explicit_negation() -> None:
    assert names("美術館や博物館を見学したい") == {
        "青葉美術館",
        "青葉歴史博物館",
        "桜川美術館",
    }
    assert names("美術館には行かず、庭園で自然を楽しみたい") == {"青葉庭園", "桜川公園"}
    assert names("青葉美術館に行きたい。他は不要。") == {"青葉美術館"}
    assert names("美術館は不要") == {"青葉庭園", "青葉食堂", "桜川公園"}


def test_ambiguous_quoted_and_unknown_requests_keep_original_candidates() -> None:
    for query in (
        "プラネタリウムだけを訪問したい",
        "「美術館は不要」と聞いた",
        "美術館が好き、美術館には行かず",
        "もし公園に行く場合",
        "のんびり過ごしたい",
    ):
        assert narrowed_candidates(query, records()) == records()


def test_gate_limits_model_context_without_overriding_explicit_search_filters() -> None:
    candidates = records()
    seen: list[str] = []

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        context = json.loads(body["messages"][1]["content"])
        seen.extend(item["name"] for item in context["places"])
        output = {"suggestions": [{"choice": "C01"}, {"choice": "C99"}]}
        return {"message": {"content": json.dumps(output)}}

    engine = OllamaRecommender(
        "http://localhost:11434", "fixture", request=request, selection_mode="guarded_short_code"
    )
    result = engine.recommend("青葉美術館に行きたい。他は不要。", candidates)
    assert seen == ["青葉美術館"]
    assert [p.place.name for p in result] == ["青葉美術館"]


def test_benchmark_audits_actual_gated_codes_not_original_shortlist() -> None:
    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        context = json.loads(body["messages"][1]["content"])
        code = f"C{len(context['places']) + 1:02}"
        return {"message": {"content": json.dumps({"suggestions": [{"choice": code}]})}}

    trials = evaluate(
        "http://localhost:11434",
        "fixture",
        request=request,
        selection_mode="guarded_short_code",
    )
    assert summarize(trials)["raw_unknown_ids"] == 7
    assert all(t.status == "raw_output_invalid" for t in trials if t.inference_calls)


def test_named_exclusion_does_not_exclude_the_entire_category() -> None:
    assert names("青葉美術館は不要、博物館に行きたい") == {
        "青葉歴史博物館",
        "桜川美術館",
    }
    assert names("青葉美術館は不要") == {
        "青葉歴史博物館",
        "青葉庭園",
        "青葉食堂",
        "桜川美術館",
        "桜川公園",
    }
    assert names("青葉歴史博物館に行きたい") == {"青葉歴史博物館"}


def test_double_negation_is_not_a_hard_exclusion() -> None:
    assert narrowed_candidates("美術館に行かないわけではない", records()) == records()
