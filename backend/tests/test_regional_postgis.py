import json
from pathlib import Path

import pytest
from test_regional_osm import XML

from scripts.regional_osm import PbfProvenance, prepare
from scripts.regional_postgis import read_snapshot, representatives


def test_regional_postgis_input_requires_explicit_fixture_mode(tmp_path: Path) -> None:
    directory = tmp_path / "region"
    report = prepare(XML, directory, downloaded=False, synthetic=True)
    raw, snapshot = read_snapshot(directory, synthetic=True)
    assert len(raw) == report["output_bytes"]
    assert snapshot.digest == report["output_sha256"]
    assert len(representatives(snapshot.records)) == 3
    with pytest.raises(ValueError):
        read_snapshot(directory)


def test_regional_postgis_refuses_modified_catalog_or_xml(tmp_path: Path) -> None:
    directory = tmp_path / "region"
    prepare(XML, directory, downloaded=False, synthetic=True)
    path = directory / "regional.osm"
    path.write_bytes(XML + b" ")
    with pytest.raises(ValueError, match="disagree"):
        read_snapshot(directory, synthetic=True)


def test_regional_postgis_refuses_inconsistent_provenance(tmp_path: Path) -> None:
    directory = tmp_path / "region"
    provenance = PbfProvenance(
        "2027-01-01T00:00:00Z",
        None,
        "a" * 64,
        123,
        "fixture",
        True,
    )
    report = prepare(XML, directory, downloaded=False, synthetic=True, provenance=provenance)
    report["source_mode"] = "operator_supplied_pbf"
    (directory / "import-report.json").write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="synthetic source"):
        read_snapshot(directory, synthetic=True)
