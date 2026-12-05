"""Experimental PostGIS repository. Callers own the transaction and credentials."""

import hashlib
import json
import re
from dataclasses import dataclass
from math import isfinite
from typing import Any

from app.domain.planning import Category
from app.services.places.catalog import CatalogPlace, PlaceCatalog, normalize
from app.services.places.snapshot import (
    MAX_CATALOG_BYTES,
    MAX_CATALOG_RECORDS,
    validate_reviewed_records,
)


@dataclass(frozen=True)
class CatalogSnapshot:
    digest: str
    records: tuple[CatalogPlace, ...]
    synthetic: bool

    @classmethod
    def parse(cls, raw: bytes, *, synthetic: bool = False) -> "CatalogSnapshot":
        if len(raw) > MAX_CATALOG_BYTES:
            raise ValueError("Catalog exceeds size limit")
        decoded = json.loads(raw)
        if not isinstance(decoded, list) or not 1 <= len(decoded) <= MAX_CATALOG_RECORDS:
            raise ValueError("Invalid catalog size")
        records = tuple(CatalogPlace.model_validate(item) for item in decoded)
        PlaceCatalog(records)  # duplicate ID check
        if len({(p.source, p.dataset_version, p.license) for p in records}) != 1:
            raise ValueError("Import each source, version and license separately")
        if synthetic:
            if any(p.license != "test-only" for p in records):
                raise ValueError("Synthetic snapshot must use test-only license")
        else:
            validate_reviewed_records(list(records))
        return cls(hashlib.sha256(raw).hexdigest(), records, synthetic)


def import_snapshot(connection: Any, raw: bytes, *, synthetic: bool = False) -> str:
    """Insert an immutable snapshot. A duplicate or partial failure rolls back at the caller."""
    snapshot = CatalogSnapshot.parse(raw, synthetic=synthetic)
    first = snapshot.records[0]
    connection.execute(
        "insert into tabi_catalog.snapshots "
        "(digest,source,dataset_version,license,record_count,synthetic) "
        "values (%s,%s,%s,%s,%s,%s)",
        (
            snapshot.digest,
            first.source,
            first.dataset_version,
            first.license,
            len(snapshot.records),
            synthetic,
        ),
    )
    with connection.cursor() as cursor:
        cursor.executemany(
            "insert into tabi_catalog.places "
            "(digest,catalog_id,source,dataset_version,license,record,name_norm,"
            "region_norm,category,lodging,point) "
            "values (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,"
            "extensions.st_setsrid(extensions.st_makepoint(%s,%s),4326)::extensions.geography)",
            [
                (
                    snapshot.digest,
                    p.catalog_id,
                    p.source,
                    p.dataset_version,
                    p.license,
                    p.model_dump_json(),
                    normalize(p.name),
                    normalize(p.region),
                    p.category,
                    p.is_lodging,
                    p.longitude,
                    p.latitude,
                )
                for p in snapshot.records
            ],
        )
    return snapshot.digest


