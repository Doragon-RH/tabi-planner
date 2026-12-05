"""Bounded GTFS service-date and provenance audit for local development."""

import argparse
import csv
import io
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import file_digest
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.routing.gtfs import inspect_gtfs

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MAX_AUDIT_ROWS = 500_000
MAX_ARCHIVE_BYTES = 500_000_000
ServiceStatus = Literal[
    "scheduled_trips_present", "no_scheduled_trips_in_span", "outside_declared_span", "unknown"
]


@dataclass(frozen=True, slots=True)
class ServiceDayReport:
    service_date: date
    status: ServiceStatus
    active_trip_records: int | None = None
    active_routes: int | None = None


@dataclass(frozen=True, slots=True)
class StopAudit:
    boarding_stops: int
    stop_time_records: int
    trips_with_stop_times: int
    after_midnight_records: int
    untimed_intermediate_records: int
    frequencies_present: bool
    frequency_records: int = 0
    frequency_trips: int = 0


@dataclass(frozen=True, slots=True)
class ServiceAudit:
    issues: tuple[str, ...]
    days: tuple[ServiceDayReport, ...]
    declared_start: date | None = None
    declared_end: date | None = None
    agency_timezones: tuple[str, ...] = ()
    stop_audit: StopAudit | None = None


def rows(
    archive: ZipFile,
    name: str,
    fields: tuple[str, ...],
    limit: int,
    *,
    optional: tuple[str, ...] = (),
) -> Iterator[dict[str, str]]:
    with (
        archive.open(name) as raw,
        io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream,
    ):
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames
        if not headers or len(headers) != len(set(headers)) or not set(fields) <= set(headers):
            raise ValueError(f"{name}: invalid headers")
        for index, row in enumerate(reader, 1):
            if index > limit:
                raise ValueError(f"{name}: audit row limit exceeded")
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{name}: invalid row width")
            result: dict[str, str] = {}
            for field in fields:
                value = row[field]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{name}: missing {field}")
                result[field] = value
            for field in optional:
                result[field] = row.get(field, "") or ""
            yield result


def service_date(value: str) -> date:
    if len(value) != 8 or not value.isascii() or not value.isdigit():
        raise ValueError("Invalid GTFS service date")
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError as exc:
        raise ValueError("Invalid GTFS service date") from exc


