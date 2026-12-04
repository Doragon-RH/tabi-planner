import json
from pathlib import Path
from typing import Any

import pytest

from app.services.places.catalog import CatalogPlace
from app.services.routing.contracts import Coordinate, RouteGeometry, RoutePath, TravelCost
from scripts.regional_osm import (
    inspect_xml,
    prepare,
    query,
    search_checks,
    select_samples,
    verify,
    verify_routes,
)

# Entirely synthetic XML at the test bbox; never advertised as a real facility.
XML = b"""<osm version="0.6" generator="tabi-planner-test">
<note>Fixture attribution (not actual OSM data)</note>
<meta osm_base="2027-01-01T00:00:00Z"/>
<node id="1" lat="35.709" lon="139.770"><tag k="name" v="Fixture Cafe"/>
<tag k="amenity" v="cafe"/></node>
<node id="2" lat="35.710" lon="139.772"><tag k="name" v="Fixture Museum"/>
<tag k="tourism" v="museum"/></node>
<node id="3" lat="35.712" lon="139.775"><tag k="name" v="Fixture Hotel"/>
<tag k="tourism" v="hotel"/></node>
<node id="4" lat="35.740" lon="139.800"><tag k="name" v="Outside"/>
<tag k="amenity" v="restaurant"/></node>
<way id="10"><nd ref="1"/><nd ref="2"/><nd ref="3"/><tag k="highway" v="residential"/></way>
</osm>"""


def test_prepare_and_search_round_trip(tmp_path: Path) -> None:
    version, _, roads, rows = inspect_xml(XML)
    assert version == "2027-01-01T00:00:00Z"
    assert roads == 1
    assert [row["id"] for row in rows] == [1, 2, 3]
    directory = tmp_path / "region"
    report = prepare(XML, directory, downloaded=False, synthetic=True)
    assert report["accepted"] == 3
    assert report["lodging_records"] == 1
    assert report["source_mode"] == "synthetic_fixture"
    assert report["license"] == "test-only"
    assert report["license_reference"] is None
    with pytest.raises(ValueError, match="fixture mode"):
        prepare(XML, tmp_path / "not-real", downloaded=False)
    assert report["independent_facility_truth_verified"] is False
    records = [
        CatalogPlace.model_validate(item)
        for item in json.loads((directory / "catalog.json").read_bytes())
    ]
    checks = search_checks(directory, records)
    assert len(checks) == 3
    assert all(c["search_found"] and c["source_matches"] for c in checks)
    assert len(select_samples(records)) == 3
    with pytest.raises(FileExistsError):
        prepare(XML, directory, downloaded=False, synthetic=True)


@pytest.mark.parametrize(
    "raw",
    [
        b"<!DOCTYPE osm [<!ENTITY x 'fixture'>]>" + XML,
        XML.replace(b"<meta osm_base=", b"<remark>timeout</remark><meta osm_base="),
        XML.replace(b"osm_base=", b"missing="),
        XML.replace(b'id="2"', b'id="1"'),
        XML.replace(b'k="highway"', b'k="unrelated"'),
    ],
)
def test_reject_incomplete_or_untrusted_snapshot(raw: bytes) -> None:
    with pytest.raises(ValueError):
        inspect_xml(raw)


def test_bounded_query_includes_road_and_restriction_references() -> None:
    value = query()
    assert "[timeout:25][maxsize:33554432]" in value
    assert 'way["highway"]' in value
    assert 'relation["type"="restriction"]' in value
    assert "(._;>>;);out body;" in value


def test_route_checks_use_local_estimates_and_flag_distant_snaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "region"
    prepare(XML, directory, downloaded=False, synthetic=True)
    records = [
        CatalogPlace.model_validate(item)
        for item in json.loads((directory / "catalog.json").read_bytes())
    ]
    distances = iter([10.0, 125.0, 20.0])
    requested: list[str] = []

    def nearest(url: str, timeout: float) -> dict[str, Any]:
        assert url.startswith("http://127.0.0.1:15000/nearest/v1/driving/")
        requested.append(url)
        return {"code": "Ok", "waypoints": [{"distance": next(distances)}]}

    geometry = RouteGeometry(
        paths=(RoutePath(mode="CAR", coordinates=((139.77, 35.709), (139.772, 35.71))),)
    )
    cost = TravelCost(120, 800, geometry=geometry)
    matrix_cost = TravelCost(120, 800)
    zero = TravelCost(0, 0)

    class LocalProvider:
        def __init__(self, url: str) -> None:
            assert url == "http://127.0.0.1:15000"

        def matrix(self, points: list[Coordinate]):
            assert len(points) == 2
            return ((zero, matrix_cost), (matrix_cost, zero))

        def route_with_geometry(self, origin, destination, departure):
            return cost

    monkeypatch.setattr("scripts.regional_osm.get_json", nearest)
    monkeypatch.setattr("scripts.regional_osm.OsrmProvider", LocalProvider)
    report = verify_routes(records)
    assert len(requested) == 3
    assert [s["within_100m"] for s in report["snap_checks"]] == [True, False, True]
    assert len(report["route_checks"]) == 2
    assert report["passed"]
    assert all(row["route_seconds"] == 120 for row in report["route_checks"])

    distances = iter([10.0, 125.0, 20.0])
    matrix_cost = TravelCost(200, 800)
    assert not verify_routes(records)["passed"]

    (directory / "catalog.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="digest"):
        verify(directory)
