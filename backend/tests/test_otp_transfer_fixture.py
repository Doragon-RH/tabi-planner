from pathlib import Path
from zipfile import ZipFile

from app.services.routing.gtfs_service import audit_service_dates
from scripts.otp_smoke import DAY
from scripts.otp_transfer_smoke import prepare_transfer


def test_transfer_fixture_is_separate_and_audited(tmp_path: Path) -> None:
    folder = tmp_path / "transfer"
    prepare_transfer(folder)
    feed = folder / "synthetic-gtfs.zip"
    report = audit_service_dates(feed, (DAY,))
    assert not report.issues
    assert report.days[0].active_trip_records == 4
    with ZipFile(feed) as archive:
        routes = archive.read("routes.txt").decode()
        assert "Synthetic feeder bus,3" in routes
        assert "Synthetic railway,2" in routes
        assert "Synthetic interchange" in archive.read("stops.txt").decode()
