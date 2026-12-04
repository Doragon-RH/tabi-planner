"""Prepare reviewed local GTFS/OSM inputs and verify scheduled bus legs on local OTP."""

import argparse
import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import urlsplit
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from app.services.places.catalog import distance_km
from app.services.routing.contracts import Coordinate, RoutingUnavailable, TransitSegment
from app.services.routing.gtfs_service import (
    WEEKDAYS,
    audit_service_dates,
    gtfs_time,
    rows,
    service_date,
)
from app.services.routing.otp import OtpProvider
from scripts.regional_osm import PbfProvenance
from scripts.regional_pbf import MAX_CUT_BYTES, MAX_PARENT_BYTES, checked_size, file_hash, osmium

MAX_FEED_BYTES = 20_000_000
MAX_EXPANDED_BYTES = 100_000_000
MAX_ROWS = 100_000
MARGIN = 0.02
MAX_SPAN = 0.3
MAX_PROBES = 6
JST = ZoneInfo("Asia/Tokyo")
LOCAL_OTP = "http://127.0.0.1:18080"


def reviewed_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or len(value) > 1000
    ):
        raise ValueError("Public reviewed HTTPS source URL required")
    return value


def check_archive(path: Path) -> None:
    checked_size(path, MAX_FEED_BYTES)
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 50
            or len({entry.filename for entry in entries}) != len(entries)
            or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES
            or any(not re.fullmatch(r"[a-z_]+\.txt", entry.filename) for entry in entries)
        ):
            raise ValueError("Unsupported regional GTFS archive contents")


@dataclass(frozen=True)
class Stop:
    name: str
    point: Coordinate


@dataclass(frozen=True)
class Call:
    stop_id: str
    sequence: int
    arrival: int | None
    departure: int | None
    pickup: bool
    dropoff: bool


@dataclass(frozen=True)
class Schedule:
    route: str
    labels: frozenset[str]
    calls: tuple[Call, ...]


@dataclass(frozen=True)
class Probe:
    origin: str
    destination: str
    departure: int
    route: str


def read_stops(archive: ZipFile) -> dict[str, Stop]:
    stops = {}
    for row in rows(
        archive,
        "stops.txt",
        ("stop_id",),
        MAX_ROWS,
        optional=("stop_name", "stop_lat", "stop_lon", "location_type"),
    ):
        if row["stop_lat"] and row["stop_lon"]:
            stops[row["stop_id"]] = Stop(
                row["stop_name"].strip(),
                Coordinate(float(row["stop_lat"]), float(row["stop_lon"])),
            )
    return stops


def envelope(archive: ZipFile) -> tuple[float, float, float, float]:
    # Include shape vertices as well as stops; a bus route can leave the stop bounding box.
    points = [stop.point for stop in read_stops(archive).values()]
    if "shapes.txt" in archive.namelist():
        for row in rows(archive, "shapes.txt", ("shape_pt_lat", "shape_pt_lon"), MAX_ROWS):
            points.append(Coordinate(float(row["shape_pt_lat"]), float(row["shape_pt_lon"])))
    if not points:
        raise ValueError("No usable regional coordinates")
    west = min(point.longitude for point in points) - MARGIN
    east = max(point.longitude for point in points) + MARGIN
    south = min(point.latitude for point in points) - MARGIN
    north = max(point.latitude for point in points) + MARGIN
    if (
        not -180 <= west < east <= 180
        or not -85 <= south < north <= 85
        or east - west > MAX_SPAN
        or north - south > MAX_SPAN
    ):
        raise ValueError("Feed is outside the bounded regional extraction scope")
    return west, south, east, north


def active_services(archive: ZipFile, day: date) -> set[str]:
    # Called only after the existing full service-date audit succeeded.
    active: set[str] = set()
    if "calendar.txt" in archive.namelist():
        fields = ("service_id", "start_date", "end_date", *WEEKDAYS)
        for row in rows(archive, "calendar.txt", fields, MAX_ROWS):
            if (
                service_date(row["start_date"]) <= day <= service_date(row["end_date"])
                and row[WEEKDAYS[day.weekday()]] == "1"
            ):
                active.add(row["service_id"])
    if "calendar_dates.txt" in archive.namelist():
        for row in rows(
            archive, "calendar_dates.txt", ("service_id", "date", "exception_type"), MAX_ROWS
        ):
            if service_date(row["date"]) == day:
                if row["exception_type"] == "1":
                    active.add(row["service_id"])
                else:
                    active.discard(row["service_id"])
    return active


