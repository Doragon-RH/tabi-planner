from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.trips import create_trips_router
from app.services.auth.supabase import InvalidCredentials, SupabaseAuth
from app.services.persistence.trips import TripStore

OWNER = uuid4()
TRIP = uuid4()
HEADERS = {"Authorization": "Bearer valid-token"}


def client() -> TestClient:
    def verify(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        if headers["Authorization"] != HEADERS["Authorization"]:
            raise InvalidCredentials("expired")
        return {"id": str(OWNER), "role": "authenticated", "is_anonymous": False}

    def rows(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        assert headers["Authorization"] == HEADERS["Authorization"]
        filters = parse_qs(urlsplit(url).query)
        if method != "POST":
            assert filters["owner_id"] == [f"eq.{OWNER}"]
            if filters["id"] != [f"eq.{TRIP}"]:
                return []
        if method in {"PATCH", "DELETE"} and filters["revision"] != ["eq.1"]:
            return []
        return [
            {
                "id": str(TRIP),
                "owner_id": str(OWNER),
                "revision": 2 if method == "PATCH" else 1,
                "draft": body["draft"] if body else {"title": "旅"},
            }
        ]

    auth = SupabaseAuth("https://fixture.example", "sb_publishable_test", getter=verify)
    store = TripStore("https://fixture.example", "sb_publishable_test", request=rows)
    app = FastAPI()
    app.include_router(create_trips_router(lambda: (auth, store)))
    return TestClient(app)


def test_missing_and_invalid_authentication() -> None:
    api = client()
    assert api.get("/api/v1/account/me").status_code == 401
    expired = api.get("/api/v1/account/me", headers={"Authorization": "Bearer expired"})
    assert expired.status_code == 401
    assert api.get("/api/v1/account/me", headers=HEADERS).json() == {"id": str(OWNER)}


def test_authenticated_trip_crud() -> None:
    api = client()
    endpoint = f"/api/v1/trips/{TRIP}"
    created = api.post("/api/v1/trips", headers=HEADERS, json={"title": "春の旅"})
    assert created.status_code == 201
    assert created.json()["owner_id"] == str(OWNER)
    assert api.get(endpoint, headers=HEADERS).status_code == 200
    patch = {"revision": 1, "draft": {"title": "夏の旅"}}
    updated = api.patch(endpoint, headers=HEADERS, json=patch)
    assert updated.json()["revision"] == 2
    assert updated.json()["draft"]["title"] == "夏の旅"
    assert api.delete(endpoint + "?revision=1", headers=HEADERS).status_code == 204


def test_owner_filter_and_revision_conflicts() -> None:
    api = client()
    assert api.get(f"/api/v1/trips/{uuid4()}", headers=HEADERS).status_code == 404
    endpoint = f"/api/v1/trips/{TRIP}"
    conflict = api.patch(endpoint, headers=HEADERS, json={"revision": 2, "draft": {}})
    assert conflict.status_code == 409
    assert api.delete(endpoint + "?revision=2", headers=HEADERS).status_code == 409
    forged = api.post("/api/v1/trips", headers=HEADERS, json={"owner_id": str(uuid4())})
    assert forged.status_code == 422