class PostgisCatalog:
    """Search only explicitly selected complete snapshots; never fall back to other versions."""

    def __init__(
        self,
        connection: Any,
        digest: str,
        *,
        allow_synthetic: bool = False,
        require_reviewed: bool = False,
    ) -> None:
        if require_reviewed and allow_synthetic:
            raise ValueError("Reviewed catalog cannot allow synthetic data")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid snapshot digest")
        row = connection.execute(
            "select s.synthetic, s.record_count, "
            "(select count(*) from tabi_catalog.places p where p.digest=s.digest) "
            "from tabi_catalog.snapshots s where s.digest=%s",
            (digest,),
        ).fetchone()
        if row is None or (row[0] and not allow_synthetic) or row[1] != row[2]:
            raise ValueError("Snapshot unavailable, synthetic or incomplete")
        self.connection = connection
        self.digest = digest
        self.require_reviewed = require_reviewed

    def reviewed(self, places: list[CatalogPlace]) -> list[CatalogPlace]:
        if self.require_reviewed and places:
            validate_reviewed_records(places)
        return places

    def get(self, catalog_id: str) -> CatalogPlace | None:
        row = self.connection.execute(
            "select record from tabi_catalog.places where digest=%s and catalog_id=%s",
            (self.digest, catalog_id),
        ).fetchone()
        if row is None:
            return None
        return self.reviewed([CatalogPlace.model_validate(row[0])])[0]

    def search(
        self,
        query: str = "",
        *,
        region: str = "",
        category: Category | None = None,
        lodging: bool | None = False,
        limit: int = 20,
    ) -> list[CatalogPlace]:
        if not 1 <= limit <= 100 or len(query) > 200 or len(region) > 200:
            raise ValueError("Invalid catalog search scope")
        name = normalize(query)
        statement = (
            "select record from tabi_catalog.places where digest=%s and strpos(region_norm,%s)>0"
        )
        parameters: list[object] = [self.digest, normalize(region)]
        # strpos interprets user-entered percent and underscore literally.
        for word in name.split():
            statement += " and strpos(name_norm,%s)>0"
            parameters.append(word)
        if category is not None:
            statement += " and category=%s"
            parameters.append(category)
        if lodging is not None:
            statement += " and lodging=%s"
            parameters.append(lodging)
        statement += ' order by (name_norm=%s) desc, catalog_id collate "C" limit %s'
        parameters.extend((name, limit))
        rows = self.connection.execute(statement, parameters).fetchall()
        return self.reviewed([CatalogPlace.model_validate(row[0]) for row in rows])

    def nearby(
        self,
        latitude: float,
        longitude: float,
        radius_m: float,
        *,
        category: Category | None = None,
        limit: int = 20,
    ) -> list[tuple[CatalogPlace, float]]:
        if (
            not all(isfinite(x) for x in (latitude, longitude, radius_m))
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
            or not 0 < radius_m <= 50_000
            or not 1 <= limit <= 100
        ):
            raise ValueError("Invalid nearby search scope")
        # Geography uses meters; this is not a travel-time or road-distance estimate.
        statement = (
            "with origin as (select extensions.st_setsrid("
            "extensions.st_makepoint(%s,%s),4326)::extensions.geography as point) "
            "select p.record, extensions.st_distance(p.point,o.point) as meters "
            "from tabi_catalog.places p cross join origin o "
            "where p.digest=%s and not p.lodging "
            "and extensions.st_dwithin(p.point,o.point,%s)"
        )
        parameters: list[object] = [longitude, latitude, self.digest, radius_m]
        if category is not None:
            statement += " and p.category=%s"
            parameters.append(category)
        statement += ' order by meters, p.catalog_id collate "C" limit %s'
        parameters.append(limit)
        rows = self.connection.execute(statement, parameters).fetchall()
        result = [(CatalogPlace.model_validate(row[0]), float(row[1])) for row in rows]
        self.reviewed([place for place, _ in result])
        return result

    def scoped_records(self, region: str, category: Category | None) -> PlaceCatalog:
        # Keep the existing ranking and distance semantics on bounded regional snapshots.
        statement = (
            "select record from tabi_catalog.places "
            "where digest=%s and not lodging and strpos(region_norm,%s)>0"
        )
        parameters: list[object] = [self.digest, normalize(region)]
        if category is not None:
            statement += " and category=%s"
            parameters.append(category)
        statement += " limit %s"
        parameters.append(MAX_CATALOG_RECORDS + 1)
        rows = self.connection.execute(statement, parameters).fetchall()
        if len(rows) > MAX_CATALOG_RECORDS:
            raise ValueError("Catalog scope exceeds the regional snapshot bound")
        return PlaceCatalog(self.reviewed([CatalogPlace.model_validate(row[0]) for row in rows]))

    def meal_suggestions(
        self,
        region: str,
        anchors: tuple[tuple[float, float], ...],
        excluded_ids: frozenset[str],
        excluded_points: frozenset[tuple[float, float]],
        *,
        limit: int = 10,
    ) -> list[tuple[CatalogPlace, float | None]]:
        return self.scoped_records(region, "restaurant").meal_suggestions(
            region, anchors, excluded_ids, excluded_points, limit=limit
        )

    def recommendation_candidates(
        self,
        interests: str,
        *,
        region: str = "",
        category: Category | None = None,
        excluded_ids: frozenset[str] = frozenset(),
        limit: int = 50,
    ) -> list[CatalogPlace]:
        return self.scoped_records(region, category).recommendation_candidates(
            interests, region=region, category=category, excluded_ids=excluded_ids, limit=limit
        )