def read_schedules(archive: ZipFile, day: date) -> tuple[dict[str, Stop], tuple[Schedule, ...]]:
    stops = read_stops(archive)
    active = active_services(archive, day)
    labels = {}
    for row in rows(
        archive,
        "routes.txt",
        ("route_id", "route_type"),
        MAX_ROWS,
        optional=("route_long_name", "route_short_name"),
    ):
        if row["route_type"] == "3":
            labels[row["route_id"]] = frozenset(
                name.strip()
                for name in (row["route_short_name"], row["route_long_name"])
                if name.strip()
            )
    trips = {
        row["trip_id"]: row["route_id"]
        for row in rows(archive, "trips.txt", ("trip_id", "service_id", "route_id"), MAX_ROWS)
        if row["service_id"] in active and labels.get(row["route_id"])
    }
    if "frequencies.txt" in archive.namelist():
        raise ValueError("Frequency-based bus probes require a separate verifier")
    calls: dict[str, list[Call]] = {trip: [] for trip in trips}
    for row in rows(
        archive,
        "stop_times.txt",
        ("trip_id", "stop_id", "stop_sequence"),
        MAX_ROWS,
        optional=("arrival_time", "departure_time", "pickup_type", "drop_off_type"),
    ):
        trip = row["trip_id"]
        if trip in calls:
            calls[trip].append(
                Call(
                    row["stop_id"],
                    int(row["stop_sequence"]),
                    gtfs_time(row["arrival_time"]) if row["arrival_time"] else None,
                    gtfs_time(row["departure_time"]) if row["departure_time"] else None,
                    row["pickup_type"] in {"", "0"},
                    row["drop_off_type"] in {"", "0"},
                )
            )
    return stops, tuple(
        Schedule(
            trips[trip],
            labels[trips[trip]],
            tuple(sorted(calls[trip], key=lambda call: call.sequence)),
        )
        for trip in sorted(trips)
    )


def choose_probes(stops: dict[str, Stop], schedules: tuple[Schedule, ...]) -> tuple[Probe, ...]:
    # Straight-line distance only prioritizes probes, never becomes a route estimate.
    ranked: list[tuple[float, Probe]] = []
    for schedule in schedules:
        step = max(1, len(schedule.calls) // 10)
        sampled = (*schedule.calls[:-1:step], schedule.calls[-1])
        for i, origin in enumerate(sampled[:-1]):
            if not origin.pickup or origin.departure is None:
                continue
            if not 7 * 3600 <= origin.departure <= 19 * 3600:
                continue
            for target in sampled[i + 1 :]:
                if not target.dropoff or target.arrival is None:
                    continue
                seconds = target.arrival - origin.departure
                if not 0 < seconds <= 3600 or origin.stop_id == target.stop_id:
                    continue
                a, b = stops[origin.stop_id].point, stops[target.stop_id].point
                distance = distance_km((a.latitude, a.longitude), (b.latitude, b.longitude))
                advantage = distance * 1000 / 1.4 - seconds - 300
                if distance >= 1.2 and advantage >= 120:
                    ranked.append(
                        (
                            advantage,
                            Probe(
                                origin.stop_id,
                                target.stop_id,
                                origin.departure - 300,
                                schedule.route,
                            ),
                        )
                    )
    ranked.sort(key=lambda item: -item[0])
    probes: list[Probe] = []
    seen: set[tuple[str, str]] = set()
    for _, probe in ranked:
        key = (probe.origin, probe.destination)
        if key not in seen:
            probes.append(probe)
            seen.add(key)
        if len(probes) == MAX_PROBES:
            break
    if not probes:
        raise ValueError("No eligible fixed-schedule regional bus probes")
    return tuple(probes)


def matches_bus(
    segment: TransitSegment,
    day: date,
    stops: dict[str, Stop],
    schedules: tuple[Schedule, ...],
) -> bool:
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=JST)
    departed = (segment.depart_at - midnight).total_seconds()
    arrived = (segment.arrive_at - midnight).total_seconds()
    for schedule in schedules:
        if segment.route_name not in schedule.labels:
            continue
        boarded = False
        for call in schedule.calls:
            name = stops[call.stop_id].name
            if (
                boarded and call.dropoff and name == segment.destination and call.arrival == arrived
            ):
                return True
            if call.pickup and name == segment.origin and call.departure == departed:
                boarded = True
    return False


