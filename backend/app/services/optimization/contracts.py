"""Solver result boundary, including optional route-provider travel evidence."""

from datetime import date, datetime, time, timedelta, timezone
from math import isclose, isfinite
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.domain.planning import MAX_CANDIDATES, MAX_TRIP_DAYS, DomainModel, Location, TripDraft
from app.services.planning import validate_draft
from app.services.routing.contracts import RouteGeometry, TransitDetails

SolveStatus = Literal["feasible", "infeasible", "no_solution_found", "failed"]


class PlannedVisit(DomainModel):
    candidate_id: UUID
    day: date
    arrival: time
    departure: time


class ExcludedCandidate(DomainModel):
    candidate_id: UUID
    reason: str | None = Field(default=None, max_length=500)


class PlannedLodging(DomainModel):
    day: date
    location: Location
    mode: Literal["booked", "suggested"]
    source: str | None = Field(default=None, max_length=500)


class PlannedTravelLeg(DomainModel):
    day: date
    origin: str = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=1, max_length=200)
    depart_at: datetime
    arrive_at: datetime
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    distance_meters: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    transit_details: TransitDetails | None = None
    geometry: RouteGeometry | None = None


class Plan(DomainModel):
    visits: list[PlannedVisit]
    excluded: list[ExcludedCandidate]
    lodging: list[PlannedLodging] = Field(default_factory=list)
    travel_legs: list[PlannedTravelLeg] | None = Field(
        default=None, max_length=MAX_CANDIDATES + MAX_TRIP_DAYS
    )


class SolveResult(DomainModel):
    status: SolveStatus
    plans: list[Plan] = Field(default_factory=list, max_length=3)
    alternative_search: Literal["complete", "exhausted", "incomplete"] | None = None
    detail: str | None = Field(default=None, max_length=1000)


def validate_result(draft: TripDraft, result: SolveResult) -> None:
    """Check structural invariants only, never certify actual route feasibility."""
    if result.status != "feasible":
        if result.alternative_search is not None:
            raise ValueError("alternative search status requires feasible plans")
        if result.plans:
            raise ValueError("non-feasible status must not contain plans")
        return
    if not result.plans:
        raise ValueError("feasible result must contain a plan")
    readiness = validate_draft(draft)
    if readiness.status != "ready_for_route_lookup":
        raise ValueError("trip draft is incomplete")
    candidates = {candidate.id: candidate for candidate in draft.candidates}
    required = {candidate.id for candidate in draft.candidates if candidate.priority == "must"}
    days = {day.date: day for day in draft.days}
    signatures: set[
        tuple[tuple[tuple[date, UUID], ...], tuple[tuple[date, float | None, float | None], ...]]
    ] = set()

    for plan in result.plans:
        nights: set[date] = set()
        for stay in plan.lodging:
            night = days.get(stay.day)
            if night is None or night.overnight is None or stay.day in nights:
                raise ValueError("Unexpected or duplicate lodging date")
            nights.add(stay.day)
            if stay.location.latitude is None or stay.location.longitude is None:
                raise ValueError("Lodging coordinates are unresolved")
            if night.overnight.mode == "booked":
                if stay.mode != "booked" or stay.location != night.overnight.location:
                    raise ValueError("Booked lodging changed")
            elif stay.mode != "suggested" or not stay.source:
                raise ValueError("Suggested lodging requires source evidence")
        included = {visit.candidate_id for visit in plan.visits}
        excluded = {item.candidate_id for item in plan.excluded}
        if len(included) != len(plan.visits) or len(excluded) != len(plan.excluded):
            raise ValueError("duplicate candidate ID in a plan")
        if included & excluded or included | excluded != set(candidates):
            raise ValueError("included and excluded candidates must partition the input")
        if not required <= included:
            raise ValueError("mandatory candidate missing")
        last_departure: dict[date, time] = {}
        signature: list[tuple[date, UUID]] = []
        for visit in plan.visits:
            day = days.get(visit.day)
            if day is None or day.activity_start is None or day.activity_end is None:
                raise ValueError("visit outside trip dates")
            if visit.arrival.tzinfo is not None or visit.departure.tzinfo is not None:
                raise ValueError("visit times must be local Japan time")
            if not day.activity_start <= visit.arrival < visit.departure <= day.activity_end:
                raise ValueError("visit outside activity window")
            previous = last_departure.get(visit.day)
            if previous is not None and visit.arrival < previous:
                raise ValueError("overlapping or out-of-order visits")
            last_departure[visit.day] = visit.departure
            signature.append((visit.day, visit.candidate_id))
        if plan.travel_legs is not None:
            validate_travel_legs(draft, plan)
        # Same physical visits in the same order are not another plan merely by shifting time.
        # Fixed lodging cannot vary; distinguish suggested lodging by its actual coordinates.
        overnight = tuple(
            sorted(
                (stay.day, stay.location.latitude, stay.location.longitude)
                for stay in plan.lodging
                if stay.mode == "suggested"
            )
        )
        ordered = (tuple(sorted(signature, key=lambda item: item[0])), overnight)
        if ordered in signatures:
            raise ValueError("duplicate plan")
        signatures.add(ordered)


