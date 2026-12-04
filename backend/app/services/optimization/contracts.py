"""Provisional solver result boundary; no objective function or solver is selected."""

from datetime import date, time
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.domain.planning import DomainModel, Location, TripDraft
from app.services.planning import validate_draft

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


class Plan(DomainModel):
    visits: list[PlannedVisit]
    excluded: list[ExcludedCandidate]
    lodging: list[PlannedLodging] = Field(default_factory=list)


class SolveResult(DomainModel):
    status: SolveStatus
    plans: list[Plan] = Field(default_factory=list)
    detail: str | None = Field(default=None, max_length=1000)


def validate_result(draft: TripDraft, result: SolveResult) -> None:
    """Check structural invariants only, never certify actual route feasibility."""
    if result.status != "feasible":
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
    signatures: set[tuple[tuple[date, UUID, time, time], ...]] = set()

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
        signature: list[tuple[date, UUID, time, time]] = []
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
            signature.append((visit.day, visit.candidate_id, visit.arrival, visit.departure))
        ordered = tuple(sorted(signature))
        if ordered in signatures:
            raise ValueError("duplicate plan")
        signatures.add(ordered)
