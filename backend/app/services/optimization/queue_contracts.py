"""Shared durable optimization queue boundary. Implementations own transactions and leases."""

from dataclasses import dataclass
from datetime import date
from typing import Protocol, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.domain.planning import DomainModel, TripDraft
from app.services.optimization.contracts import Plan, SolveResult, validate_result
from app.services.optimization.draft_time_cell import ActivityWindow, minutes
from app.services.optimization.jobs import JobState
from app.services.optimization.stay_meal import (
    MAX_LODGING_OPTIONS,
    LodgingEvidence,
    checked_lodging_evidence,
    validate_lodging_selection,
)
from app.services.optimization.time_cell import FOOD, Kind
from app.services.planning import validate_draft

JOB_RETENTION_SECONDS = 7 * 24 * 60 * 60
RATE_WINDOW_SECONDS = 3600
LEASE_SECONDS = 120


class ActivityEvidence(DomainModel):
    candidate_id: UUID
    day: date
    kind: Kind
    opens: int = Field(ge=0, lt=1440)
    closes: int = Field(gt=0, le=1440)
    score: float = Field(ge=0, le=100, allow_inf_nan=False)
    source: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.opens >= self.closes:
            raise ValueError("Opening window is empty")
        if self.kind in {"lunch", "dinner"} and self.score != 0:
            raise ValueError("Meal score must be zero")
        return self

    def window(self) -> ActivityWindow:
        return ActivityWindow(
            self.candidate_id, self.day, self.kind, self.opens, self.closes, self.score, self.source
        )


class JobRequest(DomainModel):
    revision: int = Field(ge=1)
    requested_plans: int = Field(default=1, ge=1, le=3)
    windows: list[ActivityEvidence] = Field(min_length=1, max_length=300)
    lodging_options: list[LodgingEvidence] = Field(
        default_factory=list, max_length=MAX_LODGING_OPTIONS
    )


class JobView(DomainModel):
    id: UUID
    trip_id: UUID
    revision: int
    state: JobState
    requested_plans: int = Field(default=1, ge=1, le=3)
    result: SolveResult | None = None


@dataclass(frozen=True)
class Claim:
    id: UUID
    lease: UUID
    draft: TripDraft
    request: JobRequest


def checked_request(draft: TripDraft, request: JobRequest) -> JobRequest:
    if validate_draft(draft).status != "ready_for_route_lookup":
        raise ValueError("Trip conditions are incomplete")
    if draft.transport not in {"car", "public_transport"}:
        raise ValueError("Transport is not specified")
    checked_lodging_evidence(draft, tuple(request.lodging_options))
    ids = {c.id for c in draft.candidates}
    if {w.candidate_id for w in request.windows} != ids:
        raise ValueError("Every candidate needs explicit activity evidence")
    dates = {day.date for day in draft.days}
    if any(w.day not in dates for w in request.windows):
        raise ValueError("Activity evidence does not match travel date")
    if any(
        not {"lunch", "dinner"} <= {w.kind for w in request.windows if w.day == day}
        for day in dates
    ):
        raise ValueError("Lunch and dinner candidates are required daily")
    keys = {(w.day, w.candidate_id, w.kind, w.opens, w.closes) for w in request.windows}
    if len(keys) != len(request.windows):
        raise ValueError("Duplicate activity windows")
    ordered = sorted(
        request.windows,
        key=lambda w: (str(w.candidate_id), w.kind, w.opens, w.closes, w.day),
    )
    lodging = sorted(
        request.lodging_options, key=lambda item: (item.day, item.location.model_dump_json())
    )
    return request.model_copy(update={"windows": ordered, "lodging_options": lodging}, deep=True)


def validate_activity_evidence(draft: TripDraft, request: JobRequest, plan: Plan) -> None:
    """Check that the saved windows admit a valid assignment of activity roles.

    A visit can match more than one role. Keep every reachable meal-count state,
    rather than greedily assigning the first matching evidence.
    """
    for day in draft.days:
        states: set[tuple[int, int, bool]] = {(0, 0, False)}
        for visit in (item for item in plan.visits if item.day == day.date):
            start, end = minutes(visit.arrival), minutes(visit.departure)
            roles = {
                evidence.kind
                for evidence in request.windows
                if evidence.candidate_id == visit.candidate_id
                and evidence.day == day.date
                and evidence.opens <= start < end <= evidence.closes
            }
            if not roles:
                raise ValueError("Visit outside saved activity evidence")
            next_states: set[tuple[int, int, bool]] = set()
            for lunch, dinner, previous_food in states:
                for role in roles:
                    food = role in FOOD
                    counts = (lunch + (role == "lunch"), dinner + (role == "dinner"))
                    if counts[0] <= 1 and counts[1] <= 1 and not (previous_food and food):
                        next_states.add((*counts, food))
            states = next_states
            if not states:
                raise ValueError("Saved activity roles violate meal constraints")
        if not any(lunch == dinner == 1 for lunch, dinner, _ in states):
            raise ValueError("Saved activity roles require exactly one lunch and dinner per day")


def validate_job_result(draft: TripDraft, request: JobRequest, result: SolveResult) -> None:
    """Validate against persisted job input, never the worker's mutable copy."""
    if len(result.plans) > request.requested_plans:
        raise ValueError("Too many plans")
    if result.status == "feasible" and request.requested_plans > 1:
        if len(result.plans) == request.requested_plans:
            if result.alternative_search != "complete":
                raise ValueError("Missing complete alternative search status")
        elif result.alternative_search not in {"exhausted", "incomplete"}:
            raise ValueError("Missing partial alternative search status")
    validate_result(draft, result)
    for plan in result.plans:
        validate_lodging_selection(draft, plan, tuple(request.lodging_options))
        if plan.travel_legs is None:
            raise ValueError("Missing travel leg evidence")
        validate_activity_evidence(draft, request, plan)


class WorkerQueue(Protocol):
    def claim_next(self) -> Claim | None: ...
    def finish(self, claim: Claim, result: SolveResult) -> None: ...


class JobQueue(WorkerQueue, Protocol):
    def submit(
        self,
        owner: UUID,
        trip: UUID,
        draft: TripDraft,
        request: JobRequest,
        *,
        authorized_max_plans: int = 1,
    ) -> JobView: ...
    def for_revision(self, owner: UUID, trip: UUID, revision: int) -> JobView | None: ...
    def get(self, owner: UUID, trip: UUID, job: UUID) -> JobView: ...
    def cancel(self, owner: UUID, trip: UUID, job: UUID) -> JobView: ...
    def purge_trip(self, owner: UUID, trip: UUID) -> None: ...
