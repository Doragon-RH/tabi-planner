"""Routing boundary shared by car and future transit adapters."""

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Coordinate:
    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not isfinite(self.latitude) or not -90 <= self.latitude <= 90:
            raise ValueError("invalid latitude")
        if not isfinite(self.longitude) or not -180 <= self.longitude <= 180:
            raise ValueError("invalid longitude")


@dataclass(frozen=True, slots=True)
class TravelCost:
    duration_seconds: float
    distance_meters: float | None

    def __post_init__(self) -> None:
        if not isfinite(self.duration_seconds) or self.duration_seconds < 0:
            raise ValueError("invalid duration")
        if self.distance_meters is not None and (
            not isfinite(self.distance_meters) or self.distance_meters < 0
        ):
            raise ValueError("invalid distance")


class RoutingUnavailable(RuntimeError):
    """Provider failure or missing data; distinct from a known unreachable route."""


class RoutingProvider(Protocol):
    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        """None means the provider has determined that there is no route."""
        ...
