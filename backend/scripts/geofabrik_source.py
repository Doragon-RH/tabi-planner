"""Resolve only the expected dated Geofabrik Kanto snapshot over HTTPS."""

import argparse
import re
from urllib.parse import urlsplit

LATEST = "https://download.geofabrik.de/asia/japan/kanto-latest.osm.pbf"


def resolve_source(redirect: str) -> str:
    if not redirect:
        return LATEST
    value = urlsplit(redirect)
    if (
        value.scheme not in {"http", "https"}
        or value.netloc != "download.geofabrik.de"
        or value.query
        or value.fragment
        or not re.fullmatch(r"/asia/japan/kanto-[0-9]{6}\.osm\.pbf", value.path)
    ):
        raise ValueError("Unexpected Geofabrik redirect; do not download")
    # Never make a request over HTTP, even if an official redirect spells it that way.
    return "https://download.geofabrik.de" + value.path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("redirect")
    args = parser.parse_args()
    try:
        print(resolve_source(args.redirect))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
