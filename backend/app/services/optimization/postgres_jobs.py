"""Shared PostgreSQL queue adapter; not configured by the deployed application.

A trusted driver supplies an isolated, bounded transaction and bound SQL parameters.
The adapter never accepts database credentials or SQL text from HTTP clients.
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import Field, ValidationError

from app.domain.planning import DomainModel, TripDraft
from app.services.billing.entitlements import PlanAccessDenied
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, JobNotFound, JobState, QueueUnavailable
from app.services.optimization.queue_contracts import (
    Claim,
    JobRequest,
    JobView,
    checked_request,
    validate_job_result,
)

type Parameters = tuple[str | int, ...]


class DatabaseFailure(Exception):
    """Driver must translate database failures without exposing SQL or connection details."""

    def __init__(self, sqlstate: str | None = None) -> None:
        super().__init__("Queue database operation failed")
        self.sqlstate = sqlstate


class QuerySession(Protocol):
    def query(self, statement: str, parameters: Parameters = ()) -> tuple[str, ...]:
        """Return one text column per row using driver-side parameter binding."""
        ...


type Transaction = Callable[[], AbstractContextManager[QuerySession]]


class StoredJob(DomainModel):
    id: UUID
    owner_id: UUID
    trip_id: UUID
    revision: int = Field(ge=1)
    draft: TripDraft
    request: JobRequest
    requested_plans: int = Field(ge=1, le=3)
    state: JobState
    result: SolveResult | None
    created_at: datetime

    def view(self) -> JobView:
        if (
            self.request.revision != self.revision
            or self.request.requested_plans != self.requested_plans
            or (self.state in {"completed", "failed"}) != (self.result is not None)
        ):
            raise QueueUnavailable("Inconsistent stored job")
        return JobView(
            id=self.id,
            trip_id=self.trip_id,
            revision=self.revision,
            requested_plans=self.requested_plans,
            state=self.state,
            result=self.result,
        )


class StoredClaim(DomainModel):
    job_id: UUID
    token: UUID
    draft: TripDraft
    request: JobRequest
    expires_at: datetime


def one(rows: tuple[str, ...]) -> str | None:
    if len(rows) > 1:
        raise QueueUnavailable("Unexpected queue row count")
    return rows[0] if rows else None


def boolean(rows: tuple[str, ...]) -> bool:
    value = one(rows)
    if value not in {"true", "false"}:
        raise QueueUnavailable("Unexpected queue transition response")
    return value == "true"


def record(rows: tuple[str, ...]) -> StoredJob | None:
    value = one(rows)
    return StoredJob.model_validate_json(value) if value is not None else None


def scoped(job: StoredJob, owner: UUID, trip: UUID) -> JobView:
    if job.owner_id != owner or job.trip_id != trip:
        raise QueueUnavailable("Unexpected queue owner or trip")
    return job.view()


class PostgresJobStore:
    """Adapter for the private tabi_queue schema, not a hosted runtime switch.

    A transaction must use the dedicated trusted queue role, commit on successful exit,
    rollback on exception and enforce bounded connection/statement/lock timeouts.
    Never hold it open during routing or solving.
    """

    def __init__(self, transaction: Transaction, *, ledger_authorization: bool = False) -> None:
        self._transaction = transaction
        self._ledger_authorization = ledger_authorization

    @contextmanager
    def _session(self) -> Iterator[QuerySession]:
        try:
            with self._transaction() as session:
                yield session
        except DatabaseFailure as exc:
            # Known concurrency/capacity failures; never pass through server error messages.
            if exc.sqlstate in {"P0002", "23503", "23505", "40001", "40P01", "54000"}:
                raise JobConflict("Trip revision changed or queue limit reached") from None
            if exc.sqlstate == "22023":
                raise ValueError("Invalid queue request or result") from None
            raise QueueUnavailable("Optimization queue unavailable") from None
        except ValidationError:
            raise QueueUnavailable("Invalid stored queue record") from None

    @staticmethod
    def _maintain(session: QuerySession) -> None:
        session.query("select tabi_queue.maintain()::text")

    @staticmethod
    def _owned(session: QuerySession, owner: UUID, trip: UUID, job: UUID) -> StoredJob | None:
        found = record(
            session.query(
                "select to_jsonb(j)::text from tabi_queue.jobs j "
                "where owner_id=%s::uuid and trip_id=%s::uuid and id=%s::uuid",
                (str(owner), str(trip), str(job)),
            )
        )
        if found is not None and found.id != job:
            raise QueueUnavailable("Unexpected queue job identity")
        return found

    @staticmethod
    def _check_paid_admission(session: QuerySession, owner: UUID, trip: UUID) -> None:
        # Same transaction lock as ledger write triggers. With READ COMMITTED,
        # the following separate statement observes writes committed while waiting.
        session.query("select pg_catalog.pg_advisory_xact_lock(84109,2)::text")
        active = boolean(
            session.query(
                "select exists(select 1 from tabi_billing.grants g "
                "cross join lateral (select active,valid_from,valid_until "
                "from tabi_billing.events where grant_id=g.grant_id "
                "order by revision desc limit 1) e "
                "where g.owner_id=%s::uuid and (g.trip_id is null or g.trip_id=%s::uuid) "
                "and e.active and e.valid_from<=statement_timestamp() "
                "and e.valid_until>statement_timestamp())::text",
                (str(owner), str(trip)),
            )
        )
        if not active:
            raise PlanAccessDenied("Paid grant is no longer active")

    def submit(
        self,
        owner: UUID,
        trip: UUID,
        draft: TripDraft,
        request: JobRequest,
        *,
        authorized_max_plans: int = 1,
    ) -> JobView:
        if not 1 <= authorized_max_plans <= 3 or request.requested_plans > authorized_max_plans:
            raise ValueError("Requested plans exceed the authorized count (default one plan)")
        checked = checked_request(draft, request)
        with self._session() as session:
            if self._ledger_authorization and checked.requested_plans > 1:
                # Take the queue lock before testing validity, so a wait for queue
                # capacity cannot make an already expired grant look active.
                self._maintain(session)
                self._check_paid_admission(session, owner, trip)
            job = record(
                session.query(
                    "select to_jsonb(j)::text from tabi_queue.submit("
                    "%s::uuid,%s::uuid,%s::bigint,%s::jsonb,%s::integer) j",
                    (
                        str(owner),
                        str(trip),
                        checked.revision,
                        checked.model_dump_json(),
                        authorized_max_plans,
                    ),
                )
            )
            if job is None:
                raise QueueUnavailable("Missing submitted job")
            view = scoped(job, owner, trip)
            # The DB takes its own snapshot from public.trips. If it differs from
            # the validated API snapshot, roll back the submission, including quota.
            if job.draft != draft or job.request != checked or job.revision != checked.revision:
                raise JobConflict("Trip or calculation input changed")
            return view

    def for_revision(self, owner: UUID, trip: UUID, revision: int) -> JobView | None:
        with self._session() as session:
            job = record(
                session.query(
                    "select to_jsonb(j)::text from tabi_queue.current_job(%s::uuid,%s::uuid) j "
                    "where j.revision=%s::bigint",
                    (str(owner), str(trip), revision),
                )
            )
            if job is None:
                return None
            if job.revision != revision:
                raise QueueUnavailable("Unexpected queue revision")
            return scoped(job, owner, trip)

    def get(self, owner: UUID, trip: UUID, job: UUID) -> JobView:
        with self._session() as session:
            self._maintain(session)
            stored = self._owned(session, owner, trip, job)
            view = scoped(stored, owner, trip) if stored is not None else None
        if view is None:
            raise JobNotFound("Job not found")
        return view

    def cancel(self, owner: UUID, trip: UUID, job: UUID) -> JobView:
        with self._session() as session:
            self._maintain(session)
            stored = self._owned(session, owner, trip, job)
            cancelled = False
            view = None
            if stored is not None:
                scoped(stored, owner, trip)
                cancelled = boolean(
                    session.query(
                        "select tabi_queue.cancel(%s::uuid,%s::uuid,%s::uuid)::text",
                        (str(owner), str(trip), str(job)),
                    )
                )
                if cancelled:
                    updated = self._owned(session, owner, trip, job)
                    if updated is not None:
                        view = scoped(updated, owner, trip)
                        if view.state != "cancelled":
                            raise QueueUnavailable("Unexpected cancellation state")
        if stored is None or (cancelled and view is None):
            raise JobNotFound("Job not found")
        if not cancelled or view is None:
            raise JobConflict("Job is not active")
        return view

    def purge_trip(self, owner: UUID, trip: UUID) -> None:
        # The FK has already deleted the snapshots atomically with the trip.
        # Verify the deletion rather than performing a separate destructive operation.
        with self._session() as session:
            remaining = boolean(
                session.query(
                    "select exists(select 1 from tabi_queue.jobs "
                    "where owner_id=%s::uuid and trip_id=%s::uuid)::text",
                    (str(owner), str(trip)),
                )
            )
            if remaining:
                raise QueueUnavailable("Trip deletion did not cascade to queue")

    def claim_next(self) -> Claim | None:
        with self._session() as session:
            value = one(session.query("select to_jsonb(c)::text from tabi_queue.claim_next() c"))
            if value is None:
                return None
            claimed = StoredClaim.model_validate_json(value)
            return Claim(claimed.job_id, claimed.token, claimed.draft, claimed.request)

    def finish(self, claim: Claim, result: SolveResult) -> None:
        with self._session() as session:
            self._maintain(session)
            # Hold the queue lock and the job row lock while validating the stored input.
            job = record(
                session.query(
                    "select to_jsonb(j)::text from tabi_queue.jobs j "
                    "join tabi_queue.leases l on l.job_id=j.id "
                    "where j.id=%s::uuid and l.token=%s::uuid and j.state='running' "
                    "and l.expires_at>clock_timestamp() for update of j",
                    (str(claim.id), str(claim.lease)),
                )
            )
            if job is not None:
                if job.id != claim.id:
                    raise QueueUnavailable("Unexpected claimed job identity")
                job.view()
                validate_job_result(job.draft, job.request, result)
                payload = result.model_dump_json()
            else:
                # For cancelled/deleted jobs, finish releases the matching lease without
                # publishing a result. No validation of the worker's mutable snapshot.
                payload = SolveResult(status="failed", detail="Lease is inactive").model_dump_json()
            accepted = boolean(
                session.query(
                    "select tabi_queue.finish(%s::uuid,%s::uuid,%s::jsonb)::text",
                    (str(claim.id), str(claim.lease), payload),
                )
            )
            if accepted and job is None:
                raise QueueUnavailable("Inactive claim unexpectedly accepted")
        if not accepted:
            # Commit lease cleanup and expiry before rejecting the stale worker.
            raise JobConflict("Worker lease is no longer valid")
