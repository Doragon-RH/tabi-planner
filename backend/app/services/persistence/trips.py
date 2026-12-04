"""User-scoped PostgREST persistence; never use a privileged key to bypass RLS."""

import json
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener
from uuid import UUID

from pydantic import Field, ValidationError

from app.domain.planning import DomainModel, TripDraft
from app.services.auth.supabase import AuthenticatedUser, NoRedirect


class StorageUnavailable(RuntimeError):
    pass


class TripNotFoundOrConflict(RuntimeError):
    """No accessible row matched the ID and, for a write, revision."""


class StoredTrip(DomainModel):
    id: UUID
    owner_id: UUID
    revision: int = Field(ge=1)
    draft: TripDraft


class TripSummary(DomainModel):
    id: UUID
    owner_id: UUID
    revision: int = Field(ge=1)
    title: str | None = None


RequestRows = Callable[[str, str, dict[str, str], dict[str, Any] | None], list[dict[str, Any]]]


def request_rows(
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    encoded = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(url, data=encoded, headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(2_000_001)
    except (HTTPError, URLError, OSError) as exc:
        raise StorageUnavailable("trip storage request failed") from exc
    if len(raw) > 2_000_000:
        raise StorageUnavailable("trip storage response too large")
    try:
        rows = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise StorageUnavailable("invalid trip storage response") from exc
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise StorageUnavailable("invalid trip storage response")
    return rows


class TripStore:
    def __init__(
        self,
        project_url: str,
        publishable_key: str,
        *,
        request: RequestRows = request_rows,
    ) -> None:
        parsed = urlsplit(project_url)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname
            or (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or not publishable_key
            or publishable_key.startswith("sb_secret_")
        ):
            raise ValueError("invalid storage configuration")
        self._url = project_url.rstrip("/") + "/rest/v1/trips"
        self._key = publishable_key
        self._request = request

    def _one(
        self,
        user: AuthenticatedUser,
        token: str,
        method: str,
        filters: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> StoredTrip:
        if not token or len(token) > 16384 or any(char.isspace() for char in token):
            raise ValueError("invalid user token")
        parameters = {"select": "id,owner_id,revision,draft"} | filters
        if method != "POST":
            parameters["owner_id"] = f"eq.{user.id}"
        query = urlencode(parameters)
        rows = self._request(
            method,
            self._url + "?" + query,
            {
                "apikey": self._key,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Prefer": "return=representation",
            },
            body,
        )
        if not rows:
            raise TripNotFoundOrConflict("trip not found or revision conflict")
        if len(rows) != 1:
            raise StorageUnavailable("expected exactly one trip")
        try:
            trip = StoredTrip.model_validate(rows[0])
        except ValidationError as exc:
            raise StorageUnavailable("invalid stored trip") from exc
        if trip.owner_id != user.id:
            raise StorageUnavailable("unexpected trip owner")
        return trip

    def list_trips(
        self, user: AuthenticatedUser, token: str, *, limit: int = 20, offset: int = 0
    ) -> list[TripSummary]:
        if not token or len(token) > 16384 or any(char.isspace() for char in token):
            raise ValueError("invalid user token")
        if not 1 <= limit <= 50 or not 0 <= offset <= 10_000:
            raise ValueError("invalid pagination")
        query = urlencode(
            {
                "select": "id,owner_id,revision,title:draft->>title",
                "owner_id": f"eq.{user.id}",
                "order": "updated_at.desc,id.asc",
                "limit": str(limit),
                "offset": str(offset),
            }
        )
        rows = self._request(
            "GET",
            self._url + "?" + query,
            {
                "apikey": self._key,
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
            None,
        )
        try:
            summaries = [TripSummary.model_validate(row) for row in rows]
        except ValidationError as exc:
            raise StorageUnavailable("invalid trip summaries") from exc
        if len(summaries) > limit or any(item.owner_id != user.id for item in summaries):
            raise StorageUnavailable("unexpected trip summaries")
        return summaries

    def create(self, user: AuthenticatedUser, token: str, draft: TripDraft) -> StoredTrip:
        return self._one(user, token, "POST", {}, {"draft": draft.model_dump(mode="json")})

    def get(self, user: AuthenticatedUser, token: str, trip_id: UUID) -> StoredTrip:
        return self._one(user, token, "GET", {"id": f"eq.{trip_id}"})

    def update(
        self,
        user: AuthenticatedUser,
        token: str,
        trip_id: UUID,
        revision: int,
        draft: TripDraft,
    ) -> StoredTrip:
        if revision < 1:
            raise ValueError("revision must be positive")
        return self._one(
            user,
            token,
            "PATCH",
            {"id": f"eq.{trip_id}", "revision": f"eq.{revision}"},
            {"draft": draft.model_dump(mode="json")},
        )

    def delete(self, user: AuthenticatedUser, token: str, trip_id: UUID, revision: int) -> None:
        if revision < 1:
            raise ValueError("revision must be positive")
        self._one(user, token, "DELETE", {"id": f"eq.{trip_id}", "revision": f"eq.{revision}"})
