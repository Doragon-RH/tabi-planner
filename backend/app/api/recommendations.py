import os
from collections.abc import Callable
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.domain.planning import Category, DomainModel
from app.services.agent.recommendations import (
    OllamaRecommender,
    RecommendationUnavailable,
)
from app.services.places.catalog_reader import CatalogReader


class RecommendationInput(DomainModel):
    interests: str = Field(default="", max_length=2000)
    region: str = Field(default="", max_length=200)
    category: Category | None = None
    excluded_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=100
    )


class SuggestedPlace(DomainModel):
    catalog_id: str
    name: str
    latitude: float
    longitude: float
    category: Category
    region: str
    source: str
    dataset_version: str
    license: str
    opening_hours: str | None = None
    source_url: str | None = None
    reason: str


class RecommendationResponse(DomainModel):
    suggestions: list[SuggestedPlace]


def configured_recommender() -> OllamaRecommender:
    if os.environ.get("APP_ENV", "local") != "local":
        raise HTTPException(503, "Recommendations are not enabled for public use")
    url = os.environ.get("OLLAMA_BASE_URL", "")
    model = os.environ.get("OLLAMA_MODEL", "")
    mode = os.environ.get("OLLAMA_SELECTION_MODE", "catalog_id")
    try:
        if mode == "guarded_flat":
            return OllamaRecommender(url, model, selection_mode="guarded_flat")
        if mode == "guarded_short_code":
            return OllamaRecommender(url, model, selection_mode="guarded_short_code")
        if mode == "short_code":
            return OllamaRecommender(url, model, selection_mode="short_code")
        if mode != "catalog_id":
            raise ValueError("Invalid recommendation selection mode")
        return OllamaRecommender(url, model)
    except ValueError as exc:
        raise HTTPException(503, "Local inference is not configured") from exc


def create_recommendations_router(
    catalog: Callable[[], CatalogReader],
    recommender: Callable[[], OllamaRecommender] = configured_recommender,
    *,
    enabled: bool = True,
) -> APIRouter:
    router = APIRouter()
    slots = BoundedSemaphore(1)

    @router.post("/recommend", response_model=RecommendationResponse)
    def recommend(request: RecommendationInput) -> RecommendationResponse:
        if not enabled:
            raise HTTPException(503, "Recommendations are not enabled for public use")
        if not request.interests and not request.region and request.category is None:
            raise HTTPException(422, "Provide a preference, region, or category")
        engine = recommender()
        places = catalog().recommendation_candidates(
            request.interests,
            region=request.region,
            category=request.category,
            excluded_ids=frozenset(request.excluded_ids),
        )
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "Local recommendation is busy")
        try:
            suggestions = engine.recommend(request.interests, places)
        except RecommendationUnavailable as exc:
            raise HTTPException(503, "Local inference unavailable") from exc
        finally:
            slots.release()
        return RecommendationResponse(
            suggestions=[
                SuggestedPlace(
                    catalog_id=item.place.catalog_id,
                    name=item.place.name,
                    latitude=item.place.latitude,
                    longitude=item.place.longitude,
                    category=item.place.category,
                    region=item.place.region,
                    source=item.place.source,
                    dataset_version=item.place.dataset_version,
                    license=item.place.license,
                    opening_hours=item.place.opening_hours,
                    source_url=item.place.source_url,
                    reason=item.reason,
                )
                for item in suggestions
            ]
        )

    return router
