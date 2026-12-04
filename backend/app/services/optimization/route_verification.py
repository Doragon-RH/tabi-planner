"""Verify a solver's scheduled visits against route-provider evidence.

This is not the solver. It rejects unsupported schedules and preserves uncertainty.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from time import monotonic
from typing import Literal

from app.domain.planning import Location, TripDraft
from app.services.optimization.contracts import Plan, SolveResult, validate_result
from app.services.planning import validate_draft
from app.services.routing.contracts import (
    Coordinate,
    RouteGeometry,
    RouteGeometryProvider,
    RoutingProvider,
    RoutingUnavailable,
    TransitDetails,
)

JST = timezone(timedelta(hours=9))
CheckStatus = Literal["timing_verified", "violated", "unverified"]


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    day: date
    code: str
    detail: str


@dataclass(frozen=True, slots=True)
class VerifiedLeg:
    day: date
    origin: str
    destination: str
    depart_at: datetime
    arrive_at: datetime
    duration_seconds: float
    distance_meters: float | None
    transit_details: TransitDetails | None = None
    geometry: RouteGeometry | None = None


@dataclass(frozen=True, slots=True)
class PlanVerification:
    status: CheckStatus
    issues: tuple[VerificationIssue, ...]
    legs: tuple[VerifiedLeg, ...]


def at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, tzinfo=JST)


def coordinate(location: Location) -> Coordinate:
    if location.latitude is None or location.longitude is None:
        raise ValueError("location coordinates are unresolved")
    return Coordinate(location.latitude, location.longitude)


def verify_plan_timing(
    draft: TripDraft,
    plan: Plan,
    provider: RoutingProvider,
    *,
    selected_lodging: dict[date, Location] | None = None,
    calculation_deadline: float | None = None,
) -> PlanVerification:
    """Verify travel and minimum dwell time, not opening hours or overall feasibility.

    Fixed hotels are never replaced. Unbooked hotels require explicit selections
    from the solver. The caller must separately verify facility opening windows,
    access, parking, lodging and meal availability.
    """
    validate_result(draft, SolveResult(status="feasible", plans=[plan]))
    assert draft.start_location is not None and draft.end_location is not None
    lodging = {stay.day: stay.location for stay in plan.lodging}
    for date_key, location in (selected_lodging or {}).items():
        if date_key in lodging and lodging[date_key] != location:
            raise ValueError("Conflicting selected lodging")
        lodging[date_key] = location
    candidates = {item.id: item for item in draft.candidates}
    dwell = {item.id: item.dwell_minutes for item in validate_draft(draft).effective_candidates}
    issues: list[VerificationIssue] = []
    legs: list[VerifiedLeg] = []
    violation = False

    def issue(day: date, code: str, detail: str, *, hard: bool = False) -> None:
        nonlocal violation
        issues.append(VerificationIssue(day, code, detail))
        violation = violation or hard

    def check_budget() -> None:
        if calculation_deadline is not None and monotonic() >= calculation_deadline:
            raise TimeoutError("Route verification deadline exceeded")

    def check_leg(
        day: date,
        current: Location | None,
        target: Location | None,
        departed: datetime,
        deadline: datetime,
    ) -> float:
        if current is None or target is None:
            return 0.0
        check_budget()
        try:
            if isinstance(provider, RouteGeometryProvider):
                cost = provider.route_with_geometry(
                    coordinate(current), coordinate(target), departed
                )
            else:
                cost = provider.route(coordinate(current), coordinate(target), departed)
        except (RoutingUnavailable, ValueError):
            issue(day, "route_unverified", f"{current.name} to {target.name}")
            return 0.0
        check_budget()
        if cost is None:
            issue(day, "no_route", f"{current.name} to {target.name}", hard=True)
            return 0.0
        try:
            arrival = departed + timedelta(seconds=cost.duration_seconds)
        except OverflowError:
            issue(day, "route_unverified", "Invalid route duration")
            return 0.0
        legs.append(
            VerifiedLeg(
                day,
                current.name,
                target.name,
                departed,
                arrival,
                cost.duration_seconds,
                cost.distance_meters,
                cost.transit_details,
                cost.geometry,
            )
        )
        if arrival > deadline:
            issue(day, "insufficient_travel_time", target.name, hard=True)
        return cost.duration_seconds

    origin: Location | None = draft.start_location
    for day in draft.days:
        assert day.activity_start is not None and day.activity_end is not None
        if day.overnight is None:
            destination: Location | None = draft.end_location
        elif day.overnight.mode == "booked":
            destination = day.overnight.location
            proposed = lodging.get(day.date)
            if proposed is not None and proposed != destination:
                issue(day.date, "fixed_lodging_changed", "Booked lodging changed", hard=True)
        else:
            destination = lodging.get(day.date)
        if origin is None or destination is None:
            issue(day.date, "lodging_unresolved", "A daily start or lodging location is unresolved")
        current = origin
        departed = at(day.date, day.activity_start)
        travel_seconds = 0.0

        visits = [visit for visit in plan.visits if visit.day == day.date]
        for visit in visits:
            target = candidates[visit.candidate_id].location
            arrival = at(day.date, visit.arrival)
            departure = at(day.date, visit.departure)
            travel_seconds += check_leg(day.date, current, target, departed, arrival)
            if (departure - arrival).total_seconds() < dwell[visit.candidate_id] * 60:
                issue(day.date, "insufficient_dwell_time", target.name, hard=True)
            current = target
            departed = departure
        travel_seconds += check_leg(
            day.date, current, destination, departed, at(day.date, day.activity_end)
        )
        if day.max_travel_minutes is not None and travel_seconds > day.max_travel_minutes * 60:
            issue(day.date, "daily_travel_limit_exceeded", "Daily travel limit exceeded", hard=True)
        origin = destination

    status: CheckStatus = "violated" if violation else "unverified" if issues else "timing_verified"
    return PlanVerification(status, tuple(issues), tuple(legs))
