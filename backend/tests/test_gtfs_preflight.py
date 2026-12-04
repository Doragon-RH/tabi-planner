from pathlib import Path
from zipfile import ZipFile

from app.services.routing.gtfs import CALENDAR_COLUMNS, REQUIRED_COLUMNS, inspect_gtfs


def fixture_archive(path: Path, *, calendar: bool = True) -> Path:
    headers = dict(REQUIRED_COLUMNS)
    if calendar:
        headers["calendar_dates.txt"] = CALENDAR_COLUMNS["calendar_dates.txt"]
    with ZipFile(path, "w") as archive:
        for name, columns in headers.items():
            archive.writestr(name, ",".join(sorted(columns)) + "\n")
    return path


def test_calendar_dates_only_is_accepted_for_preflight(tmp_path: Path) -> None:
    report = inspect_gtfs(fixture_archive(tmp_path / "feed.zip"))
    assert report.ready_for_graph_build
    assert report.issues == ()


def test_missing_service_calendar_is_rejected(tmp_path: Path) -> None:
    report = inspect_gtfs(fixture_archive(tmp_path / "feed.zip", calendar=False))
    assert not report.ready_for_graph_build
    assert "calendar.txt or calendar_dates.txt is required" in report.issues


def test_archive_size_and_invalid_zip_are_rejected(tmp_path: Path) -> None:
    report = inspect_gtfs(fixture_archive(tmp_path / "feed.zip"), max_uncompressed_bytes=1)
    assert not report.ready_for_graph_build
    invalid = tmp_path / "bad.zip"
    invalid.write_text("not a zip")
    assert not inspect_gtfs(invalid).ready_for_graph_build