def gtfs_time(value: str) -> int:
    """Service-day clock, including times past midnight (bounded audit subset)."""
    if not re.fullmatch(r"[0-9]{1,3}:[0-5][0-9]:[0-5][0-9]", value):
        raise ValueError("stop_times.txt: invalid service-day time")
    hours, minutes, seconds = map(int, value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def audit_frequencies(archive: ZipFile, trip_ids: set[str], limit: int) -> tuple[int, int]:
    """Validate frequency windows without expanding them into actual departures."""
    if "frequencies.txt" not in archive.namelist():
        return 0, 0
    by_trip: dict[str, list[tuple[int, int]]] = {}
    count = 0
    for row in rows(
        archive,
        "frequencies.txt",
        ("trip_id", "start_time", "end_time", "headway_secs"),
        limit,
        optional=("exact_times",),
    ):
        tid = row["trip_id"]
        start, end = gtfs_time(row["start_time"]), gtfs_time(row["end_time"])
        headway = row["headway_secs"]
        if (
            tid not in trip_ids
            or start >= end
            or not re.fullmatch(r"[0-9]{1,10}", headway)
            or int(headway) < 1
            or row["exact_times"] not in {"", "0", "1"}
        ):
            raise ValueError("frequencies.txt: invalid frequency window")
        by_trip.setdefault(tid, []).append((start, end))
        count += 1
    for windows in by_trip.values():
        windows.sort()
        if any(
            previous[1] > current[0]
            for previous, current in zip(windows, windows[1:], strict=False)
        ):
            raise ValueError("frequencies.txt: overlapping frequency windows")
    return count, len(by_trip)


def audit_stops(archive: ZipFile, trip_ids: set[str], limit: int) -> StopAudit:
    """Validate fixed-stop scheduled trips; not a full GTFS or Flex validator."""
    stops: dict[str, tuple[str, str]] = {}
    for row in rows(
        archive,
        "stops.txt",
        ("stop_id",),
        limit,
        optional=("location_type", "parent_station", "stop_name", "stop_lat", "stop_lon"),
    ):
        sid = row["stop_id"]
        kind = row["location_type"] or "0"
        parent = row["parent_station"]
        if sid in stops or kind not in {"0", "1", "2", "3", "4"}:
            raise ValueError("stops.txt: duplicate ID or invalid location type")
        if kind in {"0", "1", "2"}:
            if not row["stop_name"].strip() or not row["stop_lat"] or not row["stop_lon"]:
                raise ValueError("stops.txt: name and coordinates required")
        if row["stop_lat"] or row["stop_lon"]:
            try:
                lat, lon = float(row["stop_lat"]), float(row["stop_lon"])
            except ValueError:
                raise ValueError("stops.txt: invalid coordinates") from None
            if not -90 <= lat <= 90 or not -180 <= lon <= 180:
                raise ValueError("stops.txt: invalid coordinates")
        stops[sid] = (kind, parent)
    for kind, parent in stops.values():
        required = kind in {"2", "3", "4"}
        expected = "0" if kind == "4" else "1"
        if (required and not parent) or (
            parent and (kind == "1" or stops.get(parent, ("", ""))[0] != expected)
        ):
            raise ValueError("stops.txt: invalid parent station")
    boarding = {sid for sid, (kind, _) in stops.items() if kind == "0"}
    if not boarding:
        raise ValueError("stops.txt: no boarding stops")

    by_trip: dict[str, list[tuple[int, int | None, int | None]]] = {}
    count = after_midnight = untimed = 0
    for row in rows(
        archive,
        "stop_times.txt",
        ("trip_id", "stop_id", "stop_sequence"),
        limit,
        optional=("arrival_time", "departure_time", "timepoint"),
    ):
        tid, sid = row["trip_id"], row["stop_id"]
        sequence = row["stop_sequence"]
        if tid not in trip_ids or sid not in boarding:
            raise ValueError("stop_times.txt: unresolved trip or boarding stop")
        if not re.fullmatch(r"[0-9]{1,10}", sequence):
            raise ValueError("stop_times.txt: invalid stop sequence")
        point = row["timepoint"] or "1"
        arrival = gtfs_time(row["arrival_time"]) if row["arrival_time"] else None
        departure = gtfs_time(row["departure_time"]) if row["departure_time"] else None
        if point not in {"0", "1"} or (arrival is None) != (departure is None):
            raise ValueError("stop_times.txt: invalid timepoint or incomplete time pair")
        if arrival is None:
            if point == "1":
                raise ValueError("stop_times.txt: missing exact time")
            untimed += 1
        elif departure is not None:
            if departure < arrival:
                raise ValueError("stop_times.txt: departure before arrival")
            if departure >= 86400:
                after_midnight += 1
        by_trip.setdefault(tid, []).append((int(sequence), arrival, departure))
        count += 1

    if set(by_trip) != trip_ids:
        raise ValueError("stop_times.txt: trip without stop times")
    for entries in by_trip.values():
        entries.sort(key=lambda entry: entry[0])
        if len(entries) < 2 or entries[0][1] is None or entries[-1][2] is None:
            raise ValueError("stop_times.txt: trip requires two stops and timed endpoints")
        prior_sequence = -1
        prior_departure = -1
        for sequence_number, arrival, departure in entries:
            if sequence_number <= prior_sequence:
                raise ValueError("stop_times.txt: duplicate stop sequence")
            if arrival is not None and departure is not None:
                if arrival < prior_departure:
                    raise ValueError("stop_times.txt: decreasing service-day time")
                prior_departure = departure
            prior_sequence = sequence_number
    frequency_records, frequency_trips = audit_frequencies(archive, trip_ids, limit)
    return StopAudit(
        len(boarding),
        count,
        len(by_trip),
        after_midnight,
        untimed,
        "frequencies.txt" in archive.namelist(),
        frequency_records,
        frequency_trips,
    )


def audit_service_dates(
    path: Path, dates: tuple[date, ...], *, max_rows: int = MAX_AUDIT_ROWS
) -> ServiceAudit:
    """Count scheduled trip records, not real departures or point-to-point accessibility."""
    if not 1 <= len(dates) <= 14 or len(set(dates)) != len(dates):
        raise ValueError("Supply one to fourteen distinct service dates")
    if not 1 <= max_rows <= MAX_AUDIT_ROWS:
        raise ValueError("Invalid audit row limit")
    requested = tuple(sorted(dates))

    def unknown(*issues: str) -> ServiceAudit:
        return ServiceAudit(issues, tuple(ServiceDayReport(day, "unknown") for day in requested))

    try:
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            return unknown("Compressed archive exceeds size limit")
    except OSError:
        return unknown("Unreadable GTFS archive")
    preflight = inspect_gtfs(path, max_uncompressed_bytes=MAX_ARCHIVE_BYTES)
    if preflight.issues:
        return unknown(*preflight.issues)

    try:
        with ZipFile(path) as archive:
            # Recheck size and duplicate members before reading the tables.
            members = archive.infolist()
            if sum(member.file_size for member in members) > MAX_ARCHIVE_BYTES:
                return unknown("Archive exceeds size limit")
            files = {member.filename for member in members if not member.is_dir()}
            if len(files) != sum(not member.is_dir() for member in members):
                return unknown("Duplicate archive entries")
            zones = {
                row["agency_timezone"]
                for row in rows(archive, "agency.txt", ("agency_timezone",), max_rows)
            }
            if len(zones) != 1:
                return unknown("Expected one agency timezone in the feed")
            try:
                ZoneInfo(next(iter(zones)))
            except (ZoneInfoNotFoundError, ValueError):
                return unknown("Invalid or unavailable agency timezone")
            calendars: dict[str, tuple[date, date, tuple[bool, ...]]] = {}
            exceptions: dict[tuple[str, date], str] = {}
            span: list[date] = []
            if "calendar.txt" in files:
                fields = ("service_id", "start_date", "end_date", *WEEKDAYS)
                for row in rows(archive, "calendar.txt", fields, max_rows):
                    sid = row["service_id"]
                    start = service_date(row["start_date"])
                    end = service_date(row["end_date"])
                    flags = tuple(row[key] for key in WEEKDAYS)
                    if sid in calendars or end < start or any(v not in {"0", "1"} for v in flags):
                        raise ValueError("calendar.txt: invalid or duplicate service")
                    calendars[sid] = (start, end, tuple(v == "1" for v in flags))
                    span.extend((start, end))
            if "calendar_dates.txt" in files:
                exception_fields = ("service_id", "date", "exception_type")
                for row in rows(archive, "calendar_dates.txt", exception_fields, max_rows):
                    day = service_date(row["date"])
                    key = (row["service_id"], day)
                    flag = row["exception_type"]
                    if key in exceptions or flag not in {"1", "2"}:
                        raise ValueError("calendar_dates.txt: invalid or duplicate exception")
                    exceptions[key] = flag
                    span.append(day)
            services = set(calendars) | {sid for sid, _ in exceptions}
            if not services or not span:
                return unknown("No service calendar records")

            routes: set[str] = set()
            for row in rows(archive, "routes.txt", ("route_id",), max_rows):
                route = row["route_id"]
                if route in routes:
                    raise ValueError("routes.txt: duplicate route ID")
                routes.add(route)
            trip_ids: set[str] = set()
            service_trips: Counter[str] = Counter()
            service_routes: dict[str, set[str]] = {}
            for row in rows(archive, "trips.txt", ("trip_id", "service_id", "route_id"), max_rows):
                tid, sid, rid = row["trip_id"], row["service_id"], row["route_id"]
                if tid in trip_ids or sid not in services or rid not in routes:
                    raise ValueError("trips.txt: duplicate trip or unresolved service/route")
                trip_ids.add(tid)
                service_trips[sid] += 1
                service_routes.setdefault(sid, set()).add(rid)
            if not trip_ids:
                return unknown("No trip records")
            stop_audit = audit_stops(archive, trip_ids, max_rows)
            first, last = min(span), max(span)
            reports: list[ServiceDayReport] = []
            for day in requested:
                if not first <= day <= last:
                    reports.append(ServiceDayReport(day, "outside_declared_span", 0, 0))
                    continue
                active = {
                    sid
                    for sid, (start, end, flags) in calendars.items()
                    if start <= day <= end and flags[day.weekday()]
                }
                for sid in services:
                    override = exceptions.get((sid, day))
                    if override == "1":
                        active.add(sid)
                    elif override == "2":
                        active.discard(sid)
                count = sum(service_trips[sid] for sid in active)
                active_routes: set[str] = set()
                for sid in active:
                    active_routes.update(service_routes.get(sid, set()))
                status: ServiceStatus = (
                    "scheduled_trips_present" if count else "no_scheduled_trips_in_span"
                )
                reports.append(ServiceDayReport(day, status, count, len(active_routes)))
            return ServiceAudit((), tuple(reports), first, last, tuple(sorted(zones)), stop_audit)
    except ValueError as exc:
        return unknown(str(exc))
    except (OSError, BadZipFile, KeyError, UnicodeError, csv.Error, RuntimeError):
        return unknown("Unreadable or malformed GTFS tables")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--date", action="append", type=date.fromisoformat, required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--license-evidence", required=True)
    parser.add_argument("--retrieved-on", type=date.fromisoformat, required=True)
    parser.add_argument("--dataset-version", required=True)
    args = parser.parse_args(argv)
    source = urlsplit(args.source_url)
    if source.scheme not in {"https", "http"} or not source.hostname or source.username:
        parser.error("Provide a public source URL without credentials")
    if source.query or source.fragment or source.password:
        parser.error("Remove query strings, fragments and credentials from the source URL")
    if any(
        not value.strip() or len(value) > 1000
        for value in (args.region, args.license_evidence, args.dataset_version, args.source_url)
    ):
        parser.error("Provenance fields must be nonempty and at most 1000 characters")
    try:
        report = audit_service_dates(args.archive, tuple(args.date))
        if args.archive.stat().st_size > MAX_ARCHIVE_BYTES:
            parser.error("Archive exceeds size limit")
        with args.archive.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    output = {
        "region": args.region,
        "source_url": args.source_url,
        "license_evidence": args.license_evidence,
        "retrieved_on": args.retrieved_on,
        "dataset_version": args.dataset_version,
        "archive_sha256": digest,
        "commercial_use_verified": False,
        "service_audit": asdict(report),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    return 1 if report.issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
