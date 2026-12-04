import json
from pathlib import Path

import pytest

from app.services.places.catalog import CatalogPlace
from scripts.regional_osm import inspect_xml, prepare, query, search_checks, select_samples

# Entirely synthetic XML at the test bbox; never advertised as a real facility.
XML = b"""<osm version="0.6">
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
    report = prepare(XML, directory, downloaded=False)
    assert report["accepted"] == 3
    assert report["lodging_records"] == 1
    assert report["source_mode"] == "operator_supplied_xml"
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
        prepare(XML, directory, downloaded=False)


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
