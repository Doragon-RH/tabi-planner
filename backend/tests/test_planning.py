from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

client = TestClient(create_app(Settings("local", ("http://localhost:3000",))))
URL = "/api/v1/planning/validate"


def place(name: str) -> dict[str, Any]:
    return {"name": name, "latitude": 35.0, "longitude": 135.0}


def example() -> dict[str, Any]:
    return {
        "date_start": "2027-04-01",
        "date_end": "2027-04-02",
        "transport": "public_transport",
        "start_location": place("出発地点"),
        "end_location": place("到着地点"),
        "days": [
            {
                "date": "2027-04-01",
                "activity_start": "09:00",
                "activity_end": "18:00",
                "max_travel_minutes": 120,
                "overnight": {"mode": "undecided"},
            },
            {
                "date": "2027-04-02",
                "activity_start": "10:00",
                "activity_end": "16:00",
            },
        ],
        "candidates": [
            {
                "id": str(uuid4()),
                "location": place("必須地点"),
                "category": "museum",
                "priority": "must",
            },
            {
                "id": str(uuid4()),
                "location": place("希望地点"),
                "priority": "want",
                "dwell_minutes": 35,
            },
            {
                "id": str(uuid4()),
                "location": place("興味のある地点"),
                "priority": "interested",
            },
        ],
    }


def test_empty_draft_can_be_checked() -> None:
    response = client.post(URL, json={})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "needs_input"
    assert "dates_missing" in {issue["code"] for issue in result["issues"]}
    assert "candidates_missing" in {issue["code"] for issue in result["issues"]}


def test_complete_draft_is_ready_for_route_lookup_not_a_feasible_plan() -> None:
    response = client.post(URL, json=example())
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ready_for_route_lookup"
    assert result["issues"] == []
    assert result["priority_counts"] == {"must": 1, "want": 1, "interested": 1}
    assert result["effective_candidates"][0]["dwell_minutes"] == 90
    assert result["effective_candidates"][0]["dwell_source"] == "category_default"
    assert result["effective_candidates"][1]["dwell_minutes"] == 35
    assert result["effective_candidates"][1]["dwell_source"] == "user"
    assert len(result["effective_candidates"]) == 3


def test_missing_coordinates_are_not_silently_dropped() -> None:
    draft = example()
    draft["candidates"][0]["location"] = {"name": "未解決の必須地点"}
    response = client.post(URL, json=draft)
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "needs_input"
    assert result["priority_counts"]["must"] == 1
    assert "coordinates_unresolved" in {issue["code"] for issue in result["issues"]}


def test_bad_day_and_missing_booked_hotel() -> None:
    draft = example()
    draft["days"][0]["activity_end"] = "08:00"
    draft["days"][0]["overnight"] = {"mode": "booked"}
    response = client.post(URL, json=draft)
    assert response.status_code == 200
    codes = {issue["code"] for issue in response.json()["issues"]}
    assert {"activity_window_invalid", "location_missing"} <= codes


def test_duplicate_candidate_ids_are_rejected() -> None:
    draft = example()
    draft["candidates"].append(draft["candidates"][0])
    assert client.post(URL, json=draft).status_code == 422


def test_coordinates_must_be_a_pair() -> None:
    draft = example()
    draft["start_location"] = {"name": "出発", "latitude": 35}
    assert client.post(URL, json=draft).status_code == 422


def test_cors_preflight_allows_post() -> None:
    response = client.options(
        URL,
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert "POST" in response.headers["access-control-allow-methods"]