def prepare(
    parent: Path,
    feed: Path,
    directory: Path,
    dates: tuple[date, ...],
    *,
    osm_source: str | None,
    gtfs_source: str | None,
    gtfs_license: str | None,
    synthetic: bool,
) -> dict[str, Any]:
    if directory.exists():
        raise FileExistsError("Choose a new regional OTP directory")
    if synthetic:
        if any((osm_source, gtfs_source, gtfs_license)):
            raise ValueError("Synthetic inputs must not claim public provenance")
    elif not osm_source or not gtfs_source or not gtfs_license:
        raise ValueError("Review and record both source URLs and GTFS license evidence")
    else:
        reviewed_url(osm_source)
        reviewed_url(gtfs_source)
        if not gtfs_license.strip() or len(gtfs_license) > 1000:
            raise ValueError("Invalid GTFS license evidence")
    size = checked_size(parent, MAX_PARENT_BYTES)
    digest = file_hash(parent)
    generator = osmium("fileinfo", "-g", "header.option.generator", str(parent), capture=True)
    if (generator == "tabi-planner-test") != synthetic:
        raise ValueError("Synthetic PBF requires explicit fixture mode")
    provenance = PbfProvenance(
        osmium(
            "fileinfo",
            "-g",
            "header.option.osmosis_replication_timestamp",
            str(parent),
            capture=True,
        ),
        osm_source,
        digest,
        size,
        osmium("--version", capture=True).splitlines()[0],
        synthetic,
    )
    check_archive(feed)
    with TemporaryDirectory(prefix="tabi-otp-inputs-") as temporary:
        stage = Path(temporary)
        archive_path = stage / "regional-gtfs.zip"
        shutil.copyfile(feed, archive_path)
        check_archive(archive_path)
        audit = audit_service_dates(archive_path, dates, max_rows=MAX_ROWS)
        if audit.issues or audit.agency_timezones != ("Asia/Tokyo",):
            raise ValueError("Regional GTFS audit failed or timezone is unsupported")
        active = [day.service_date for day in audit.days if day.status == "scheduled_trips_present"]
        if not active or audit.declared_start is None or audit.declared_end is None:
            raise ValueError("No audited scheduled service in the requested window")
        if any(day.status == "outside_declared_span" for day in audit.days):
            raise ValueError("Requested regional graph dates exceed the feed span")
        probe_day = active[0]
        with ZipFile(archive_path) as archive:
            bounds = envelope(archive)
            stops, schedules = read_schedules(archive, probe_day)
            probes = choose_probes(stops, schedules)
        cut = stage / "regional.osm.pbf"
        osmium(
            "extract",
            "-b",
            ",".join(f"{value:.7f}" for value in bounds),
            "--strategy",
            "smart",
            "-S",
            "types=restriction",
            str(parent),
            "-o",
            str(cut),
        )
        checked_size(cut, MAX_CUT_BYTES)
        osmium("check-refs", str(cut))
        if checked_size(parent, MAX_PARENT_BYTES) != size or file_hash(parent) != digest:
            raise ValueError("Parent PBF changed during extraction")
        config: dict[str, Any] = {
            "transitServiceStart": str(max(audit.declared_start, min(dates) - timedelta(days=1))),
            "transitServiceEnd": str(min(audit.declared_end, max(dates) + timedelta(days=1))),
            "transitModelTimeZone": "Asia/Tokyo",
        }
        if synthetic:
            config["islandPruning"] = {
                "islandWithStopsMaxSize": 0,
                "islandWithoutStopsMaxSize": 0,
            }
        report = {
            "synthetic": synthetic,
            "pbf": asdict(provenance),
            "cut_sha256": file_hash(cut),
            "cut_bytes": cut.stat().st_size,
            "gtfs_source_url": gtfs_source,
            "gtfs_license_evidence": gtfs_license,
            "gtfs_sha256": file_hash(archive_path),
            "bbox_west_south_east_north": bounds,
            "service_audit": asdict(audit),
            "probe_day": probe_day.isoformat(),
            "probes": [asdict(probe) for probe in probes],
            "independent_road_coverage_verified": False,
        }
        (stage / "build-config.json").write_text(json.dumps(config), encoding="utf-8")
        (stage / "input-report.json").write_text(
            json.dumps(report, ensure_ascii=False, default=str, indent=2), encoding="utf-8"
        )
        directory.mkdir(parents=True, exist_ok=False)
        try:
            for path in stage.iterdir():
                shutil.move(str(path), str(directory / path.name))
        except BaseException:
            shutil.rmtree(directory)
            raise
    return report


