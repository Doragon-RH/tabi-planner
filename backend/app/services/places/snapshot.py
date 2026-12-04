"""Load a bounded, operator-reviewed catalog snapshot for hosted use."""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from app.services.places.catalog import CatalogPlace, PlaceCatalog, normalize

MAX_CATALOG_BYTES = 5_000_000
MAX_CATALOG_RECORDS = 20_000
# Only licenses already used by the initial OSM and Overture import contracts.
# A matching label is not a license review; publication still requires operator approval.
REVIEWABLE_LICENSES = {
    "osm": {"ODbL-1.0", "ODbL 1.0"},
    "overture": {"CDLA-Permissive-2.0", "CDLA Permissive 2.0"},
}
FIXTURE_MARKERS = re.compile(
    r"(?:^|[^a-z0-9])(synthetic|fixture|test-only|test|demo)(?:$|[^a-z0-9])"
)


def validate_reviewed_records(records: list[CatalogPlace]) -> None:
    if not records:
        raise ValueError("Reviewed catalog is empty")
    for place in records:
        if (
            place.license not in REVIEWABLE_LICENSES[place.source]
            or FIXTURE_MARKERS.search(normalize(place.dataset_version))
            or FIXTURE_MARKERS.search(normalize(place.source_id))
            or not place.region.strip()
            or not place.dataset_version.strip()
        ):
            raise ValueError("Catalog contains unreviewable or synthetic provenance")
        if place.source == "osm" and not re.fullmatch(
            r"(node|way|relation)/[1-9][0-9]*", place.source_id
        ):
            raise ValueError("Invalid reviewed OSM identity")


def load_catalog(path: str, *, expected_sha256: str | None = None) -> PlaceCatalog:
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError("local catalog exceeds size limit")
    if expected_sha256 is not None and (
        not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
        or hashlib.sha256(raw).hexdigest() != expected_sha256
    ):
        raise ValueError("Reviewed catalog digest mismatch")
    records = json.loads(raw)
    if not isinstance(records, list) or len(records) > MAX_CATALOG_RECORDS:
        raise ValueError("invalid local catalog")
    places = [CatalogPlace.model_validate(record) for record in records]
    if expected_sha256 is not None:
        validate_reviewed_records(places)
    return PlaceCatalog(places)


@lru_cache(maxsize=4)
def load_reviewed_catalog(path: str, expected_sha256: str) -> PlaceCatalog:
    # The validated snapshot remains immutable; API results are copies.
    # Publishing a different digest requires new configuration/restart.
    return load_catalog(path, expected_sha256=expected_sha256)
