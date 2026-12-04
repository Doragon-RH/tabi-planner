"""Bounded departure-time travel evidence shared across daily network variants."""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
from time import monotonic

from app.services.optimization.time_cell import TimedTravel
from app.services.routing.contracts import Coordinate, RoutingProvider

JST = timezone(timedelta(hours=9))
MAX_SCHEDULED_QUERIES = 120


class ScheduledTravelLookup:
    """Cache exact date, departure minute and directional coordinates, not static OD averages."""

    def __init__(
        self,
        provider: RoutingProvider,
        sites: Mapping[str, Coordinate],
        *,
        deadline: float,
        max_queries: int = MAX_SCHEDULED_QUERIES,
    ) -> None:
        if not isfinite(deadline) or not 1 <= max_queries <= MAX_SCHEDULED_QUERIES:
            raise ValueError("Invalid scheduled routing budget")
        self._provider = provider
        self._sites = dict(sites)
        self._deadline = deadline
        self._max_queries = max_queries
        self._calls = 0
        self._cache: dict[tuple[date, int, Coordinate, Coordinate], float | None] = {}

    @property
    def calls(self) -> int:
        return self._calls

    def for_day(self, day: date) -> TimedTravel:
        def lookup(origin: str, destination: str, minute: int) -> float | None:
            if monotonic() >= self._deadline:
                raise TimeoutError("Scheduled route deadline exceeded")
            if (
                not 0 <= minute < 1440
                or origin not in self._sites
                or destination not in self._sites
            ):
                raise ValueError("Invalid scheduled route query")
            start, end = self._sites[origin], self._sites[destination]
            if start == end:
                return 0.0
            key = (day, minute, start, end)
            if key not in self._cache:
                if self._calls >= self._max_queries:
                    raise TimeoutError("Scheduled route query budget exceeded")
                self._calls += 1
                departed = datetime.combine(day, time(minute // 60, minute % 60), tzinfo=JST)
                # RoutingUnavailable propagates. Never cache a provider error as no route.
                cost = self._provider.route(start, end, departed)
                if monotonic() >= self._deadline:
                    raise TimeoutError("Scheduled route deadline exceeded")
                self._cache[key] = None if cost is None else cost.duration_seconds / 60
            return self._cache[key]

        return lookup
