"""Small preflight check for a local GTFS archive, not a full GTFS validator."""

import csv
import io
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

REQUIRED_COLUMNS: dict[str, set[str]] = {
    "agency.txt": {"agency_name", "agency_url", "agency_timezone"},
    "stops.txt": {"stop_id", "stop_name", "stop_lat", "stop_lon"},
    "routes.txt": {"route_id", "route_type"},
    "trips.txt": {"route_id", "service_id", "trip_id"},
    "stop_times.txt": {"trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"},
}
CALENDAR_COLUMNS = {
    "calendar.txt": {
        "service_id",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "start_date",
        "end_date",
    },
    "calendar_dates.txt": {"service_id", "date", "exception_type"},
}


@dataclass(frozen=True, slots=True)
class FeedReport:
    issues: tuple[str, ...]
    files: tuple[str, ...]

    @property
    def ready_for_graph_build(self) -> bool:
        return not self.issues


def inspect_gtfs(path: Path, *, max_uncompressed_bytes: int = 500_000_000) -> FeedReport:
    """Check presence, size and basic headers. No extraction or network calls."""
    if max_uncompressed_bytes <= 0:
        raise ValueError("invalid archive size limit")
    issues: list[str] = []
    files: tuple[str, ...] = ()
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            files = tuple(member.filename for member in members if not member.is_dir())
            if len(files) != len(set(files)):
                return FeedReport(("duplicate archive entries",), files)
            if sum(member.file_size for member in members) > max_uncompressed_bytes:
                return FeedReport(("archive exceeds size limit",), files)
            if not any(name in files for name in CALENDAR_COLUMNS):
                issues.append("calendar.txt or calendar_dates.txt is required")
            expected = REQUIRED_COLUMNS | {
                name: columns for name, columns in CALENDAR_COLUMNS.items() if name in files
            }
            for name, columns in expected.items():
                if name not in files:
                    issues.append(f"missing {name}")
                    continue
                with (
                    archive.open(name) as raw,
                    io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text,
                ):
                    # Bound the header before parsing it.
                    header = text.readline(65537)
                    if len(header) > 65536:
                        issues.append(f"header too long: {name}")
                        continue
                    actual = set(next(csv.reader([header]), []))
                    missing = columns - actual
                    if missing:
                        issues.append(f"{name}: missing columns {', '.join(sorted(missing))}")
    except (OSError, BadZipFile, UnicodeError, csv.Error, RuntimeError):
        issues.append("unreadable GTFS archive")
    return FeedReport(tuple(issues), files)
