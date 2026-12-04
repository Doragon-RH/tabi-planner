"""Local worker bridge. Production scheduling and solver selection remain external."""

from datetime import datetime
from time import monotonic
from typing import Protocol
from uuid import UUID

from app.domain.planning import TripDraft
from app.services.billing.entitlements import PaidGrant, authorize_plan_count, resolve_entitlement
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import InMemoryJobStore, JobConflict, OptimizationJob


class Solver(Protocol):
    def solve(self, draft: TripDraft, *, max_plans: int, deadline: float) -> SolveResult:
        """Return only checked results and cooperate with a monotonic deadline."""
        ...


def submit_authorized(
    store: InMemoryJobStore,
    owner_id: UUID,
    trip_id: UUID,
    revision: int,
    draft: TripDraft,
    requested_plans: int,
    grants: tuple[PaidGrant, ...],
    *,
    now: datetime,
) -> OptimizationJob:
    """Only a trusted application service supplies owner, saved input and grants."""
    entitlement = resolve_entitlement(owner_id, trip_id, grants, now=now)
    count = authorize_plan_count(requested_plans, entitlement)
    return store.submit(owner_id, trip_id, revision, draft, requested_plans=count)


def finish(
    store: InMemoryJobStore, owner_id: UUID, job_id: UUID, result: SolveResult
) -> OptimizationJob:
    try:
        return store.complete(owner_id, job_id, result)
    except JobConflict:
        current = store.get(owner_id, job_id)
        if current.state == "cancelled":
            return current
        raise


def run_job(
    store: InMemoryJobStore,
    owner_id: UUID,
    job_id: UUID,
    solver: Solver,
    *,
    time_limit_seconds: float,
) -> OptimizationJob:
    """Execute one claimed job. This must run outside the HTTP request process."""
    if not 0 < time_limit_seconds <= 3600:
        raise ValueError("invalid computation time limit")
    job = store.claim(owner_id, job_id)
    deadline = monotonic() + time_limit_seconds
    try:
        result = solver.solve(job.draft, max_plans=job.requested_plans, deadline=deadline)
        if monotonic() > deadline:
            result = SolveResult(status="no_solution_found", detail="Computation deadline exceeded")
        return finish(store, owner_id, job_id, result)
    except JobConflict:
        raise
    except Exception:
        # Do not expose exception messages or unverified partial solutions.
        return finish(store, owner_id, job_id, SolveResult(status="failed"))
