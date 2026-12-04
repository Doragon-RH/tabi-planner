"""Synthetic fixed-stop OTP graph inputs and loopback-only GraphQL smoke test."""

import argparse
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from app.services.routing.contracts import Coordinate, RoutingUnavailable
from app.services.routing.gtfs_service import audit_service_dates
from app.services.routing.otp import OtpProvider

DAY = date(2027, 4, 1)
JST = timezone(timedelta(hours=9))
URL = "http://127.0.0.1:18080"
ORIGIN = Coordinate(35.0, 135.0004)
DESTINATION = Coordinate(35.0, 135.0296)


def prepare(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    # All names, road shapes and schedules below are invented for testing only.
    tables = {
        "agency.txt": (
            "agency_id,agency_name,agency_url,agency_timezone\n"
            "S,Synthetic bus,https://example.test,Asia/Tokyo\n"
        ),
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "A,Synthetic west,35.0,135.0\n"
            "B,Synthetic east,35.0,135.03\n"
        ),
        "routes.txt": (
            "route_id,agency_id,route_short_name,route_long_name,route_type\n"
            "R,S,1,Synthetic express,3\n"
        ),
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign\n"
            "R,regular,T1,Synthetic east\nR,regular,T2,Synthetic east\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "T1,09:10:00,09:10:00,A,1\nT1,09:20:00,09:20:00,B,2\n"
            "T2,10:10:00,10:10:00,A,1\nT2,10:20:00,10:20:00,B,2\n"
        ),
        "calendar.txt": (
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
            "start_date,end_date\nregular,1,1,1,1,1,1,1,20270401,20270403\n"
        ),
        "calendar_dates.txt": "service_id,date,exception_type\nregular,20270402,2\n",
        "feed_info.txt": (
            "feed_publisher_name,feed_publisher_url,feed_lang,feed_version\n"
            "Synthetic fixture,https://example.test,ja,synthetic-v1\n"
        ),
    }
    archive = directory / "synthetic-gtfs.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as out:
        for name, content in tables.items():
            out.writestr(name, content)
    audit = audit_service_dates(archive, (DAY, DAY + timedelta(days=1)))
    assert not audit.issues
    assert [day.active_trip_records for day in audit.days] == [2, 0]

    # Two connected parallel streets and cross streets keep the walking network
    # large enough not to be treated as a single isolated street segment.
    nodes = []
    ways = []
    for row in range(2):
        for column in range(11):
            node = row * 11 + column + 1
            lat = 35.0 + row * 0.002
            lon = 135.0 + column * 0.003
            nodes.append(f'<node id="{node}" lat="{lat:.7f}" lon="{lon:.7f}" version="1"/>')
    paths = [list(range(1, 12)), list(range(12, 23))]
    paths.extend([[column, column + 11] for column in (1, 6, 11)])
    for identity, path in enumerate(paths, 100):
        refs = "".join(f'<nd ref="{node}"/>' for node in path)
        ways.append(
            f'<way id="{identity}" version="1">{refs}'
            '<tag k="highway" v="residential"/>'
            '<tag k="name" v="Synthetic street"/></way>'
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<osm version="0.6" generator="tabi-planner-test">\n'
    )
    (directory / "synthetic.osm").write_text(
        xml + "\n".join([*nodes, *ways]) + "\n</osm>\n", encoding="utf-8"
    )
    config = {
        "transitServiceStart": "2027-04-01",
        "transitServiceEnd": "2027-04-03",
        "transitModelTimeZone": "Asia/Tokyo",
        "islandPruning": {
            "islandWithStopsMaxSize": 0,
            "islandWithoutStopsMaxSize": 0,
        },
    }
    (directory / "build-config.json").write_text(json.dumps(config), encoding="utf-8")


def verify() -> None:
    provider = OtpProvider(URL, timeout=20)
    first = datetime(2027, 4, 1, 9, 0, tzinfo=JST)
    later = first + timedelta(minutes=5)
    arrivals = []
    for departure in (first, later):
        result = provider.route_with_geometry(ORIGIN, DESTINATION, departure)
        assert result is not None and result.duration_seconds > 0
        assert result.transit_details is not None, "Missing actual segment timing"
        buses = [s for s in result.transit_details.segments if s.mode == "BUS"]
        assert len(buses) == 1, "Fixture journey should select the scheduled bus"
        bus = buses[0]
        assert bus.depart_at == first + timedelta(minutes=10)
        assert bus.arrive_at == first + timedelta(minutes=20)
        assert bus.route_name in {"Synthetic express", "1"}
        arrival = departure + timedelta(seconds=result.duration_seconds)
        assert arrival >= bus.arrive_at
        assert result.duration_seconds >= (bus.arrive_at - departure).total_seconds()
        result.transit_details.validate_window(departure, arrival)
        arrivals.append(arrival)
    assert arrivals[0] == arrivals[1], "Both requests must reach the same scheduled journey"

    # The next calendar day is excluded from service by calendar_dates.
    # Walking is still allowed; an unavailable search is not proof of no route.
    try:
        cancelled = provider.route(ORIGIN, DESTINATION, first + timedelta(days=1))
    except RoutingUnavailable:
        print("Excluded service date: engine result inconclusive (not proven unreachable)")
    else:
        assert cancelled is not None, "Fixture streets should remain walkable"
        assert cancelled.transit_details is not None
        assert all(s.mode != "BUS" for s in cancelled.transit_details.segments)
        print("Excluded service date: no scheduled bus in returned itinerary")
    print("Real OTP synthetic GTFS GraphQL, scheduled departure and elapsed-time checks passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare").add_argument("directory", type=Path)
    commands.add_parser("verify")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.directory)
    else:
        verify()


if __name__ == "__main__":
    main()
