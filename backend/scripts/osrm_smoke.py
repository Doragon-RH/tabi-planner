"""Smoke test against an actual OSRM instance containing only synthetic roads."""

from datetime import UTC, datetime

from app.services.routing.contracts import Coordinate
from app.services.routing.osrm import OsrmProvider


def main() -> None:
    provider = OsrmProvider("http://127.0.0.1:15000")
    start = Coordinate(35.000000, 135.000000)
    end = Coordinate(35.005000, 135.005000)
    route = provider.route(start, end, datetime.now(UTC))
    assert route is not None
    assert route.duration_seconds > 0
    assert route.distance_meters is not None and route.distance_meters > 0
    detailed = provider.route_with_geometry(start, end, datetime.now(UTC))
    assert detailed is not None and detailed.geometry is not None
    assert detailed.duration_seconds == route.duration_seconds
    assert len(detailed.geometry.paths[0].coordinates) >= 2
    matrix = provider.matrix([start, end])
    assert matrix[0][0] is not None and matrix[0][0].duration_seconds == 0
    assert matrix[0][1] is not None and matrix[0][1].duration_seconds > 0
    assert matrix[1][0] is not None
    print("Real OSRM Route/Table smoke passed on synthetic graph")


if __name__ == "__main__":
    main()
