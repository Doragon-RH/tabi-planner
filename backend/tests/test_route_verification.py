from datetime import date, datetime, time
from uuid import uuid4

from app.domain.planning import Location, Lodging, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import Plan, PlannedVisit
from app.services.optimization.route_verification import verify_plan_timing
from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost

DAY = date(2027, 4, 1)
NEXT_DAY = date(2027, 4, 2)


class Provider:
    def __init__(self, seconds: float | None = 1200, *, unavailable: bool = False) -> None:
        self.seconds = seconds
        self.unavailable = unavailable
        self.departures: list[datetime] = []

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        self.departures.append(departure)
        if self.unavailable:
            raise RoutingUnavailable("missing graph")
        return None if self.seconds is None else TravelCost(self.seconds, 1000)


def sample() -> tuple[TripDraft, Plan]:
    start = Location(name="start", latitude=35, longitude=135)
    destination = Location(name="end", latitude=35.1, longitude=135.1)
    candidate = VisitCandidate(id=uuid4(), location=destination, priority="must", dwell_minutes=60)
    draft = TripDraft(
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=start,
        end_location=destination,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(18))],
        candidates=[candidate],
    )
    plan = Plan(
        visits=[
            PlannedVisit(candidate_id=candidate.id, day=DAY, arrival=time(10), departure=time(11))
        ],
        excluded=[],
    )
    return draft, plan


def test_checks_start_and_end_routes_with_actual_departure() -> None:
    draft, plan = sample()
    provider = Provider()
    result = verify_plan_timing(draft, plan, provider)
    assert result.status == "timing_verified"
    assert len(result.legs) == 2
    assert [departure.hour for departure in provider.departures] == [9, 11]


def test_dwell_travel_and_daily_limit_violations() -> None:
    draft, plan = sample()
    plan.visits[0].departure = time(10, 30)
    draft.days[0].max_travel_minutes = 30
    result = verify_plan_timing(draft, plan, Provider(4000))
    assert result.status == "violated"
    assert {issue.code for issue in result.issues} >= {
        "insufficient_dwell_time",
        "insufficient_travel_time",
        "daily_travel_limit_exceeded",
    }


def test_unavailable_data_is_not_infeasible() -> None:
    draft, plan = sample()
    assert verify_plan_timing(draft, plan, Provider(unavailable=True)).status == "unverified"
    assert verify_plan_timing(draft, plan, Provider(None)).status == "violated"


def test_undecided_lodging_requires_selected_location() -> None:
    draft, plan = sample()
    draft.date_end = NEXT_DAY
    draft.days[0].overnight = Lodging()
    draft.days.append(TravelDay(date=NEXT_DAY, activity_start=time(9), activity_end=time(18)))
    assert verify_plan_timing(draft, plan, Provider()).status == "unverified"
    assert draft.end_location is not None
    selection = {DAY: draft.end_location}
    assert verify_plan_timing(draft, plan, Provider(), selected_lodging=selection).status == (
        "timing_verified"
    )
