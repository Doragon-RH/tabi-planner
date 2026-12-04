from dataclasses import replace

import pytest

from app.services.optimization.time_cell import FOOD, SOURCE, Activity, DayInput, build_network
from app.services.optimization.time_cell_gurobi import solve_day


def example() -> DayInput:
    activities = (
        Activity("lunch", "R1", "lunch", 30, 540, 600),
        Activity("sight", "S1", "sightseeing", 30, 600, 660, 8, True),
        Activity("dinner", "R2", "dinner", 30, 660, 720),
    )
    sites = {"DEPOT", "R1", "R2", "S1"}
    travel = {(a, b): 5.0 for a in sites for b in sites if a != b}
    return DayInput(540, 735, "DEPOT", "DEPOT", activities, travel)


def test_network_earliest_starts_and_meal_separation() -> None:
    day = example()
    network = build_network(day)
    assert network.arcs
    assert any(a.u == SOURCE and a.v == ("lunch", 1) for a in network.arcs)
    kinds = {a.id: a.kind for a in day.activities}
    for a in network.arcs:
        if a.u != SOURCE and a.v != network.sink:
            assert a.v[1] >= a.u[1] + network.durations[a.u[0]] + a.travel
            assert not (kinds[a.u[0]] in FOOD and kinds[a.v[0]] in FOOD)


def test_unknown_route_is_not_unreachable() -> None:
    day = example()
    matrix = dict(day.travel_minutes)
    matrix.pop(("DEPOT", "R1"))
    with pytest.raises(ValueError, match="unknown travel"):
        build_network(replace(day, travel_minutes=matrix))


def test_no_route_is_infeasible_without_solver() -> None:
    day = example()
    matrix = dict.fromkeys(day.travel_minutes, None)
    assert solve_day(replace(day, travel_minutes=matrix)).status == "infeasible"


def test_real_gurobi() -> None:
    pytest.importorskip("gurobipy")
    result = solve_day(example())
    assert result.status == "feasible", result.detail
    assert [v.activity_id for v in result.visits] == ["lunch", "sight", "dinner"]
    assert result.travel_minutes == 60
    assert result.objective == pytest.approx(7.1)
    assert result.gap is not None


def test_overlapping_meal_site_cannot_be_used_twice() -> None:
    pytest.importorskip("gurobipy")
    day = example()
    activities = (*day.activities[:2], replace(day.activities[2], site="R1"))
    assert solve_day(replace(day, activities=activities)).status == "infeasible"


def test_mandatory_sight_unavailable() -> None:
    pytest.importorskip("gurobipy")
    day = example()
    activities = (
        day.activities[0],
        replace(day.activities[1], opens=0, closes=30),
        day.activities[2],
    )
    assert solve_day(replace(day, activities=activities)).status == "infeasible"
