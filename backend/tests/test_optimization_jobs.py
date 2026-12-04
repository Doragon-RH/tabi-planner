from datetime import date, time
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import InMemoryJobStore, JobConflict, JobNotFound


def draft() -> TripDraft:
    day = date(2027, 4, 1)
    place = Location(name="fixture", latitude=35, longitude=135)
    return TripDraft(
        date_start=day,
        date_end=day,
        transport="car",
        start_location=place,
        end_location=place,
        days=[TravelDay(date=day, activity_start=time(9), activity_end=time(18))],
        candidates=[VisitCandidate(id=uuid4(), location=place)],
    )


def test_submit_is_idempotent_and_input_is_copied() -> None:
    store = InMemoryJobStore()
    owner, trip = uuid4(), uuid4()
    original = draft()
    job = store.submit(owner, trip, 1, original)
    assert store.submit(owner, trip, 1, original).id == job.id
    original.title = "changed"
    with pytest.raises(JobConflict):
        store.submit(owner, trip, 1, original)
    assert store.get(owner, job.id).draft.title == ""


def test_state_transitions_and_owner_isolation() -> None:
    store = InMemoryJobStore()
    owner = uuid4()
    job = store.submit(owner, uuid4(), 1, draft())
    with pytest.raises(JobNotFound):
        store.get(uuid4(), job.id)
    assert store.claim(owner, job.id).state == "running"
    with pytest.raises(JobConflict):
        store.claim(owner, job.id)
    result = SolveResult(status="no_solution_found")
    completed = store.complete(owner, job.id, result)
    assert completed.state == "completed"
    assert completed.result == result
    with pytest.raises(JobConflict):
        store.cancel(owner, job.id)


def test_cancel_prevents_late_results_and_releases_limit() -> None:
    store = InMemoryJobStore()
    owner = uuid4()
    job = store.submit(owner, uuid4(), 1, draft())
    store.claim(owner, job.id)
    with pytest.raises(JobConflict):
        store.submit(owner, uuid4(), 1, draft())
    assert store.cancel(owner, job.id).state == "cancelled"
    with pytest.raises(JobConflict):
        store.complete(owner, job.id, SolveResult(status="failed"))
    assert store.submit(owner, uuid4(), 1, draft()).state == "queued"
