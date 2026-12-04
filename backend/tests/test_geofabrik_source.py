import pytest

from scripts.geofabrik_source import LATEST, resolve_source


def test_only_dated_same_host_redirect_is_upgraded() -> None:
    target = "https://download.geofabrik.de/asia/japan/kanto-261204.osm.pbf"
    assert resolve_source(target) == target
    assert resolve_source(target.replace("https:", "http:")) == target
    assert resolve_source("") == LATEST


@pytest.mark.parametrize(
    "redirect",
    [
        "http://example.test/asia/japan/kanto-261204.osm.pbf",
        "http://user@download.geofabrik.de/asia/japan/kanto-261204.osm.pbf",
        "http://download.geofabrik.de:80/asia/japan/kanto-261204.osm.pbf",
        "http://download.geofabrik.de/asia/japan/kanto-261204.osm.pbf?x=1",
        "http://download.geofabrik.de/asia/japan/kansai-261204.osm.pbf",
        "http://download.geofabrik.de/asia/japan/../kanto-261204.osm.pbf",
        "ftp://download.geofabrik.de/asia/japan/kanto-261204.osm.pbf",
    ],
)
def test_unexpected_redirect_is_rejected(redirect: str) -> None:
    with pytest.raises(ValueError, match="Unexpected Geofabrik"):
        resolve_source(redirect)
