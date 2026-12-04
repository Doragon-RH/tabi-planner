"""Read-only catalog boundary shared by the file and database implementations."""

from typing import Protocol

from app.domain.planning import Category
from app.services.places.catalog import CatalogPlace


class CatalogReader(Protocol):
    def get(self, catalog_id: str) -> CatalogPlace | None: ...

    def search(
        self,
        query: str = "",
        *,
        region: str = "",
        category: Category | None = None,
        lodging: bool | None = False,
        limit: int = 20,
    ) -> list[CatalogPlace]: ...

    def meal_suggestions(
        self,
        region: str,
        anchors: tuple[tuple[float, float], ...],
        excluded_ids: frozenset[str],
        excluded_points: frozenset[tuple[float, float]],
        *,
        limit: int = 10,
    ) -> list[tuple[CatalogPlace, float | None]]: ...

    def recommendation_candidates(
        self,
        interests: str,
        *,
        region: str = "",
        category: Category | None = None,
        excluded_ids: frozenset[str] = frozenset(),
        limit: int = 50,
    ) -> list[CatalogPlace]: ...


class CatalogUnavailable(RuntimeError):
    """Database unavailable or configured snapshot no longer valid."""
