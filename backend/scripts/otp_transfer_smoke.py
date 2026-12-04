"""Exercise a synthetic bus-to-rail transfer using the actual local OTP engine."""

import argparse
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from app.services.routing.contracts import Coordinate, RoutingUnavailable
from app.services.routing.gtfs_service import audit_service_dates
from app.services.routing.otp import OtpProvider
from scripts.otp_smoke import DAY, JST, URL, prepare

ORIGIN = Coordinate(35.0, 135.0004)
DESTINATION = Coordinate(35.0, 135.0596)


def prepare_transfer(directory: Path) -> None:
    # Reuse the invented calendar and street topology, but make a separate graph.
    prepare(directory)
    osm_path = directory / "synthetic.osm"
    osm = ElementTree.parse(osm_path)
    for node in osm.getroot().findall("node"):
        lon = float(node.attrib["lon"])
        node.set("lon", f"{135 + 2 * (lon - 135):.7f}")
    osm.write(osm_path, encoding="utf-8", xml_declaration=True)

    feed = directory / "synthetic-gtfs.zip"
    with ZipFile(feed) as archive:
        tables = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    tables.update(
        {
            "stops.txt": (
                "stop_id,stop_name,stop_lat,stop_lon\n"
                "A,Synthetic west,35.0,135.0\n"
                "M,Synthetic interchange,35.0,135.03\n"
                "B,Synthetic east,35.0,135.06\n"
            ),
            "routes.txt": (
                "route_id,agency_id,route_short_name,route_long_name,route_type\n"
                "BUS,S,B1,Synthetic feeder bus,3\n"
                "RAIL,S,R1,Synthetic railway,2\n"
            ),
            "trips.txt": (
                "route_id,service_id,trip_id,trip_headsign\n"
                "BUS,regular,B1,Synthetic interchange\n"
                "RAIL,regular,R1,Synthetic east\n"
                "BUS,regular,B2,Synthetic interchange\n"
                "RAIL,regular,R2,Synthetic east\n"
            ),
            "stop_times.txt": (
                "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                "B1,09:06:00,09:06:00,A,1\nB1,09:12:00,09:12:00,M,2\n"
                "R1,09:19:00,09:19:00,M,1\nR1,09:24:00,09:24:00,B,2\n"
                "B2,09:36:00,09:36:00,A,1\nB2,09:42:00,09:42:00,M,2\n"
                "R2,09:49:00,09:49:00,M,1\nR2,09:54:00,09:54:00,B,2\n"
            ),
        }
    )
    with ZipFile(feed, "w", compression=ZIP_DEFLATED) as archive:
        for name, value in tables.items():
            archive.writestr(name, value)
    report = audit_service_dates(feed, (DAY, DAY + timedelta(days=1)))
    assert not report.issues
    assert [day.active_trip_records for day in report.days] == [4, 0]


def verify_transfer() -> None:
    provider = OtpProvider(URL, timeout=20)
    start = datetime(2027, 4, 1, 9, 0, tzinfo=JST)
    arrivals = []
    for departure in (start, start + timedelta(minutes=2)):
        result = provider.route_with_geometry(ORIGIN, DESTINATION, departure)
        assert result is not None
        details = result.transit_details
        assert details is not None and details.transfers == 1, result
        movement = [s for s in details.segments if s.mode in {"BUS", "RAIL"}]
        assert [s.mode for s in movement] == ["BUS", "RAIL"]
        bus, rail = movement
        assert bus.route_name in {"B1", "Synthetic feeder bus"}
        assert rail.route_name in {"R1", "Synthetic railway"}
        assert bus.depart_at == start + timedelta(minutes=6)
        assert bus.arrive_at == start + timedelta(minutes=12)
        assert rail.depart_at == start + timedelta(minutes=19)
        assert rail.arrive_at == start + timedelta(minutes=24)
        assert rail.depart_at - bus.arrive_at == timedelta(minutes=7)
        assert rail.stay_on_board is False
        arrival = departure + timedelta(seconds=result.duration_seconds)
        assert arrival >= rail.arrive_at
        details.validate_window(departure, arrival)
        assert result.geometry is not None
        assert {"BUS", "RAIL"} <= {p.mode for p in result.geometry.paths}
        arrivals.append(arrival)
    assert arrivals[0] == arrivals[1]

    # A query after the first bus leaves cannot return the same connection.
    missed = start + timedelta(minutes=7)
    result = provider.route(ORIGIN, DESTINATION, missed)
    assert result is not None
    assert missed + timedelta(seconds=result.duration_seconds) > arrivals[0]
    if result.transit_details is not None:
        assert all(
            not (s.mode == "BUS" and s.depart_at == start + timedelta(minutes=6))
            for s in result.transit_details.segments
        )
    # The next service date is explicitly removed from the fixture.
    try:
        closed = provider.route(ORIGIN, DESTINATION, start + timedelta(days=1))
    except RoutingUnavailable:
        print("Removed service day: result inconclusive, not a proven no-route")
    else:
        assert closed is not None and closed.transit_details is not None
        assert all(s.mode not in {"BUS", "RAIL"} for s in closed.transit_details.segments)
    print("Real OTP bus-to-rail transfer, seven-minute gap, geometry and missed-service checks passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare").add_argument("directory", type=Path)
    commands.add_parser("verify")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare_transfer(args.directory)
    else:
        verify_transfer()


if __name__ == "__main__":
    main()
