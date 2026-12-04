from collections.abc import Sequence
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from test_multi_day_time_cell import DAY, NEXT, Routes, fixture

from app.domain.planning import Location, Lodging
from app.services.optimization.draft_time_cell import DraftTimeCellSolver
from app.services.optimization.local_jobs import ActivityEvidence, JobRequest, LocalJobStore
from app.services.optimization.stay_meal import LodgingEvidence, checked_lodging_evidence
from app.services.routing.contracts import Coordinate, TravelCost


class LodgingRoutes(Routes):
    """A is reachable on day one, but cannot reach day-two lunch in time."""

    def matrix(self, points: Sequence[Coordinate]) -> tuple[tuple[TravelCost | None, ...], ...]:
        self.calls += 1
        return tuple(
            tuple(
                TravelCost(
                    0
                    if a == b
                    else (18000 if a.latitude == 35.1 and round(b.latitude, 2) == 35.03 else 300),
                    None,
                )
                for b in points
            )
            for a in points
        )


def options() -> tuple[LodgingEvidence, ...]:
    return (
        LodgingEvidence(
            day=DAY, location=Location(name="A", latitude=35.1, longitude=135), source="fixture"
        ),
        LodgingEvidence(
            day=DAY, location=Location(name="B", latitude=35.15, longitude=135), source="fixture"
        ),
    )


def test_lodging_evidence_refuses_replacement_and_missing_options() -> None:
    draft, _ = fixture()
    with pytest.raises(ValueError, match="Unexpected"):
        checked_lodging_evidence(draft, options())
    draft.days[0].overnight = Lodging()
    with pytest.raises(ValueError, match="lodging"):
        checked_lodging_evidence(draft, ())
    with pytest.raises(ValueError, match="Duplicate"):
        checked_lodging_evidence(draft, (options()[0], options()[0]))
    assert len(checked_lodging_evidence(draft, options())[DAY]) == 2


def test_unknown_lodging_stops_before_routing() -> None:
    draft, windows = fixture()
    draft.days[0].overnight = Lodging()
    routes = Routes()
    result = DraftTimeCellSolver(draft, windows, routes).solve(
        draft, max_plans=1, deadline=monotonic() + 5
    )
    assert result.status == "failed"
    assert routes.calls == 0


def test_joint_lodging_choice_uses_next_day_and_persists(tmp_path: Path) -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    draft.days[0].overnight = Lodging()
    evidence = options()
    routes = LodgingRoutes()
    solver = DraftTimeCellSolver(draft, windows, routes, lodging_options=evidence)
    result = solver.solve(draft, max_plans=1, deadline=monotonic() + 10)
    assert result.status == "feasible", result.detail
    plan = result.plans[0]
    assert len(plan.lodging) == 1
    assert plan.lodging[0].location == evidence[1].location
    assert plan.lodging[0].mode == "suggested"
    assert routes.calls == 1
    hotel = Coordinate(35.15, 135)
    assert any(destination == hotel and day == DAY for _, destination, day in routes.legs)
    assert any(origin == hotel and day == NEXT for origin, _, day in routes.legs)
    request = JobRequest(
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
        lodging_options=list(evidence),
    )
    owner, trip = uuid4(), uuid4()
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    queued = store.submit(owner, trip, draft, request)
    claim = store.claim_next()
    assert claim is not None
    forged = result.model_copy(deep=True)
    forged.plans[0].lodging[0].location = Location(name="not submitted", latitude=36, longitude=135)
    with pytest.raises(ValueError, match="Travel leg"):
        store.finish(claim, forged)
    # Even if the recorded leg endpoints are altered to match the forged location,
    # the persisted candidate evidence must independently reject it.
    assert forged.plans[0].travel_legs is not None
    for leg in forged.plans[0].travel_legs:
        if leg.day == DAY and leg.destination == evidence[1].location.name:
            leg.destination = "not submitted"
        if leg.day == NEXT and leg.origin == evidence[1].location.name:
            leg.origin = "not submitted"
    with pytest.raises(ValueError, match="submitted options"):
        store.finish(claim, forged)
    store.finish(claim, result)
    assert store.get(owner, trip, queued.id).result == result
