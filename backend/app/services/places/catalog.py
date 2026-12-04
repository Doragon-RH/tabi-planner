"""Source-qualified facility records shared by search and recommendation."""

import re
import unicodedata
from collections.abc import Iterable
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
