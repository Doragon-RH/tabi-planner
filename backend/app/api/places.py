import os
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

from app.api.recommendations import create_recommendations_router
from app.domain.planning import Category, DomainModel
from app.services.places.catalog import CatalogPlace
from app.services.places.catalog_reader import CatalogReader
from app.services.places.opening_hours import weekly_windows
from app.services.places.snapshot import load_catalog as load_catalog
from app.services.places.snapshot import load_reviewed_catalog


class SearchPlace(DomainModel):
    catalog_id: str
    name: str
    latitude: float
    longitude: float
    category: Category
    is_lodging: bool = False
    region: str
    source: str
    dataset_version: str
    license: str
    opening_hours: str | None = None
    source_url: str | None = None

    @classmethod
    def from_catalog(cls, place: CatalogPlace) -> "SearchPlace":
        return cls(
            catalog_id=place.catalog_id,
            name=place.name,
            latitude=place.latitude,
            longitude=place.longitude,
            category=place.category,
            is_lodging=place.is_lodging,
            region=place.region,
            source=place.source,
            dataset_version=place.dataset_version,
            license=place.license,
            opening_hours=place.opening_hours,
            source_url=place.source_url,
        )


class OpeningWindow(DomainModel):
    opens: int = Field(ge=0, lt=1440)
    closes: int = Field(gt=0, le=1440)


class OpeningHoursResponse(DomainModel):
    place: SearchPlace
    day: date
    status: Literal["weekly_windows", "no_weekly_window", "unknown"]
    reason: Literal["weekly_pattern", "missing", "unsupported_syntax", "unsupported_source"]
    windows: list[OpeningWindow] = Field(default_factory=list, max_length=8)
    source_label: str | None = Field(default=None, max_length=500)


class MealPoint(DomainModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class MealSuggestionRequest(DomainModel):
    region: str = Field(min_length=1, max_length=200)
    anchors: list[MealPoint] = Field(default_factory=list, max_length=20)
    excluded_ids: list[str] = Field(default_factory=list, max_length=100)
    excluded_points: list[MealPoint] = Field(default_factory=list, max_length=100)


class MealSuggestion(DomainModel):
    place: SearchPlace
    straight_line_km: float | None = None


class MealSuggestionResponse(DomainModel):
    suggestions: list[MealSuggestion]


class SearchResponse(DomainModel):
    places: list[SearchPlace]


def create_places_router(
    catalog: CatalogReader | None = None,
    *,
    enable_recommendations: bool = True,
    require_reviewed_catalog: bool = False,
) -> APIRouter:
    if require_reviewed_catalog and catalog is not None:
        raise ValueError("Hosted catalog must be a reviewed file snapshot")
    router = APIRouter(prefix="/api/v1/places", tags=["places"])
    # Hosted deployments pin both values at application creation, not per request.
    reviewed_path = os.environ.get("PLACE_CATALOG_PATH", "")
    reviewed_digest = os.environ.get("PLACE_CATALOG_SHA256", "")

    def active_catalog() -> CatalogReader:
        if catalog is not None:
            return catalog
        path = reviewed_path if require_reviewed_catalog else os.environ.get("PLACE_CATALOG_PATH")
        if not path:
            raise HTTPException(503, "Facility catalog is not configured")
        try:
            if require_reviewed_catalog:
                if not reviewed_digest:
                    raise ValueError("Reviewed catalog digest is required")
                return load_reviewed_catalog(path, reviewed_digest)
            return load_catalog(path)
        except (OSError, ValueError) as exc:
            raise HTTPException(503, "Facility catalog unavailable") from exc

    @router.get("/search", response_model=SearchResponse)
    def search(
        q: Annotated[str, Query(max_length=200)] = "",
        region: Annotated[str, Query(max_length=200)] = "",
        category: Category | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> SearchResponse:
        if not q.strip() and not region.strip() and category is None:
            raise HTTPException(422, "Specify a name, region, or category")
        active = active_catalog()
        return SearchResponse(
            places=[
                SearchPlace.from_catalog(place)
                for place in active.search(q, region=region, category=category, limit=limit)
            ]
        )

    @router.post("/meal-suggestions", response_model=MealSuggestionResponse)
    def suggest_meals(request: MealSuggestionRequest) -> MealSuggestionResponse:
        return MealSuggestionResponse(
            suggestions=[
                MealSuggestion(place=SearchPlace.from_catalog(place), straight_line_km=distance)
                for place, distance in active_catalog().meal_suggestions(
                    request.region,
                    tuple((p.latitude, p.longitude) for p in request.anchors),
                    frozenset(request.excluded_ids),
                    frozenset((p.latitude, p.longitude) for p in request.excluded_points),
                )
            ]
        )

    @router.get("/lodging", response_model=SearchResponse)
    def lodging_search(
        q: Annotated[str, Query(max_length=200)] = "",
        region: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=20)] = 10,
    ) -> SearchResponse:
        if not q.strip() and not region.strip():
            raise HTTPException(422, "Specify a lodging name or region")
        return SearchResponse(
            places=[
                SearchPlace.from_catalog(place)
                for place in active_catalog().search(q, region=region, lodging=True, limit=limit)
            ]
        )

    @router.get("/opening-hours", response_model=OpeningHoursResponse)
    def opening_hours(
        catalog_id: Annotated[str, Query(min_length=1, max_length=200)],
        day: date,
    ) -> OpeningHoursResponse:
        record = active_catalog().get(catalog_id)
        if record is None:
            raise HTTPException(404, "Facility not found in configured catalog")
        place = SearchPlace.from_catalog(record)
        if record.source != "osm" or record.is_lodging:
            return OpeningHoursResponse(
                place=place, day=day, status="unknown", reason="unsupported_source"
            )
        if not record.opening_hours:
            return OpeningHoursResponse(place=place, day=day, status="unknown", reason="missing")
        windows = weekly_windows(record.opening_hours, day)
        if windows is None:
            return OpeningHoursResponse(
                place=place, day=day, status="unknown", reason="unsupported_syntax"
            )
        source_prefix = "OSM opening_hours（記載値・未確認） / "
        label = f"{source_prefix}{record.catalog_id} / {record.dataset_version}"
        return OpeningHoursResponse(
            place=place,
            day=day,
            status="weekly_windows" if windows else "no_weekly_window",
            reason="weekly_pattern",
            windows=[OpeningWindow(opens=start, closes=end) for start, end in windows],
            source_label=label if windows else None,
        )

    @router.get("/catalog", response_model=SearchPlace)
    def lookup(catalog_id: Annotated[str, Query(min_length=1, max_length=200)]) -> SearchPlace:
        place = active_catalog().get(catalog_id)
        if place is None:
            raise HTTPException(404, "Facility not found in configured catalog")
        return SearchPlace.from_catalog(place)

    router.include_router(
        create_recommendations_router(active_catalog, enabled=enable_recommendations)
    )
    return router
