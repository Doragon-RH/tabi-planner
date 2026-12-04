"""Select a recent dated Kanto snapshot from the official HTTPS listing."""

import argparse
import re
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://download.geofabrik.de/asia/japan/"
MAX_LIST_BYTES = 1_000_000


class SnapshotLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for key, value in attrs:
            if key != "href" or value is None:
                continue
            if value.startswith(BASE):
                value = value[len(BASE) :]
            if re.fullmatch(r"kanto-[0-9]{6}\.osm\.pbf", value):
                self.names.add(value)


def select_source(html: str, today: date) -> str:
    parser = SnapshotLinks()
    parser.feed(html)
    dated: list[tuple[date, str]] = []
    for name in parser.names:
        try:
            snapshot = datetime.strptime(name[6:12], "%y%m%d").date()
        except ValueError:
            continue
        if 0 <= (today - snapshot).days <= 7:
            dated.append((snapshot, name))
    if not dated:
        raise ValueError("No recent dated Kanto file on official listing")
    return BASE + max(dated)[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("listing", type=Path)
    parser.add_argument("--today", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    try:
        with args.listing.open("rb") as stream:
            raw = stream.read(MAX_LIST_BYTES + 1)
        if len(raw) > MAX_LIST_BYTES:
            raise ValueError("Official listing exceeds size limit")
        print(select_source(raw.decode("utf-8"), args.today))
    except (ValueError, OSError):
        parser.error("Cannot select a recent dated Kanto file")


if __name__ == "__main__":
    main()
