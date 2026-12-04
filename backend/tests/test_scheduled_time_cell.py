from dataclasses import replace
from datetime import date, datetime, timedelta
from time import monotonic

import pytest
from test_time_cell import example

from app.services.optimization.scheduled_travel import ScheduledTravelLookup
from app.services.optimization.time_cell import SOURCE, build_network
from app.services.optimization.time_cell_gurobi import solve_day
from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost


def scheduled_cost(origin: str, destination: str, minute: int) -> float:
    # Same arrival on a later departure, but less time waiting for the service.
    if origin == "S1" and destination == "R2":
        return max(5, 660 - minute)
    return 5


def test_timed_network_retains_later_starts_and_uses_departure_cell() -> None:
    day = replace(example(), travel_minutes={}, travel_at=scheduled_cost)
    network = build_network(day)
    assert any(a.u == SOURCE and a.v == ("lunch", 1) for a in network.arcs)
    assert any(a.u == SOURCE and a.v == ("lunch", 2) for a in network.arcs)
    assert any(
        a.u == ("sight", 4) and a.v == ("dinner", 8) and a.travel == 2 for a in network.arcs
    )
    assert any(
        a.u == ("sight", 5) and a.v == ("dinner", 8) and a.travel == 1 for a in network.arcs
    )


def test_scheduled_solver_accounts_for_waiting_and_preserves_mandatory_visit() -> None:
    pytest.importorskip("gurobipy")
    day = replace(
        example(), travel_minutes={}, travel_at=scheduled_cost, max_travel_minutes=60
    )
    result = solve_day(day)
    assert result.status == "feasible", result.detail
    assert [v.activity_id for v in result.visits] == ["lunch", "sight", "dinner"]
    assert result.visits[1].start >= 615
    assert result.travel_minutes == 60


def test_scheduled_unknown_and_budget_exhaustion_are_not_infeasible() -> None:
    def unknown(*_: object) -> float:
        raise RoutingUnavailable("missing timetable")

    def budget(*_: object) -> float:
        raise TimeoutError("lookup limit")

    day = replace(example(), travel_minutes={}, travel_at=unknown)
    assert solve_day(day).status == "failed"
    assert solve_day(replace(day, travel_at=budget)).status == "no_solution_found"
    assert solve_day(replace(day, travel_at=lambda *_: None)).status == "infeasible"


def test_lookup_caches_only_exact_date_time_direction_and_bounds_work() -> None:
    class Provider:
        def __init__(self) -> None:
            self.departures: list[datetime] = []

        def route(
            self, origin: Coordinate, destination: Coordinate, departure: datetime
        ) -> TravelCost | None:
            self.departures.append(departure)
            return TravelCost(1200, None)

    provider = Provider()
    sites = {"A": Coordinate(35, 135), "B": Coordinate(35.01, 135)}
    lookup = ScheduledTravelLookup(provider, sites, deadline=monotonic() + 5, max_queries=4)
    first = lookup.for_day(date(2027, 4, 1))
    second = lookup.for_day(date(2027, 4, 2))
    assert first("A", "B", 540) == 20
    assert first("A", "B", 540) == 20
    assert first("B", "A", 540) == 20
    assert first("A", "B", 555) == 20
    assert second("A", "B", 540) == 20
    assert first("A", "A", 600) == 0
    assert lookup.calls == 4
    assert provider.departures[-1].date() == date(2027, 4, 2)
    assert provider.departures[0].utcoffset() == timedelta(hours=9)
    with pytest.raises(TimeoutError, match="budget"):
        second("A", "B", 555)


def test_timed_network_refuses_static_fallback() -> None:
    with pytest.raises(ValueError, match="mix"):
        build_network(replace(example(), travel_at=scheduled_cost))
