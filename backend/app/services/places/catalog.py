"""Source-qualified facility records shared by search and recommendation."""

import re
import unicodedata
from collections.abc import Iterable
from math import asin, cos, radians, sin, sqrt
from typing import Literal

from pydantic import Field, field_validator

from app.domain.planning import Category, DomainModel, PlaceName

Source = Literal["osm", "overture"]


class CatalogPlace(DomainModel):
    source: Source
    source_id: str = Field(min_length=1, max_length=150)
    dataset_version: str = Field(min_length=1, max_length=100)
    license: str = Field(min_length=1, max_length=200)
    name: PlaceName
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    category: Category = "other"
    is_lodging: bool = False
    region: str = Field(default="", max_length=200)
    opening_hours: str | None = Field(default=None, max_length=1000)

    @field_validator("opening_hours")
    @classmethod
    def normalize_hours(cls, value: str | None) -> str | None:
        return value or None

    @property
    def source_url(self) -> str | None:
        if self.source == "osm" and re.fullmatch(
            r"(node|way|relation)/[1-9][0-9]*", self.source_id
        ):
            return f"https://www.openstreetmap.org/{self.source_id}"
        return None

    @property
    def catalog_id(self) -> str:
        return f"{self.source}:{self.source_id}"


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line distance for suggestion ranking only; not road distance."""
    lat_a, lon_a = map(radians, a)
    lat_b, lon_b = map(radians, b)
    h = sin((lat_b - lat_a) / 2) ** 2 + cos(lat_a) * cos(lat_b) * sin((lon_b - lon_a) / 2) ** 2
    return 6371.0 * 2 * asin(sqrt(min(1.0, max(0.0, h))))


class PlaceCatalog:
    """Small in-memory catalog for local verification; not a national POI database."""

    def __init__(self, records: Iterable[CatalogPlace]) -> None:
        self._records: dict[str, CatalogPlace] = {}
        for record in records:
            if record.catalog_id in self._records:
                raise ValueError(f"duplicate catalog ID: {record.catalog_id}")
            self._records[record.catalog_id] = record.model_copy(deep=True)

    def get(self, catalog_id: str) -> CatalogPlace | None:
        record = self._records.get(catalog_id)
        return record.model_copy(deep=True) if record is not None else None

    def search(
        self,
        query: str = "",
        *,
        region: str = "",
        category: Category | None = None,
        lodging: bool | None = False,
        limit: int = 20,
    ) -> list[CatalogPlace]:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        words = normalize(query).split()
        region_query = normalize(region)
        matches: list[tuple[int, str, CatalogPlace]] = []
        for record in self._records.values():
            if lodging is not None and record.is_lodging != lodging:
                continue
            if category is not None and record.category != category:
                continue
            if region_query and region_query not in normalize(record.region):
                continue
            name = normalize(record.name)
            if not all(word in name for word in words):
                continue
            rank = 0 if name == normalize(query) else 1
            matches.append((rank, record.catalog_id, record))
        matches.sort(key=lambda item: (item[0], item[1]))
        return [record.model_copy(deep=True) for _, _, record in matches[:limit]]


    def meal_suggestions(
        self,
        region: str,
        anchors: tuple[tuple[float, float], ...],
        excluded_ids: frozenset[str],
        excluded_points: frozenset[tuple[float, float]],
        *,
        limit: int = 10,
    ) -> list[tuple[CatalogPlace, float | None]]:
        """Return optional restaurant candidates, without claiming opening or accessibility."""
        region_query = normalize(region)
        if not region_query or not 1 <= limit <= 20 or len(anchors) > 20:
            raise ValueError("Invalid meal suggestion scope")
        matches: list[tuple[float, str, CatalogPlace, float | None]] = []
        for place in self._records.values():
            point = (place.latitude, place.longitude)
            if (
                place.is_lodging
                or place.category != "restaurant"
                or region_query not in normalize(place.region)
                or place.catalog_id in excluded_ids
                or point in excluded_points
            ):
                continue
            distance = min((distance_km(point, anchor) for anchor in anchors), default=None)
            matches.append(
                (distance if distance is not None else 0.0, place.catalog_id, place, distance)
            )
        matches.sort(key=lambda row: (row[0], row[1]))
        result: list[tuple[CatalogPlace, float | None]] = []
        seen_points = set(excluded_points)
        for _, _, place, distance in matches:
            point = (place.latitude, place.longitude)
            if point in seen_points:
                continue
            result.append((place.model_copy(deep=True), distance))
            seen_points.add(point)
            if len(result) == limit:
                break
        return result
