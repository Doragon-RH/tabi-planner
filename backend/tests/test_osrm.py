from datetime import UTC, datetime
from typing import Any

import pytest

from app.services.routing.contracts import Coordinate, RoutingUnavailable, TravelCost
from app.services.routing.osrm import OsrmProvider

ORIGIN = Coordinate(35.0, 135.0)
DESTINATION = Coordinate(35.1, 135.1)
DEPARTURE = datetime(2027, 4, 1, tzinfo=UTC)


def provider(data: dict[str, Any], urls: list[str]) -> OsrmProvider:
    def get(url: str, timeout: float) -> dict[str, Any]:
        assert timeout == 15
        urls.append(url)
        return data

    return OsrmProvider("http://localhost:5000", getter=get)


def test_route_uses_longitude_first_and_seconds_meters() -> None:
    urls: list[str] = []
    osrm = provider(
        {"code": "Ok", "routes": [{"duration": 240.5, "distance": 1234}]}, urls
    )
    assert osrm.route(ORIGIN, DESTINATION, DEPARTURE) == TravelCost(240.5, 1234)
    assert "/route/v1/driving/135.0000000,35.0000000;" in urls[0]


def test_unreachable_is_distinct_from_provider_failure() -> None:
    assert provider({"code": "NoRoute"}, []).route(ORIGIN, DESTINATION, DEPARTURE) is None
    with pytest.raises(RoutingUnavailable):
        provider({"code": "NoSegment"}, []).route(ORIGIN, DESTINATION, DEPARTURE)


def test_matrix_is_directed_and_keeps_unreachable_cells() -> None:
    osrm = provider(
        {
            "code": "Ok",
            "durations": [[0, 12], [None, 0]],
            "distances": [[0, 200], [None, 0]],
        },
        [],
    )
    matrix = osrm.matrix([ORIGIN, DESTINATION])
    assert matrix[0][1] == TravelCost(12, 200)
    assert matrix[1][0] is None


def test_invalid_matrix_and_cost_rejected() -> None:
    with pytest.raises(RoutingUnavailable):
        provider({"code": "Ok", "durations": [[0]], "distances": [[0]]}, []).matrix(
            [ORIGIN, DESTINATION]
        )
    with pytest.raises(RoutingUnavailable):
        provider(
            {"code": "Ok", "routes": [{"duration": -1, "distance": 5}]}, []
        ).route(ORIGIN, DESTINATION, DEPARTURE)


def test_coordinate_and_configuration_validation() -> None:
    with pytest.raises(ValueError):
        Coordinate(float("nan"), 135)
    with pytest.raises(ValueError):
        OsrmProvider("file:///tmp/osrm")
