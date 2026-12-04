"""Optional Gurobi MILP for static time-cell inputs with consistent daily endpoints."""

from collections import defaultdict
from dataclasses import dataclass
from importlib import import_module
from math import isfinite
from time import monotonic

from app.services.optimization.contracts import SolveStatus
from app.services.optimization.time_cell import (
    FOOD,
    MAX_NETWORK_ARCS,
    SOURCE,
    Arc,
    DayInput,
    Network,
    Node,
    build_network,
)
from app.services.routing.contracts import RoutingUnavailable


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
    endpoints: tuple[tuple[str, str], ...] = ()


# Day endpoints and ordered physical visit sites, independent of time cells.
RouteSignature = tuple[tuple[str, ...], ...]
RouteEdge = tuple[int, str, str, str, str]


def route_signature(result: TripResult) -> RouteSignature:
    if result.status != "feasible" or not result.days:
        raise ValueError("Only feasible trips have route signatures")
    return tuple(
        (origin, *(visit.site for visit in day.visits), destination)
        for day, (origin, destination) in zip(result.days, result.endpoints, strict=True)
    )


def signature_edges(signature: RouteSignature) -> frozenset[RouteEdge]:
    edges: set[RouteEdge] = set()
    for i, route in enumerate(signature):
        if len(route) < 2 or len(set(route[1:-1])) != len(route[1:-1]):
            raise ValueError("Invalid route signature")
        for j, (origin, destination) in enumerate(zip(route, route[1:], strict=False)):
            edges.add(
                (
                    i,
                    "start" if j == 0 else "visit",
                    origin,
                    "end" if j == len(route) - 2 else "visit",
                    destination,
                )
            )
    return frozenset(edges)


