"""Source-qualified facility records shared by search and recommendation."""

import re
import unicodedata
from collections import defaultdict, deque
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


# A bounded lexical shortlist, not a semantic classifier or a claim about the facility.
INTEREST_TERMS: dict[Category, tuple[str, ...]] = {
    "museum": ("美術館", "博物館", "ミュージアム", "museum", "art gallery"),
    "park": ("自然", "公園", "庭園", "花", "nature", "park", "garden"),
    "restaurant": ("食事", "飲食", "グルメ", "ごはん", "料理", "ランチ", "カフェ", "restaurant"),
    "shopping": ("買い物", "ショッピング", "お土産", "shopping"),
    "sightseeing": ("観光", "歴史", "神社", "寺", "名所", "sightseeing", "history"),
    "other": (),
}
CATEGORY_NAMES: dict[Category, str] = {
    "museum": "博物館・美術館",
    "park": "自然・公園",
    "restaurant": "飲食店",
    "shopping": "買い物",
    "sightseeing": "観光地",
    "other": "その他",
}


def interest_matches(interests: str, place: CatalogPlace) -> tuple[bool, bool, bool]:
    query = normalize(interests)
    name, region = normalize(place.name), normalize(place.region)
    return (
        len(name) >= 2 and name in query,
        len(region) >= 2 and region in query,
        any(normalize(term) in query for term in INTEREST_TERMS[place.category]),
    )


def recommendation_reason(interests: str, place: CatalogPlace) -> str:
    name, region, category = interest_matches(interests, place)
    matched = [
        label
        for label, yes in (("施設名", name), ("地域名", region), ("カテゴリ関連語", category))
        if yes
    ]
    evidence = "登録カテゴリ：" + CATEGORY_NAMES[place.category]
    if matched:
        return "入力文との語句一致（" + "・".join(matched) + "）を含むAI選択候補。" + evidence
    return "AIが提示された候補から選択。" + evidence + "。具体的な希望との一致は未確認。"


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

    def recommendation_candidates(
        self,
        interests: str,
        *,
        region: str = "",
        category: Category | None = None,
        excluded_ids: frozenset[str] = frozenset(),
        limit: int = 50,
    ) -> list[CatalogPlace]:
        """Filter first, then shortlist across regions/categories at the same lexical rank."""
        if not 1 <= limit <= 50 or len(interests) > 2000 or len(excluded_ids) > 100:
            raise ValueError("Invalid recommendation scope")
        region_query = normalize(region)
        groups: dict[tuple[bool, bool, bool], dict[tuple[str, Category], deque[CatalogPlace]]] = (
            defaultdict(lambda: defaultdict(deque))
        )
        for place in sorted(self._records.values(), key=lambda p: p.catalog_id):
            if (
                place.is_lodging
                or place.catalog_id in excluded_ids
                or (category is not None and place.category != category)
                or (region_query and region_query not in normalize(place.region))
            ):
                continue
            rank = interest_matches(interests, place)
            groups[rank][(normalize(place.region), place.category)].append(place)
        selected: list[CatalogPlace] = []
        for rank in sorted(groups, reverse=True):
            queues = deque(groups[rank][key] for key in sorted(groups[rank]))
            while queues and len(selected) < limit:
                queue = queues.popleft()
                selected.append(queue.popleft().model_copy(deep=True))
                if queue:
                    queues.append(queue)
            if len(selected) == limit:
                break
        return selected
