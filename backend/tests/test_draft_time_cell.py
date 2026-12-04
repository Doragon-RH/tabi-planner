from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.draft_time_cell import (
    ActivityWindow,
    DraftTimeCellSolver,
    InputUnavailable,
    prepare,
)
from app.services.optimization.jobs import InMemoryJobStore
from app.services.optimization.local_jobs import ActivityEvidence, JobRequest, LocalJobStore
from app.services.optimization.worker import run_job, submit_authorized
from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost

DAY = date(2027, 4, 1)


def fixture() -> tuple[TripDraft, tuple[ActivityWindow, ...]]:
    depot = Location(name="depot fixture", latitude=35, longitude=135)
    draft = TripDraft(
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(12, 15))],
        candidates=[
            VisitCandidate(
                id=uuid4(),
                location=Location(name="lunch fixture", latitude=35.01, longitude=135),
                priority="must",
                category="restaurant",
                dwell_minutes=30,
            ),
            VisitCandidate(
                id=uuid4(),
                location=Location(name="sight fixture", latitude=35.02, longitude=135),
                priority="must",
                dwell_minutes=30,
            ),
            VisitCandidate(
                id=uuid4(),
                location=Location(name="dinner fixture", latitude=35.03, longitude=135),
                category="restaurant",
                dwell_minutes=30,
            ),
            VisitCandidate(
                id=uuid4(),
                location=Location(name="closed fixture", latitude=35.04, longitude=135),
                dwell_minutes=30,
            ),
        ],
    )
    a, b, c, d = draft.candidates
    return draft, (
        ActivityWindow(a.id, DAY, "lunch", 540, 600, 0, "fixture"),
        ActivityWindow(a.id, DAY, "dinner", 660, 720, 0, "fixture"),
        ActivityWindow(b.id, DAY, "sightseeing", 600, 660, 8, "fixture"),
        ActivityWindow(c.id, DAY, "dinner", 660, 720, 0, "fixture"),
        ActivityWindow(d.id, DAY, "sightseeing", 0, 30, 10, "fixture"),
    )


class MatrixFixture:
    def __init__(self, *, fail: bool = False, route_seconds: float = 300) -> None:
        self.fail = fail
        self.route_seconds = route_seconds
        self.calls = 0

    def matrix(self, points: Sequence[Coordinate]) -> tuple[tuple[TravelCost | None, ...], ...]:
        self.calls += 1
        if self.fail:
            raise RoutingUnavailable("fixture")
        return tuple(tuple(TravelCost(0 if a == b else 300, None) for b in points) for a in points)

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        return TravelCost(self.route_seconds, None)


def test_explicit_windows_and_required_sites() -> None:
    draft, windows = fixture()
    provider = MatrixFixture()
    data, mapping = prepare(draft, windows, provider, deadline=monotonic() + 5)
    assert len(data.activities) == 5
    assert mapping["0"] == mapping["1"] == draft.candidates[0].id
    assert data.activities[0].site in data.required_sites
    assert provider.calls == 1


def test_missing_window_rejected_before_routing() -> None:
    draft, windows = fixture()
    provider = MatrixFixture()
    with pytest.raises(InputUnavailable, match="missing"):
        prepare(draft, windows[:-1], provider, deadline=monotonic() + 5)
    assert provider.calls == 0


def test_missing_meals_not_infeasible() -> None:
    draft, windows = fixture()
    solver = DraftTimeCellSolver(
        draft, tuple(w for w in windows if w.kind != "lunch"), MatrixFixture()
    )
    assert solver.solve(draft, max_plans=1, deadline=monotonic() + 5).status == "failed"


def test_stale_snapshot_and_route_failure() -> None:
    draft, windows = fixture()
    provider = MatrixFixture(fail=True)
    solver = DraftTimeCellSolver(draft, windows, provider)
    changed = draft.model_copy(update={"title": "changed"})
    assert solver.solve(changed, max_plans=1, deadline=monotonic() + 5).status == "failed"
    assert provider.calls == 0
    assert solver.solve(draft, max_plans=1, deadline=monotonic() + 5).status == "failed"


def test_mismatched_provider_and_deadline() -> None:
    draft, windows = fixture()
    provider = MatrixFixture()
    solver = DraftTimeCellSolver(draft, windows, provider)
    assert solver.solve(draft, max_plans=1, deadline=monotonic() - 1).status == "no_solution_found"
    transit = draft.model_copy(update={"transport": "public_transport"})
    solver = DraftTimeCellSolver(transit, windows, provider)
    result = solver.solve(transit, max_plans=1, deadline=monotonic() + 5)
    assert result.status == "failed"
    assert result.detail == "Public transport requires a scheduled routing provider"
    assert provider.calls == 0


