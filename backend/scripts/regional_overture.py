"""Explicit, bounded development check of a dated public Overture Places extract."""

import argparse
import gzip
import hashlib
import json
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from app.services.places.catalog import PlaceCatalog
from app.services.places.import_catalog import convert, load_overture_policy
from app.services.places.snapshot import validate_reviewed_records

RELEASE = "2026-11-18.0"
SOURCE = f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=places/type=place/*.parquet"
LICENSE = "CDLA-Permissive-2.0"
REGION = "上野周辺"
WEST, SOUTH, EAST, NORTH = 139.77, 35.71, 139.78, 35.72
MAX_ROWS = 5000
MAX_BYTES = 10_000_000
MAX_EXTENSION_BYTES = 128_000_000

# Only the Meta dataset is selected for this initial evaluation, based on the
# published attribution page. Missing source-level license is explicitly reviewed.
POLICY = {
    "dataset_version": RELEASE,
    "reviewed_license": LICENSE,
    "sources": [
        {"dataset": "meta", "license": None},
        {"dataset": "meta", "license": LICENSE},
    ],
}


def feature_document(rows: Iterable[tuple[Any, ...]]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    for identity, names, category, taxonomy, status, sources, geometry in rows:
        if len(features) >= MAX_ROWS:
            raise ValueError("Overture extract exceeds row limit")
        point = json.loads(geometry) if geometry else None
        if (
            not isinstance(point, dict)
            or point.get("type") != "Point"
            or not isinstance(point.get("coordinates"), list)
            or len(point["coordinates"]) != 2
        ):
            raise ValueError("Expected exact point geometry")
        lon, lat = point["coordinates"]
        if (
            type(lon) not in {int, float}
            or type(lat) not in {int, float}
            or not WEST <= lon <= EAST
            or not SOUTH <= lat <= NORTH
        ):
            raise ValueError("Point outside reviewed extract bounds")
        features.append(
            {
                "type": "Feature",
                "geometry": point,
                "properties": {
                    "id": identity,
                    "names": json.loads(names) if names else None,
                    "basic_category": category,
                    "taxonomy": json.loads(taxonomy) if taxonomy else None,
                    "operating_status": status,
                    "sources": json.loads(sources) if sources else None,
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


def verify(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise ValueError("Overture extract exceeds byte limit")
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("Expected a feature collection")
    approved = load_overture_policy(POLICY, dataset_version=RELEASE, license_name=LICENSE)
    records, rejected = convert(
        "overture",
        document,
        dataset_version=RELEASE,
        license_name=LICENSE,
        region=REGION,
        approved_overture_sources=approved,
    )
    validate_reviewed_records(records)
    catalog = PlaceCatalog(records)
    for record in records:
        if not WEST <= record.longitude <= EAST or not SOUTH <= record.latitude <= NORTH:
            raise ValueError("Imported point outside reviewed bounds")
        if catalog.get(record.catalog_id) != record:
            raise ValueError("Imported identity or properties changed")
    representatives = {}
    for record in records:
        representatives.setdefault((record.category, record.is_lodging), record)
    if len(records) < 5 or not any(record.category == "restaurant" for record in records):
        raise ValueError("Too few usable reviewed facilities for the regional check")
    for record in representatives.values():
        hits = catalog.search(
            record.name,
            region=REGION,
            category=record.category,
            lodging=record.is_lodging,
            limit=100,
        )
        if record.catalog_id not in {hit.catalog_id for hit in hits}:
            raise ValueError("Representative catalog search did not preserve identity")
    return {
        "release": RELEASE,
        "source": SOURCE,
        "license": LICENSE,
        "attribution": "Overture Maps Foundation; data from Meta",
        "license_evidence": "https://docs.overturemaps.org/attribution/#places",
        "bbox": [WEST, SOUTH, EAST, NORTH],
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "accepted": len(records),
        "rejected": rejected,
        "representative_searches": len(representatives),
        "commercial_use_approved": False,
    }


def fetch_signed_extension(directory: Path, name: str) -> Path:
    # HTTPS bootstrap via the standard library avoids httpfs depending on itself.
    url = f"https://extensions.duckdb.org/v1.4.4/linux_amd64/{name}.duckdb_extension.gz"
    with urlopen(url, timeout=60) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected extension download redirect")
        compressed = response.read(MAX_EXTENSION_BYTES + 1)
    if len(compressed) > MAX_EXTENSION_BYTES:
        raise ValueError("Extension download exceeds limit")
    with gzip.GzipFile(fileobj=BytesIO(compressed)) as stream:
        binary = stream.read(MAX_EXTENSION_BYTES + 1)
    if len(binary) > MAX_EXTENSION_BYTES:
        raise ValueError("Extension binary exceeds limit")
    path = directory / f"{name}.duckdb_extension"
    with path.open("xb") as stream:
        stream.write(binary)
    return path.resolve()


def download(directory: Path) -> dict[str, Any]:
    # Imported only in the explicitly invoked development tool; not a runtime dependency.
    import duckdb

    directory.mkdir(parents=True, exist_ok=False)
    with duckdb.connect(":memory:") as db:
        db.execute("SET threads=2")
        db.execute("SET memory_limit='768MB'")
        # Loading locally still enforces DuckDB's default extension signature checks.
        for extension in ("httpfs", "spatial"):
            db.load_extension(str(fetch_signed_extension(directory, extension)))
        db.execute("SET s3_region='us-west-2'")
        cursor = db.execute(
            f"""
            SELECT id, CAST(names AS JSON), basic_category, CAST(taxonomy AS JSON),
                   operating_status, CAST(sources AS JSON), ST_AsGeoJSON(geometry)
            FROM read_parquet('{SOURCE}')
            WHERE bbox.xmin BETWEEN ? AND ? AND bbox.ymin BETWEEN ? AND ?
              AND ST_X(geometry) BETWEEN ? AND ? AND ST_Y(geometry) BETWEEN ? AND ?
            LIMIT {MAX_ROWS + 1}
            """,
            [
                WEST - 0.00002,
                EAST + 0.00002,
                SOUTH - 0.00002,
                NORTH + 0.00002,
                WEST,
                EAST,
                SOUTH,
                NORTH,
            ],
        )
        document = feature_document(cursor.fetchall())
    raw = json.dumps(document, ensure_ascii=False, allow_nan=False).encode()
    report = verify(raw)
    with (directory / "extract.geojson").open("xb") as stream:
        stream.write(raw)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(download(args.directory), ensure_ascii=False))


if __name__ == "__main__":
    main()
