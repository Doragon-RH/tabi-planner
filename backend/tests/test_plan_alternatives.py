from dataclasses import replace

import pytest
from test_time_cell import example

from app.services.optimization.time_cell import Activity
from app.services.optimization.time_cell_gurobi import route_signature, solve_alternatives


def test_alternative_plans_are_different_physical_routes() -> None:
    pytest.importorskip("gurobipy")
    day = example()
    # Two distinct lunch sites, both compatible with the required sightseeing visit.
    lunch = Activity("alt_lunch", "R3", "lunch", 30, 540, 600)
    sites = {day.origin, *(activity.site for activity in day.activities), lunch.site}
    matrix = {(a, b): 5.0 for a in sites for b in sites if a != b}
    day = replace(day, activities=(*day.activities, lunch), travel_minutes=matrix)
    result = solve_alternatives(((day,),), max_plans=3)
    assert result.status == "feasible", result.detail
    assert result.exhausted
    assert len(result.plans) == 2
    signatures = {route_signature(plan) for plan in result.plans}
    assert signatures == {
        (("DEPOT", "R1", "S1", "R2", "DEPOT"),),
        (("DEPOT", "R3", "S1", "R2", "DEPOT"),),
    }
    assert all(plan.days[0].visits[1].site == "S1" for plan in result.plans)


def test_time_window_variants_of_same_site_are_not_distinct_plans() -> None:
    pytest.importorskip("gurobipy")
    day = example()
    alt = replace(day.activities[0], id="later_lunch", opens=555, closes=615)
    day = replace(day, activities=(*day.activities, alt))
    result = solve_alternatives(((day,),), max_plans=3)
    assert result.status == "feasible", result.detail
    assert result.exhausted
    assert len(result.plans) == 1


def test_alternative_generation_preserves_infeasibility_and_plan_limit() -> None:
    day = example()
    blocked = replace(day, travel_minutes=dict.fromkeys(day.travel_minutes, None))
    result = solve_alternatives(((blocked,),), max_plans=3)
    assert result.status == "infeasible"
    assert result.exhausted
    assert result.plans == ()
    with pytest.raises(ValueError, match="plan count"):
        solve_alternatives(((day,),), max_plans=4)
