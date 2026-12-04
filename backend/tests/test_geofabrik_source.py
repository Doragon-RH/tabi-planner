from datetime import date

import pytest

from scripts.geofabrik_source import BASE, select_source

TODAY = date(2026, 12, 4)


def test_selects_newest_recent_link_only() -> None:
    page = (
        '<a href="kanto-261201.osm.pbf">old</a>'
        '<a href="kanto-261203.osm.pbf">new</a>'
        '<a href="kanto-261205.osm.pbf">future</a>'
        '<a href="https://evil.test/kanto-261204.osm.pbf">external</a>'
        '<a href="kanto-261204.osm.pbf.md5">checksum</a>'
        '<a href="kanto-latest.osm.pbf">redirect</a>'
        '<a href="kanto-261199.osm.pbf">invalid date</a>'
    )
    assert select_source(page, TODAY) == BASE + "kanto-261203.osm.pbf"


def test_accepts_absolute_official_link() -> None:
    url = BASE + "kanto-261204.osm.pbf"
    assert select_source(f'<a href="{url}">current</a>', TODAY) == url


@pytest.mark.parametrize(
    "link",
    [
        "kanto-261126.osm.pbf",
        "kanto-261205.osm.pbf",
        "kanto-261204.osm.pbf?x=1",
        "../kanto-261204.osm.pbf",
        "http://download.geofabrik.de/asia/japan/kanto-261204.osm.pbf",
        "https://other.example/asia/japan/kanto-261204.osm.pbf",
    ],
)
def test_rejects_stale_or_untrusted_links(link: str) -> None:
    with pytest.raises(ValueError, match="No recent dated"):
        select_source(f'<a href="{link}">file</a>', TODAY)
