from datetime import date, time
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, JobNotFound
from app.services.optimization.local_jobs import ActivityEvidence, JobRequest, LocalJobStore

DAY = date(2027, 4, 1)


def fixture() -> tuple[TripDraft, JobRequest]:
    depot = Location(name="depot", latitude=35, longitude=135)
    a = VisitCandidate(
        id=uuid4(), location=Location(name="lunch", latitude=35.01, longitude=135)
    )
    b = VisitCandidate(
        id=uuid4(), location=Location(name="dinner", latitude=35.02, longitude=135)
    )
    draft = TripDraft(
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(18))],
        candidates=[a, b],
    )
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=a.id,
                day=DAY,
                kind="lunch",
                opens=660,
                closes=780,
                score=0,
                source="fixture",
            ),
            ActivityEvidence(
                candidate_id=b.id,
                day=DAY,
                kind="dinner",
                opens=900,
                closes=1080,
                score=0,
                source="fixture",
            ),
        ],
    )
    return draft, request


def test_queue_persists_and_prevents_duplicate_execution(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite"
    first = LocalJobStore(path)
    second = LocalJobStore(path)
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    queued = first.submit(owner, trip, draft, request)
    assert second.submit(owner, trip, draft, request) == queued
    claim = second.claim_next()
    assert claim is not None
    assert first.claim_next() is None
    assert first.get(owner, trip, queued.id).state == "running"
    second.finish(claim, SolveResult(status="no_solution_found"))
    finished = LocalJobStore(path).get(owner, trip, queued.id)
    assert finished.state == "completed"
    assert finished.result == SolveResult(status="no_solution_found")
    assert first.submit(owner, trip, draft, request) == finished
    assert second.claim_next() is None


def test_ownership_revision_and_cancel(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    job = store.submit(owner, trip, draft, request)
    with pytest.raises(JobNotFound):
        store.get(uuid4(), trip, job.id)
    with pytest.raises(JobNotFound):
        store.cancel(owner, uuid4(), job.id)
    with pytest.raises(JobConflict):
        store.submit(owner, trip, draft.model_copy(update={"title": "changed"}), request)
    with pytest.raises(JobConflict):
        store.submit(owner, uuid4(), draft, request)
    claim = store.claim_next()
    assert claim is not None
    assert store.cancel(owner, trip, job.id).state == "cancelled"
    assert store.claim_next() is None
    store.finish(claim, SolveResult(status="infeasible"))
    assert store.get(owner, trip, job.id).result is None
    with pytest.raises(JobConflict):
        store.finish(claim, SolveResult(status="infeasible"))
    updated = request.model_copy(update={"revision": 2})
    assert store.submit(owner, trip, draft, updated).state == "queued"


def test_input_and_plan_limit(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    with pytest.raises(ValueError, match="one plan"):
        store.submit(owner, trip, draft, request.model_copy(update={"requested_plans": 2}))
    with pytest.raises(ValueError, match="candidate"):
        store.submit(owner, trip, draft, request.model_copy(update={"windows": request.windows[:1]}))
    assert store.claim_next() is None
