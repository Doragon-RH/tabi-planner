"""Convert reviewed regional POI exports into the existing local catalog format."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from app.domain.planning import Category
from app.services.places.catalog import CatalogPlace, PlaceCatalog, Source

MAX_INPUT_BYTES = 50_000_000
MAX_OUTPUT_BYTES = 5_000_000
MAX_RECORDS = 20_000
OSM_LODGING_TAGS = {"hotel", "hostel", "guest_house", "motel"}


def osm_category(tags: dict[str, Any]) -> Category | None:
    if tags.get("amenity") in {"restaurant", "cafe", "fast_food", "food_court"}:
        return "restaurant"
    if tags.get("tourism") in {"museum", "gallery"}:
        return "museum"
    if tags.get("leisure") in {"park", "garden", "nature_reserve"}:
        return "park"
    tourist_site = tags.get("tourism") in {"attraction", "viewpoint", "zoo", "aquarium"}
    if tourist_site or tags.get("historic"):
        return "sightseeing"
    if tags.get("shop") not in {None, "", "no", "vacant"}:
        return "shopping"
    return None


def overture_category(properties: dict[str, Any]) -> Category | None:
    labels = {properties.get("basic_category")}
    taxonomy = properties.get("taxonomy")
    if isinstance(taxonomy, dict):
        labels.add(taxonomy.get("primary"))
        hierarchy = taxonomy.get("hierarchy")
        if isinstance(hierarchy, list):
            labels.update(hierarchy)
    # Pre-September 2026 releases can still contain categories.primary.
    legacy = properties.get("categories")
    if isinstance(legacy, dict):
        labels.add(legacy.get("primary"))
    if labels & {"restaurant", "casual_eatery", "cafe", "food_and_drink", "coffee_shop"}:
        return "restaurant"
    if labels & {"museum", "art_museum", "art_gallery"}:
        return "museum"
    if labels & {"park", "garden", "nature_reserve", "botanical_garden"}:
        return "park"
    if labels & {"tourist_attraction", "landmark", "historical_landmark", "zoo", "aquarium"}:
        return "sightseeing"
    if labels & {"shopping", "shopping_mall", "retail", "bookstore", "gift_shop"}:
        return "shopping"
    return None


def load_overture_policy(
    policy: object, *, dataset_version: str, license_name: str
) -> set[tuple[str, str | None]]:
    """Require an operator-reviewed source list tied to the exact data release."""
    if (
        not isinstance(policy, dict)
        or policy.get("dataset_version") != dataset_version
        or policy.get("reviewed_license") != license_name
    ):
        raise ValueError("source policy must match dataset version and reviewed license")
    sources = policy.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("source policy requires a nonempty sources list")
    approved: set[tuple[str, str | None]] = set()
    for source in sources:
        if not isinstance(source, dict) or set(source) != {"dataset", "license"}:
            raise ValueError("source policy requires explicit dataset and license pairs")
        dataset, license_label = source["dataset"], source["license"]
        if not isinstance(dataset, str) or not dataset.strip():
            raise ValueError("source policy dataset must be nonempty")
        if license_label is not None and (
            not isinstance(license_label, str) or not license_label.strip()
        ):
            raise ValueError("source policy license must be nonempty or explicitly null")
        approved.add((dataset, license_label))
    if len(approved) != len(sources):
        raise ValueError("duplicate source policy entry")
    return approved


def overture_sources_approved(
    properties: dict[str, Any], approved: set[tuple[str, str | None]]
) -> bool:
    """Reject the whole feature if any root or field-level source is unreviewed."""
    sources = properties.get("sources")
    if not isinstance(sources, list) or not sources:
        return False
    root_found = False
    for source in sources:
        if not isinstance(source, dict):
            return False
        pointer, dataset, license_label = (
            source.get("property"),
            source.get("dataset"),
            source.get("license"),
        )
        if not isinstance(pointer, str) or (
            pointer and (not pointer.startswith("/") or re.search(r"~(?![01])", pointer))
        ):
            return False
        if not isinstance(dataset, str) or not dataset.strip():
            return False
        if license_label is not None and not isinstance(license_label, str):
            return False
        if (dataset, license_label) not in approved:
            return False
        root_found = root_found or pointer == ""
    return root_found


def convert(
    source: Source,
    document: dict[str, Any],
    *,
    dataset_version: str,
    license_name: str,
    region: str,
    approved_overture_sources: set[tuple[str, str | None]] | None = None,
) -> tuple[list[CatalogPlace], dict[str, int]]:
    """Input is a preselected regional export, not an automatic license check."""
    if not dataset_version.strip() or not license_name.strip() or not region.strip():
        raise ValueError("dataset version, reviewed license and region are required")
    if approved_overture_sources is not None and source != "overture":
        raise ValueError("source policy only applies to Overture")
    if source == "overture" and document.get("type") != "FeatureCollection":
        raise ValueError("Overture input must be a GeoJSON FeatureCollection")
    rows = document.get("elements" if source == "osm" else "features")
    if not isinstance(rows, list):
        raise ValueError("input does not match the source export format")
    accepted: list[CatalogPlace] = []
    rejected: Counter[str] = Counter()
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            rejected["invalid"] += 1
            continue
        try:
            if source == "osm":
                tags = row.get("tags")
                if not isinstance(tags, dict):
                    rejected["no_tags"] += 1
                    continue
                name = tags.get("name:ja") or tags.get("name")
                is_lodging = tags.get("tourism") in OSM_LODGING_TAGS
                category = "other" if is_lodging else osm_category(tags)
                kind = row.get("type")
                source_id = row.get("id")
                if (
                    kind not in {"node", "way", "relation"}
                    or type(source_id) is not int
                    or source_id <= 0
                ):
                    raise ValueError("invalid OSM identity")
                identity = f"{kind}/{source_id}"
                # Only nodes have actual point positions. Other objects need reviewed entrances.
                if kind != "node":
                    rejected["needs_routing_point"] += 1
                    continue
                latitude, longitude = row.get("lat"), row.get("lon")
                opening_hours = tags.get("opening_hours")
            else:
                props = row.get("properties")
                geometry = row.get("geometry")
                if not isinstance(props, dict) or not isinstance(geometry, dict):
                    raise ValueError("missing feature properties or geometry")
                if approved_overture_sources is not None and not overture_sources_approved(
                    props, approved_overture_sources
                ):
                    rejected["unapproved_provenance"] += 1
                    continue
                if props.get("operating_status") in {"permanently_closed", "temporarily_closed"}:
                    rejected["closed"] += 1
                    continue
                names = props.get("names")
                name = names.get("primary") if isinstance(names, dict) else None
                # Accept only explicit hotel labels; broader accommodation taxonomy needs review.
                taxonomy = props.get("taxonomy")
                legacy = props.get("categories")
                is_lodging = (
                    props.get("basic_category") == "hotel"
                    or (isinstance(taxonomy, dict) and taxonomy.get("primary") == "hotel")
                    or (isinstance(legacy, dict) and legacy.get("primary") == "hotel")
                )
                category = "other" if is_lodging else overture_category(props)
                feature_id = props.get("id") or row.get("id")
                if not isinstance(feature_id, str) or not feature_id.strip():
                    raise ValueError("invalid Overture identity")
                identity = feature_id
                coords = geometry.get("coordinates")
                if (
                    geometry.get("type") != "Point"
                    or not isinstance(coords, list)
                    or len(coords) < 2
                ):
                    raise ValueError("expected point geometry")
                longitude, latitude = coords[:2]
                opening_hours = None
            # Reject coercion of booleans and strings into real-world coordinates.
            if type(latitude) not in {int, float} or type(longitude) not in {int, float}:
                raise ValueError("coordinates must be numeric JSON values")
            if not isinstance(name, str) or not name.strip():
                rejected["unnamed"] += 1
                continue
            if category is None:
                rejected["unsupported_category"] += 1
                continue
            place = CatalogPlace.model_validate(
                {
                    "source": source,
                    "source_id": identity,
                    "dataset_version": dataset_version,
                    "license": license_name,
                    "name": name,
                    "latitude": latitude,
                    "longitude": longitude,
                    "category": category,
                    "is_lodging": is_lodging,
                    "region": region,
                    "opening_hours": opening_hours,
                }
            )
            if place.catalog_id in seen:
                raise ValueError("duplicate source ID in regional export")
        except (ValueError, TypeError):
            rejected["invalid"] += 1
            continue
        seen.add(place.catalog_id)
        accepted.append(place)
        if len(accepted) > MAX_RECORDS:
            raise ValueError("too many records for the local catalog")
    PlaceCatalog(accepted)
    return accepted, dict(rejected)


def import_report(
    records: list[CatalogPlace],
    skipped: dict[str, int],
    raw: bytes,
    encoded: bytes,
    *,
    source: Source,
    dataset_version: str,
    license_name: str,
    region: str,
    expectations: list[tuple[str, str]],
) -> dict[str, Any]:
    """Record reproducible import and operator-selected search checks."""
    catalog = PlaceCatalog(records)
    checks = []
    for query, expected_id in expectations:
        if not query.strip() or not expected_id.strip():
            raise ValueError("search check requires query and expected catalog ID")
        hits = catalog.search(query, region=region, lodging=None, limit=20)
        ids = [place.catalog_id for place in hits]
        checks.append(
            {
                "query": query,
                "expected_id": expected_id,
                "returned_ids": ids,
                "passed": expected_id in ids,
            }
        )
    return {
        "source": source,
        "dataset_version": dataset_version,
        "license": license_name,
        "region": region,
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "output_sha256": hashlib.sha256(encoded).hexdigest(),
        "input_bytes": len(raw),
        "output_bytes": len(encoded),
        "accepted": len(records),
        "skipped": skipped,
        "categories": dict(sorted(Counter(place.category for place in records).items())),
        "lodging_records": sum(place.is_lodging for place in records),
        "opening_hours_present": sum(place.opening_hours is not None for place in records),
        "opening_hours_unknown": sum(place.opening_hours is None for place in records),
        "search_checks": checks,
    }


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["osm", "overture"], required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset-version", required=True)
    parser.add_argument("--reviewed-license", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--overture-source-policy", type=Path)
    parser.add_argument("--min-records", type=int, default=0)
    parser.add_argument(
        "--expect", nargs=2, action="append", default=[], metavar=("QUERY", "CATALOG_ID")
    )
    args = parser.parse_args()
    with args.input.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        parser.error("input exceeds local import size limit")
    data = json.loads(raw)
    if not isinstance(data, dict):
        parser.error("input must be a JSON object")
    approved_sources = None
    policy_digest = None
    if args.source == "overture":
        if args.overture_source_policy is None:
            parser.error("Overture import requires a reviewed --overture-source-policy")
        with args.overture_source_policy.open("rb") as stream:
            policy_raw = stream.read(65_537)
        if len(policy_raw) > 65_536:
            parser.error("source policy exceeds size limit")
        try:
            approved_sources = load_overture_policy(
                json.loads(policy_raw, object_pairs_hook=unique_object),
                dataset_version=args.dataset_version,
                license_name=args.reviewed_license,
            )
        except ValueError as exc:
            parser.error(str(exc))
        policy_digest = hashlib.sha256(policy_raw).hexdigest()
    elif args.overture_source_policy is not None:
        parser.error("source policy only applies to Overture")
    records, skipped = convert(
        args.source,
        data,
        dataset_version=args.dataset_version,
        license_name=args.reviewed_license,
        region=args.region,
        approved_overture_sources=approved_sources,
    )
    payload = json.dumps([item.model_dump(mode="json") for item in records], ensure_ascii=False)
    encoded = payload.encode("utf-8")
    if len(encoded) > MAX_OUTPUT_BYTES:
        parser.error("output exceeds local catalog limit")
    if args.min_records < 0 or len(records) < args.min_records:
        parser.error("regional catalog does not meet minimum record count")
    report = import_report(
        records,
        skipped,
        raw,
        encoded,
        source=args.source,
        dataset_version=args.dataset_version,
        license_name=args.reviewed_license,
        region=args.region,
        expectations=[(query, expected) for query, expected in args.expect],
    )
    if policy_digest is not None:
        report["source_policy_sha256"] = policy_digest
    if any(not check["passed"] for check in report["search_checks"]):
        print(json.dumps(report, ensure_ascii=False))
        parser.error("one or more expected facility IDs were not found")
    # Do not overwrite an existing reviewed dataset.
    with args.output.open("xb") as stream:
        stream.write(encoded)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
