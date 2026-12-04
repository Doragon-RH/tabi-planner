"""Opt-in regional OSM/OSRM check. Never used by the running application."""

import argparse
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router, load_catalog
from app.services.places.catalog import CatalogPlace, distance_km
from app.services.places.import_catalog import MAX_OUTPUT_BYTES, convert, import_report
from app.services.routing.contracts import Coordinate
from app.services.routing.osrm import OsrmProvider, coordinate_string, get_json

BBOX = (35.7075, 139.768, 35.7145, 139.7795)
REGION = "東京都台東区（上野周辺）"
ENDPOINT = "https://overpass-api.de/api/interpreter"
MAX_XML_BYTES = 12_000_000
LOCAL_OSRM = "http://127.0.0.1:15000"


@dataclass(frozen=True, slots=True)
class PbfProvenance:
    snapshot_at: str
    source_url: str | None
    parent_sha256: str
    parent_bytes: int
    extraction_tool: str
    synthetic: bool

    def __post_init__(self) -> None:
        if (
            datetime.fromisoformat(self.snapshot_at.replace("Z", "+00:00")).utcoffset() is None
            or not re.fullmatch(r"[a-f0-9]{64}", self.parent_sha256)
            or self.parent_bytes <= 0
            or not self.extraction_tool.strip()
        ):
            raise ValueError("Invalid PBF provenance")
        if self.synthetic:
            if self.source_url is not None:
                raise ValueError("Synthetic PBF must not claim a public source")
        else:
            parsed = urlsplit(self.source_url or "")
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Reviewed public HTTPS source URL required")


def query() -> str:
    box = "(" + ",".join(str(value) for value in BBOX) + ")"
    return (
        "[out:xml][timeout:25][maxsize:33554432];("
        f'way["highway"]{box};relation["type"="restriction"]{box};'
        f'node["name"]{box};node["name:ja"]{box};'
        ");(._;>>;);out body;"
    )


def download() -> bytes:
    # One bounded request only; never retry, parallelize or fall back to public routing.
    headers = {"User-Agent": "tabi-planner opt-in regional development verification"}
    with httpx.Client(timeout=35, follow_redirects=False, trust_env=False) as client:
        with client.stream("POST", ENDPOINT, data={"data": query()}, headers=headers) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_XML_BYTES:
                    raise ValueError("Regional XML size limit exceeded")
    return bytes(body)


