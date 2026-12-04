from datetime import date, time

import pytest

from app.domain.planning import Location, Lodging, TravelDay, TripDraft
from app.services.optimization.stay_meal import MealWindow, prepare_stay_meal_input

DAY = date(2027, 4, 1)


def location(name: str) -> Location:
    return Location(name=name, latitude=35, longitude=135)


def draft(lodging: Lodging, *, meals: bool = False) -> TripDraft:
    return TripDraft(
        meal_suggestions=meals,
        days=[
            TravelDay(
                date=DAY,
                activity_start=time(9),
                activity_end=time(18),
                overnight=lodging,
            )
        ],
    )


def test_booked_lodging_is_fixed_and_cannot_be_replaced() -> None:
    hotel = location("予約済み")
    result = prepare_stay_meal_input(
        draft(Lodging(mode="booked", location=hotel)),
        {DAY: [location("他の宿")]},
        [],
        {},
    )
    assert result.lodging[0].mode == "fixed"
    assert result.lodging[0].locations == [hotel]


def test_undecided_lodging_returns_options_not_a_chosen_hotel() -> None:
    first = location("宿A")
    second = location("宿B")
    result = prepare_stay_meal_input(
        draft(Lodging()),
        {DAY: [first, second, first]},
        [],
        {},
    )
    assert result.lodging[0].mode == "search"
    assert result.lodging[0].locations == [first, second]


def test_meals_are_optional_and_only_added_when_requested() -> None:
    window = MealWindow(day=DAY, kind="lunch", start=time(12), end=time(14), duration_minutes=60)
    options = {(DAY, "lunch"): [location("食事候補")]}
    assert not prepare_stay_meal_input(draft(Lodging()), {}, [window], options).meals
    result = prepare_stay_meal_input(draft(Lodging(), meals=True), {}, [window], options)
    assert result.meals[0].optional
    assert len(result.meals[0].locations) == 1


def test_missing_coordinates_and_invalid_meal_window_rejected() -> None:
    with pytest.raises(ValueError, match="coordinates"):
        prepare_stay_meal_input(draft(Lodging()), {DAY: [Location(name="不明")]}, [], {})
    with pytest.raises(ValueError, match="shorter"):
        MealWindow(day=DAY, kind="lunch", start=time(12), end=time(12, 15), duration_minutes=60)
