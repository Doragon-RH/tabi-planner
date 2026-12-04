from datetime import date, time
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Priority = Literal["must", "want", "interested"]
Transport = Literal["car", "public_transport"]
Category = Literal["sightseeing", "museum", "park", "restaurant", "shopping", "other"]
PlaceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
DEFAULT_DWELL_MINUTES: dict[Category, int] = {
    "sightseeing": 60,
    "museum": 90,
    "park": 60,
    "restaurant": 60,
    "shopping": 45,
    "other": 60,
}
# Initial UI guardrails, not limits of the future optimizer.
MAX_TRIP_DAYS = 14
MAX_CANDIDATES = 100


class DomainModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Location(DomainModel):
    name: PlaceName
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    catalog_id: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def coordinate_pair(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class VisitCandidate(DomainModel):
    id: UUID
    location: Location
    category: Category = "other"
    priority: Priority = "interested"
    dwell_minutes: int | None = Field(default=None, ge=5, le=720)
    added_via: Literal["manual", "search", "ai", "meal_suggestion"] = "manual"


class Lodging(DomainModel):
    mode: Literal["undecided", "booked"] = "undecided"
    location: Location | None = None

    @model_validator(mode="after")
    def undecided_has_no_fixed_location(self) -> Self:
        if self.mode == "undecided" and self.location is not None:
            raise ValueError("undecided lodging cannot have a fixed location")
        return self


class TravelDay(DomainModel):
    date: date
    activity_start: time | None = None
    activity_end: time | None = None
    max_travel_minutes: int | None = Field(default=None, ge=0, le=1440)
    overnight: Lodging | None = None

    @field_validator("activity_start", "activity_end")
    @classmethod
    def local_time(cls, value: time | None) -> time | None:
        if value is not None and value.tzinfo is not None:
            raise ValueError("activity times must be local Japan time without an offset")
        return value


class TripDraft(DomainModel):
    title: str = Field(default="", max_length=120)
    region: str = Field(default="", max_length=200)
    interests: str = Field(default="", max_length=2000)
    date_start: date | None = None
    date_end: date | None = None
    transport: Transport | None = None
    start_location: Location | None = None
    end_location: Location | None = None
    meal_suggestions: bool = False
    days: list[TravelDay] = Field(default_factory=list, max_length=MAX_TRIP_DAYS)
    candidates: list[VisitCandidate] = Field(default_factory=list, max_length=MAX_CANDIDATES)

    @model_validator(mode="after")
    def unique_ids(self) -> Self:
        if len({candidate.id for candidate in self.candidates}) != len(self.candidates):
            raise ValueError("candidate IDs must be unique")
        if len({day.date for day in self.days}) != len(self.days):
            raise ValueError("travel day dates must be unique")
        return self


class ReadinessIssue(DomainModel):
    code: str
    path: str
    message: str


class EffectiveCandidate(DomainModel):
    id: UUID
    dwell_minutes: int
    dwell_source: Literal["user", "category_default"]


class PriorityCounts(DomainModel):
    must: int
    want: int
    interested: int


class DraftValidation(DomainModel):
    status: Literal["needs_input", "ready_for_route_lookup"]
    issues: list[ReadinessIssue]
    priority_counts: PriorityCounts
    effective_candidates: list[EffectiveCandidate]
