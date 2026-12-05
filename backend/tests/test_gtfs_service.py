import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.services.routing.gtfs_service import audit_service_dates, main

MON = date(2027, 4, 5)
TUE = date(2027, 4, 6)
SUN = date(2027, 4, 11)
LATER = date(2027, 4, 12)


def fixture(
    path: Path,
    *,
    calendar: str | None = (
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
        "regular,1,1,1,1,1,0,0,20270405,20270411\n"
    ),
    exceptions: str = "service_id,date,exception_type\nregular,20270406,2\nspecial,20270406,1\n",
    trips: str = "route_id,service_id,trip_id\nA,regular,t1\nA,regular,t2\nB,special,t3\n",
    stops: str = "stop_id,stop_name,stop_lat,stop_lon\na,A,35,135\nb,B,35.01,135\n",
    stop_times: str | None = None,
    timezone: str = "Asia/Tokyo",
) -> Path:
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "agency.txt",
            f"agency_name,agency_url,agency_timezone\nFixture,https://example.test,{timezone}\n",
        )
        archive.writestr("stops.txt", stops)
        if stop_times is None:
            stop_times = "trip_id,stop_id,stop_sequence,arrival_time,departure_time,timepoint\n"
            for tid in sorted({line.split(",")[-1] for line in trips.splitlines()[1:]}):
                stop_times += f"{tid},a,1,08:00:00,08:00:00,1\n{tid},b,3,08:10:00,08:10:00,1\n"
        archive.writestr("stop_times.txt", stop_times)
        archive.writestr("routes.txt", "route_id,route_type\nA,3\nB,2\n")
        archive.writestr("trips.txt", trips)
        if calendar is not None:
            archive.writestr("calendar.txt", calendar)
        archive.writestr("calendar_dates.txt", exceptions)
    return path


def test_regular_dates_exceptions_gaps_and_outside_span(tmp_path: Path) -> None:
    report = audit_service_dates(fixture(tmp_path / "feed.zip"), (LATER, TUE, MON, SUN))
    assert not report.issues
    assert report.declared_start == MON
    assert report.declared_end == SUN
    assert report.agency_timezones == ("Asia/Tokyo",)
    assert [(d.status, d.active_trip_records, d.active_routes) for d in report.days] == [
        ("scheduled_trips_present", 2, 1),
        ("scheduled_trips_present", 1, 1),
        ("no_scheduled_trips_in_span", 0, 0),
        ("outside_declared_span", 0, 0),
    ]


def test_calendar_dates_only_and_unique_routes(tmp_path: Path) -> None:
    path = fixture(
        tmp_path / "feed.zip",
        calendar=None,
        exceptions="service_id,date,exception_type\nregular,20270405,1\nspecial,20270405,1\n",
        trips="route_id,service_id,trip_id\nA,regular,t1\nA,special,t2\n",
    )
    report = audit_service_dates(path, (MON, TUE))
    assert not report.issues
    assert report.days[0].active_trip_records == 2
    assert report.days[0].active_routes == 1
    assert report.days[1].status == "outside_declared_span"


@pytest.mark.parametrize(
    "exceptions",
    [
        "service_id,date,exception_type\nregular,20270406,2\nregular,20270406,1\n",
        "service_id,date,exception_type\nregular,20270230,1\n",
        "service_id,date,exception_type\nregular,20270406,3\n",
    ],
)
def test_invalid_exceptions_preserve_uncertainty(tmp_path: Path, exceptions: str) -> None:
    report = audit_service_dates(fixture(tmp_path / "bad.zip", exceptions=exceptions), (MON, TUE))
    assert report.issues
    assert all(d.status == "unknown" and d.active_trip_records is None for d in report.days)


def test_unknown_service_duplicate_trip_and_row_limit(tmp_path: Path) -> None:
    for trips in (
        "route_id,service_id,trip_id\nA,unknown,t1\n",
        "route_id,service_id,trip_id\nA,regular,t1\nB,special,t1\n",
    ):
        report = audit_service_dates(fixture(tmp_path / "bad.zip", trips=trips), (MON,))
        assert report.days[0].status == "unknown"
    path = fixture(tmp_path / "bounded.zip")
    assert audit_service_dates(path, (MON,), max_rows=1).days[0].status == "unknown"
    with pytest.raises(ValueError, match="distinct"):
        audit_service_dates(path, (MON, MON))


