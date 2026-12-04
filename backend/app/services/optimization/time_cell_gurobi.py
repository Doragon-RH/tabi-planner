"""Optional Gurobi MILP for static time-cell inputs with fixed daily endpoints."""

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


@dataclass(frozen=True)
class TripResult:
    status: SolveStatus
    days: tuple[DayResult, ...] = ()
    objective: float | None = None
    gap: float | None = None
    detail: str | None = None


def solve_days(
    days: tuple[DayInput, ...],
    *,
    required_sites: frozenset[str] = frozenset(),
    time_limit: float = 30,
    mip_gap: float = 0.01,
) -> TripResult:
    """Optimize all daily paths together; visit a physical site at most once per trip."""
    if not days or not isfinite(time_limit) or time_limit <= 0 or not 0 <= mip_gap <= 1:
        raise ValueError("invalid solver settings")
    if any(a.destination != b.origin for a, b in zip(days, days[1:], strict=False)):
        raise ValueError("daily endpoints do not connect")
    sites = {a.site for day in days for a in day.activities}
    if not required_sites <= sites:
        raise ValueError("mandatory site has no activity")
    deadline = monotonic() + time_limit
    networks: list[Network] = []
    for day in days:
        if monotonic() >= deadline:
            return TripResult("no_solution_found", detail="Time limit building networks")
        network = build_network(day)
        if not network.arcs:
            return TripResult("infeasible", detail="A day has no source-to-sink path")
        networks.append(network)
    try:
        gp = import_module("gurobipy")
    except ImportError:
        return TripResult("failed", detail="Gurobi is not installed")

    try:
        with gp.Model("TimeIndexedTouristTrip") as model:
            model.Params.OutputFlag = 0
            model.Params.MIPGap = mip_gap
            keys = [
                (i, j) for i, network in enumerate(networks) for j in range(len(network.arcs))
            ]
            x = model.addVars(keys, vtype=gp.GRB.BINARY, name="x")
            model.setObjective(
                gp.quicksum(
                    (a.score - day.penalty_per_minute * day.slot * a.travel) * x[i, j]
                    for i, (day, network) in enumerate(zip(days, networks, strict=True))
                    for j, a in enumerate(network.arcs)
                ),
                gp.GRB.MAXIMIZE,
            )
            trip_sites: dict[str, list[tuple[int, int]]] = defaultdict(list)
            for i, (day, network) in enumerate(zip(days, networks, strict=True)):
                if monotonic() >= deadline:
                    return TripResult("no_solution_found", detail="Time limit building model")
                outgoing: dict[Node, list[int]] = defaultdict(list)
                incoming: dict[Node, list[int]] = defaultdict(list)
                by_activity: dict[str, list[int]] = defaultdict(list)
                for j, arc in enumerate(network.arcs):
                    outgoing[arc.u].append(j)
                    incoming[arc.v].append(j)
                    if arc.v != network.sink:
                        by_activity[arc.v[0]].append(j)
                nodes = set(outgoing) | set(incoming) | {SOURCE, network.sink}
                for v in nodes:
                    rhs = 1 if v == SOURCE else -1 if v == network.sink else 0
                    model.addConstr(
                        gp.quicksum(x[i, j] for j in outgoing[v])
                        - gp.quicksum(x[i, j] for j in incoming[v])
                        == rhs
                    )
                daily_sites: dict[str, list[int]] = defaultdict(list)
                for a in day.activities:
                    indices = by_activity[a.id]
                    daily_sites[a.site].extend(indices)
                    trip_sites[a.site].extend((i, j) for j in indices)
                    if a.mandatory:
                        model.addConstr(gp.quicksum(x[i, j] for j in indices) == 1)
                for site in day.required_sites:
                    model.addConstr(gp.quicksum(x[i, j] for j in daily_sites[site]) == 1)
                for kind in ("lunch", "dinner"):
                    model.addConstr(
                        gp.quicksum(
                            x[i, j]
                            for a in day.activities
                            if a.kind == kind
                            for j in by_activity[a.id]
                        )
                        == 1
                    )
                if day.max_travel_minutes is not None:
                    model.addConstr(
                        gp.quicksum(
                            a.travel * day.slot * x[i, j] for j, a in enumerate(network.arcs)
                        )
                        <= day.max_travel_minutes
                    )
            for site, indices in trip_sites.items():
                expr = gp.quicksum(x[i, j] for i, j in indices)
                if site in required_sites:
                    model.addConstr(expr == 1)
                else:
                    model.addConstr(expr <= 1)
            remaining = deadline - monotonic()
            if remaining <= 0:
                return TripResult("no_solution_found", detail="Time limit before optimization")
            model.Params.TimeLimit = remaining
            model.optimize()
            if model.Status == gp.GRB.INFEASIBLE:
                return TripResult("infeasible", detail="Gurobi proved the static MILP infeasible")
            if model.SolCount == 0:
                if model.Status in (gp.GRB.TIME_LIMIT, gp.GRB.INTERRUPTED):
                    return TripResult("no_solution_found", detail="No incumbent found")
                return TripResult("failed", detail="Unexpected solver status")
            results = tuple(
                decode(day, network, [a for j, a in enumerate(network.arcs) if x[i, j].X > 0.5])
                for i, (day, network) in enumerate(zip(days, networks, strict=True))
            )
            visited = [v.site for result in results for v in result.visits]
            if len(set(visited)) != len(visited) or not required_sites <= set(visited):
                raise ValueError("Trip-wide visit constraints violated")
            return TripResult(
                "feasible",
                results,
                sum(result.objective or 0 for result in results),
                float(model.MIPGap),
            )
    except (gp.GurobiError, ValueError):
        return TripResult("failed", detail="Solver or solution validation failed")


def solve_day(day: DayInput, *, time_limit: float = 30, mip_gap: float = 0.01) -> DayResult:
    """Compatibility entry point for the original single-day formulation."""
    result = solve_days((day,), time_limit=time_limit, mip_gap=mip_gap)
    if result.status != "feasible":
        return DayResult(result.status, detail=result.detail)
    solved = result.days[0]
    return DayResult(
        solved.status, solved.visits, solved.travel_minutes, solved.objective, result.gap
    )
