from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from app.services.auth.supabase import AuthenticatedUser
from app.services.persistence.trips import StorageUnavailable, TripStore


def test_list_is_owner_scoped_and_does_not_fetch_full_drafts() -> None:
    user = AuthenticatedUser(uuid4())
    trip_id = uuid4()

    def request(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        assert method == "GET"
        assert body is None
        assert headers["Authorization"] == "Bearer token"
        query = parse_qs(urlsplit(url).query)
        assert query["owner_id"] == [f"eq.{user.id}"]
        assert query["select"] == ["id,owner_id,revision,title:draft->>title"]
        assert query["limit"] == ["10"]
        assert query["offset"] == ["20"]
        return [{"id": str(trip_id), "owner_id": str(user.id), "revision": 2, "title": "旅"}]

    store = TripStore("https://example.test", "sb_publishable_fixture", request=request)
    trips = store.list_trips(user, "token", limit=10, offset=20)
    assert trips[0].id == trip_id
    assert trips[0].title == "旅"


def test_list_rejects_unexpected_owner() -> None:
    row = {"id": str(uuid4()), "owner_id": str(uuid4()), "revision": 1, "title": "other"}
    store = TripStore("https://example.test", "sb_publishable_fixture", request=lambda *_: [row])
    with pytest.raises(StorageUnavailable, match="unexpected"):
        store.list_trips(AuthenticatedUser(uuid4()), "token")