def test_cli_records_provenance_without_certifying_license(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = fixture(tmp_path / "feed.zip")
    exit_code = main(
        [
            str(path),
            "--date",
            MON.isoformat(),
            "--region",
            "Fixture region",
            "--source-url",
            "https://example.test/gtfs.zip",
            "--license-evidence",
            "Fixture only",
            "--retrieved-on",
            "2027-04-01",
            "--dataset-version",
            "fixture-v1",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert report["archive_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert report["commercial_use_verified"] is False
    assert report["service_audit"]["days"][0]["active_trip_records"] == 2


TIMES_HEADER = "trip_id,stop_id,stop_sequence,arrival_time,departure_time,timepoint\n"
ONE_TRIP = "route_id,service_id,trip_id\nA,regular,t1\n"


def test_stop_time_audit_accepts_unsorted_rows_and_next_calendar_day(tmp_path: Path) -> None:
    path = fixture(
        tmp_path / "feed.zip",
        trips=ONE_TRIP,
        stop_times=(
            TIMES_HEADER
            + "t1,b,8,25:01:00,25:02:00,1\n"
            + "t1,a,2,23:59:00,23:59:00,1\n"
            + "t1,a,4,,,0\n"
        ),
    )
    report = audit_service_dates(path, (MON,))
    assert not report.issues
    assert report.stop_audit is not None
    assert report.stop_audit.boarding_stops == 2
    assert report.stop_audit.trips_with_stop_times == 1
    assert report.stop_audit.stop_time_records == 3
    assert report.stop_audit.after_midnight_records == 1
    assert report.stop_audit.untimed_intermediate_records == 1


@pytest.mark.parametrize(
    "second",
    [
        "t1,unknown,2,08:10:00,08:10:00,1\n",
        "unknown,b,2,08:10:00,08:10:00,1\n",
        "t1,b,1,08:10:00,08:10:00,1\n",
        "t1,b,-1,08:10:00,08:10:00,1\n",
        "t1,b,2,07:59:00,08:10:00,1\n",
        "t1,b,2,08:10:00,08:09:00,1\n",
        "t1,b,2,08:60:00,08:60:00,1\n",
        "t1,b,2,,,0\n",
        "t1,b,2,08:10:00,,0\n",
        "t1,b,2,,,1\n",
        "",
    ],
)
def test_invalid_stop_times_make_service_unknown(tmp_path: Path, second: str) -> None:
    path = fixture(
        tmp_path / "feed.zip",
        trips=ONE_TRIP,
        stop_times=TIMES_HEADER + "t1,a,1,08:00:00,08:00:00,1\n" + second,
    )
    report = audit_service_dates(path, (MON,))
    assert report.issues and report.stop_audit is None
    assert report.days[0].status == "unknown"
    assert report.days[0].active_trip_records is None


@pytest.mark.parametrize(
    "stops",
    [
        "stop_id,stop_name,stop_lat,stop_lon\na,A,NaN,135\nb,B,35,135\n",
        "stop_id,stop_name,stop_lat,stop_lon\na,A,35,135\na,B,35,135\n",
        (
            "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
            "a,A,35,135,0,missing\nb,B,35,135,0,\n"
        ),
        (
            "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
            "a,A,35,135,1,\nb,B,35,135,0,a\n"
        ),
    ],
)
def test_invalid_stop_references_make_service_unknown(tmp_path: Path, stops: str) -> None:
    report = audit_service_dates(fixture(tmp_path / "feed.zip", stops=stops), (MON,))
    assert report.issues
    assert report.days[0].status == "unknown"


def test_unavailable_timezone_is_not_assumed_valid(tmp_path: Path) -> None:
    path = fixture(tmp_path / "feed.zip", timezone="Not/AZone")
    report = audit_service_dates(path, (MON,))
    assert report.days[0].status == "unknown"


FREQUENCY_HEADER = "trip_id,start_time,end_time,headway_secs,exact_times\n"


def test_frequency_windows_are_audited_without_expanding_departures(tmp_path: Path) -> None:
    path = fixture(tmp_path / "frequency.zip", trips=ONE_TRIP)
    with ZipFile(path, "a") as archive:
        archive.writestr(
            "frequencies.txt",
            FREQUENCY_HEADER + "t1,23:00:00,24:00:00,600,0\nt1,24:00:00,25:00:00,900,1\n",
        )
    report = audit_service_dates(path, (MON,))
    assert not report.issues
    assert report.stop_audit is not None
    assert report.stop_audit.frequency_records == 2
    assert report.stop_audit.frequency_trips == 1
    assert report.days[0].active_trip_records == 1


@pytest.mark.parametrize(
    "records",
    [
        "missing,08:00:00,09:00:00,600,0\n",
        "t1,09:00:00,08:00:00,600,0\n",
        "t1,08:00:00,09:00:00,0,0\n",
        "t1,08:00:00,09:00:00,600,2\n",
        "t1,08:00:00,09:00:00,600,0\nt1,08:30:00,10:00:00,600,1\n",
    ],
)
def test_invalid_frequency_windows_are_unknown(tmp_path: Path, records: str) -> None:
    path = fixture(tmp_path / "frequency.zip", trips=ONE_TRIP)
    with ZipFile(path, "a") as archive:
        archive.writestr("frequencies.txt", FREQUENCY_HEADER + records)
    report = audit_service_dates(path, (MON,))
    assert report.issues
    assert report.days[0].status == "unknown"
