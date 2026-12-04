from datetime import UTC, datetime
from typing import Any

import pytest

from app.services.routing.contracts import Coordinate
from app.services.routing.geometry import decode_polyline, osrm_geometry, otp_geometry
from app.services.routing.osrm import OsrmProvider
from app.services.routing.otp import OtpProvider

ENCODED = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
POINTS = ((-120.2, 38.5), (-120.95, 40.7), (-126.453, 43.252))
START = Coordinate(38.5, -120.2)
END = Coordinate(43.252, -126.453)
DEPARTURE = datetime(2027, 4, 1, 9, tzinfo=UTC)


def test_polyline_precision_and_coordinate_order() -> None:
    assert decode_polyline(ENCODED) == POINTS
    for bad in ("", "?", "?????_", "?", " " + ENCODED, ENCODED + "_", "?" * 2402):
        with pytest.raises(ValueError):
            decode_polyline(bad)


def test_osrm_geometry_is_strict_and_optional() -> None:
    raw = {"type": "LineString", "coordinates": [[135, 35], [135.1, 35.1]]}
    valid = osrm_geometry(raw)
    assert valid is not None
    assert valid.paths[0].coordinates == ((135, 35), (135.1, 35.1))
    for coordinates in (
        [[135, 35]],
        [[True, 35], [135.1, 35.1]],
        [["135", 35], [135.1, 35.1]],
        [[135, 35], [181, 35]],
        [[135, 35], [135, 86]],
        [[135, 35, 0], [135.1, 35.1, 0]],
        [[135, 35]] * 1201,
    ):
        assert osrm_geometry({"type": "LineString", "coordinates": coordinates}) is None
    assert osrm_geometry({"type": "MultiLineString", "coordinates": []}) is None


def test_osrm_uses_geometry_only_for_evidence_request() -> None:
    urls: list[str] = []

    def get(url: str, timeout: float) -> dict[str, Any]:
        urls.append(url)
        return {
            "code": "Ok",
            "routes": [
                {
                    "duration": 120,
                    "distance": 300,
                    "geometry": {"type": "LineString", "coordinates": [[135, 35], [135.1, 35.1]]},
                }
            ],
        }

    provider = OsrmProvider("http://localhost:5000", getter=get)
    basic = provider.route(START, END, DEPARTURE)
    detailed = provider.route_with_geometry(START, END, DEPARTURE)
    assert basic is not None and basic.geometry is None
    assert detailed is not None and detailed.geometry is not None
    assert basic.duration_seconds == detailed.duration_seconds == 120
    assert "overview=false" in urls[0]
    assert "overview=simplified&geometries=geojson" in urls[1]


def test_otp_never_bridges_missing_paths_and_validates_point_counts() -> None:
    first = {"mode": "WALK", "legGeometry": {"length": 3, "points": ENCODED}}
    second = {"mode": "RAIL", "legGeometry": {"length": 3, "points": ENCODED}}
    shape = otp_geometry([first, second])
    assert shape is not None
    assert [p.mode for p in shape.paths] == ["WALK", "RAIL"]
    assert shape.paths[0].coordinates == POINTS
    assert otp_geometry([first, {"mode": "RAIL"}]) is None
    wrong_length = {**second, "legGeometry": {"length": 4, "points": ENCODED}}
    assert otp_geometry([first, wrong_length]) is None


def test_otp_shape_belongs_to_same_earliest_arrival_itinerary() -> None:
    queries: list[str] = []

    def request(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        queries.append(body["query"])
        return {
            "data": {
                "planConnection": {
                    "edges": [
                        {
                            "node": {
                                "start": "2027-04-01T09:00:00Z",
                                "end": "2027-04-01T09:40:00Z",
                                "legs": [
                                    {
                                        "distance": 1000,
                                        "mode": "BUS",
                                        "legGeometry": {"points": ENCODED, "length": 3},
                                    }
                                ],
                            }
                        },
                        {
                            "node": {
                                "start": "2027-04-01T09:00:00Z",
                                "end": "2027-04-01T09:20:00Z",
                                "legs": [
                                    {
                                        "distance": 500,
                                        "mode": "RAIL",
                                        "legGeometry": {"points": ENCODED, "length": 3},
                                    }
                                ],
                            }
                        },
                    ],
                    "routingErrors": [],
                }
            }
        }

    provider = OtpProvider("http://localhost:8080", request=request)
    basic = provider.route(START, END, DEPARTURE)
    detailed = provider.route_with_geometry(START, END, DEPARTURE)
    assert basic is not None and basic.geometry is None
    assert detailed is not None and detailed.geometry is not None
    assert detailed.duration_seconds == basic.duration_seconds == 1200
    assert detailed.distance_meters == basic.distance_meters == 500
    assert detailed.geometry.paths[0].mode == "RAIL"
    assert "legGeometry" not in queries[0]
    assert "legGeometry" in queries[1]