def solve_day_choices(
    choices: tuple[tuple[DayInput, ...], ...],
    *,
    required_sites: frozenset[str] = frozenset(),
    time_limit: float = 30,
    mip_gap: float = 0.01,
    excluded_routes: tuple[RouteSignature, ...] = (),
) -> TripResult:
    """Choose one daily path and matching overnight endpoints in one MILP."""
    if not choices or not isfinite(time_limit) or time_limit <= 0 or not 0 <= mip_gap <= 1:
        raise ValueError("invalid solver settings")
    if len(excluded_routes) > 2 or any(len(route) != len(choices) for route in excluded_routes):
        raise ValueError("Invalid alternative route exclusions")
    excluded_edges = [signature_edges(route) for route in excluded_routes]
    if any(not variants for variants in choices):
        raise ValueError("empty daily endpoint choices")
    sites = {a.site for variants in choices for day in variants for a in day.activities}
    if not required_sites <= sites:
        raise ValueError("mandatory site has no activity")
    deadline = monotonic() + time_limit
    remaining_arcs = MAX_NETWORK_ARCS
    paths: list[tuple[int, DayInput, Network]] = []
    groups: list[list[int]] = []
    for i, variants in enumerate(choices):
        group: list[int] = []
        seen_endpoints: set[tuple[str, str]] = set()
        for day in variants:
            if monotonic() >= deadline:
                return TripResult("no_solution_found", detail="Time limit building networks")
            endpoint = (day.origin, day.destination)
            if endpoint in seen_endpoints:
                raise ValueError("duplicate daily endpoint choice")
            seen_endpoints.add(endpoint)
            if remaining_arcs <= 0:
                return TripResult(
                    "no_solution_found", detail="Combined network arc budget exceeded"
                )
            try:
                network = build_network(day, deadline=deadline, arc_limit=remaining_arcs)
            except RoutingUnavailable:
                return TripResult("failed", detail="Scheduled route data unavailable")
            except TimeoutError:
                return TripResult("no_solution_found", detail="Network preparation budget exceeded")
            if network.arcs:
                group.append(len(paths))
                paths.append((i, day, network))
                remaining_arcs -= len(network.arcs)
        if not group:
            return TripResult("infeasible", detail="A day has no source-to-sink path")
        groups.append(group)
    try:
        gp = import_module("gurobipy")
    except ImportError:
        return TripResult("failed", detail="Gurobi is not installed")

    try:
        with gp.Model("TimeIndexedTouristTrip") as model:
            model.Params.OutputFlag = 0
            model.Params.Threads = 2
            model.Params.MIPGap = mip_gap
            keys = [
                (p, j) for p, (_, _, network) in enumerate(paths) for j in range(len(network.arcs))
            ]
            x = model.addVars(keys, vtype=gp.GRB.BINARY, name="x")
            z = model.addVars(len(paths), vtype=gp.GRB.BINARY, name="day_path")
            model.setObjective(
                gp.quicksum(
                    (a.score - day.penalty_per_minute * day.slot * a.travel) * x[p, j]
                    for p, (_, day, network) in enumerate(paths)
                    for j, a in enumerate(network.arcs)
                ),
                gp.GRB.MAXIMIZE,
            )
            for group in groups:
                model.addConstr(gp.quicksum(z[p] for p in group) == 1)
            for left, right in zip(groups, groups[1:], strict=False):
                locations = {paths[p][1].destination for p in left} | {
                    paths[p][1].origin for p in right
                }
                for location in locations:
                    model.addConstr(
                        gp.quicksum(z[p] for p in left if paths[p][1].destination == location)
                        == gp.quicksum(z[p] for p in right if paths[p][1].origin == location)
                    )
            trip_sites: dict[str, list[tuple[int, int]]] = defaultdict(list)
            semantic_edges: dict[RouteEdge, list[tuple[int, int]]] = defaultdict(list)
            for p, (day_index, day, network) in enumerate(paths):
                if monotonic() >= deadline:
                    return TripResult("no_solution_found", detail="Time limit building model")
                outgoing: dict[Node, list[int]] = defaultdict(list)
                incoming: dict[Node, list[int]] = defaultdict(list)
                by_activity: dict[str, list[int]] = defaultdict(list)
                activity_sites = {activity.id: activity.site for activity in day.activities}
                for j, arc in enumerate(network.arcs):
                    if excluded_edges:
                        origin = day.origin if arc.u == SOURCE else activity_sites[arc.u[0]]
                        destination = (
                            day.destination if arc.v == network.sink else activity_sites[arc.v[0]]
                        )
                        key = (
                            day_index,
                            "start" if arc.u == SOURCE else "visit",
                            origin,
                            "end" if arc.v == network.sink else "visit",
                            destination,
                        )
                        semantic_edges[key].append((p, j))
                    outgoing[arc.u].append(j)
                    incoming[arc.v].append(j)
                    if arc.v != network.sink:
                        by_activity[arc.v[0]].append(j)
                nodes = set(outgoing) | set(incoming) | {SOURCE, network.sink}
                for v in nodes:
                    rhs = 1 if v == SOURCE else -1 if v == network.sink else 0
                    model.addConstr(
                        gp.quicksum(x[p, j] for j in outgoing[v])
                        - gp.quicksum(x[p, j] for j in incoming[v])
                        == rhs * z[p]
                    )
                daily_sites: dict[str, list[int]] = defaultdict(list)
                for a in day.activities:
                    indices = by_activity[a.id]
                    daily_sites[a.site].extend(indices)
                    trip_sites[a.site].extend((p, j) for j in indices)
                    if a.mandatory:
                        model.addConstr(gp.quicksum(x[p, j] for j in indices) == z[p])
                for site in day.required_sites:
                    model.addConstr(gp.quicksum(x[p, j] for j in daily_sites[site]) == z[p])
                for kind in ("lunch", "dinner"):
                    model.addConstr(
                        gp.quicksum(
                            x[p, j]
                            for a in day.activities
                            if a.kind == kind
                            for j in by_activity[a.id]
                        )
                        == z[p]
                    )
                if day.max_travel_minutes is not None:
                    model.addConstr(
                        gp.quicksum(
                            a.travel * day.slot * x[p, j] for j, a in enumerate(network.arcs)
                        )
                        <= day.max_travel_minutes * z[p]
                    )
            for site in sites:
                expr = gp.quicksum(x[path_i, arc_j] for path_i, arc_j in trip_sites[site])
                model.addConstr(expr == 1 if site in required_sites else expr <= 1)
            for edges in excluded_edges:
                model.addConstr(
                    gp.quicksum(x[p, j] for edge in edges for p, j in semantic_edges[edge])
                    <= len(edges) - 1
                )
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
            results: list[DayResult] = []
            endpoints: list[tuple[str, str]] = []
            for group in groups:
                selected = [p for p in group if z[p].X > 0.5]
                if len(selected) != 1:
                    raise ValueError("Invalid daily path selection")
                p = selected[0]
                _, day, network = paths[p]
                endpoints.append((day.origin, day.destination))
                results.append(
                    decode(day, network, [a for j, a in enumerate(network.arcs) if x[p, j].X > 0.5])
                )
            if any(a[1] != b[0] for a, b in zip(endpoints, endpoints[1:], strict=False)):
                raise ValueError("Disconnected lodging selection")
            visited = [v.site for result in results for v in result.visits]
            if len(set(visited)) != len(visited) or not required_sites <= set(visited):
                raise ValueError("Trip-wide visit constraints violated")
            result = TripResult(
                "feasible",
                tuple(results),
                sum(result.objective or 0 for result in results),
                float(model.MIPGap),
                endpoints=tuple(endpoints),
            )
            if route_signature(result) in excluded_routes:
                raise ValueError("Excluded route was repeated")
            return result
    except (gp.GurobiError, ValueError):
        return TripResult("failed", detail="Solver or solution validation failed")


