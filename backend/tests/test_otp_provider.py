from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.services.routing.contracts import Coordinate, RoutingUnavailable
from app.services.routing.otp import OtpProvider

JST = timezone(timedelta(hours=9))
START = datetime(2027, 4, 1, 9, tzinfo=JST)
POINT = Coordinate(35, 135)


def test_travel_cost_includes_initial_wait_and_transfer() -> None:
    def request(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert url == "http://localhost:8080/otp/gtfs/v1"
        assert payload["variables"]["dateTime"]["earliestDeparture"] == START.isoformat()
        return {
            "data": {
                "planConnection": {
                    "edges": [
                        {
                            "node": {
                                "start": "2027-04-01T09:15:00+09:00",
                                "end": "2027-04-01T10:00:00+09:00",
                                "legs": [{"distance": 1000}, {"distance": 3000}],
                            }
                        },
                        {
                            "node": {
                                "start": "2027-04-01T09:10:00+09:00",
                                "end": "2027-04-01T09:45:00+09:00",
                                "legs": [{"distance": 800}, {"distance": 2500}],
                            }
                        },
                    ],
                    "routingErrors": [],
                }
            }
        }

    provider = OtpProvider("http://localhost:8080", request=request)
    cost = provider.route(POINT, POINT, START)
    assert cost is not None
    assert cost.duration_seconds == 2700
    assert cost.distance_meters == 3300


@pytest.mark.parametrize(
    "code", ["OUTSIDE_SERVICE_PERIOD", "OUTSIDE_BOUNDS", "NO_TRANSIT_CONNECTION_IN_SEARCH_WINDOW"]
)
def test_missing_data_or_search_window_is_not_no_route(code: str) -> None:
    provider = OtpProvider(
        "http://localhost:8080",
        request=lambda *_: {
            "data": {"planConnection": {"edges": [], "routingErrors": [{"code": code}]}}
        },
    )
    with pytest.raises(RoutingUnavailable):
        provider.route(POINT, POINT, START)


def test_explicit_absence_of_both_modes() -> None:
    provider = OtpProvider(
        "http://localhost:8080",
        request=lambda *_: {
            "data": {
                "planConnection": {
                    "edges": [],
                    "routingErrors": [
                        {"code": "NO_TRANSIT_CONNECTION"},
                        {"code": "NO_DIRECT_MODE_CONNECTION"},
                    ],
                }
            }
        },
    )
    assert provider.route(POINT, POINT, START) is None
