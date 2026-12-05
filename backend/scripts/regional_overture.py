"""Explicit, bounded development check of a dated public Overture Places extract."""

import argparse
import hashlib
import json
import warnings
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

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

# Select Meta and Overture's own contributions under the same reviewed license.
# Other providers remain excluded; missing Meta license is explicitly reviewed.
POLICY = {
    "dataset_version": RELEASE,
    "reviewed_license": LICENSE,
    "sources": [
        {"dataset": "meta", "license": None},
        {"dataset": "meta", "license": LICENSE},
        {"dataset": "Overture", "license": LICENSE},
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
    # Aggregate only provenance labels, not facility names, coordinates or IDs.
    provenance: Counter[tuple[str, str, str]] = Counter()
    for feature in document.get("features", []):
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            continue
        sources = properties.get("sources")
        if not isinstance(sources, list):
            continue
        for source in sources:
            if not isinstance(source, dict):
                continue
            dataset = source.get("dataset")
            license_label = source.get("license")
            pointer = source.get("property")
            if not isinstance(dataset, str) or len(dataset) > 120:
                dataset = "<invalid>"
            if license_label is None:
                license_label = "<null>"
            elif not isinstance(license_label, str) or len(license_label) > 120:
                license_label = "<invalid>"
            if pointer == "":
                scope = "root"
            else:
                scope = "field" if isinstance(pointer, str) else "invalid"
            provenance[(dataset, license_label, scope)] += 1
    print(
        json.dumps(
            {
                "input_features": len(document.get("features", [])),
                "accepted": len(records),
                "rejected": rejected,
                "provenance": [
                    {"dataset": dataset, "license": label, "scope": scope, "count": count}
                    for (dataset, label, scope), count in provenance.most_common(30)
                ],
            },
            ensure_ascii=False,
        ),
        flush=True,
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


def download(directory: Path) -> dict[str, Any]:
    # The official development-only client uses anonymous public S3 access.
    import pyarrow as pa
    from overturemaps import record_batch_reader
    from overturemaps.core import StacIndexWarning
    from shapely import from_wkb

    directory.mkdir(parents=True, exist_ok=False)
    pa.set_cpu_count(2)
    pa.set_io_thread_count(2)
    with warnings.catch_warnings():
        # Never fall back to scanning the whole global Places dataset.
        warnings.simplefilter("error", StacIndexWarning)
        reader = record_batch_reader(
            "place",
            bbox=(WEST - 0.00002, SOUTH - 0.00002, EAST + 0.00002, NORTH + 0.00002),
            release=RELEASE,
            connect_timeout=30,
            request_timeout=60,
            stac=True,
        )
        if reader is None:
            raise ValueError("Official Overture client did not return a reader")
        rows = []
        try:
            for batch in reader:
                for row in batch.select(
                    [
                        "id",
                        "names",
                        "basic_category",
                        "taxonomy",
                        "operating_status",
                        "sources",
                        "geometry",
                    ]
                ).to_pylist():
                    point = from_wkb(row["geometry"])
                    if point is None or point.geom_type != "Point" or point.is_empty or point.has_z:
                        raise ValueError("Expected exact point geometry")
                    if not WEST <= point.x <= EAST or not SOUTH <= point.y <= NORTH:
                        continue
                    if len(rows) >= MAX_ROWS:
                        raise ValueError("Overture extract exceeds row limit")
                    rows.append(
                        (
                            row["id"],
                            json.dumps(row["names"], default=str),
                            row["basic_category"],
                            json.dumps(row["taxonomy"], default=str),
                            row["operating_status"],
                            json.dumps(row["sources"], default=str),
                            json.dumps({"type": "Point", "coordinates": [point.x, point.y]}),
                        )
                    )
        finally:
            reader.close()
        document = feature_document(rows)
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
