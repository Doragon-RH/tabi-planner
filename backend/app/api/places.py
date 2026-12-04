import json
import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

from app.api.recommendations import create_recommendations_router
from app.domain.planning import Category, DomainModel
from app.services.places.catalog import CatalogPlace, PlaceCatalog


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


def load_catalog(path: str) -> PlaceCatalog:
    # Initial local catalog, intentionally bounded. National data will use PostGIS.
    with Path(path).open("rb") as stream:
        raw = stream.read(5_000_001)
    if len(raw) > 5_000_000:
        raise ValueError("local catalog exceeds size limit")
    records = json.loads(raw)
    if not isinstance(records, list) or len(records) > 20_000:
        raise ValueError("invalid local catalog")
    return PlaceCatalog(CatalogPlace.model_validate(record) for record in records)


def create_places_router(catalog: PlaceCatalog | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/places", tags=["places"])

    def active_catalog() -> PlaceCatalog:
        if catalog is not None:
            return catalog
        path = os.environ.get("PLACE_CATALOG_PATH")
        if not path:
            raise HTTPException(503, "Facility catalog is not configured")
        try:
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

    @router.get("/catalog", response_model=SearchPlace)
    def lookup(catalog_id: Annotated[str, Query(min_length=1, max_length=200)]) -> SearchPlace:
        place = active_catalog().get(catalog_id)
        if place is None:
            raise HTTPException(404, "Facility not found in configured catalog")
        return SearchPlace.from_catalog(place)

    router.include_router(create_recommendations_router(active_catalog))
    return router
