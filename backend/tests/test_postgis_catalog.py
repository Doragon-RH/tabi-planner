import json
from unittest.mock import Mock

import pytest

from app.services.places.postgis_catalog import CatalogSnapshot, PostgisCatalog


def row(**overrides: object) -> dict[str, object]:
    return {
        "source": "osm",
        "source_id": "node/1",
        "dataset_version": "synthetic-v1",
        "license": "test-only",
        "name": "検証施設",
        "region": "検証地域",
        "latitude": 35.0,
        "longitude": 135.0,
        "category": "museum",
        **overrides,
    }


def encode(*records: dict[str, object]) -> bytes:
    return json.dumps(records, ensure_ascii=False).encode()


def test_snapshot_keeps_sources_versions_and_licenses_separate() -> None:
    raw = encode(row())
    snapshot = CatalogSnapshot.parse(raw, synthetic=True)
    assert len(snapshot.digest) == 64 and snapshot.synthetic
    with pytest.raises(ValueError, match="separately"):
        CatalogSnapshot.parse(
            encode(row(), row(source_id="node/2", dataset_version="synthetic-v2")),
            synthetic=True,
        )
    with pytest.raises(ValueError, match="duplicate"):
        CatalogSnapshot.parse(encode(row(), row()), synthetic=True)
    with pytest.raises(ValueError):
        CatalogSnapshot.parse(raw)
    with pytest.raises(ValueError, match="test-only"):
        CatalogSnapshot.parse(encode(row(license="ODbL-1.0")), synthetic=True)


def test_reader_rejects_synthetic_and_incomplete_snapshots() -> None:
    connection = Mock()
    for metadata in (None, (True, 2, 2), (False, 2, 1)):
        connection.execute.return_value.fetchone.return_value = metadata
        with pytest.raises(ValueError, match="unavailable"):
            PostgisCatalog(connection, "a" * 64)


def test_search_is_parameterized_and_radius_is_bounded() -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = (False, 1, 1)
    connection.execute.return_value.fetchall.return_value = []
    reader = PostgisCatalog(connection, "a" * 64)
    assert reader.search("％_ '") == []
    statement, params = connection.execute.call_args.args
    assert "％_" not in statement and "%_" in params
    with pytest.raises(ValueError):
        reader.nearby(35, 135, 50_001)
    with pytest.raises(ValueError):
        reader.nearby(float("nan"), 135, 1)


def test_reviewed_reader_rechecks_returned_provenance() -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = (False, 1, 1)
    reader = PostgisCatalog(connection, "a" * 64, require_reviewed=True)
    connection.execute.return_value.fetchall.return_value = [(row(),)]
    with pytest.raises(ValueError, match="provenance"):
        reader.search("検証施設")
    reviewed = row(dataset_version="2026-12-01T00:00:00Z", license="ODbL-1.0")
    connection.execute.return_value.fetchall.return_value = [(reviewed,)]
    assert reader.search("検証施設")[0].catalog_id == "osm:node/1"
    connection.execute.return_value.fetchone.return_value = (row(),)
    with pytest.raises(ValueError, match="provenance"):
        reader.get("osm:node/1")
    connection.execute.return_value.fetchone.return_value = (reviewed,)
    assert reader.get("osm:node/1").catalog_id == "osm:node/1"
