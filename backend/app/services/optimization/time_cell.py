"""Time-cell network of the supplied single-day Gurobi formulation."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, isfinite
from typing import Literal

Kind = Literal["sightseeing", "lunch", "dinner", "cafe"]
Node = tuple[str, int]
FOOD = {"lunch", "dinner", "cafe"}
SOURCE: Node = ("START", 0)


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


def build_network(day: DayInput) -> Network:
    """Keep only earliest-start transitions on a static travel-time matrix."""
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
    for i in sites:
        for j in sites:
            if i == j:
                continue
            if (i, j) not in day.travel_minutes:
                raise ValueError("unknown travel duration")
            minutes = day.travel_minutes[i, j]
            if minutes is not None and (not isfinite(minutes) or minutes < 0):
                raise ValueError("invalid travel duration")

    def travel(i: str, j: str) -> int | None:
        if i == j:
            return 0
        minutes = day.travel_minutes[i, j]
        return None if minutes is None else max(1, ceil(minutes / day.slot))

    durations: dict[str, int] = {}
    starts: dict[str, list[int]] = {}
    for a in day.activities:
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

    def connect(u: Node, origin: str, end: int, b: Activity) -> None:
        q = travel(origin, b.site)
        if q is None:
            return
        possible = starts[b.id]
        ix = bisect_left(possible, end + q)
        if ix < len(possible):
            arcs.append(Arc(u, (b.id, possible[ix]), q, b.score))

    for b in day.activities:
        connect(SOURCE, day.origin, 0, b)
    for a in day.activities:
        for t in starts[a.id]:
            u = (a.id, t)
            end = t + durations[a.id]
            for b in day.activities:
                if a.id != b.id and not (a.kind in FOOD and b.kind in FOOD):
                    connect(u, a.site, end, b)
            q = travel(a.site, day.destination)
            if q is not None and end + q <= horizon:
                arcs.append(Arc(u, sink, q, 0))

    outgoing: dict[Node, list[Node]] = defaultdict(list)
    incoming: dict[Node, list[Node]] = defaultdict(list)
    for arc in arcs:
        outgoing[arc.u].append(arc.v)
        incoming[arc.v].append(arc.u)

    def reachable(start: Node, adjacency: dict[Node, list[Node]]) -> set[Node]:
        seen, todo = {start}, [start]
        while todo:
            for nxt in adjacency[todo.pop()]:
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    forward = reachable(SOURCE, outgoing)
    backward = reachable(sink, incoming)
    return Network(tuple(a for a in arcs if a.u in forward and a.v in backward), sink, durations)
