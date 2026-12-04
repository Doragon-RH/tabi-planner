from pathlib import Path

import pytest
from test_regional_osm import XML

from scripts.regional_osm import PbfProvenance, prepare

STAMP = "2027-01-01T00:00:00Z"


def test_pbf_metadata_is_not_fabricated_in_xml(tmp_path: Path) -> None:
    raw = (
        XML.replace(b' generator="tabi-planner-test"', b' generator="osmium"')
        .replace(b"<note>Fixture attribution (not actual OSM data)</note>", b"")
        .replace(b'<meta osm_base="2027-01-01T00:00:00Z"/>', b"")
    )
    provenance = PbfProvenance(STAMP, None, "a" * 64, 123, "osmium fixture", True)
    report = prepare(
        raw, tmp_path / "region", downloaded=False, synthetic=True, provenance=provenance
    )
    assert report["source_mode"] == "synthetic_fixture"
    assert report["license"] == "test-only"
    assert report["pbf_provenance"]["parent_sha256"] == "a" * 64
    assert report["pbf_provenance"]["snapshot_at"] == STAMP
    assert (tmp_path / "region" / "regional.osm").read_bytes() == raw
    with pytest.raises(ValueError, match="fixture mode"):
        prepare(raw, tmp_path / "wrong", downloaded=False, provenance=provenance)


@pytest.mark.parametrize(
    "url",
    [None, "http://example.test/a", "https://user@example.test/a", "https://example.test/a?key=x"],
)
def test_real_parent_requires_reviewed_public_source(url: str | None) -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        PbfProvenance(STAMP, url, "a" * 64, 123, "osmium", False)


def test_invalid_provenance_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        PbfProvenance("2027-01-01", None, "a" * 64, 123, "osmium", True)
    with pytest.raises(ValueError):
        PbfProvenance(STAMP, None, "not-a-hash", 123, "osmium", True)
    provenance = PbfProvenance("2027-01-02T00:00:00Z", None, "a" * 64, 123, "osmium", True)
    with pytest.raises(ValueError, match="conflicts"):
        prepare(XML, tmp_path / "wrong", downloaded=False, synthetic=True, provenance=provenance)
