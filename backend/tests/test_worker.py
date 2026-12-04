from datetime import UTC, date, datetime, time
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.billing.entitlements import PaidGrant, PlanAccessDenied
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import InMemoryJobStore, JobConflict
from app.services.optimization.worker import run_job, submit_authorized

NOW = datetime(2027, 4, 1, tzinfo=UTC)


def draft() -> TripDraft:
    place = Location(name="fixture", latitude=35, longitude=135)
    return TripDraft(
        date_start=date(2027, 4, 1),
        date_end=date(2027, 4, 1),
        transport="car",
        start_location=place,
        end_location=place,
        days=[TravelDay(date=date(2027, 4, 1), activity_start=time(9), activity_end=time(18))],
        candidates=[VisitCandidate(id=uuid4(), location=place)],
    )


class SolverFixture:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.count: int | None = None

    def solve(self, draft: TripDraft, *, max_plans: int, deadline: float) -> SolveResult:
        self.count = max_plans
        assert deadline > 0
        if self.fail:
            raise RuntimeError("internal error")
        return SolveResult(status="no_solution_found")


def test_free_cannot_submit_multiple_plans() -> None:
    store = InMemoryJobStore()
    owner, trip = uuid4(), uuid4()
    with pytest.raises(PlanAccessDenied):
        submit_authorized(store, owner, trip, 1, draft(), 2, (), now=NOW)
    job = submit_authorized(store, owner, trip, 1, draft(), 1, (), now=NOW)
    solver = SolverFixture()
    result = run_job(store, owner, job.id, solver, time_limit_seconds=10)
    assert solver.count == 1
    assert result.state == "completed"
    assert result.result is not None and result.result.status == "no_solution_found"


def test_grant_bound_to_trip_and_request_count() -> None:
    store = InMemoryJobStore()
    owner, trip = uuid4(), uuid4()
    original = draft()
    grants = (PaidGrant(owner, trip, None),)
    job = submit_authorized(store, owner, trip, 1, original, 3, grants, now=NOW)
    assert job.requested_plans == 3
    with pytest.raises(JobConflict):
        submit_authorized(store, owner, trip, 1, original, 2, grants, now=NOW)
    solver = SolverFixture(fail=True)
    result = run_job(store, owner, job.id, solver, time_limit_seconds=10)
    assert solver.count == 3
    assert result.state == "failed"
    assert result.result == SolveResult(status="failed")


def test_cancelled_job_discards_solver_output() -> None:
    store = InMemoryJobStore()
    owner, trip = uuid4(), uuid4()
    job = submit_authorized(store, owner, trip, 1, draft(), 1, (), now=NOW)

    class CancelledSolver:
        def solve(self, draft: TripDraft, *, max_plans: int, deadline: float) -> SolveResult:
            store.cancel(owner, job.id)
            return SolveResult(status="infeasible")

    result = run_job(store, owner, job.id, CancelledSolver(), time_limit_seconds=10)
    assert result.state == "cancelled"
    assert result.result is None