def validate_travel_legs(draft: TripDraft, plan: Plan) -> None:
    """Check the shape and timing of recorded legs, not the provider's real-world accuracy."""
    legs = plan.travel_legs
    if legs is None:
        return
    if len(legs) != len(plan.visits) + len(draft.days):
        raise ValueError("Incomplete travel leg evidence")
    jst = timezone(timedelta(hours=9))
    offset = timedelta(hours=9)
    selected = {stay.day: stay.location for stay in plan.lodging}
    candidates = {candidate.id: candidate.location for candidate in draft.candidates}
    dwell = {item.id: item.dwell_minutes for item in validate_draft(draft).effective_candidates}
    origin = draft.start_location
    index = 0
    for day in draft.days:
        if day.activity_start is None or day.activity_end is None:
            raise ValueError("Missing daily activity time")
        if day.overnight is None:
            destination = draft.end_location
        elif day.overnight.mode == "booked":
            destination = day.overnight.location
        else:
            destination = selected.get(day.date)
        if origin is None or destination is None:
            raise ValueError("Unresolved travel leg endpoints")
        current = origin
        departure = datetime.combine(day.date, day.activity_start, tzinfo=jst)
        total = 0.0
        visits = [visit for visit in plan.visits if visit.day == day.date]
        for visit in [*visits, None]:
            target = candidates[visit.candidate_id] if visit is not None else destination
            latest = datetime.combine(
                day.date, visit.arrival if visit is not None else day.activity_end, tzinfo=jst
            )
            leg = legs[index]
            index += 1
            if (
                leg.day != day.date
                or leg.origin != current.name
                or leg.destination != target.name
                or leg.depart_at.utcoffset() != offset
                or leg.arrive_at.utcoffset() != offset
                or leg.depart_at != departure
                or leg.arrive_at < departure
                or leg.arrive_at > latest
                or not isfinite(leg.duration_seconds)
                or leg.duration_seconds < 0
                or not isclose(
                    (leg.arrive_at - leg.depart_at).total_seconds(),
                    leg.duration_seconds,
                    rel_tol=0,
                    abs_tol=0.000001,
                )
                or (
                    leg.distance_meters is not None
                    and (not isfinite(leg.distance_meters) or leg.distance_meters < 0)
                )
            ):
                raise ValueError("Travel leg does not match the itinerary")
            if leg.transit_details is not None:
                if draft.transport != "public_transport":
                    raise ValueError("Transit details require public transport")
                leg.transit_details.validate_window(leg.depart_at, leg.arrive_at)
            if leg.geometry is not None:
                if draft.transport == "car" and any(
                    path.mode != "CAR" for path in leg.geometry.paths
                ):
                    raise ValueError("Route geometry mode does not match driving itinerary")
                if draft.transport == "public_transport" and leg.transit_details is not None:
                    if tuple(path.mode for path in leg.geometry.paths) != tuple(
                        segment.mode for segment in leg.transit_details.segments
                    ):
                        raise ValueError("Route geometry modes do not match transit segments")
            total += leg.duration_seconds
            if visit is not None:
                arrival = datetime.combine(day.date, visit.arrival, tzinfo=jst)
                departure = datetime.combine(day.date, visit.departure, tzinfo=jst)
                if (departure - arrival).total_seconds() < dwell[visit.candidate_id] * 60:
                    raise ValueError("Insufficient dwell time in travel evidence")
                current = target
        if day.max_travel_minutes is not None and total > day.max_travel_minutes * 60:
            raise ValueError("Daily travel limit exceeded")
        origin = destination
