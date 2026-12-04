from dataclasses import asdict
from datetime import time
from pathlib import Path
from uuid import uuid4

import pytest
from test_draft_time_cell import DAY, MatrixFixture, fixture
from test_postgres_jobs import Scripted, stored

from app.domain.planning import TripDraft
from app.services.optimization.contracts import (
    ExcludedCandidate,
    Plan,
    PlannedTravelLeg,
    PlannedVisit,
    SolveResult,
)
from app.services.optimization.local_jobs import LocalJobStore
from app.services.optimization.postgres_jobs import PostgresJobStore
from app.services.optimization.queue_contracts import (
    ActivityEvidence,
    Claim,
    JobRequest,
    validate_job_result,
)
from app.services.optimization.route_verification import verify_plan_timing


def verified_fixture() -> tuple[TripDraft, JobRequest, SolveResult]:
    draft, windows = fixture()
    request = JobRequest(
        revision=1,
        windows=[ActivityEvidence(**asdict(window)) for window in windows],
    )
    plan = Plan(
        visits=[
            PlannedVisit(candidate_id=c.id, day=DAY, arrival=start, departure=end)
            for c, (start, end) in zip(
                draft.candidates[:3],
                [(time(9, 15), time(9, 45)), (time(10), time(10, 30)), (time(11), time(11, 30))],
                strict=True,
            )
        ],
        excluded=[ExcludedCandidate(candidate_id=draft.candidates[3].id)],
    )
    verification = verify_plan_timing(draft, plan, MatrixFixture())
    assert verification.status == "timing_verified"
    plan.travel_legs = [PlannedTravelLeg(**asdict(leg)) for leg in verification.legs]
    return draft, request, SolveResult(status="feasible", plans=[plan])


def test_ambiguous_roles_are_not_assigned_greedily() -> None:
    draft, request, result = verified_fixture()
    extra = request.windows[0].model_copy(update={"kind": "sightseeing"})
    request.windows.insert(0, extra)
    validate_job_result(draft, request, result)


def test_requires_saved_opening_window() -> None:
    draft, request, result = verified_fixture()
    request.windows[2] = request.windows[2].model_copy(update={"opens": 630})
    with pytest.raises(ValueError, match="outside saved activity evidence"):
        validate_job_result(draft, request, result)


def test_rejects_consecutive_meals_and_missing_daily_meal() -> None:
    draft, request, result = verified_fixture()
    adjacent = request.model_copy(deep=True)
    adjacent.windows[2] = adjacent.windows[2].model_copy(update={"kind": "dinner", "score": 0})
    adjacent.windows[3] = adjacent.windows[3].model_copy(update={"kind": "sightseeing"})
    with pytest.raises(ValueError, match="meal constraints"):
        validate_job_result(draft, adjacent, result)

    missing = request.model_copy(deep=True)
    missing.windows[0] = missing.windows[0].model_copy(update={"kind": "sightseeing"})
    # Lunch evidence exists, but not for a selected visit in that time window.
    missing.windows[-1] = missing.windows[-1].model_copy(update={"kind": "lunch", "score": 0})
    with pytest.raises(ValueError, match="one lunch and dinner"):
        validate_job_result(draft, missing, result)


def test_requires_complete_travel_evidence_for_feasible_result() -> None:
    draft, request, result = verified_fixture()
    result.plans[0].travel_legs = None
    with pytest.raises(ValueError, match="Missing travel leg"):
        validate_job_result(draft, request, result)
    for status in ("failed", "infeasible", "no_solution_found"):
        validate_job_result(draft, request, SolveResult(status=status))


def test_sqlite_checks_saved_windows_not_mutable_claim(tmp_path: Path) -> None:
    draft, request, result = verified_fixture()
    blocked = request.model_copy(deep=True)
    blocked.windows[2] = blocked.windows[2].model_copy(update={"opens": 630})
    owner, trip = uuid4(), uuid4()
    store = LocalJobStore(tmp_path / "queue.sqlite")
    job = store.submit(owner, trip, draft, blocked)
    claim = store.claim_next()
    assert claim is not None
    forged = Claim(claim.id, claim.lease, draft, request)
    with pytest.raises(ValueError, match="outside saved activity evidence"):
        store.finish(forged, result)
    assert store.get(owner, trip, job.id).state == "running"
    store.finish(claim, SolveResult(status="failed"))
    assert store.get(owner, trip, job.id).state == "failed"


def test_postgres_rolls_back_invalid_result_against_saved_windows() -> None:
    draft, request, result = verified_fixture()
    blocked = request.model_copy(deep=True)
    blocked.windows[2] = blocked.windows[2].model_copy(update={"opens": 630})
    owner, trip, job, lease = uuid4(), uuid4(), uuid4(), uuid4()
    row = stored(owner, trip, job, draft, blocked, state="running")
    db = Scripted([("",), (row,)])
    store = PostgresJobStore(db.transaction)
    with pytest.raises(ValueError, match="outside saved activity evidence"):
        store.finish(Claim(job, lease, draft, request), result)
    assert db.rolled_back == 1 and db.committed == 0
    assert len(db.calls) == 2
