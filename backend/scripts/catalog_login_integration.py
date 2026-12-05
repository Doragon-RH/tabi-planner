"""CI-only exercise of independent importer/reader logins and actual local API."""

import hashlib
import json
import os
import secrets
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql

from app.core.config import Settings
from app.main import create_app
from app.services.places.catalog_reader import CatalogUnavailable
from app.services.places.local_import import import_file
from scripts.catalog_postgis_integration import fixture


@contextmanager
def disposable_catalog(
    db_url: str, raw: bytes, record_count: int, *, synthetic: bool = True
) -> Iterator[tuple[Path, str]]:
    url = urlsplit(db_url)
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or url.scheme not in {"postgres", "postgresql"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.port != 54322
        or url.path != "/postgres"
        or url.query
        or url.fragment
        or url.username != "postgres"
        or not url.password
    ):
        raise ValueError("Use only the fresh disposable CI database")
    login_names = ("tabi_catalog_import_" + uuid4().hex, "tabi_catalog_api_" + uuid4().hex)
    passwords = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
    roles = ("tabi_catalog_importer", "tabi_catalog_reader")
    host = url.hostname
    authority = f"[{host}]" if ":" in host else host
    urls = tuple(
        f"postgresql://{name}:{password}@{authority}:54322/postgres"
        for name, password in zip(login_names, passwords, strict=True)
    )
    try:
        with psycopg.connect(
            host=host,
            port=54322,
            dbname="postgres",
            user="postgres",
            password=unquote(url.password),
            sslmode="disable",
            connect_timeout=5,
        ) as admin:
            # The migration owns the schema; only create disposable login roles.
            with admin.transaction():
                admin.execute("set local statement_timeout = '30s'")
                for name, password, role in zip(login_names, passwords, roles, strict=True):
                    admin.execute(
                        sql.SQL(
                            "create role {} login noinherit nosuperuser nobypassrls password {}"
                        ).format(sql.Identifier(name), sql.Literal(password))
                    )
                    admin.execute(
                        sql.SQL("grant {} to {} with set true").format(
                            sql.Identifier(role), sql.Identifier(name)
                        )
                    )
            imported_digest: str | None = None
            try:
                with TemporaryDirectory(prefix="tabi-catalog-ci-") as temp:
                    path = Path(temp) / "fixture.json"
                    path.write_bytes(raw)
                    digest = hashlib.sha256(raw).hexdigest()
                    with patch.dict(
                        os.environ,
                        {
                            "APP_ENV": "local",
                            "K_SERVICE": "",
                            "PLACE_CATALOG_PATH": "",
                            "LOCAL_PLACE_POSTGRES_IMPORT_URL": urls[0],
                            "LOCAL_PLACE_POSTGRES_URL": urls[1],
                            "LOCAL_PLACE_POSTGRES_SHA256": digest,
                            "LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC": "1" if synthetic else "0",
                        },
                    ):
                        imported = import_file(path, digest, synthetic=synthetic)
                        assert imported == (digest, record_count)
                        imported_digest = digest
                        yield path, digest
            finally:
                with admin.transaction():
                    admin.execute("set local statement_timeout = '30s'")
                    if imported_digest is not None:
                        admin.execute(
                            "delete from tabi_catalog.places where digest=%s", (imported_digest,)
                        )
                        admin.execute(
                            "delete from tabi_catalog.snapshots where digest=%s", (imported_digest,)
                        )
                    for name in login_names:
                        admin.execute(sql.SQL("drop role {}").format(sql.Identifier(name)))
    except psycopg.Error:
        raise RuntimeError("Disposable catalog login setup or cleanup failed") from None


def verify(db_url: str) -> None:
    version = "synthetic-independent-" + uuid4().hex
    with (
        patch.dict(
            os.environ,
            {
                "LOCAL_OPTIMIZATION_DB": "",
                "LOCAL_OPTIMIZATION_POSTGRES_URL": "",
                "LOCAL_TEST_GRANTS_DB": "",
                "LOCAL_BILLING_POSTGRES_URL": "",
            },
        ),
        disposable_catalog(db_url, fixture(version), 5) as (path, digest),
    ):
        try:
            import_file(path, digest, synthetic=True)
        except CatalogUnavailable:
            pass
        else:
            raise AssertionError("Duplicate immutable snapshot accepted")
        with TestClient(create_app(Settings("local", ()))) as client:
            route = "/api/v1/places/"
            response = client.get(route + "search", params={"q": "美術館"})
            assert response.status_code == 200
            assert len(response.json()["places"]) == 2
            found = client.get(route + "catalog", params={"catalog_id": "osm:node/1"})
            assert found.status_code == 200
            assert found.json()["dataset_version"] == version
            result = client.post(route + "meal-suggestions", json={"region": "架空地域"})
            assert result.status_code == 200
            suggestion = result.json()["suggestions"][0]["place"]
            assert suggestion["catalog_id"] == "osm:node/2"
        with patch.dict(os.environ, {"LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC": "0"}):
            with TestClient(create_app(Settings("local", ()))) as client:
                rejected = client.get(route + "search", params={"q": "美術館"})
                assert rejected.status_code == 503
    print("Independent local catalog importer and reader logins with actual API checks passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the fresh disposable local Supabase status JSON")
    status = json.loads(Path(sys.argv[1]).read_text())
    verify(status.get("env", status)["DB_URL"])
