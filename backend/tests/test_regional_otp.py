from datetime import datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.services.routing.contracts import TransitSegment
from scripts.otp_smoke import DAY, prepare
from scripts.regional_otp import (
    JST,
    active_services,
    check_archive,
    choose_probes,
    envelope,
    matches_bus,
    read_schedules,
    reviewed_url,
)


def test_regional_probe_uses_audited_stop_names_and_schedule(tmp_path: Path) -> None:
    folder = tmp_path / "fixture"
    prepare(folder)
    with ZipFile(folder / "synthetic-gtfs.zip") as archive:
        bounds = envelope(archive)
        assert bounds == pytest.approx((134.98, 34.98, 135.05, 35.02))
        assert active_services(archive, DAY) == {"regular"}
        assert active_services(archive, DAY + timedelta(days=1)) == set()
        stops, schedules = read_schedules(archive, DAY)
    probes = choose_probes(stops, schedules)
    assert len(probes) == 1
    assert (probes[0].origin, probes[0].destination, probes[0].departure) == ("A", "B", 32700)
    segment = TransitSegment(
        mode="BUS",
        origin="Synthetic west",
        destination="Synthetic east",
        route_name="Synthetic express",
        depart_at=datetime(2027, 4, 1, 9, 10, tzinfo=JST),
        arrive_at=datetime(2027, 4, 1, 9, 20, tzinfo=JST),
    )
    assert matches_bus(segment, DAY, stops, schedules)
    wrong_time = segment.model_copy(update={"arrive_at": segment.arrive_at + timedelta(seconds=1)})
    assert not matches_bus(wrong_time, DAY, stops, schedules)
    assert not matches_bus(segment, DAY + timedelta(days=1), stops, schedules)
    unknown = segment.model_copy(update={"route_name": "unknown"})
    assert not matches_bus(unknown, DAY, stops, schedules)


def test_graph_input_archive_rejects_paths(tmp_path: Path) -> None:
    archive_path = tmp_path / "fixture.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("../stops.txt", "invalid")
    with pytest.raises(ValueError, match="archive contents"):
        check_archive(archive_path)


@pytest.mark.parametrize(
    "url", ["http://example.test", "https://user@example.test", "https://example.test?key=x"]
)
def test_reviewed_source_refuses_unsafe_url(url: str) -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        reviewed_url(url)
