"""Bounded synthetic graph and real evaluation-solver benchmark; no live routes or user data."""

import json
from dataclasses import asdict, dataclass, replace
from time import monotonic
from typing import Literal

from app.services.optimization.time_cell import Activity, DayInput, build_network
from app.services.optimization.time_cell_gurobi import solve_day


@dataclass(frozen=True)
class Sample:
    name: str
    mode: str
    activities: int
    arcs: int
    graph_ms: float
    solve_ms: float | None = None
    status: str | None = None
    objective: float | None = None
    gap: float | None = None


def fixture(size: int, mode: Literal["static", "scheduled"]) -> DayInput:
    if not 1 <= size <= 40:
        raise ValueError("Synthetic fixture size is out of bounds")
    activities = (
        Activity("lunch", "lunch", "lunch", 30, 540, 600),
        Activity("dinner", "dinner", "dinner", 30, 660, 720),
        *(
            Activity(
                f"sight-{index}",
                f"sight-{index}",
                "sightseeing",
                30,
                600,
                660,
                float(index + 1),
            )
            for index in range(size)
        ),
    )
    sites = {a.site for a in activities} | {"depot"}
    travel = {(a, b): 5.0 for a in sites for b in sites if a != b}
    day = DayInput(540, 735, "depot", "depot", activities, travel)
    if mode == "scheduled":
        # Fixed invented elapsed times, not a real-world transit estimate.
        return replace(day, travel_minutes={}, travel_at=lambda *_: 5.0)
    return day


def benchmark() -> list[Sample]:
    samples = []
    modes: tuple[Literal["static", "scheduled"], ...] = ("static", "scheduled")
    for mode in modes:
        for size in (1, 5, 20, 40):
            day = fixture(size, mode)
            start = monotonic()
            graph = build_network(day, deadline=start + 5)
            elapsed = (monotonic() - start) * 1000
            if not graph.arcs:
                raise AssertionError("Synthetic graph unexpectedly has no path")
            if size > 5:
                samples.append(
                    Sample(f"{mode}-{size}", mode, size + 2, len(graph.arcs), elapsed)
                )
                continue
            started = monotonic()
            result = solve_day(day, time_limit=10, mip_gap=0)
            duration = (monotonic() - started) * 1000
            assert result.status == "feasible", result.detail
            # The sightseeing window admits one 30-minute stop, plus travel to
            # another stop. The highest-score single sight is the known optimum.
            assert len(result.visits) == 3
            assert [v.activity_id for v in result.visits] == [
                "lunch",
                f"sight-{size - 1}",
                "dinner",
            ]
            assert result.travel_minutes == 60
            assert result.objective is not None and abs(result.objective - (size - 0.9)) < 1e-7
            assert result.gap is not None and result.gap <= 1e-7
            samples.append(
                Sample(
                    f"{mode}-{size}",
                    mode,
                    size + 2,
                    len(graph.arcs),
                    elapsed,
                    duration,
                    result.status,
                    result.objective,
                    result.gap,
                )
            )
    return samples


if __name__ == "__main__":
    print(json.dumps({"synthetic": True, "samples": [asdict(s) for s in benchmark()]}, indent=2))
