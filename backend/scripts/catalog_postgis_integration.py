"""Run the catalog schema draft only against a disposable local Supabase database."""

import json
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router
from app.services.places.catalog import PlaceCatalog
from app.services.places.postgis_catalog import CatalogSnapshot, PostgisCatalog, import_snapshot


def fixture(version: str) -> bytes:
    records = [
        {
            "source": "osm",
            "source_id": f"node/{i}",
            "dataset_version": version,
            "license": "test-only",
            "name": name,
            "region": "架空地域",
            "latitude": lat,
            "longitude": 135,
            "category": category,
            "is_lodging": lodging,
        }
        for i, name, lat, category, lodging in [
            (1, "合成美術館", 35.0, "museum", False),
            (2, "合成食堂", 35.005, "restaurant", False),
            (3, "合成ホテル", 35.001, "other", True),
            (4, "遠方美術館", 35.1, "museum", False),
            (5, "記号%_施設", 35.002, "other", False),
        ]
    ]
    return json.dumps(records, ensure_ascii=False).encode()


def verify(db_url: str) -> None:
    url = urlsplit(db_url)
    if (
        url.scheme not in {"postgresql", "postgres"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.port != 54322
        or url.username != "postgres"
        or url.path != "/postgres"
        or url.query
        or url.fragment
        or not url.password
    ):
        raise ValueError("Use the disposable local CLI database only")
    with psycopg.connect(
        host=url.hostname,
        port=url.port,
        dbname="postgres",
        user="postgres",
        password=unquote(url.password),
        sslmode="disable",
        connect_timeout=5,
    ) as conn:
        # Everything including the draft DDL is rolled back.
        try:
            conn.execute("set local statement_timeout = '30s'")
            ddl = Path("../supabase/schema-drafts/catalog.sql").read_text(encoding="utf-8")
            conn.execute(ddl)
            # PostgreSQL 17 gives creators ADMIN, not automatically SET membership.
            conn.execute("grant tabi_catalog_importer to postgres with set true")
            conn.execute("grant tabi_catalog_reader to postgres with set true")
            conn.execute("set local role tabi_catalog_importer")
            raw = fixture("synthetic-v1")
            digest = import_snapshot(conn, raw, synthetic=True)
            second = import_snapshot(conn, fixture("synthetic-v2"), synthetic=True)
            assert digest != second
            try:
                with conn.transaction():
                    import_snapshot(conn, raw, synthetic=True)
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("Duplicate snapshot accepted")
            conn.execute("reset role")
            conn.execute("set local role tabi_catalog_reader")
            try:
                PostgisCatalog(conn, digest)
            except ValueError:
                pass
            else:
                raise AssertionError("Synthetic snapshot accepted without explicit flag")
            reader = PostgisCatalog(conn, digest, allow_synthetic=True)
            expected = PlaceCatalog(CatalogSnapshot.parse(raw, synthetic=True).records)
            for q, region, category, lodging in (
                ("美術館", "", "museum", False),
                ("", "架空地域", None, True),
                ("%_", "", None, False),
                ("存在しない", "", None, None),
            ):
                assert reader.search(q, region=region, category=category, lodging=lodging) == (
                    expected.search(q, region=region, category=category, lodging=lodging)
                )
            assert reader.get("osm:node/1") == expected.get("osm:node/1")
            assert reader.recommendation_candidates("美術館", region="架空地域") == (
                expected.recommendation_candidates("美術館", region="架空地域")
            )
            assert reader.meal_suggestions("架空地域", ((35, 135),), frozenset(), frozenset()) == (
                expected.meal_suggestions("架空地域", ((35, 135),), frozenset(), frozenset())
            )
            application = FastAPI()
            application.include_router(create_places_router(reader, enable_recommendations=False))
            with TestClient(application) as client:
                route = "/api/v1/places/"
                result = client.get(route + "search", params={"q": "美術館"})
                assert result.status_code == 200
                assert len(result.json()["places"]) == 2
                lookup = client.get(route + "catalog", params={"catalog_id": "osm:node/1"})
                assert lookup.status_code == 200
                assert lookup.json()["dataset_version"] == "synthetic-v1"
                result = client.get(route + "lodging", params={"region": "架空地域"})
                assert result.status_code == 200 and len(result.json()["places"]) == 1
                result = client.post(route + "meal-suggestions", json={"region": "架空地域"})
                assert result.status_code == 200
                assert result.json()["suggestions"][0]["place"]["catalog_id"] == "osm:node/2"
                missing = client.get(route + "catalog", params={"catalog_id": "missing"})
                assert missing.status_code == 404
                disabled = client.post(route + "recommend", json={"region": "架空地域"})
                assert disabled.status_code == 503
            nearby = reader.nearby(35, 135, 1000)
            assert [place.source_id for place, _ in nearby] == ["node/1", "node/5", "node/2"]
            assert nearby[0][1] == 0 and 500 < nearby[2][1] < 600
            new = PostgisCatalog(conn, second, allow_synthetic=True).get("osm:node/1")
            assert new is not None and new.dataset_version == "synthetic-v2"
            try:
                with conn.transaction():
                    conn.execute("delete from tabi_catalog.places")
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Read-only catalog role could write")
            conn.execute("reset role")
            for role in ("anon", "authenticated", "service_role"):
                conn.execute("set local role " + role)
                try:
                    with conn.transaction():
                        conn.execute("select record from tabi_catalog.places").fetchall()
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("Data API role could read the private catalog")
                conn.execute("reset role")
        finally:
            conn.rollback()
    print("Real local PostGIS catalog, immutable versions, spatial queries and role checks passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the disposable local Supabase status JSON")
    status = json.loads(Path(sys.argv[1]).read_text())
    verify(status.get("env", status)["DB_URL"])
