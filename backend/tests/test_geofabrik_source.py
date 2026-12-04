from datetime import date

import pytest

from scripts.geofabrik_source import BASE, LATEST, resolve_source

TODAY = date(2026, 12, 4)


def test_new_official_directory_and_https_upgrade() -> None:
    target = BASE + "kanto-261203.osm.pbf"
    assert resolve_source(301, target, TODAY) == target
    assert resolve_source(302, target.replace("https:", "http:"), TODAY) == target
    assert resolve_source(200, "", TODAY) == LATEST


@pytest.mark.parametrize(
    "target",
    [
        "https://download.geofabrik.de/asia/japan/kanto-261203.osm.pbf",
        "https://evil.test/asia/japan/kanto/kanto-261203.osm.pbf",
        "https://user@download.geofabrik.de/asia/japan/kanto/kanto-261203.osm.pbf",
        BASE + "kanto-261203.osm.pbf?x=1",
        BASE + "kanto-261203.osm.pbf#fragment",
        BASE + "kanto-261205.osm.pbf",
        BASE + "kanto-261126.osm.pbf",
        BASE + "kanto-261199.osm.pbf",
        BASE + "kanto-latest.osm.pbf",
    ],
)
def test_refuses_unreviewed_destination_or_date(target: str) -> None:
    with pytest.raises(ValueError):
        resolve_source(301, target, TODAY)


@pytest.mark.parametrize("status", [204, 404, 429, 503])
def test_non_download_status_is_not_treated_as_success(status: int) -> None:
    with pytest.raises(ValueError):
        resolve_source(status, "", TODAY)
