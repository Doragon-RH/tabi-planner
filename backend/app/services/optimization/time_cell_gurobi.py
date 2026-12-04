"""Optional Gurobi MILP for static single-day time-cell inputs."""

from collections import defaultdict
from dataclasses import dataclass
from importlib import import_module
from math import isfinite
from time import monotonic

from app.services.optimization.contracts import SolveStatus
from app.services.optimization.time_cell import (
    FOOD,
    SOURCE,
    Arc,
    DayInput,
    Network,
    Node,
    build_network,
)


@dataclass(frozen=True)
class Visit:
    activity_id: str
    site: str
    start: int
    end: int


@dataclass(frozen=True)
class DayResult:
    status: SolveStatus
    visits: tuple[Visit, ...] = ()
    travel_minutes: int | None = None
    objective: float | None = None
    gap: float | None = None
    detail: str | None = None


def decode(day: DayInput, network: Network, chosen: list[Arc]) -> DayResult:
    """Independently check selected flow before returning a schedule."""
    by_node = {a.u: a for a in chosen}
    if len(by_node) != len(chosen):
        raise ValueError("branching solution")
    activities = {a.id: a for a in day.activities}
    visits: list[Visit] = []
    used: set[str] = set()
    seen_sites: set[str] = set()
    previous_food = False
    travel = 0
    score = 0.0
    cursor = SOURCE
    while cursor != network.sink:
        arc = by_node.pop(cursor, None)
        if arc is None:
            raise ValueError("broken path")
        travel += arc.travel * day.slot
        cursor = arc.v
        if cursor == network.sink:
            break
        a = activities[cursor[0]]
        food = a.kind in FOOD
        if a.site in seen_sites or (previous_food and food):
            raise ValueError("invalid activity sequence")
        previous_food = food
        seen_sites.add(a.site)
        used.add(a.id)
        start = day.start + cursor[1] * day.slot
        end = start + network.durations[a.id] * day.slot
        visits.append(Visit(a.id, a.site, start, end))
        score += a.score
    if (
        by_node
        or not day.required_sites <= seen_sites
        or any(a.mandatory and a.id not in used for a in day.activities)
    ):
        raise ValueError("disconnected path or mandatory activity missing")
    for kind in ("lunch", "dinner"):
        if sum(activities[v.activity_id].kind == kind for v in visits) != 1:
            raise ValueError("meal count violation")
    if day.max_travel_minutes is not None and travel > day.max_travel_minutes:
        raise ValueError("travel budget violation")
    return DayResult("feasible", tuple(visits), travel, score - day.penalty_per_minute * travel)


def solve_day(day: DayInput, *, time_limit: float = 30, mip_gap: float = 0.01) -> DayResult:
    """Solve one day; never substitute guessed routes or a heuristic result."""
    if not isfinite(time_limit) or time_limit <= 0 or not 0 <= mip_gap <= 1:
        raise ValueError("invalid solver settings")
    deadline = monotonic() + time_limit
    network = build_network(day)
    if not network.arcs:
        return DayResult("infeasible", detail="No source-to-sink path in the static network")
    try:
        gp = import_module("gurobipy")
    except ImportError:
        return DayResult("failed", detail="Gurobi is not installed")

    outgoing: dict[Node, list[int]] = defaultdict(list)
    incoming: dict[Node, list[int]] = defaultdict(list)
    by_activity: dict[str, list[int]] = defaultdict(list)
    for j, arc in enumerate(network.arcs):
        outgoing[arc.u].append(j)
        incoming[arc.v].append(j)
        if arc.v != network.sink:
            by_activity[arc.v[0]].append(j)
    nodes = set(outgoing) | set(incoming) | {SOURCE, network.sink}

    try:
        with gp.Model("TimeIndexedTouristTrip") as model:
            model.Params.OutputFlag = 0
            model.Params.MIPGap = mip_gap
            x = model.addVars(len(network.arcs), vtype=gp.GRB.BINARY, name="x")
            model.setObjective(
                gp.quicksum(
                    (a.score - day.penalty_per_minute * day.slot * a.travel) * x[j]
                    for j, a in enumerate(network.arcs)
                ),
                gp.GRB.MAXIMIZE,
            )
            for v in nodes:
                rhs = 1 if v == SOURCE else -1 if v == network.sink else 0
                model.addConstr(
                    gp.quicksum(x[j] for j in outgoing[v]) - gp.quicksum(x[j] for j in incoming[v])
                    == rhs
                )
            by_site: dict[str, list[int]] = defaultdict(list)
            for a in day.activities:
                indices = by_activity[a.id]
                by_site[a.site].extend(indices)
                expr = gp.quicksum(x[j] for j in indices)
                if a.mandatory:
                    model.addConstr(expr == 1)
                else:
                    model.addConstr(expr <= 1)
            for kind in ("lunch", "dinner"):
                model.addConstr(
                    gp.quicksum(
                        x[j] for a in day.activities if a.kind == kind for j in by_activity[a.id]
                    )
                    == 1
                )
            for site, indices in by_site.items():
                expr = gp.quicksum(x[j] for j in indices)
                if site in day.required_sites:
                    model.addConstr(expr == 1)
                else:
                    model.addConstr(expr <= 1)
            if day.max_travel_minutes is not None:
                model.addConstr(
                    gp.quicksum(a.travel * day.slot * x[j] for j, a in enumerate(network.arcs))
                    <= day.max_travel_minutes
                )
            remaining = deadline - monotonic()
            if remaining <= 0:
                return DayResult("no_solution_found", detail="Time limit before optimization")
            model.Params.TimeLimit = remaining
            model.optimize()
            if model.Status == gp.GRB.INFEASIBLE:
                return DayResult("infeasible", detail="Gurobi proved the static MILP infeasible")
            if model.SolCount == 0:
                if model.Status in (gp.GRB.TIME_LIMIT, gp.GRB.INTERRUPTED):
                    return DayResult("no_solution_found", detail="No incumbent found")
                return DayResult("failed", detail="Unexpected solver status")
            result = decode(day, network, [a for j, a in enumerate(network.arcs) if x[j].X > 0.5])
            return DayResult(
                result.status,
                result.visits,
                result.travel_minutes,
                result.objective,
                float(model.MIPGap),
            )
    except (gp.GurobiError, ValueError):
        return DayResult("failed", detail="Solver or solution validation failed")
