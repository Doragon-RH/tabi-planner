"""Authenticated trip CRUD. User identity and RLS both apply."""

import os
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field

from app.domain.planning import DomainModel, TripDraft
from app.services.auth.supabase import (
    AuthenticatedUser,
    AuthUnavailable,
    InvalidCredentials,
    SupabaseAuth,
)
from app.services.persistence.trips import (
    StorageUnavailable,
    StoredTrip,
    TripNotFoundOrConflict,
    TripStore,
    TripSummary,
)


class TripUpdate(DomainModel):
    revision: int = Field(ge=1)
    draft: TripDraft


class CurrentAccount(DomainModel):
    id: UUID


def configured_services() -> tuple[SupabaseAuth, TripStore]:
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not url or not key:
        raise HTTPException(503, "Trip storage is not configured")
    try:
        return SupabaseAuth(url, key), TripStore(url, key)
    except ValueError as exc:
        raise HTTPException(503, "Trip storage configuration is invalid") from exc


def create_trips_router(
    services: Callable[[], tuple[SupabaseAuth, TripStore]] = configured_services,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["trips"])
    bearer = HTTPBearer(auto_error=False)

    def current(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> tuple[AuthenticatedUser, str, TripStore]:
        if credentials is None:
            raise HTTPException(
                401, "Authentication required", headers={"WWW-Authenticate": "Bearer"}
            )
        auth, store = services()
        try:
            user = auth.verify(credentials.credentials)
        except InvalidCredentials as exc:
            raise HTTPException(
                401, "Invalid access token", headers={"WWW-Authenticate": "Bearer"}
            ) from exc
        except AuthUnavailable as exc:
            raise HTTPException(503, "Authentication unavailable") from exc
        return user, credentials.credentials, store

    Session = Annotated[tuple[AuthenticatedUser, str, TripStore], Depends(current)]

    def unavailable() -> HTTPException:
        return HTTPException(503, "Trip storage unavailable")

    @router.get("/account/me", response_model=CurrentAccount)
    def me(session: Session) -> CurrentAccount:
        return CurrentAccount(id=session[0].id)

    @router.get("/trips", response_model=list[TripSummary])
    def list_trips(
        session: Session,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    ) -> list[TripSummary]:
        user, token, store = session
        try:
            return store.list_trips(user, token, limit=limit, offset=offset)
        except StorageUnavailable as exc:
            raise unavailable() from exc

    @router.post("/trips", response_model=StoredTrip, status_code=201)
    def create(draft: TripDraft, session: Session) -> StoredTrip:
        user, token, store = session
        try:
            return store.create(user, token, draft)
        except (StorageUnavailable, TripNotFoundOrConflict) as exc:
            raise HTTPException(503, "Trip storage unavailable") from exc

    @router.get("/trips/{trip_id}", response_model=StoredTrip)
    def read(trip_id: UUID, session: Session) -> StoredTrip:
        user, token, store = session
        try:
            return store.get(user, token, trip_id)
        except TripNotFoundOrConflict as exc:
            raise HTTPException(404, "Trip not found") from exc
        except StorageUnavailable as exc:
            raise unavailable() from exc

    @router.patch("/trips/{trip_id}", response_model=StoredTrip)
    def update(trip_id: UUID, update: TripUpdate, session: Session) -> StoredTrip:
        user, token, store = session
        try:
            return store.update(user, token, trip_id, update.revision, update.draft)
        except TripNotFoundOrConflict as exc:
            raise HTTPException(409, "Trip unavailable or revision changed") from exc
        except StorageUnavailable as exc:
            raise unavailable() from exc

    @router.delete("/trips/{trip_id}", status_code=204)
    def delete(trip_id: UUID, session: Session, revision: Annotated[int, Query(ge=1)]) -> Response:
        user, token, store = session
        try:
            store.delete(user, token, trip_id, revision)
        except TripNotFoundOrConflict as exc:
            raise HTTPException(409, "Trip unavailable or revision changed") from exc
        except StorageUnavailable as exc:
            raise unavailable() from exc
        return Response(status_code=204)

    return router
