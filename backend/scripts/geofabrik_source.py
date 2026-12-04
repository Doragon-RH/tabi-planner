"""Resolve the current Geofabrik Kanto HTTPS snapshot without following redirects."""

import argparse
import re
from datetime import date, datetime
from urllib.parse import urlsplit

BASE = "https://download.geofabrik.de/asia/japan/kanto/"
LATEST = BASE + "kanto-latest.osm.pbf"


def resolve_source(status: int, redirect: str, today: date) -> str:
    if status == 200 and not redirect:
        return LATEST
    if status not in {301, 302, 303, 307, 308} or not redirect:
        raise ValueError("Unexpected response from official Kanto source")
    target = urlsplit(redirect)
    if (
        target.scheme not in {"http", "https"}
        or target.netloc != "download.geofabrik.de"
        or target.query
        or target.fragment
    ):
        raise ValueError("Unexpected Geofabrik redirect host or query")
    match = re.fullmatch(r"/asia/japan/kanto/(kanto-([0-9]{6})\.osm\.pbf)", target.path)
    if match is None:
        raise ValueError("Unexpected Geofabrik redirect path")
    snapshot = datetime.strptime(match[2], "%y%m%d").date()
    if not 0 <= (today - snapshot).days <= 7:
        raise ValueError("Unexpected snapshot date")
    # The target must match the new official path. Never send a request over HTTP.
    return BASE + match[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", type=int, required=True)
    parser.add_argument("--redirect", default="")
    parser.add_argument("--today", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        print(resolve_source(args.status, args.redirect, args.today))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
