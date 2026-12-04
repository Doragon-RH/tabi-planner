"""Bind one checked draft and explicit activity evidence to the notebook MILP."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, time
from math import isfinite
from time import monotonic
from typing import Protocol
from uuid import UUID

from app.domain.planning import Location, TripDraft
from app.services.optimization.contracts import (
    ExcludedCandidate,
    Plan,
    PlannedVisit,
    SolveResult,
    validate_result,
)
from app.services.optimization.route_verification import coordinate, verify_plan_timing
from app.services.optimization.time_cell import Activity, DayInput, Kind
from app.services.optimization.time_cell_gurobi import solve_day
from app.services.planning import validate_draft
from app.services.routing.contracts import (
    Coordinate,
    RoutingProvider,
    RoutingUnavailable,
    TravelCost,
)


@dataclass(frozen=True)
class ActivityWindow:
    candidate_id: UUID
    day: date
    kind: Kind
    opens: int
    closes: int
    score: float
    source: str


class StaticMatrixProvider(RoutingProvider, Protocol):
    def matrix(self, points: Sequence[Coordinate]) -> tuple[tuple[TravelCost | None, ...], ...]: ...


class InputUnavailable(ValueError):
    """Input is missing, unsupported, or not bound to the same draft."""


def minutes(clock: time) -> int:
    if clock.second or clock.microsecond or clock.tzinfo is not None:
        raise InputUnavailable("Whole-minute local Japan time required")
    return clock.hour * 60 + clock.minute


def local_clock(value: int) -> time:
    return time(value // 60, value % 60)


def prepare(
    draft: TripDraft,
    windows: tuple[ActivityWindow, ...],
    provider: StaticMatrixProvider,
    *,
    deadline: float,
) -> tuple[DayInput, dict[str, UUID]]:
    readiness = validate_draft(draft)
    if readiness.status != "ready_for_route_lookup":
        raise InputUnavailable("Trip draft is incomplete")
    if len(draft.days) != 1 or draft.transport != "car":
        raise InputUnavailable("Only single-day static driving is supported")
    if draft.meal_suggestions:
        raise InputUnavailable("Automatic meal candidate generation is not connected")
    day = draft.days[0]
    assert day.activity_start is not None and day.activity_end is not None
    assert draft.start_location is not None and draft.end_location is not None
    start, end = minutes(day.activity_start), minutes(day.activity_end)
    end = start + (end - start) // 15 * 15
    if end <= start:
        raise InputUnavailable("Activity window is shorter than one 15-minute cell")

    points: list[Coordinate] = []
    site_by_point: dict[Coordinate, str] = {}

    def site(location: Location) -> str:
        point = coordinate(location)
        if point not in site_by_point:
            site_by_point[point] = str(len(points))
            points.append(point)
        return site_by_point[point]

    origin, destination = site(draft.start_location), site(draft.end_location)
    sites = {c.id: site(c.location) for c in draft.candidates}
    catalog_ids = [c.location.catalog_id for c in draft.candidates if c.location.catalog_id]
    if len(set(sites.values())) != len(sites) or len(set(catalog_ids)) != len(catalog_ids):
        raise InputUnavailable("Duplicate or ambiguous candidate locations")
    if len(points) > 100:
        raise InputUnavailable("OSRM matrix point limit exceeded")
    if len(windows) > 300:
        raise InputUnavailable("Too many activity windows")
    dwell = {c.id: c.dwell_minutes for c in readiness.effective_candidates}
    required = frozenset(sites[c.id] for c in draft.candidates if c.priority == "must")
    mapping: dict[str, UUID] = {}
    activities: list[Activity] = []
    seen: set[tuple[UUID, Kind, int, int]] = set()
    for w in windows:
        key = (w.candidate_id, w.kind, w.opens, w.closes)
        if (
            w.day != day.date
            or w.candidate_id not in sites
            or not w.source.strip()
            or w.kind not in {"sightseeing", "lunch", "dinner", "cafe"}
            or not 0 <= w.opens < w.closes <= 1440
            or not isfinite(w.score)
            or (w.kind in {"lunch", "dinner"} and w.score != 0)
            or key in seen
        ):
            raise InputUnavailable("Invalid or duplicate activity evidence")
        seen.add(key)
        aid = str(len(activities))
        mapping[aid] = w.candidate_id
        activities.append(
            Activity(
                aid,
                sites[w.candidate_id],
                w.kind,
                dwell[w.candidate_id],
                w.opens,
                w.closes,
                w.score,
            )
        )
    if set(mapping.values()) != set(sites):
        raise InputUnavailable("Opening windows or activity roles missing for a candidate")
    if not {"lunch", "dinner"} <= {a.kind for a in activities}:
        raise InputUnavailable("The initial formulation requires lunch and dinner candidates")
    if monotonic() >= deadline:
        raise TimeoutError
    if len(points) == 1:
        raise InputUnavailable("At least two distinct route locations required")
    matrix = provider.matrix(points)
    if len(matrix) != len(points) or any(len(row) != len(points) for row in matrix):
        raise RoutingUnavailable("Invalid matrix shape")
    travel = {
        (str(i), str(j)): cost.duration_seconds / 60 if cost is not None else None
        for i, row in enumerate(matrix)
        for j, cost in enumerate(row)
        if i != j
    }
    return DayInput(
        start,
        end,
        origin,
        destination,
        tuple(activities),
        travel,
        max_travel_minutes=day.max_travel_minutes,
        required_sites=required,
    ), mapping


class DraftTimeCellSolver:
    """Worker adapter. Trusted evidence is bound to one immutable draft snapshot."""

    def __init__(
        self,
        draft: TripDraft,
        windows: tuple[ActivityWindow, ...],
        provider: StaticMatrixProvider,
    ) -> None:
        self._draft = draft.model_copy(deep=True)
        self._windows = windows
        self._provider = provider

    def solve(self, draft: TripDraft, *, max_plans: int, deadline: float) -> SolveResult:
        if draft != self._draft:
            return SolveResult(status="failed", detail="Activity evidence does not match draft")
        if max_plans < 1:
            return SolveResult(status="failed", detail="Invalid plan count")
        try:
            day_input, mapping = prepare(draft, self._windows, self._provider, deadline=deadline)
        except InputUnavailable as exc:
            return SolveResult(status="failed", detail=str(exc))
        except RoutingUnavailable:
            return SolveResult(status="failed", detail="Route matrix unavailable")
        except TimeoutError:
            return SolveResult(status="no_solution_found", detail="Preparation deadline exceeded")
        remaining = deadline - monotonic()
        if remaining <= 0:
            return SolveResult(status="no_solution_found", detail="Preparation deadline exceeded")
        solved = solve_day(day_input, time_limit=remaining)
        if solved.status != "feasible":
            return SolveResult(status=solved.status, detail=solved.detail)
        if monotonic() >= deadline:
            return SolveResult(status="no_solution_found", detail="Calculation deadline exceeded")
        day = draft.days[0].date
        visits = [
            PlannedVisit(
                candidate_id=mapping[v.activity_id],
                day=day,
                arrival=local_clock(v.start),
                departure=local_clock(v.end),
            )
            for v in solved.visits
        ]
        included = {v.candidate_id for v in visits}
        plan = Plan(
            visits=visits,
            excluded=[
                ExcludedCandidate(candidate_id=c.id)
                for c in draft.candidates
                if c.id not in included
            ],
        )
        result = SolveResult(status="feasible", plans=[plan])
        validate_result(draft, result)
        verification = verify_plan_timing(draft, plan, self._provider)
        if monotonic() >= deadline:
            return SolveResult(status="no_solution_found", detail="Verification deadline exceeded")
        if verification.status == "unverified":
            return SolveResult(status="failed", detail="Route verification unavailable")
        if verification.status == "violated":
            return SolveResult(
                status="no_solution_found", detail="Route recheck rejected incumbent"
            )
        return result
