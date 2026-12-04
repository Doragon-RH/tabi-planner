"""Time-dependent OTP GTFS GraphQL provider."""

import json
from collections.abc import Callable
from datetime import datetime
from math import isfinite
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost

GraphqlRequest = Callable[[str, dict[str, Any], float], dict[str, Any]]

QUERY = """
query Journey($origin: PlanLabeledLocationInput!, $destination: PlanLabeledLocationInput!,
              $dateTime: PlanDateTimeInput) {
  planConnection(origin: $origin, destination: $destination, dateTime: $dateTime,
                 first: 8, searchWindow: "PT2H") {
    edges { node { start end legs { distance } } }
    routingErrors { code }
  }
}
"""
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
    return TravelCost(duration, distance)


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
        if departure.utcoffset() is None:
            raise ValueError("departure must be timezone-aware")
        if origin == destination:
            return TravelCost(0, 0)
        payload = {
            "query": QUERY,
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
                costs = [journey_cost(edge["node"], departure) for edge in edges]
                return min(costs, key=lambda cost: cost.duration_seconds)
            # Only explicit absence of both connection modes is a known no-route result.
            if codes == NO_CONNECTION:
                return None
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise RoutingUnavailable("invalid OTP itinerary response") from exc
        raise RoutingUnavailable("OTP data coverage or search result is inconclusive")