def verify(directory: Path) -> dict[str, Any]:
    report = json.loads((directory / "input-report.json").read_text(encoding="utf-8"))
    feed = directory / "regional-gtfs.zip"
    check_archive(feed)
    if (
        file_hash(feed) != report["gtfs_sha256"]
        or file_hash(directory / "regional.osm.pbf") != report["cut_sha256"]
    ):
        raise ValueError("Regional OTP graph inputs changed")
    day = date.fromisoformat(report["probe_day"])
    audit = audit_service_dates(feed, (day,), max_rows=MAX_ROWS)
    if audit.issues or audit.days[0].status != "scheduled_trips_present":
        raise ValueError("Probe day is no longer valid")
    with ZipFile(feed) as archive:
        stops, schedules = read_schedules(archive, day)
    probes = choose_probes(stops, schedules)
    provider = OtpProvider(LOCAL_OTP, timeout=20)
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=JST)
    checks = []
    for probe in probes:
        departure = midnight + timedelta(seconds=probe.departure)
        check: dict[str, Any] = {
            "origin": stops[probe.origin].name,
            "destination": stops[probe.destination].name,
            "query_departure": departure.isoformat(),
            "verified_bus": False,
        }
        try:
            result = provider.route_with_geometry(
                stops[probe.origin].point, stops[probe.destination].point, departure
            )
        except RoutingUnavailable:
            check["status"] = "routing_unavailable"
        else:
            if result is None or result.transit_details is None:
                check["status"] = "no_verified_transit_details"
            else:
                buses = [s for s in result.transit_details.segments if s.mode == "BUS"]
                check["duration_seconds"] = result.duration_seconds
                check["bus_segments"] = [s.model_dump(mode="json") for s in buses]
                check["geometry_available"] = result.geometry is not None
                check["verified_bus"] = (
                    bool(buses)
                    and all(matches_bus(bus, day, stops, schedules) for bus in buses)
                    and result.geometry is not None
                )
                check["status"] = "verified" if check["verified_bus"] else "unverified"
        checks.append(check)
    return {
        "synthetic": report["synthetic"],
        "probe_day": day.isoformat(),
        "gtfs_sha256": report["gtfs_sha256"],
        "cut_sha256": report["cut_sha256"],
        "checks": checks,
        "passed": any(check["verified_bus"] for check in checks),
        "real_world_accuracy_verified": False,
        "full_network_coverage_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare")
    setup.add_argument("--pbf", type=Path, required=True)
    setup.add_argument("--feed", type=Path, required=True)
    setup.add_argument("--directory", type=Path, required=True)
    setup.add_argument("--date", action="append", type=date.fromisoformat, required=True)
    setup.add_argument("--osm-source-url")
    setup.add_argument("--gtfs-source-url")
    setup.add_argument("--gtfs-license-evidence")
    setup.add_argument("--synthetic-fixture", action="store_true")
    commands.add_parser("verify").add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        report = prepare(
            args.pbf.resolve(strict=True),
            args.feed.resolve(strict=True),
            args.directory,
            tuple(args.date),
            osm_source=args.osm_source_url,
            gtfs_source=args.gtfs_source_url,
            gtfs_license=args.gtfs_license_evidence,
            synthetic=args.synthetic_fixture,
        )
        print(json.dumps(report, ensure_ascii=False, default=str, indent=2))
        return 0
    report = verify(args.directory)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
