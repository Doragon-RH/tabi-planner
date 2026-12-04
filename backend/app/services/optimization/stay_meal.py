"""Explicit lodging and meal choices for the future solver input."""

from datetime import date, time
from typing import Literal, Self

from pydantic import Field, model_validator

from app.domain.planning import DomainModel, Location, TripDraft
from app.services.optimization.contracts import Plan, PlannedLodging


class MealWindow(DomainModel):
    day: date
    kind: Literal["lunch", "dinner"]
    start: time
    end: time
    duration_minutes: int = Field(ge=5, le=180)

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.start.tzinfo is not None or self.end.tzinfo is not None:
            raise ValueError("meal window must use local Japan time")
        start_seconds = self.start.hour * 3600 + self.start.minute * 60 + self.start.second
        end_seconds = self.end.hour * 3600 + self.end.minute * 60 + self.end.second
        if end_seconds - start_seconds < self.duration_minutes * 60:
            raise ValueError("meal window is shorter than the meal duration")
        return self


class LodgingChoice(DomainModel):
    day: date
    mode: Literal["fixed", "search"]
    locations: list[Location] = Field(default_factory=list)


class MealChoice(DomainModel):
    window: MealWindow
    locations: list[Location] = Field(default_factory=list)
    optional: bool = True


class StayMealInput(DomainModel):
    lodging: list[LodgingChoice]
    meals: list[MealChoice]


def checked_options(locations: list[Location]) -> list[Location]:
    result: list[Location] = []
    seen: set[tuple[float, float, str]] = set()
    for location in locations:
        if location.latitude is None or location.longitude is None:
            raise ValueError("search options require resolved coordinates")
        key = (location.latitude, location.longitude, location.catalog_id or location.name)
        if key in seen:
            continue
        seen.add(key)
        result.append(location.model_copy(deep=True))
    return result


def prepare_stay_meal_input(
    draft: TripDraft,
    lodging_options: dict[date, list[Location]],
    meal_windows: list[MealWindow],
    meal_options: dict[tuple[date, str], list[Location]],
) -> StayMealInput:
    """Do not choose a hotel or assert feasibility before the solver runs."""
    days = {day.date: day for day in draft.days}
    lodging: list[LodgingChoice] = []
    for day in draft.days:
        if day.overnight is None:
            continue
        if day.overnight.mode == "booked":
            if day.overnight.location is None:
                raise ValueError("booked lodging location is missing")
            fixed = checked_options([day.overnight.location])
            lodging.append(LodgingChoice(day=day.date, mode="fixed", locations=fixed))
        else:
            options = checked_options(lodging_options.get(day.date, []))
            lodging.append(LodgingChoice(day=day.date, mode="search", locations=options))

    meals: list[MealChoice] = []
    seen_windows: set[tuple[date, str]] = set()
    if draft.meal_suggestions:
        for window in meal_windows:
            key = (window.day, window.kind)
            if key in seen_windows:
                raise ValueError("duplicate meal window")
            seen_windows.add(key)
            meal_day = days.get(window.day)
            if (
                meal_day is None
                or meal_day.activity_start is None
                or meal_day.activity_end is None
                or not meal_day.activity_start <= window.start < window.end <= meal_day.activity_end
            ):
                raise ValueError("meal window outside daily activity time")
            meals.append(
                MealChoice(
                    window=window.model_copy(deep=True),
                    locations=checked_options(meal_options.get(key, [])),
                )
            )
    # User-selected restaurants stay in draft.candidates with their original priorities.
    return StayMealInput(lodging=lodging, meals=meals)


# Conservative development bounds; not commercial limits.
MAX_LODGING_PER_NIGHT = 4
MAX_LODGING_OPTIONS = 40


class LodgingEvidence(DomainModel):
    day: date
    location: Location
    source: str = Field(min_length=1, max_length=500)


def checked_lodging_evidence(
    draft: TripDraft, options: tuple[LodgingEvidence, ...]
) -> dict[date, tuple[PlannedLodging, ...]]:
    """Reject extraneous, ambiguous or missing lodging evidence before routing."""
    if len(options) > MAX_LODGING_OPTIONS:
        raise ValueError("Too many lodging options")
    choices: dict[date, tuple[PlannedLodging, ...]] = {}
    nights = {day.date: day.overnight for day in draft.days if day.overnight is not None}
    for option in options:
        night = nights.get(option.day)
        if night is None or night.mode != "undecided":
            raise ValueError("Unexpected lodging option for this date")
    for day, night in nights.items():
        assert night is not None
        if night.mode == "booked":
            if night.location is None:
                raise ValueError("Booked lodging location missing")
            checked_options([night.location])
            choices[day] = (PlannedLodging(day=day, location=night.location, mode="booked"),)
            continue
        candidates = [option for option in options if option.day == day]
        if not 1 <= len(candidates) <= MAX_LODGING_PER_NIGHT:
            raise ValueError("Provide one to four lodging options for every undecided night")
        points: set[tuple[float, float]] = set()
        identities: set[str] = set()
        stays: list[PlannedLodging] = []
        for option in candidates:
            location = option.location
            if location.latitude is None or location.longitude is None:
                raise ValueError("Lodging option coordinates are unresolved")
            point = (location.latitude, location.longitude)
            if point in points or (location.catalog_id and location.catalog_id in identities):
                raise ValueError("Duplicate lodging option")
            points.add(point)
            if location.catalog_id:
                identities.add(location.catalog_id)
            stays.append(
                PlannedLodging(
                    day=day, location=location, mode="suggested", source=option.source
                )
            )
        choices[day] = tuple(stays)
    return choices


def validate_lodging_selection(
    draft: TripDraft, plan: Plan, options: tuple[LodgingEvidence, ...]
) -> None:
    choices = checked_lodging_evidence(draft, options)
    selected = {stay.day: stay for stay in plan.lodging}
    if any(stay not in choices.get(stay.day, ()) for stay in plan.lodging):
        raise ValueError("Lodging selection does not match submitted options")
    for day, stays in choices.items():
        if stays[0].mode == "suggested" and day not in selected:
            raise ValueError("Missing suggested lodging")
