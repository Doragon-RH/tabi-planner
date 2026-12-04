"""Routing boundary shared by car and future transit adapters."""

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Annotated, Protocol, Self, runtime_checkable

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    model_validator,
)

MAX_TRANSIT_SEGMENTS = 12
MAX_ROUTE_POINTS = 1200
Longitude = Annotated[StrictFloat, Field(ge=-180, le=180, allow_inf_nan=False)]
Latitude = Annotated[StrictFloat, Field(ge=-85, le=85, allow_inf_nan=False)]


@dataclass(frozen=True, slots=True)
class Coordinate:
    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        if not isfinite(self.latitude) or not -90 <= self.latitude <= 90:
            raise ValueError("invalid latitude")
        if not isfinite(self.longitude) or not -180 <= self.longitude <= 180:
            raise ValueError("invalid longitude")


class TransitSegment(BaseModel):
    """One provider-reported movement segment, not a user-confirmed booking."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    mode: str = Field(pattern=r"^[A-Z_]{1,32}$")
    origin: str | None = Field(default=None, min_length=1, max_length=120)
    destination: str | None = Field(default=None, min_length=1, max_length=120)
    depart_at: datetime
    arrive_at: datetime
    route_name: str | None = Field(default=None, min_length=1, max_length=120)
    headsign: str | None = Field(default=None, min_length=1, max_length=120)
    stay_on_board: StrictBool | None = None


class TransitDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    segments: tuple[TransitSegment, ...] = Field(min_length=1, max_length=MAX_TRANSIT_SEGMENTS)
    transfers: StrictInt | None = Field(default=None, ge=0, le=MAX_TRANSIT_SEGMENTS - 1)

    def validate_window(self, departure: datetime, arrival: datetime) -> None:
        if departure.utcoffset() is None or arrival.utcoffset() is None:
            raise ValueError("Transit evidence requires timezone-aware times")
        previous = departure
        for segment in self.segments:
            if (
                segment.depart_at.utcoffset() != departure.utcoffset()
                or segment.arrive_at.utcoffset() != departure.utcoffset()
                or not previous <= segment.depart_at <= segment.arrive_at <= arrival
            ):
                raise ValueError("Transit segment timing is inconsistent")
            previous = segment.arrive_at
        if previous != arrival or (
            self.transfers is not None and self.transfers >= len(self.segments)
        ):
            raise ValueError("Transit details do not cover the reported journey")


class RoutePath(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: str = Field(pattern=r"^[A-Z_]{1,32}$")
    coordinates: tuple[tuple[Longitude, Latitude], ...] = Field(
        min_length=2, max_length=MAX_ROUTE_POINTS
    )


class RouteGeometry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    paths: tuple[RoutePath, ...] = Field(min_length=1, max_length=MAX_TRANSIT_SEGMENTS)

    @model_validator(mode="after")
    def limit_points(self) -> Self:
        if sum(len(path.coordinates) for path in self.paths) > MAX_ROUTE_POINTS:
            raise ValueError("Route geometry point limit exceeded")
        return self


@dataclass(frozen=True, slots=True)
class TravelCost:
    duration_seconds: float
    distance_meters: float | None
    transit_details: TransitDetails | None = None
    geometry: RouteGeometry | None = None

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


@runtime_checkable
class RouteGeometryProvider(Protocol):
    def route_with_geometry(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        """Get timing and optional geometry from the same selected route."""
        ...
