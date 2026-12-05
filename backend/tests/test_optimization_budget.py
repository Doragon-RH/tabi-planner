from dataclasses import replace
from time import monotonic

import pytest
from test_time_cell import example

from app.services.optimization import time_cell_gurobi
from app.services.optimization.time_cell import SOURCE, build_network
from app.services.optimization.time_cell_gurobi import solve_day


@pytest.mark.parametrize("timed", [False, True])
def test_network_budget_is_not_an_infeasibility_proof(timed: bool) -> None:
    day = example()
    if timed:
        day = replace(day, travel_minutes={}, travel_at=lambda *_: 5.0)
    with pytest.raises(TimeoutError, match="arc budget"):
        build_network(day, arc_limit=1)
    with pytest.raises(TimeoutError, match="deadline"):
        build_network(day, deadline=monotonic() - 1)


def test_solver_budget_exhaustion_returns_no_solution_not_infeasible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time_cell_gurobi, "MAX_NETWORK_ARCS", 1)
    result = solve_day(example())
    assert result.status == "no_solution_found"
    assert result.detail == "Network preparation budget exceeded"


def test_static_network_expands_only_reachable_states_without_changing_paths() -> None:
    network = build_network(example())
    seen = {SOURCE}
    for arc in network.arcs:
        assert arc.u in seen
        seen.add(arc.v)
    assert network.sink in seen
    assert any(a.u == SOURCE and a.v == ("lunch", 1) for a in network.arcs)
    assert any(a.u[0] == "dinner" and a.v == network.sink for a in network.arcs)


@pytest.mark.parametrize("timed", [False, True])
def test_unreachable_activity_does_not_change_existing_network(timed: bool) -> None:
    day = example()
    # A real activity at an existing site, but with an opening window outside the day.
    extra = replace(day.activities[1], id="closed", opens=0, closes=30, mandatory=False)
    if timed:
        day = replace(day, travel_minutes={}, travel_at=lambda *_: 5.0)
    baseline = build_network(day)
    expanded = build_network(replace(day, activities=(*day.activities, extra)))
    assert expanded.arcs == baseline.arcs
    assert expanded.sink == baseline.sink
    assert expanded.durations["closed"] == baseline.durations[day.activities[1].id]