@pytest.mark.parametrize("meal_suggestions", [False, True])
def test_real_worker_with_gurobi(meal_suggestions: bool) -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    draft.meal_suggestions = meal_suggestions
    store = InMemoryJobStore()
    owner, trip = uuid4(), uuid4()
    job = submit_authorized(
        store, owner, trip, 1, draft, 1, (), now=datetime(2027, 4, 1, tzinfo=UTC)
    )
    solver = DraftTimeCellSolver(draft, windows, MatrixFixture())
    result = run_job(store, owner, job.id, solver, time_limit_seconds=10)
    assert result.state == "completed"
    assert result.result is not None and result.result.status == "feasible"
    plan = result.result.plans[0]
    assert [v.candidate_id for v in plan.visits] == [c.id for c in draft.candidates[:3]]
    assert [v.candidate_id for v in plan.excluded] == [draft.candidates[3].id]
    assert plan.travel_legs is not None and len(plan.travel_legs) == 4
    assert sum(leg.duration_seconds for leg in plan.travel_legs) == 1200
    assert all(leg.distance_meters is None for leg in plan.travel_legs)
    assert plan.travel_legs[0].origin == plan.travel_legs[-1].destination == "depot fixture"


def test_real_gurobi_route_recheck_and_required_restaurant() -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    solver = DraftTimeCellSolver(draft, windows, MatrixFixture(route_seconds=3600))
    assert solver.solve(draft, max_plans=1, deadline=monotonic() + 5).status == "no_solution_found"
    blocked = tuple(
        replace(w, opens=0, closes=30) if w.candidate_id == draft.candidates[0].id else w
        for w in windows
    )
    solver = DraftTimeCellSolver(draft, blocked, MatrixFixture())
    assert solver.solve(draft, max_plans=1, deadline=monotonic() + 5).status == "infeasible"


def test_multiple_verified_alternatives_share_one_matrix(tmp_path: Path) -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    candidate = draft.candidates[3]
    candidate.category = "restaurant"
    windows = (*windows[:-1], ActivityWindow(candidate.id, DAY, "dinner", 660, 720, 0, "fixture"))
    provider = MatrixFixture()
    result = DraftTimeCellSolver(draft, windows, provider).solve(
        draft, max_plans=3, deadline=monotonic() + 10
    )
    assert result.status == "feasible", result.detail
    assert result.alternative_search == "exhausted"
    assert len(result.plans) == 2
    assert provider.calls == 1
    assert {plan.visits[-1].candidate_id for plan in result.plans} == {
        draft.candidates[2].id,
        candidate.id,
    }
    for plan in result.plans:
        assert plan.travel_legs is not None and len(plan.travel_legs) == 4

    request = JobRequest(
        revision=1,
        requested_plans=3,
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
    owner, trip = uuid4(), uuid4()
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    job = store.submit(owner, trip, draft, request, authorized_max_plans=3)
    claim = store.claim_next()
    assert claim is not None
    invalid = result.model_copy(update={"alternative_search": "complete"})
    with pytest.raises(ValueError, match="partial alternative"):
        store.finish(claim, invalid)
    store.finish(claim, result)
    restored = LocalJobStore(tmp_path / "jobs.sqlite").get(owner, trip, job.id)
    assert restored.requested_plans == 3
    assert restored.result == result


def test_verified_first_plan_survives_later_route_failure() -> None:
    pytest.importorskip("gurobipy")

    class LaterFailure(MatrixFixture):
        calls_to_route = 0

        def route(
            self, origin: Coordinate, destination: Coordinate, departure: datetime
        ) -> TravelCost | None:
            self.calls_to_route += 1
            if self.calls_to_route > 4:
                raise RoutingUnavailable("fixture")
            return super().route(origin, destination, departure)

    draft, windows = fixture()
    candidate = draft.candidates[3]
    candidate.category = "restaurant"
    windows = (*windows[:-1], ActivityWindow(candidate.id, DAY, "dinner", 660, 720, 0, "fixture"))
    result = DraftTimeCellSolver(draft, windows, LaterFailure()).solve(
        draft, max_plans=2, deadline=monotonic() + 10
    )
    assert result.status == "feasible"
    assert result.alternative_search == "incomplete"
    assert len(result.plans) == 1
    assert result.plans[0].travel_legs is not None


def test_replan_new_mandatory_visit_is_not_silently_excluded() -> None:
    pytest.importorskip("gurobipy")
    draft, windows = fixture()
    original = DraftTimeCellSolver(draft, windows, MatrixFixture()).solve(
        draft, max_plans=1, deadline=monotonic() + 10
    )
    assert original.status == "feasible"
    assert original.plans[0].excluded[0].candidate_id == draft.candidates[3].id
    revised = draft.model_copy(deep=True)
    revised.candidates[3].priority = "must"
    result = DraftTimeCellSolver(revised, windows, MatrixFixture()).solve(
        revised, max_plans=1, deadline=monotonic() + 10
    )
    assert result.status == "infeasible"
    assert result.plans == []
