"""Explicit one-shot download of a small OSM node export for development only."""

import argparse
import json
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

ENDPOINT = "https://overpass-api.de/api/interpreter"
MAX_BYTES = 5_000_000


def build_query(south: float, west: float, north: float, east: float) -> str:
    if (
        not all(isfinite(value) for value in (south, west, north, east))
        or not -90 <= south < north <= 90
        or not -180 <= west < east <= 180
        or north - south > 0.025
        or east - west > 0.025
    ):
        raise ValueError("bbox must be a small valid south,west,north,east rectangle")
    box = f"({south:.7f},{west:.7f},{north:.7f},{east:.7f})"
    filters = (
        '["amenity"~"^(restaurant|cafe|fast_food|food_court)$"]',
        '["tourism"~"^(museum|gallery|attraction|viewpoint|zoo|aquarium)$"]',
        '["tourism"~"^(hotel|hostel|guest_house|motel)$"]',
        '["leisure"~"^(park|garden|nature_reserve)$"]',
        '["historic"]',
        '["shop"]',
    )
    lines = [
        f'node["{name_key}"]{tags}{box};' for name_key in ("name", "name:ja") for tags in filters
    ]
    return "[out:json][timeout:20];(" + "".join(lines) + ");out body;"


def inspect_export(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise ValueError("OSM regional export exceeds size limit")
    document = json.loads(raw)
    if (
        not isinstance(document, dict)
        or document.get("remark")
        or not isinstance(document.get("elements"), list)
    ):
        raise ValueError("OSM export is incomplete or invalid")
    metadata = document.get("osm3s")
    if not isinstance(metadata, dict):
        raise ValueError("OSM source metadata missing")
    timestamp = metadata.get("timestamp_osm_base")
    copyright = metadata.get("copyright")
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("OSM dataset timestamp missing")
    if not isinstance(copyright, str) or not copyright.strip():
        raise ValueError("OSM copyright metadata missing")
    return {
        "dataset_version": timestamp,
        "copyright": copyright,
        "raw_records": len(document["elements"]),
        "bytes": len(raw),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bbox", type=float, nargs=4, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--endpoint", default=ENDPOINT)
    args = parser.parse_args()
    url = urlsplit(args.endpoint)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        parser.error("use an explicit HTTPS Overpass interpreter URL")
    if args.output.exists():
        parser.error("output already exists")
    query = build_query(*args.bbox)
    request = Request(
        args.endpoint,
        data=urlencode({"data": query}).encode(),
        headers={
            "Accept": "application/json",
            "User-Agent": "tabi-planner manual regional development import",
        },
    )
    # One bounded request, no automatic retry or dependency in the running API.
    with urlopen(request, timeout=30) as response:
        raw = response.read(MAX_BYTES + 1)
    metadata = inspect_export(raw)
    with args.output.open("xb") as stream:
        stream.write(raw)
    print(json.dumps(metadata, ensure_ascii=False))


if __name__ == "__main__":
    main()
