"""Authenticated trip CRUD. User identity and RLS both apply."""

import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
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
from app.services.billing.entitlements import (
    PaidGrant,
    PlanAccessDenied,
    PlanEntitlement,
    authorize_plan_count,
    resolve_entitlement,
)
from app.services.optimization.jobs import JobConflict, JobNotFound, QueueUnavailable
from app.services.optimization.queue_contracts import JobQueue, JobRequest, JobView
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
    *,
    jobs: JobQueue | None = None,
    grant_source: Callable[[UUID, UUID], tuple[PaidGrant, ...]] | None = None,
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
        if jobs is not None:
            try:
                jobs.purge_trip(user.id, trip_id)
            except (sqlite3.Error, QueueUnavailable) as exc:
                # The remote delete has already succeeded; do not report full cleanup success.
                raise HTTPException(503, "Trip deleted; local job cleanup failed") from exc
        return Response(status_code=204)

    if jobs is not None:
        queue = jobs

        def saved_trip(trip_id: UUID, session: Session) -> StoredTrip:
            return read(trip_id, session)

        def queue_unavailable() -> HTTPException:
            return HTTPException(503, "Optimization queue unavailable")

        def entitlement(owner_id: UUID, trip_id: UUID) -> PlanEntitlement:
            # No provider means free access. Never trust user metadata or request flags.
            try:
                grants = grant_source(owner_id, trip_id) if grant_source is not None else ()
                return resolve_entitlement(owner_id, trip_id, grants, now=datetime.now(UTC))
            except Exception as exc:
                raise HTTPException(503, "Plan entitlement unavailable") from exc

        @router.get("/trips/{trip_id}/optimization-entitlement")
        def optimization_entitlement(trip_id: UUID, session: Session) -> PlanEntitlement:
            saved_trip(trip_id, session)
            return entitlement(session[0].id, trip_id)

        @router.post("/trips/{trip_id}/optimization-jobs", response_model=JobView, status_code=202)
        def submit_job(trip_id: UUID, request: JobRequest, session: Session) -> JobView:
            trip = saved_trip(trip_id, session)
            if trip.revision != request.revision:
                raise HTTPException(409, "Trip revision changed")
            access = entitlement(session[0].id, trip_id)
            try:
                authorize_plan_count(request.requested_plans, access)
                return queue.submit(
                    session[0].id,
                    trip_id,
                    trip.draft,
                    request,
                    authorized_max_plans=access.max_plans,
                )
            except PlanAccessDenied as exc:
                raise HTTPException(403, "Requested plan count is not authorized") from exc
            except JobConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except (sqlite3.Error, QueueUnavailable) as exc:
                raise queue_unavailable() from exc

        @router.get("/trips/{trip_id}/optimization-jobs", response_model=JobView | None)
        def current_job(trip_id: UUID, session: Session) -> JobView | None:
            trip = saved_trip(trip_id, session)
            try:
                return queue.for_revision(session[0].id, trip_id, trip.revision)
            except (sqlite3.Error, QueueUnavailable) as exc:
                raise queue_unavailable() from exc
            except JobConflict as exc:
                raise HTTPException(409, str(exc)) from exc

        @router.get("/trips/{trip_id}/optimization-jobs/{job_id}", response_model=JobView)
        def get_job(trip_id: UUID, job_id: UUID, session: Session) -> JobView:
            trip = saved_trip(trip_id, session)
            try:
                job = queue.get(session[0].id, trip_id, job_id)
            except JobNotFound as exc:
                raise HTTPException(404, "Job not found") from exc
            except (sqlite3.Error, QueueUnavailable) as exc:
                raise queue_unavailable() from exc
            except JobConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            if job.revision != trip.revision:
                raise HTTPException(409, "Trip revision changed")
            return job

        @router.delete("/trips/{trip_id}/optimization-jobs/{job_id}", response_model=JobView)
        def cancel_job(trip_id: UUID, job_id: UUID, session: Session) -> JobView:
            saved_trip(trip_id, session)
            try:
                return queue.cancel(session[0].id, trip_id, job_id)
            except (sqlite3.Error, QueueUnavailable) as exc:
                raise queue_unavailable() from exc
            except JobNotFound as exc:
                raise HTTPException(404, "Job not found") from exc
            except JobConflict as exc:
                raise HTTPException(409, str(exc)) from exc

    return router
