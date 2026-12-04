"""OSRM adapter. No public demo endpoint or network request at import time."""

import json
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost
from app.services.routing.geometry import osrm_geometry

JsonGetter = Callable[[str, float], dict[str, Any]]


def get_json(url: str, timeout: float) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(4_000_001)
    except HTTPError as exc:
        # OSRM can return a structured NoRoute / NoTable error with HTTP 400.
        if exc.code != 400:
            raise RoutingUnavailable(f"OSRM HTTP {exc.code}") from exc
        with exc:
            raw = exc.read(4_000_001)
    except (URLError, OSError) as exc:
        raise RoutingUnavailable("OSRM request failed") from exc
    if len(raw) > 4_000_000:
        raise RoutingUnavailable("OSRM response too large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RoutingUnavailable("OSRM returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise RoutingUnavailable("OSRM response must be an object")
    return data


def coordinate_string(points: Sequence[Coordinate]) -> str:
    return ";".join(f"{p.longitude:.7f},{p.latitude:.7f}" for p in points)


def parse_cost(duration: object, distance: object) -> TravelCost:
    if (
        not isinstance(duration, (int, float))
        or isinstance(duration, bool)
        or (
            distance is not None
            and (not isinstance(distance, (int, float)) or isinstance(distance, bool))
        )
    ):
        raise RoutingUnavailable("OSRM returned invalid travel cost")
    try:
        return TravelCost(float(duration), None if distance is None else float(distance))
    except (ValueError, TypeError, OverflowError) as exc:
        raise RoutingUnavailable("OSRM returned invalid travel cost") from exc


class OsrmProvider:
    """Static driving estimates. Departure-time traffic is not modeled by OSRM."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15.0,
        getter: JsonGetter = get_json,
        max_points: int = 100,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("OSRM base URL must be an HTTP(S) service URL")
        if timeout <= 0 or max_points < 2:
            raise ValueError("invalid OSRM limits")
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._getter = getter
        self._max_points = max_points

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        return self._route(origin, destination, include_geometry=False)

    def route_with_geometry(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        return self._route(origin, destination, include_geometry=True)

    def _route(
        self, origin: Coordinate, destination: Coordinate, *, include_geometry: bool
    ) -> TravelCost | None:
        points = coordinate_string([origin, destination])
        options = (
            "overview=simplified&geometries=geojson&steps=false"
            if include_geometry
            else "overview=false&steps=false"
        )
        url = f"{self._base_url}/route/v1/driving/{points}?{options}"
        data = self._getter(url, self._timeout)
        if data.get("code") == "NoRoute":
            return None
        routes = data.get("routes")
        if data.get("code") != "Ok" or not isinstance(routes, list) or not routes:
            raise RoutingUnavailable("OSRM did not return a route")
        route = routes[0]
        if not isinstance(route, dict):
            raise RoutingUnavailable("OSRM returned malformed route")
        cost = parse_cost(route.get("duration"), route.get("distance"))
        return TravelCost(
            cost.duration_seconds,
            cost.distance_meters,
            geometry=osrm_geometry(route.get("geometry")) if include_geometry else None,
        )

    def matrix(self, points: Sequence[Coordinate]) -> tuple[tuple[TravelCost | None, ...], ...]:
        size = len(points)
        if not 2 <= size <= self._max_points:
            raise ValueError("invalid OSRM matrix size")
        locations = coordinate_string(points)
        url = f"{self._base_url}/table/v1/driving/{locations}?annotations=duration,distance"
        data = self._getter(url, self._timeout)
        durations = data.get("durations")
        distances = data.get("distances")
        if (
            data.get("code") != "Ok"
            or not isinstance(durations, list)
            or not isinstance(distances, list)
            or len(durations) != size
            or len(distances) != size
        ):
            raise RoutingUnavailable("OSRM did not return a valid matrix")
        result: list[tuple[TravelCost | None, ...]] = []
        for duration_row, distance_row in zip(durations, distances, strict=True):
            if (
                not isinstance(duration_row, list)
                or not isinstance(distance_row, list)
                or len(duration_row) != size
                or len(distance_row) != size
            ):
                raise RoutingUnavailable("OSRM returned malformed matrix rows")
            row: list[TravelCost | None] = []
            for duration, distance in zip(duration_row, distance_row, strict=True):
                if duration is None:
                    if distance is not None:
                        raise RoutingUnavailable("OSRM returned inconsistent matrix cells")
                    row.append(None)
                else:
                    row.append(parse_cost(duration, distance))
            result.append(tuple(row))
        return tuple(result)