def inspect_xml(
    raw: bytes, *, provenance: PbfProvenance | None = None
) -> tuple[str, str, int, list[dict[str, Any]]]:
    if len(raw) > MAX_XML_BYTES or not raw:
        raise ValueError("Invalid regional XML size")
    # Parse UTF-8 only and reject DTD/entity declarations before parsing.
    content = raw.decode("utf-8")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", content, re.IGNORECASE):
        raise ValueError("XML declarations are unsupported")
    root = ElementTree.fromstring(content)
    if root.tag != "osm" or root.get("version") != "0.6" or root.find("remark") is not None:
        raise ValueError("Incomplete OSM XML")
    metadata = root.find("meta")
    version = metadata.get("osm_base") if metadata is not None else None
    attribution = (root.findtext("note") or "").strip()
    if provenance is not None:
        if version is not None and version != provenance.snapshot_at:
            raise ValueError("XML timestamp conflicts with parent PBF")
        version = provenance.snapshot_at
        attribution = (
            "Synthetic development fixture; not OSM data"
            if provenance.synthetic
            else "© OpenStreetMap contributors (ODbL 1.0)"
        )
    if not version or not attribution or len(attribution) > 1000:
        raise ValueError("OSM timestamp and attribution are required")
    if datetime.fromisoformat(version.replace("Z", "+00:00")).utcoffset() is None:
        raise ValueError("OSM timestamp must include a timezone")
    roads = sum(
        any(tag.get("k") == "highway" for tag in way.findall("tag")) for way in root.findall("way")
    )
    if roads == 0:
        raise ValueError("No road ways in regional snapshot")
    south, west, north, east = BBOX
    rows = []
    seen = set()
    for node in root.findall("node"):
        tags = {tag.get("k", ""): tag.get("v", "") for tag in node.findall("tag")}
        if not (tags.get("name") or tags.get("name:ja")):
            continue
        identity = int(node.get("id", "0"))
        lat = float(node.get("lat", "nan"))
        lon = float(node.get("lon", "nan"))
        if identity <= 0 or identity in seen or not isfinite(lat) or not isfinite(lon):
            raise ValueError("Invalid or duplicate named OSM node")
        seen.add(identity)
        if south <= lat <= north and west <= lon <= east:
            rows.append({"type": "node", "id": identity, "lat": lat, "lon": lon, "tags": tags})
    return version, attribution, roads, rows


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def prepare(
    raw: bytes,
    directory: Path,
    *,
    downloaded: bool,
    synthetic: bool = False,
    provenance: PbfProvenance | None = None,
) -> dict[str, Any]:
    if provenance is not None and downloaded:
        raise ValueError("PBF provenance requires offline input")
    version, attribution, roads, rows = inspect_xml(raw, provenance=provenance)
    fixture = ElementTree.fromstring(raw).get("generator") == "tabi-planner-test"
    fixture = fixture or (provenance is not None and provenance.synthetic)
    if synthetic != fixture or (synthetic and downloaded):
        raise ValueError("Synthetic fixtures require explicit offline fixture mode")
    license_name = "test-only" if synthetic else "ODbL-1.0"
    records, skipped = convert(
        "osm", {"elements": rows}, dataset_version=version, license_name=license_name, region=REGION
    )
    if len(records) < 3:
        raise ValueError("Regional catalog requires at least three named supported facilities")
    encoded = json.dumps(
        [item.model_dump(mode="json") for item in records], ensure_ascii=False
    ).encode("utf-8")
    if len(encoded) > MAX_OUTPUT_BYTES:
        raise ValueError("Regional catalog exceeds size limit")
    report = import_report(
        records,
        skipped,
        raw,
        encoded,
        source="osm",
        dataset_version=version,
        license_name=license_name,
        region=REGION,
        expectations=[],
    )
    source_mode = "overpass_download" if downloaded else "operator_supplied_xml"
    if provenance is not None:
        source_mode = "operator_supplied_pbf"
    if synthetic:
        source_mode = "synthetic_fixture"
    report.update(
        {
            "source_mode": source_mode,
            "source_url": ENDPOINT if downloaded else provenance.source_url if provenance else None,
            "pbf_provenance": asdict(provenance) if provenance else None,
            "attribution": attribution,
            "license_reference": None if synthetic else "https://www.openstreetmap.org/copyright",
            "prepared_at": datetime.now(UTC).isoformat(),
            "bbox_south_west_north_east": BBOX,
            "road_ways": roads,
            "independent_facility_truth_verified": False,
            "on_road_accuracy_verified": False,
        }
    )
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "regional.osm").write_bytes(raw)
    (directory / "catalog.json").write_bytes(encoded)
    (directory / "import-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def search_checks(directory: Path, records: list[CatalogPlace]) -> list[dict[str, Any]]:
    # Exercise the production search/lookup handlers using a file-loaded catalog.
    app = FastAPI()
    app.include_router(create_places_router(load_catalog(str(directory / "catalog.json"))))
    samples: dict[tuple[str, bool], CatalogPlace] = {}
    for record in sorted(records, key=lambda p: p.catalog_id):
        samples.setdefault((record.category, record.is_lodging), record)
    checks = []
    with TestClient(app) as client:
        for record in samples.values():
            path = "/api/v1/places/"
            params = {"q": record.name, "region": REGION, "limit": 20}
            if not record.is_lodging:
                params["category"] = record.category
            response = client.get(
                path + ("lodging" if record.is_lodging else "search"), params=params
            )
            response.raise_for_status()
            found = any(p["catalog_id"] == record.catalog_id for p in response.json()["places"])
            lookup = client.get(path + "catalog", params={"catalog_id": record.catalog_id})
            lookup.raise_for_status()
            evidence = lookup.json()
            matches = (
                evidence["name"] == record.name
                and evidence["latitude"] == record.latitude
                and evidence["longitude"] == record.longitude
                and evidence["dataset_version"] == record.dataset_version
                and evidence["source_url"] == record.source_url
                and evidence["license"] == record.license
            )
            checks.append(
                {
                    "catalog_id": record.catalog_id,
                    "name": record.name,
                    "search_found": found,
                    "source_matches": matches,
                }
            )
    return checks


def select_samples(records: list[CatalogPlace]) -> list[CatalogPlace]:
    # Deterministic geographically spread samples, selected before consulting OSRM.
    pool = sorted(records, key=lambda p: p.catalog_id)
    selected = [pool.pop(0)]

    def separation(place: CatalogPlace) -> float:
        return min(
            distance_km((place.latitude, place.longitude), (p.latitude, p.longitude))
            for p in selected
        )

    while pool and len(selected) < 4:
        chosen = max(pool, key=separation)
        if separation(chosen) < 0.1:
            break
        selected.append(chosen)
        pool.remove(chosen)
    return selected


def verify_routes(records: list[CatalogPlace]) -> dict[str, Any]:
    provider = OsrmProvider(LOCAL_OSRM)
    usable = []
    snap_checks = []
    for record in select_samples(records):
        point = Coordinate(record.latitude, record.longitude)
        url = LOCAL_OSRM + "/nearest/v1/driving/" + coordinate_string([point]) + "?number=1"
        nearest = get_json(url, 10)
        if nearest.get("code") != "Ok":
            raise ValueError("Local OSRM nearest query unavailable")
        distance = nearest["waypoints"][0]["distance"]
        if type(distance) not in (float, int) or not isfinite(distance) or distance < 0:
            raise ValueError("Invalid road snapping distance")
        accepted = distance <= 100
        snap_checks.append(
            {"catalog_id": record.catalog_id, "distance_meters": distance, "within_100m": accepted}
        )
        if accepted:
            usable.append((record, point))
    checks = []
    if len(usable) >= 2:
        matrix = provider.matrix([point for _, point in usable])
        now = datetime.now(UTC)
        for i, (origin, start) in enumerate(usable):
            for j, (destination, end) in enumerate(usable):
                if i == j:
                    continue
                route = provider.route_with_geometry(start, end, now)
                cell = matrix[i][j]
                agrees = route is None and cell is None
                if route is not None and cell is not None:
                    agrees = (
                        route.duration_seconds > 0
                        and route.distance_meters is not None
                        and route.distance_meters > 0
                        and cell.distance_meters is not None
                        and abs(route.duration_seconds - cell.duration_seconds) <= 2
                        and abs(route.distance_meters - cell.distance_meters)
                        <= max(5, 0.01 * route.distance_meters)
                    )
                checks.append(
                    {
                        "origin": origin.catalog_id,
                        "destination": destination.catalog_id,
                        "reachable": route is not None,
                        "route_seconds": route.duration_seconds if route else None,
                        "route_meters": route.distance_meters if route else None,
                        "table_seconds": cell.duration_seconds if cell else None,
                        "table_meters": cell.distance_meters if cell else None,
                        "geometry_available": route is not None and route.geometry is not None,
                        "agrees": agrees,
                    }
                )
    return {
        "snap_checks": snap_checks,
        "route_checks": checks,
        "passed": bool(checks)
        and all(c["agrees"] for c in checks)
        and any(c["reachable"] and c["geometry_available"] for c in checks),
    }


def verify(directory: Path) -> dict[str, Any]:
    report = json.loads((directory / "import-report.json").read_text(encoding="utf-8"))
    raw = (directory / "regional.osm").read_bytes()
    encoded = (directory / "catalog.json").read_bytes()
    if report["input_sha256"] != digest(raw) or report["output_sha256"] != digest(encoded):
        raise ValueError("Snapshot digest mismatch")
    records = [CatalogPlace.model_validate(item) for item in json.loads(encoded)]
    checks = search_checks(directory, records)
    routes = verify_routes(records)
    return {
        "import": report,
        "search_round_trip": checks,
        "routing": routes,
        "passed": bool(checks)
        and all(c["search_found"] and c["source_matches"] for c in checks)
        and routes["passed"],
        "scope": "bounded catalog round-trip and local OSRM model consistency; not ground truth",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    collect = sub.add_parser("prepare")
    source = collect.add_mutually_exclusive_group(required=True)
    source.add_argument("--download", action="store_true")
    source.add_argument("--input", type=Path)
    collect.add_argument("--directory", type=Path, required=True)
    collect.add_argument("--synthetic-fixture", action="store_true")
    validate = sub.add_parser("verify")
    validate.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        if args.synthetic_fixture and args.download:
            parser.error("Fixture mode requires offline input")
        if args.directory.exists():
            parser.error("Choose a new directory before fetching data")
        if args.download:
            raw = download()
        else:
            with args.input.open("rb") as stream:
                raw = stream.read(MAX_XML_BYTES + 1)
        report = prepare(
            raw, args.directory, downloaded=args.download, synthetic=args.synthetic_fixture
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    report = verify(args.directory)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
