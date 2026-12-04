"""Time-dependent OTP GTFS GraphQL provider."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from math import isfinite
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.services.routing.contracts import (
    MAX_TRANSIT_SEGMENTS,
    Coordinate,
    RoutingUnavailable,
    TransitDetails,
    TransitSegment,
    TravelCost,
)
from app.services.routing.geometry import otp_geometry

GraphqlRequest = Callable[[str, dict[str, Any], float], dict[str, Any]]

QUERY = """
query Journey($origin: PlanLabeledLocationInput!, $destination: PlanLabeledLocationInput!,
              $dateTime: PlanDateTimeInput) {
  planConnection(origin: $origin, destination: $destination, dateTime: $dateTime,
                 first: 8, searchWindow: "PT2H") {
    edges { node {
      start end numberOfTransfers
      legs {
        distance mode from { name } to { name }
        start { scheduledTime estimated { time } }
        end { scheduledTime estimated { time } }
        route { shortName longName }
        headsign interlineWithPreviousLeg
      }
    } }
    routingErrors { code }
  }
}
"""
GEOMETRY_QUERY = QUERY.replace("distance mode", "legGeometry { length points } distance mode")
NO_CONNECTION = {"NO_TRANSIT_CONNECTION", "NO_DIRECT_MODE_CONNECTION"}


def graphql_request(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(2_000_001)
    except (HTTPError, URLError, OSError) as exc:
        raise RoutingUnavailable("OTP request failed") from exc
    if len(raw) > 2_000_000:
        raise RoutingUnavailable("OTP response too large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RoutingUnavailable("OTP response is not JSON") from exc
    if not isinstance(data, dict):
        raise RoutingUnavailable("OTP response is not an object")
    return data


def point(coordinate: Coordinate) -> dict[str, Any]:
    return {
        "location": {
            "coordinate": {
                "latitude": coordinate.latitude,
                "longitude": coordinate.longitude,
            }
        }
    }


def instant(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing itinerary timestamp")
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("timestamp must contain a timezone offset")
    return result


def leg_instant(value: object) -> datetime:
    if not isinstance(value, dict):
        raise ValueError("Missing segment time")
    estimated = value.get("estimated")
    if estimated is not None:
        if not isinstance(estimated, dict):
            raise ValueError("Invalid estimated time")
        return instant(estimated.get("time"))
    return instant(value.get("scheduledTime"))


def optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid transit label")
    value = value.strip()
    return value if value and len(value) <= 120 else None


def place_name(value: object) -> str | None:
    return optional_text(value.get("name")) if isinstance(value, dict) else None


def transit_details(
    node: dict[str, Any], departure: datetime, start: datetime, end: datetime
) -> TransitDetails | None:
    """Keep aggregate route evidence when optional segment evidence is absent or invalid."""
    raw = node.get("legs")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_TRANSIT_SEGMENTS:
        return None
    segments: list[TransitSegment] = []
    try:
        for leg in raw:
            if not isinstance(leg, dict):
                raise ValueError("Invalid segment")
            mode = leg.get("mode")
            if not isinstance(mode, str):
                raise ValueError("Missing segment mode")
            route = leg.get("route")
            name = None
            if isinstance(route, dict):
                name = optional_text(route.get("longName")) or optional_text(route.get("shortName"))
            segments.append(
                TransitSegment(
                    mode=mode,
                    origin=place_name(leg.get("from")),
                    destination=place_name(leg.get("to")),
                    depart_at=leg_instant(leg.get("start")).astimezone(departure.tzinfo),
                    arrive_at=leg_instant(leg.get("end")).astimezone(departure.tzinfo),
                    route_name=name,
                    headsign=optional_text(leg.get("headsign")),
                    stay_on_board=leg.get("interlineWithPreviousLeg"),
                )
            )
        details = TransitDetails(segments=tuple(segments), transfers=node.get("numberOfTransfers"))
        if segments[0].depart_at != start:
            raise ValueError("Segment start differs from itinerary")
        details.validate_window(departure, end)
        return details
    except (ValueError, TypeError, OverflowError):
        return None


def journey_cost(node: dict[str, Any], departure: datetime) -> TravelCost:
    start = instant(node.get("start"))
    end = instant(node.get("end"))
    if start < departure or end < start:
        raise ValueError("inconsistent itinerary times")
    # Include waiting at the origin, not merely the vehicle's itinerary duration.
    duration = (end - departure).total_seconds()
    legs = node.get("legs")
    distance: float | None = None
    if isinstance(legs, list) and legs:
        distances: list[float] = []
        for leg in legs:
            value = leg.get("distance") if isinstance(leg, dict) else None
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not isfinite(value)
                or value < 0
            ):
                break
            distances.append(float(value))
        else:
            distance = sum(distances, 0.0)
    return TravelCost(duration, distance, transit_details(node, departure, start, end))


class OtpProvider:
    def __init__(
        self,
        base_url: str,
        *,
        request: GraphqlRequest = graphql_request,
        timeout: float = 20,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or timeout <= 0
        ):
            raise ValueError("invalid OTP configuration")
        self._url = base_url.rstrip("/") + "/otp/gtfs/v1"
        self._request = request
        self._timeout = timeout

    def route(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        return self._route(origin, destination, departure, include_geometry=False)

    def route_with_geometry(
        self, origin: Coordinate, destination: Coordinate, departure: datetime
    ) -> TravelCost | None:
        return self._route(origin, destination, departure, include_geometry=True)

    def _route(
        self,
        origin: Coordinate,
        destination: Coordinate,
        departure: datetime,
        *,
        include_geometry: bool,
    ) -> TravelCost | None:
        if departure.utcoffset() is None:
            raise ValueError("departure must be timezone-aware")
        if origin == destination:
            return TravelCost(0, 0)
        payload = {
            "query": GEOMETRY_QUERY if include_geometry else QUERY,
            "variables": {
                "origin": point(origin),
                "destination": point(destination),
                "dateTime": {"earliestDeparture": departure.isoformat()},
            },
        }
        result = self._request(self._url, payload, self._timeout)
        if result.get("errors"):
            raise RoutingUnavailable("OTP GraphQL error")
        try:
            plan = result["data"]["planConnection"]
            edges = plan["edges"]
            errors = plan["routingErrors"]
            if not isinstance(edges, list) or not isinstance(errors, list):
                raise ValueError("invalid plan response")
            codes = {error["code"] for error in errors}
            if edges:
                costs = [(journey_cost(edge["node"], departure), edge["node"]) for edge in edges]
                cost, node = min(costs, key=lambda item: item[0].duration_seconds)
                if include_geometry:
                    return replace(cost, geometry=otp_geometry(node.get("legs")))
                return cost
            # Only explicit absence of both connection modes is a known no-route result.
            if codes == NO_CONNECTION:
                return None
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise RoutingUnavailable("invalid OTP itinerary response") from exc
        raise RoutingUnavailable("OTP data coverage or search result is inconclusive")
