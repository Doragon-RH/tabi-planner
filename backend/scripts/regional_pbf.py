"""Cut a reviewed local PBF into the existing bounded Ueno verification pipeline."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scripts.regional_osm import BBOX, MAX_XML_BYTES, PbfProvenance, prepare

MAX_PARENT_BYTES = 800_000_000
MAX_CUT_BYTES = 80_000_000


def osmium(*args: str, capture: bool = False) -> str:
    result = subprocess.run(
        ["osmium", *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        timeout=240,
    )
    return result.stdout.strip() if capture else ""


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_size(path: Path, limit: int) -> int:
    if not path.is_file() or not 0 < (size := path.stat().st_size) <= limit:
        raise ValueError("PBF or regional extract exceeds size limit or is missing")
    return size


def prepare_pbf(
    parent: Path,
    directory: Path,
    *,
    source_url: str | None,
    synthetic: bool = False,
) -> dict[str, Any]:
    if directory.exists():
        raise FileExistsError("Choose a new output directory")
    parent = parent.resolve(strict=True)
    if not parent.name.endswith(".osm.pbf"):
        raise ValueError("Expected an OSM PBF file")
    size = checked_size(parent, MAX_PARENT_BYTES)
    initial_hash = file_hash(parent)
    version = osmium("--version", capture=True).splitlines()[0]
    generator = osmium("fileinfo", "-g", "header.option.generator", str(parent), capture=True)
    if (generator == "tabi-planner-test") != synthetic:
        raise ValueError("Synthetic PBF requires explicit fixture mode")
    stamp = osmium(
        "fileinfo", "-g", "header.option.osmosis_replication_timestamp", str(parent), capture=True
    )
    provenance = PbfProvenance(stamp, source_url, initial_hash, size, version, synthetic)

    south, west, north, east = BBOX
    box = f"{west},{south},{east},{north}"
    with TemporaryDirectory(prefix="tabi-region-") as temporary:
        cut = Path(temporary) / "cut.osm.pbf"
        xml = Path(temporary) / "filtered.osm"
        # Complete crossing ways and turn-restriction relations before filtering.
        osmium(
            "extract",
            "-b",
            box,
            "--strategy",
            "smart",
            "-S",
            "types=restriction",
            str(parent),
            "-o",
            str(cut),
        )
        checked_size(cut, MAX_CUT_BYTES)
        osmium(
            "tags-filter",
            str(cut),
            "nw/highway",
            "r/type=restriction",
            "n/name",
            "n/name:ja",
            "-o",
            str(xml),
        )
        checked_size(xml, MAX_XML_BYTES)
        osmium("check-refs", "--check-relations", str(xml))
        if checked_size(parent, MAX_PARENT_BYTES) != size or file_hash(parent) != initial_hash:
            raise ValueError("Parent PBF changed during extraction")
        with xml.open("rb") as stream:
            raw = stream.read(MAX_XML_BYTES + 1)
        return prepare(
            raw, directory, downloaded=False, synthetic=synthetic, provenance=provenance
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-url")
    source.add_argument("--synthetic-fixture", action="store_true")
    args = parser.parse_args()
    report = prepare_pbf(
        args.input, args.directory, source_url=args.source_url, synthetic=args.synthetic_fixture
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
