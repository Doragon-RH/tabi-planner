"""Time-cell network of the supplied single-day Gurobi formulation."""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, isfinite
from time import monotonic
from typing import Literal

from app.services.routing.contracts import RoutingUnavailable

Kind = Literal["sightseeing", "lunch", "dinner", "cafe"]
Node = tuple[str, int]
FOOD = {"lunch", "dinner", "cafe"}
SOURCE: Node = ("START", 0)
TimedTravel = Callable[[str, str, int], float | None]
MAX_NETWORK_ARCS = 100_000


@dataclass(frozen=True)
class Activity:
    id: str
    site: str
    kind: Kind
    duration: int
    opens: int
    closes: int
    score: float = 0
    mandatory: bool = False


@dataclass(frozen=True)
class DayInput:
    start: int
    end: int
    origin: str
    destination: str
    activities: tuple[Activity, ...]
    # Missing entry means unknown; None means verified unreachable.
    travel_minutes: dict[tuple[str, str], float | None]
    slot: int = 15
    penalty_per_minute: float = 0.015
    max_travel_minutes: int | None = None
    required_sites: frozenset[str] = frozenset()
    # Optional departure-sensitive lookup: local minute, elapsed minutes including waiting.
    travel_at: TimedTravel | None = None


@dataclass(frozen=True)
class Arc:
    u: Node
    v: Node
    travel: int
    score: float


@dataclass(frozen=True)
class Network:
    arcs: tuple[Arc, ...]
    sink: Node
    durations: dict[str, int]


def build_network(
    day: DayInput, *, deadline: float | None = None, arc_limit: int = MAX_NETWORK_ARCS
) -> Network:
    """Use earliest starts for static travel; preserve later starts for scheduled travel."""
    if not 1 <= arc_limit <= MAX_NETWORK_ARCS:
        raise ValueError("Invalid network arc limit")
    if deadline is not None and not isfinite(deadline):
        raise ValueError("Invalid network deadline")

    def check_deadline() -> None:
        if deadline is not None and monotonic() >= deadline:
            raise TimeoutError("Network preparation deadline exceeded")

    check_deadline()
    if not (0 <= day.start < day.end <= 1440 and day.slot > 0):
        raise ValueError("invalid day window")
    if (day.end - day.start) % day.slot:
        raise ValueError("day window must align to cells")
    if not isfinite(day.penalty_per_minute) or day.penalty_per_minute < 0:
        raise ValueError("invalid travel penalty")
    if day.max_travel_minutes is not None and day.max_travel_minutes < 0:
        raise ValueError("invalid travel budget")
    horizon = (day.end - day.start) // day.slot
    sink = ("END", horizon)
    ids = {a.id for a in day.activities}
    if len(ids) != len(day.activities) or ids & {"START", "END"}:
        raise ValueError("duplicate or reserved activity ID")
    activity_sites = {a.site for a in day.activities}
    if not day.required_sites <= activity_sites:
        raise ValueError("mandatory site has no activity")
    sites = activity_sites | {day.origin, day.destination}
    timed = day.travel_at is not None
    if timed and day.travel_minutes:
        raise ValueError("Cannot mix static and scheduled travel evidence")
    if not timed:
        for i in sites:
            check_deadline()
            for j in sites:
                if i == j:
                    continue
                if (i, j) not in day.travel_minutes:
                    raise ValueError("unknown travel duration")
                minutes = day.travel_minutes[i, j]
                if minutes is not None and (not isfinite(minutes) or minutes < 0):
                    raise ValueError("invalid travel duration")

    def travel(i: str, j: str, cell: int) -> int | None:
        if i == j:
            return 0
        if day.travel_at is not None:
            if cell >= horizon:
                return None
            cost = day.travel_at(i, j, day.start + cell * day.slot)
            if cost is not None and (not isfinite(cost) or cost < 0):
                raise RoutingUnavailable("Invalid scheduled travel duration")
            return None if cost is None else max(1, ceil(cost / day.slot))
        cost = day.travel_minutes[i, j]
        return None if cost is None else max(1, ceil(cost / day.slot))

    durations: dict[str, int] = {}
    starts: dict[str, list[int]] = {}
    for a in day.activities:
        check_deadline()
        if (
            not a.id
            or not a.site
            or a.duration <= 0
            or not 0 <= a.opens < a.closes <= 1440
            or not isfinite(a.score)
            or a.kind not in FOOD | {"sightseeing"}
            or (a.mandatory and a.kind != "sightseeing")
            or (a.kind in {"lunch", "dinner"} and a.score != 0)
        ):
            raise ValueError("invalid activity")
        dur = ceil(a.duration / day.slot)
        durations[a.id] = dur
        lo = max(0, ceil((a.opens - day.start) / day.slot))
        hi = min(horizon, (a.closes - day.start) // day.slot) - dur
        starts[a.id] = list(range(lo, hi + 1))

    arcs: list[Arc] = []
    activity_order = {a.id: index for index, a in enumerate(day.activities)}
    reached_by_cell: dict[int, set[int]] = defaultdict(set)

    def append(arc: Arc) -> None:
        check_deadline()
        if len(arcs) >= arc_limit:
            raise TimeoutError("Network arc budget exceeded")
        arcs.append(arc)
        if arc.v[0] in activity_order:
            reached_by_cell[arc.v[1]].add(activity_order[arc.v[0]])

    def connect(u: Node, origin: str, end: int, b: Activity) -> None:
        check_deadline()
        possible = starts[b.id]
        if not possible or possible[-1] < end:
            return
        q = travel(origin, b.site, end)
        if q is None:
            return
        ix = bisect_left(possible, end + q)
        if ix < len(possible):
            # A later activity start can catch a different service or reduce waiting.
            # Static travel retains the original earliest-start compression.
            cells = possible[ix:] if timed else possible[ix : ix + 1]
            for cell in cells:
                append(Arc(u, (b.id, cell), q, b.score))

    def expand(a: Activity, t: int) -> None:
        u = (a.id, t)
        end = t + durations[a.id]
        for b in day.activities:
            if a.id != b.id and not (a.kind in FOOD and b.kind in FOOD):
                if timed and a.site == b.site:
                    continue
                connect(u, a.site, end, b)
        q = travel(a.site, day.destination, end)
        if q is not None and end + q <= horizon:
            append(Arc(u, sink, q, 0))

    for b in day.activities:
        connect(SOURCE, day.origin, 0, b)
    # All activity arcs advance time strictly (duration is positive). Visit only
    # reached states in each cell, retaining the original activity order.
    for t in range(horizon):
        check_deadline()
        for index in sorted(reached_by_cell.pop(t, ())):
            expand(day.activities[index], t)

    outgoing: dict[Node, list[Node]] = defaultdict(list)
    incoming: dict[Node, list[Node]] = defaultdict(list)
    for arc in arcs:
        outgoing[arc.u].append(arc.v)
        incoming[arc.v].append(arc.u)

    def reachable(start: Node, adjacency: dict[Node, list[Node]]) -> set[Node]:
        seen, todo = {start}, [start]
        while todo:
            check_deadline()
            for nxt in adjacency[todo.pop()]:
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    forward = reachable(SOURCE, outgoing)
    backward = reachable(sink, incoming)
    result = Network(tuple(a for a in arcs if a.u in forward and a.v in backward), sink, durations)
    check_deadline()
    return result
