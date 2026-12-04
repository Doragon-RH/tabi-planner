from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.services.routing.contracts import Coordinate, RoutingUnavailable
from app.services.routing.otp import OtpProvider

JST = timezone(timedelta(hours=9))
START = datetime(2027, 4, 1, 9, tzinfo=JST)
POINT = Coordinate(35, 135)
DESTINATION = Coordinate(35.1, 135)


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
    cost = provider.route(POINT, DESTINATION, START)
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
        provider.route(POINT, DESTINATION, START)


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
    assert provider.route(POINT, DESTINATION, START) is None


def test_same_coordinate_has_zero_travel_without_network() -> None:
    def unexpected(*_: object) -> dict[str, Any]:
        raise AssertionError("No network query is required")

    provider = OtpProvider("http://localhost:8080", request=unexpected)
    cost = provider.route(POINT, POINT, START)
    assert cost is not None
    assert cost.duration_seconds == cost.distance_meters == 0


def detail_node(*, start: int = 10, end: int = 40) -> dict[str, Any]:
    def stamp(minute: int) -> str:
        return (START + timedelta(minutes=minute)).astimezone(timezone.utc).isoformat()

    return {
        "start": stamp(start),
        "end": stamp(end),
        "numberOfTransfers": 0,
        "legs": [
            {
                "distance": 1000,
                "mode": "BUS",
                "from": {"name": "Stop A"},
                "to": {"name": "Stop B"},
                "start": {"scheduledTime": stamp(start - 2), "estimated": {"time": stamp(start)}},
                "end": {"scheduledTime": stamp(20), "estimated": None},
                "route": {"shortName": "10", "longName": "Fixture bus"},
                "headsign": "Terminal",
                "interlineWithPreviousLeg": False,
            },
            {
                "distance": 3000,
                "mode": "BUS",
                "from": {"name": "Stop B"},
                "to": {"name": "Stop C"},
                "start": {"scheduledTime": stamp(25), "estimated": None},
                "end": {"scheduledTime": stamp(end), "estimated": None},
                "route": {"shortName": "20", "longName": None},
                "headsign": None,
                "interlineWithPreviousLeg": True,
            },
        ],
    }


def test_selected_earliest_arrival_preserves_segments_and_normalizes_offset() -> None:
    later = detail_node(end=50)
    later["legs"][0]["route"]["longName"] = "Later service"
    chosen = detail_node()
    provider = OtpProvider(
        "http://localhost:8080",
        request=lambda *_: {
            "data": {
                "planConnection": {
                    "edges": [{"node": later}, {"node": chosen}],
                    "routingErrors": [],
                }
            }
        },
    )
    cost = provider.route(POINT, DESTINATION, START)
    assert cost is not None and cost.duration_seconds == 2400
    details = cost.transit_details
    assert details is not None and details.transfers == 0
    assert details.segments[0].route_name == "Fixture bus"
    assert details.segments[0].depart_at == START + timedelta(minutes=10)
    assert details.segments[0].depart_at.utcoffset() == timedelta(hours=9)
    assert details.segments[1].route_name == "20"
    assert details.segments[1].stay_on_board is True
    assert details.segments[1].arrive_at == START + timedelta(minutes=40)


@pytest.mark.parametrize("problem", ["overlap", "incomplete", "too_many", "invalid_transfer"])
def test_bad_optional_segments_do_not_invent_directions_or_discard_cost(problem: str) -> None:
    node = detail_node()
    if problem == "overlap":
        node["legs"][1]["start"]["scheduledTime"] = (START + timedelta(minutes=19)).isoformat()
    elif problem == "incomplete":
        node["legs"] = node["legs"][:1]
    elif problem == "too_many":
        node["legs"] *= 7
    else:
        node["numberOfTransfers"] = 3
    provider = OtpProvider(
        "http://localhost:8080",
        request=lambda *_: {
            "data": {"planConnection": {"edges": [{"node": node}], "routingErrors": []}}
        },
    )
    cost = provider.route(POINT, DESTINATION, START)
    assert cost is not None and cost.duration_seconds == 2400
    assert cost.transit_details is None
