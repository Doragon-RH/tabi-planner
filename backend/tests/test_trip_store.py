from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from app.domain.planning import TripDraft
from app.services.auth.supabase import AuthenticatedUser
from app.services.persistence.trips import StorageUnavailable, TripNotFoundOrConflict, TripStore


def test_update_is_owner_and_revision_scoped() -> None:
    user = AuthenticatedUser(uuid4())
    trip_id = uuid4()
    draft = TripDraft(title="春の旅")

    def request(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        assert method == "PATCH"
        assert headers["Authorization"] == "Bearer user-token"
        filters = parse_qs(urlsplit(url).query)
        assert filters["owner_id"] == [f"eq.{user.id}"]
        assert filters["id"] == [f"eq.{trip_id}"]
        assert filters["revision"] == ["eq.2"]
        assert body == {"draft": draft.model_dump(mode="json")}
        return [
            {
                "id": str(trip_id),
                "owner_id": str(user.id),
                "revision": 3,
                "draft": draft.model_dump(mode="json"),
            }
        ]

    store = TripStore("https://example.test", "sb_publishable_fixture", request=request)
    assert store.update(user, "user-token", trip_id, 2, draft).revision == 3


def test_missing_or_conflicting_trip_is_not_returned() -> None:
    store = TripStore("https://example.test", "sb_publishable_fixture", request=lambda *_: [])
    with pytest.raises(TripNotFoundOrConflict):
        store.get(AuthenticatedUser(uuid4()), "user-token", uuid4())


def test_unexpected_owner_never_returned() -> None:
    row = {
        "id": str(uuid4()),
        "owner_id": str(uuid4()),
        "revision": 1,
        "draft": {},
    }
    store = TripStore("https://example.test", "sb_publishable_fixture", request=lambda *_: [row])
    with pytest.raises(StorageUnavailable, match="owner"):
        store.get(AuthenticatedUser(uuid4()), "user-token", uuid4())
