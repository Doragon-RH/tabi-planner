"""Real OTP timetable -> Gurobi -> durable local worker/result integration."""

from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.local_jobs import LocalJobStore
from app.services.optimization.local_worker import process_one
from app.services.optimization.queue_contracts import (
    ActivityEvidence,
    JobRequest,
    validate_job_result,
)
from app.services.routing.otp import OtpProvider
from scripts.otp_smoke import DAY, DESTINATION, JST, ORIGIN, URL


def fixture(day: date) -> tuple[TripDraft, JobRequest]:
    origin = Location(name="synthetic west", latitude=ORIGIN.latitude, longitude=ORIGIN.longitude)
    end = Location(name="synthetic east", latitude=35, longitude=135.0299)
    candidates = [
        VisitCandidate(
            id=uuid4(),
            location=Location(
                name="synthetic lunch",
                latitude=DESTINATION.latitude,
                longitude=DESTINATION.longitude,
            ),
            category="restaurant",
            priority="must",
            dwell_minutes=15,
        ),
        VisitCandidate(
            id=uuid4(),
            location=Location(name="synthetic sight", latitude=35, longitude=135.027),
            priority="must",
            dwell_minutes=15,
        ),
        VisitCandidate(
            id=uuid4(),
            location=Location(name="synthetic dinner", latitude=35, longitude=135.026),
            category="restaurant",
            priority="must",
            dwell_minutes=15,
        ),
    ]
    draft = TripDraft(
        title="Synthetic transit service-day evaluation",
        date_start=day,
        date_end=day,
        transport="public_transport",
        start_location=origin,
        end_location=end,
        days=[TravelDay(date=day, activity_start=time(9), activity_end=time(11))],
        candidates=candidates,
    )
    lunch, sight, dinner = candidates
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=lunch.id,
                day=day,
                kind="lunch",
                opens=570,
                closes=585,
                score=0,
                source="synthetic fixture",
            ),
            ActivityEvidence(
                candidate_id=sight.id,
                day=day,
                kind="sightseeing",
                opens=600,
                closes=615,
                score=8,
                source="synthetic fixture",
            ),
            ActivityEvidence(
                candidate_id=dinner.id,
                day=day,
                kind="dinner",
                opens=630,
                closes=645,
                score=0,
                source="synthetic fixture",
            ),
        ],
    )
    return draft, request


def verify_worker() -> None:
    with (
        TemporaryDirectory(prefix="tabi-transit-") as directory,
        patch.dict("os.environ", {"OTP_BASE_URL": URL, "OSRM_BASE_URL": ""}),
    ):
        store = LocalJobStore(Path(directory) / "jobs.sqlite")
        owner, trip = uuid4(), uuid4()
        draft, request = fixture(DAY)
        submitted = store.submit(owner, trip, draft, request)
        assert submitted.state == "queued"
        assert process_one(store)
        finished = store.get(owner, trip, submitted.id)
        assert finished.result is not None, "Missing worker result"
        assert finished.state == "completed", finished.result.detail
        assert finished.result.status == "feasible", finished.result.detail
        validate_job_result(draft, request, finished.result)
        plan = finished.result.plans[0]
        assert [v.candidate_id for v in plan.visits] == [c.id for c in draft.candidates]
        assert [v.arrival for v in plan.visits] == [time(9, 30), time(10), time(10, 30)]
        assert plan.travel_legs is not None and len(plan.travel_legs) == 4
        first = plan.travel_legs[0]
        assert first.transit_details is not None
        buses = [s for s in first.transit_details.segments if s.mode == "BUS"]
        assert len(buses) == 1
        assert buses[0].depart_at == datetime.combine(DAY, time(9, 10), tzinfo=JST)
        assert buses[0].arrive_at == datetime.combine(DAY, time(9, 20), tzinfo=JST)
        assert first.duration_seconds >= 20 * 60
        assert first.arrive_at <= datetime.combine(DAY, time(9, 30), tzinfo=JST)
        assert first.geometry is not None
        assert all(leg.day == DAY for leg in plan.travel_legs)

        # Same fixture on the day excluded by calendar_dates. A real walking
        # itinerary exists, but it cannot reach the mandatory first window.
        closed = DAY + timedelta(days=1)
        departure = datetime.combine(closed, time(9), tzinfo=JST)
        walking = OtpProvider(URL).route(ORIGIN, DESTINATION, departure)
        assert walking is not None and walking.duration_seconds > 30 * 60
        assert walking.transit_details is not None
        assert all(s.mode != "BUS" for s in walking.transit_details.segments)
        closed_draft, closed_request = fixture(closed)
        closed_request = closed_request.model_copy(update={"revision": 2})
        blocked = store.submit(owner, trip, closed_draft, closed_request)
        assert process_one(store)
        result = store.get(owner, trip, blocked.id)
        assert result.result is not None
        assert result.state == "completed" and result.result.status == "infeasible", result.result
        assert not result.result.plans
        store.purge_trip(owner, trip)
        assert store.claim_next() is None
    print("Real OTP and Gurobi public-transport worker timetable and excluded-day checks passed")


if __name__ == "__main__":
    verify_worker()
