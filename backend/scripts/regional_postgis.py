"""Verify the same bounded regional PBF catalog in disposable local PostGIS."""

import argparse
import hashlib
import json
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import unquote, urlsplit

from app.services.places.catalog import CatalogPlace, PlaceCatalog, distance_km
from app.services.places.postgis_catalog import CatalogSnapshot, PostgisCatalog, import_snapshot
from app.services.places.snapshot import MAX_CATALOG_BYTES
from scripts.regional_osm import MAX_XML_BYTES, REGION, PbfProvenance

MAX_REPORT_BYTES = 100_000


def bounded_read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError("Missing or oversized regional verification input")
    return data


def read_snapshot(directory: Path, *, synthetic: bool = False) -> tuple[bytes, CatalogSnapshot]:
    raw = bounded_read(directory / "catalog.json", MAX_CATALOG_BYTES)
    xml = bounded_read(directory / "regional.osm", MAX_XML_BYTES)
    report = json.loads(bounded_read(directory / "import-report.json", MAX_REPORT_BYTES))
    snapshot = CatalogSnapshot.parse(raw, synthetic=synthetic)
    first = snapshot.records[0]
    if (
        not isinstance(report, dict)
        or report.get("output_sha256") != snapshot.digest
        or report.get("input_sha256") != hashlib.sha256(xml).hexdigest()
        or report.get("output_bytes") != len(raw)
        or report.get("input_bytes") != len(xml)
        or report.get("accepted") != len(snapshot.records)
        or first.source != "osm"
        or report.get("source") != "osm"
        or report.get("region") != REGION
        or report.get("dataset_version") != first.dataset_version
        or report.get("license") != first.license
        or any(place.region != REGION for place in snapshot.records)
    ):
        raise ValueError("Regional catalog and import report disagree")
    if synthetic:
        if report.get("source_mode") != "synthetic_fixture":
            raise ValueError("Explicit synthetic source required")
    else:
        if report.get("source_mode") != "operator_supplied_pbf":
            raise ValueError("Verified regional PBF provenance required")
        evidence = report.get("pbf_provenance")
        if not isinstance(evidence, dict):
            raise ValueError("Missing parent PBF provenance")
        provenance = PbfProvenance(**evidence)
        if (
            provenance.synthetic
            or first.license not in {"ODbL-1.0", "ODbL 1.0"}
            or provenance.snapshot_at != first.dataset_version
            or provenance.source_url != report.get("source_url")
            or report.get("license_reference") != "https://www.openstreetmap.org/copyright"
        ):
            raise ValueError("Regional PBF provenance mismatch")
    return raw, snapshot


def representatives(records: tuple[CatalogPlace, ...]) -> list[CatalogPlace]:
    groups = {}
    for place in sorted(records, key=lambda p: p.catalog_id):
        groups.setdefault((place.category, place.is_lodging), place)
    return list(groups.values())


def compare(conn: Any, snapshot: CatalogSnapshot, *, synthetic: bool) -> dict[str, Any]:
    started = monotonic()
    reader = PostgisCatalog(conn, snapshot.digest, allow_synthetic=synthetic)
    expected = PlaceCatalog(snapshot.records)
    rows = conn.execute(
        'select record from tabi_catalog.places where digest=%s order by catalog_id collate "C"',
        (snapshot.digest,),
    ).fetchall()
    restored = [CatalogPlace.model_validate(row[0]) for row in rows]
    assert restored == sorted(snapshot.records, key=lambda p: p.catalog_id)
    search_ms = []
    cases = 0
    for place in representatives(snapshot.records):
        assert reader.get(place.catalog_id) == expected.get(place.catalog_id)
        for query in ("", place.name):
            started_query = monotonic()
            actual = reader.search(
                query, region=REGION, category=place.category, lodging=place.is_lodging
            )
            search_ms.append((monotonic() - started_query) * 1000)
            assert actual == expected.search(
                query, region=REGION, category=place.category, lodging=place.is_lodging
            )
            cases += 1
    assert reader.search("不存在の検証文字列_％", region=REGION) == []
    assert reader.get("osm:node/0") is None

    anchors = [p for p in representatives(snapshot.records) if not p.is_lodging][:3]
    for place in anchors:
        nearby = reader.nearby(place.latitude, place.longitude, 250, limit=100)
        assert nearby and any(record.catalog_id == place.catalog_id for record, _ in nearby)
        assert all(not record.is_lodging and 0 <= meters <= 250 for record, meters in nearby)
        assert [m for _, m in nearby] == sorted(m for _, m in nearby)
        for record, meters in nearby:
            reference = 1000 * distance_km(
                (place.latitude, place.longitude), (record.latitude, record.longitude)
            )
            # Spherical and ellipsoidal straight-line distances differ slightly.
            assert abs(reference - meters) <= max(2, reference * 0.01)
    assert anchors, "No non-lodging place for spatial comparison"
    return {
        "catalog_sha256": snapshot.digest,
        "records_round_tripped": len(restored),
        "name_category_region_search_cases": cases + 1,
        "spatial_anchor_cases": len(anchors),
        "max_db_search_ms": round(max(search_ms), 3),
        "comparison_ms": round((monotonic() - started) * 1000, 3),
        "independent_facility_truth_verified": False,
        "synthetic": synthetic,
    }


def verify(db_url: str, directory: Path, *, synthetic: bool = False) -> dict[str, Any]:
    import psycopg

    url = urlsplit(db_url)
    if (
        url.scheme not in {"postgresql", "postgres"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.port != 54322
        or url.username != "postgres"
        or url.path != "/postgres"
        or url.query
        or url.fragment
        or not url.password
    ):
        raise ValueError("Use the disposable local CLI database only")
    raw, snapshot = read_snapshot(directory, synthetic=synthetic)
    with psycopg.connect(
        host=url.hostname,
        port=url.port,
        dbname="postgres",
        user="postgres",
        password=unquote(url.password),
        sslmode="disable",
        connect_timeout=5,
    ) as conn:
        try:
            conn.execute("set local statement_timeout = '30s'")
            conn.execute(Path("../supabase/schema-drafts/catalog.sql").read_text(encoding="utf-8"))
            conn.execute("grant tabi_catalog_importer to postgres with set true")
            conn.execute("grant tabi_catalog_reader to postgres with set true")
            conn.execute("set local role tabi_catalog_importer")
            started = monotonic()
            assert import_snapshot(conn, raw, synthetic=synthetic) == snapshot.digest
            import_ms = (monotonic() - started) * 1000
            conn.execute("reset role")
            conn.execute("set local role tabi_catalog_reader")
            result = compare(conn, snapshot, synthetic=synthetic)
            result["import_ms"] = round(import_ms, 3)
            result["catalog_bytes"] = len(raw)
        finally:
            conn.rollback()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--status", type=Path, required=True)
    parser.add_argument("--synthetic-fixture", action="store_true")
    args = parser.parse_args()
    status = json.loads(bounded_read(args.status, MAX_REPORT_BYTES))
    report = verify(
        status.get("env", status)["DB_URL"], args.directory, synthetic=args.synthetic_fixture
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