def solve_days(
    days: tuple[DayInput, ...],
    *,
    required_sites: frozenset[str] = frozenset(),
    time_limit: float = 30,
    mip_gap: float = 0.01,
) -> TripResult:
    """Compatibility entry point for fixed overnight locations."""
    if any(a.destination != b.origin for a, b in zip(days, days[1:], strict=False)):
        raise ValueError("daily endpoints do not connect")
    return solve_day_choices(
        tuple((day,) for day in days),
        required_sites=required_sites,
        time_limit=time_limit,
        mip_gap=mip_gap,
    )


def solve_day(day: DayInput, *, time_limit: float = 30, mip_gap: float = 0.01) -> DayResult:
    """Compatibility entry point for the original single-day formulation."""
    result = solve_days((day,), time_limit=time_limit, mip_gap=mip_gap)
    if result.status != "feasible":
        return DayResult(result.status, detail=result.detail)
    solved = result.days[0]
    return DayResult(
        solved.status, solved.visits, solved.travel_minutes, solved.objective, result.gap
    )


@dataclass(frozen=True)
class AlternativeResult:
    status: SolveStatus
    plans: tuple[TripResult, ...] = ()
    # True only when the remaining MILP was proved infeasible, not on time limit.
    exhausted: bool = False
    detail: str | None = None


def solve_alternatives(
    choices: tuple[tuple[DayInput, ...], ...],
    *,
    max_plans: int,
    required_sites: frozenset[str] = frozenset(),
    time_limit: float = 30,
    mip_gap: float = 0.01,
) -> AlternativeResult:
    """Development-only generation, under one deadline; no authorization is granted here."""
    if not 1 <= max_plans <= 3 or not isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Invalid alternative plan count or time limit")
    deadline = monotonic() + time_limit
    plans: list[TripResult] = []
    signatures: list[RouteSignature] = []
    for _ in range(max_plans):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return AlternativeResult(
                "feasible" if plans else "no_solution_found",
                tuple(plans),
                detail="Shared calculation time limit reached",
            )
        result = solve_day_choices(
            choices,
            required_sites=required_sites,
            time_limit=remaining,
            mip_gap=mip_gap,
            excluded_routes=tuple(signatures),
        )
        if result.status != "feasible":
            return AlternativeResult(
                "feasible" if plans else result.status,
                tuple(plans),
                exhausted=result.status == "infeasible",
                detail=result.detail,
            )
        signature = route_signature(result)
        if signature in signatures:
            return AlternativeResult(
                "feasible" if plans else "failed", tuple(plans), detail="Duplicate route returned"
            )
        if monotonic() >= deadline:
            return AlternativeResult(
                "feasible" if plans else "no_solution_found",
                tuple(plans),
                detail="Shared calculation time limit reached",
            )
        signatures.append(signature)
        plans.append(result)
    return AlternativeResult("feasible", tuple(plans))
