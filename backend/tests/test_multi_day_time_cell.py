from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from time import monotonic
from uuid import uuid4

import pytest

from app.domain.planning import Location, Lodging, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.draft_time_cell import (
    ActivityWindow,
    DraftTimeCellSolver,
    InputUnavailable,
    prepare_trip,
)
from app.services.optimization.local_jobs import ActivityEvidence, JobRequest, checked_request
from app.services.optimization.time_cell_gurobi import solve_days
from app.services.routing.contracts import Coordinate, TravelCost

DAY = date(2027, 4, 1)
NEXT = DAY + timedelta(days=1)


class Routes:
    def __init__(self) -> None:
        self.calls = 0
        self.legs: list[tuple[Coordinate, Coordinate, date]] = []

    def matrix(self, points: Sequence[Coordinate]) -> tuple[tuple[TravelCost | None, ...], ...]:
        self.calls += 1
        return tuple(tuple(TravelCost(0 if a == b else 300, None) for b in points) for a in points)

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        self.legs.append((origin, destination, departure.date()))
        return TravelCost(0 if origin == destination else 300, None)


def fixture() -> tuple[TripDraft, tuple[ActivityWindow, ...]]:
    start = Location(name="start", latitude=35, longitude=135)
    hotel = Location(name="hotel", latitude=35.1, longitude=135)
    end = Location(name="end", latitude=35.2, longitude=135)
    candidates = [
        VisitCandidate(
            id=uuid4(),
            location=Location(name=f"fixture {i}", latitude=35.01 + i * 0.01, longitude=135),
            dwell_minutes=30,
            priority="must" if i == 4 else "interested",
        )
        for i in range(6)
    ]
    draft = TripDraft(
        date_start=DAY,
        date_end=NEXT,
        transport="car",
        start_location=start,
        end_location=end,
        days=[
            TravelDay(
                date=DAY,
                activity_start=time(9),
                activity_end=time(12, 15),
                overnight=Lodging(mode="booked", location=hotel),
            ),
            TravelDay(date=NEXT, activity_start=time(9), activity_end=time(12, 15)),
        ],
        candidates=candidates,
    )
    a, b, c, d, shared, other = candidates
    windows = (
        ActivityWindow(a.id, DAY, "lunch", 540, 600, 0, "fixture"),
        ActivityWindow(b.id, DAY, "dinner", 660, 720, 0, "fixture"),
        ActivityWindow(c.id, NEXT, "lunch", 540, 600, 0, "fixture"),
        ActivityWindow(d.id, NEXT, "dinner", 660, 720, 0, "fixture"),
        ActivityWindow(shared.id, DAY, "sightseeing", 600, 660, 10, "fixture"),
        ActivityWindow(shared.id, NEXT, "sightseeing", 600, 660, 20, "fixture"),
        ActivityWindow(other.id, DAY, "sightseeing", 600, 660, 8, "fixture"),
        ActivityWindow(other.id, NEXT, "sightseeing", 600, 660, 1, "fixture"),
    )
    return draft, windows


def test_fixed_lodging_and_shared_matrix() -> None:
    draft, windows = fixture()
    routes = Routes()
    days, mapping, required = prepare_trip(draft, windows, routes, deadline=monotonic() + 5)
    assert len(days) == 2
    assert routes.calls == 1
    assert days[0].destination == days[1].origin
    assert days[0].origin != days[1].destination
    assert len(required) == 1
    assert mapping["4"] == mapping["5"] == draft.candidates[4].id
    assert not days[0].required_sites and not days[1].required_sites


def test_missing_daily_meals_and_unknown_lodging_rejected_before_routing() -> None:
    draft, windows = fixture()
    routes = Routes()
    with pytest.raises(InputUnavailable, match="daily"):
        missing_lunch = windows[:2] + windows[3:] + (replace(windows[2], day=DAY),)
        prepare_trip(draft, missing_lunch, routes, deadline=monotonic() + 5)
    draft.days[0].overnight = Lodging()
    with pytest.raises(InputUnavailable, match="lodging"):
        prepare_trip(draft, windows, routes, deadline=monotonic() + 5)
    assert routes.calls == 0


def test_request_allows_evidence_for_same_candidate_on_different_days() -> None:
    draft, windows = fixture()
    payload = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=w.candidate_id,
                day=w.day,
                kind=w.kind,
                opens=w.opens,
                closes=w.closes,
                score=w.score,
                source=w.source,
            )
            for w in windows
        ],
    )
    assert len(checked_request(draft, payload).windows) == 8
    with pytest.raises(ValueError, match="Duplicate"):
        duplicate = payload.model_copy(update={"windows": [*payload.windows, payload.windows[0]]})
        checked_request(draft, duplicate)


def test_real_solver_allocates_shared_sites_jointly_across_days() -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    routes = Routes()
    result = DraftTimeCellSolver(draft, windows, routes).solve(
        draft, max_plans=1, deadline=monotonic() + 10
    )
    assert result.status == "feasible", result.detail
    plan = result.plans[0]
    a, b, c, d, shared, other = draft.candidates
    assert [v.candidate_id for v in plan.visits if v.day == DAY] == [a.id, other.id, b.id]
    assert [v.candidate_id for v in plan.visits if v.day == NEXT] == [c.id, shared.id, d.id]
    assert not plan.excluded
    assert draft.days[0].overnight is not None
    hotel = Coordinate(35.1, 135)
    assert any(destination == hotel and day == DAY for _, destination, day in routes.legs)
    assert any(origin == hotel and day == NEXT for origin, _, day in routes.legs)


def test_global_uniqueness_can_make_individually_feasible_days_infeasible() -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    days, _, required = prepare_trip(draft, windows, Routes(), deadline=monotonic() + 5)
    only_shared = tuple(
        replace(
            day,
            activities=tuple(
                a for a in day.activities if a.kind != "sightseeing" or a.site in required
            ),
        )
        for day in days
    )
    assert solve_days(only_shared, required_sites=required).status == "infeasible"
