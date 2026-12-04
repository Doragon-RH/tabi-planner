"""Bind one checked draft and explicit activity evidence to the notebook MILP."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, time
from math import isfinite
from time import monotonic
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.domain.planning import Location, TripDraft
from app.services.optimization.contracts import (
    ExcludedCandidate,
    Plan,
    PlannedLodging,
    PlannedTravelLeg,
    PlannedVisit,
    SolveResult,
    SolveStatus,
    validate_result,
)
from app.services.optimization.route_verification import coordinate, verify_plan_timing
from app.services.optimization.scheduled_travel import ScheduledTravelLookup
from app.services.optimization.stay_meal import (
    LodgingEvidence,
    checked_lodging_evidence,
    validate_lodging_selection,
)
from app.services.optimization.time_cell import Activity, DayInput, Kind
from app.services.optimization.time_cell_gurobi import (
    RouteSignature,
    TripResult,
    route_signature,
    solve_day_choices,
)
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


@runtime_checkable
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


def prepare_choices(
    draft: TripDraft,
    windows: tuple[ActivityWindow, ...],
    provider: RoutingProvider,
    *,
    deadline: float,
    lodging_options: tuple[LodgingEvidence, ...] = (),
) -> tuple[
    tuple[tuple[DayInput, ...], ...],
    dict[str, UUID],
    frozenset[str],
    dict[tuple[date, str], PlannedLodging],
]:
    readiness = validate_draft(draft)
    if readiness.status != "ready_for_route_lookup":
        raise InputUnavailable("Trip draft is incomplete")
    if draft.transport not in {"car", "public_transport"}:
        raise InputUnavailable("Transport is not specified")
    if draft.transport == "public_transport" and isinstance(provider, StaticMatrixProvider):
        raise InputUnavailable("Public transport requires a scheduled routing provider")
    try:
        lodging = checked_lodging_evidence(draft, lodging_options)
    except ValueError as exc:
        raise InputUnavailable(str(exc)) from exc
    assert draft.start_location is not None and draft.end_location is not None

    points: list[Coordinate] = []
    site_by_point: dict[Coordinate, str] = {}

    def site(location: Location) -> str:
        point = coordinate(location)
        if point not in site_by_point:
            site_by_point[point] = str(len(points))
            points.append(point)
        return site_by_point[point]

    origins: tuple[str, ...] = (site(draft.start_location),)
    final = site(draft.end_location)
    boundaries: list[tuple[int, int, tuple[str, ...], tuple[str, ...]]] = []
    stays: dict[tuple[date, str], PlannedLodging] = {}
    for day in draft.days:
        assert day.activity_start is not None and day.activity_end is not None
        start, end = minutes(day.activity_start), minutes(day.activity_end)
        end = start + (end - start) // 15 * 15
        if end <= start:
            raise InputUnavailable("Activity window is shorter than one 15-minute cell")
        destinations: tuple[str, ...]
        if day.overnight is None:
            destinations = (final,)
        else:
            destinations = tuple(site(stay.location) for stay in lodging[day.date])
            for destination, stay in zip(destinations, lodging[day.date], strict=True):
                stays[day.date, destination] = stay
        boundaries.append((start, end, origins, destinations))
        origins = destinations

    sites = {c.id: site(c.location) for c in draft.candidates}
    catalog_ids = [c.location.catalog_id for c in draft.candidates if c.location.catalog_id]
    if len(set(sites.values())) != len(sites) or len(set(catalog_ids)) != len(catalog_ids):
        raise InputUnavailable("Duplicate or ambiguous candidate locations")
    if len(points) > 100:
        raise InputUnavailable("Route location limit exceeded")
    if len(windows) > 300:
        raise InputUnavailable("Too many activity windows")
    dwell = {c.id: c.dwell_minutes for c in readiness.effective_candidates}
    required = frozenset(sites[c.id] for c in draft.candidates if c.priority == "must")
    mapping: dict[str, UUID] = {}
    activities: dict[date, list[Activity]] = {day.date: [] for day in draft.days}
    seen: set[tuple[date, UUID, Kind, int, int]] = set()
    for w in windows:
        key = (w.day, w.candidate_id, w.kind, w.opens, w.closes)
        if (
            w.day not in activities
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
        aid = str(len(mapping))
        mapping[aid] = w.candidate_id
        activities[w.day].append(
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
    if any(not {"lunch", "dinner"} <= {a.kind for a in items} for items in activities.values()):
        raise InputUnavailable("The initial formulation requires lunch and dinner candidates daily")
    if monotonic() >= deadline:
        raise TimeoutError
    if len(points) == 1:
        raise InputUnavailable("At least two distinct route locations required")
    travel: dict[tuple[str, str], float | None] = {}
    lookup: ScheduledTravelLookup | None = None
    if draft.transport == "car":
        if not isinstance(provider, StaticMatrixProvider):
            raise InputUnavailable("Driving requires a static matrix provider")
        matrix = provider.matrix(points)
        if len(matrix) != len(points) or any(len(row) != len(points) for row in matrix):
            raise RoutingUnavailable("Invalid matrix shape")
        travel = {
            (str(i), str(j)): cost.duration_seconds / 60 if cost is not None else None
            for i, row in enumerate(matrix)
            for j, cost in enumerate(row)
            if i != j
        }
    else:
        lookup = ScheduledTravelLookup(
            provider, {str(i): point for i, point in enumerate(points)}, deadline=deadline
        )
    return (
        tuple(
            tuple(
                DayInput(
                    start,
                    end,
                    origin,
                    destination,
                    tuple(activities[day.date]),
                    travel,
                    max_travel_minutes=day.max_travel_minutes,
                    travel_at=lookup.for_day(day.date) if lookup is not None else None,
                )
                for origin in origins
                for destination in destinations
            )
            for day, (start, end, origins, destinations) in zip(draft.days, boundaries, strict=True)
        ),
        mapping,
        required,
        stays,
    )


def prepare_trip(
    draft: TripDraft,
    windows: tuple[ActivityWindow, ...],
    provider: RoutingProvider,
    *,
    deadline: float,
) -> tuple[tuple[DayInput, ...], dict[str, UUID], frozenset[str]]:
    """Compatibility entry point for fixed overnight locations."""
    days, mapping, required, _ = prepare_choices(draft, windows, provider, deadline=deadline)
    return tuple(day[0] for day in days), mapping, required


def prepare(
    draft: TripDraft,
    windows: tuple[ActivityWindow, ...],
    provider: RoutingProvider,
    *,
    deadline: float,
) -> tuple[DayInput, dict[str, UUID]]:
    """Compatibility entry point for the original one-day callers."""
    if len(draft.days) != 1:
        raise InputUnavailable("Only one day can be returned by prepare")
    days, mapping, required = prepare_trip(draft, windows, provider, deadline=deadline)
    return replace(days[0], required_sites=required), mapping


class DraftTimeCellSolver:
    """Worker adapter. Trusted evidence is bound to one immutable draft snapshot."""

    def __init__(
        self,
        draft: TripDraft,
        windows: tuple[ActivityWindow, ...],
        provider: RoutingProvider,
        *,
        lodging_options: tuple[LodgingEvidence, ...] = (),
    ) -> None:
        self._draft = draft.model_copy(deep=True)
        self._windows = windows
        self._provider = provider
        self._lodging_options = tuple(option.model_copy(deep=True) for option in lodging_options)

    def solve(self, draft: TripDraft, *, max_plans: int, deadline: float) -> SolveResult:
        if draft != self._draft:
            return SolveResult(status="failed", detail="Activity evidence does not match draft")
        if not 1 <= max_plans <= 3:
            return SolveResult(status="failed", detail="Invalid plan count")
        try:
            days, mapping, required, stays = prepare_choices(
                draft,
                self._windows,
                self._provider,
                deadline=deadline,
                lodging_options=self._lodging_options,
            )
        except InputUnavailable as exc:
            return SolveResult(status="failed", detail=str(exc))
        except RoutingUnavailable:
            return SolveResult(status="failed", detail="Route data unavailable")
        except TimeoutError:
            return SolveResult(status="no_solution_found", detail="Preparation deadline exceeded")
        remaining = deadline - monotonic()
        if remaining <= 0:
            return SolveResult(status="no_solution_found", detail="Preparation deadline exceeded")
        plans: list[Plan] = []
        signatures: list[RouteSignature] = []
        for _ in range(max_plans):
            remaining = deadline - monotonic()
            if remaining <= 0:
                return self._partial(plans, "no_solution_found", "Calculation deadline exceeded")
            solved = solve_day_choices(
                days,
                required_sites=required,
                time_limit=remaining,
                excluded_routes=tuple(signatures),
            )
            if solved.status != "feasible":
                if plans and solved.status == "infeasible":
                    return SolveResult(
                        status="feasible", plans=plans, alternative_search="exhausted"
                    )
                return self._partial(plans, solved.status, solved.detail)
            if monotonic() >= deadline:
                return self._partial(plans, "no_solution_found", "Calculation deadline exceeded")
            plan = self._decode_plan(draft, solved, mapping, stays)
            validate_result(draft, SolveResult(status="feasible", plans=[plan]))
            validate_lodging_selection(draft, plan, self._lodging_options)
            try:
                verification = verify_plan_timing(
                    draft, plan, self._provider, calculation_deadline=deadline
                )
            except TimeoutError:
                return self._partial(plans, "no_solution_found", "Verification deadline exceeded")
            if monotonic() >= deadline:
                return self._partial(plans, "no_solution_found", "Verification deadline exceeded")
            if verification.status == "unverified":
                return self._partial(plans, "failed", "Route verification unavailable")
            if verification.status == "violated":
                return self._partial(plans, "no_solution_found", "Route recheck rejected incumbent")
            plan.travel_legs = [
                PlannedTravelLeg(
                    day=leg.day,
                    origin=leg.origin,
                    destination=leg.destination,
                    depart_at=leg.depart_at,
                    arrive_at=leg.arrive_at,
                    duration_seconds=leg.duration_seconds,
                    distance_meters=leg.distance_meters,
                    transit_details=leg.transit_details,
                    geometry=leg.geometry,
                )
                for leg in verification.legs
            ]
            validate_result(draft, SolveResult(status="feasible", plans=[*plans, plan]))
            plans.append(plan)
            signatures.append(route_signature(solved))
        return SolveResult(
            status="feasible",
            plans=plans,
            alternative_search="complete" if max_plans > 1 else None,
        )

    @staticmethod
    def _partial(plans: list[Plan], status: SolveStatus, detail: str | None) -> SolveResult:
        if plans:
            return SolveResult(
                status="feasible", plans=plans, detail=detail, alternative_search="incomplete"
            )
        return SolveResult(status=status, detail=detail)

    @staticmethod
    def _decode_plan(
        draft: TripDraft,
        solved: TripResult,
        mapping: dict[str, UUID],
        stays: dict[tuple[date, str], PlannedLodging],
    ) -> Plan:
        visits = [
            PlannedVisit(
                candidate_id=mapping[v.activity_id],
                day=day.date,
                arrival=local_clock(v.start),
                departure=local_clock(v.end),
            )
            for day, result in zip(draft.days, solved.days, strict=True)
            for v in result.visits
        ]
        included = {v.candidate_id for v in visits}
        return Plan(
            visits=visits,
            lodging=[
                stays[day.date, destination]
                for day, (_, destination) in zip(draft.days, solved.endpoints, strict=True)
                if day.overnight is not None
            ],
            excluded=[
                ExcludedCandidate(candidate_id=c.id)
                for c in draft.candidates
                if c.id not in included
            ],
        )
