"""Local and shared PostGIS reader boundaries."""

import os
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from threading import BoundedSemaphore
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from app.domain.planning import Category
from app.services.places.catalog import CatalogPlace
from app.services.places.catalog_reader import CatalogReader, CatalogUnavailable
from app.services.places.postgis_catalog import PostgisCatalog

LOCAL_HOSTS = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}


@dataclass(frozen=True, slots=True)
class LocalCatalogConnection:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    digest: str
    allow_synthetic: bool = False

    @classmethod
    def parse(
        cls,
        url: str,
        digest: str,
        *,
        allow_synthetic: bool = False,
        purpose: Literal["api", "import"] = "api",
    ) -> "LocalCatalogConnection":
        try:
            value = urlsplit(url)
            host = LOCAL_HOSTS.get(value.hostname or "")
            port = value.port
            username = value.username or ""
            password = unquote(value.password or "", errors="strict")
            if (
                value.scheme not in {"postgres", "postgresql"}
                or not host
                or not port
                or value.path != "/postgres"
                or value.query
                or value.fragment
                or purpose not in {"api", "import"}
                or not re.fullmatch(rf"tabi_catalog_{purpose}_[a-z0-9_]{{1,40}}", username)
                or not password
                or any(char.isspace() or ord(char) < 32 for char in url)
                or any(ord(char) < 32 for char in password)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ValueError()
            return cls(host, port, username, password, digest, allow_synthetic)
        except (ValueError, UnicodeError):
            raise ValueError("Invalid local catalog database configuration") from None


def checked_catalog_role(connection: Any, username: str, *, importing: bool = False) -> None:
    login = connection.execute(
        "select rolname,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolinherit "
        "from pg_catalog.pg_roles "
        "where rolname=session_user and current_user=session_user"
    ).fetchone()
    if login != (username, False, False, False, False, False):
        raise CatalogUnavailable("Local catalog role is not restricted")
    role = "tabi_catalog_importer" if importing else "tabi_catalog_reader"
    connection.execute("set local role " + role)
    identity = connection.execute("select current_user::text,session_user::text").fetchone()
    if identity != (role, username):
        raise CatalogUnavailable("Local catalog role verification failed")


class PostgisReader:
    """Common catalog API over a short, read-only database transaction."""

    def reader(self) -> AbstractContextManager[PostgisCatalog]:
        raise NotImplementedError

    def get(self, catalog_id: str) -> CatalogPlace | None:
        with self.reader() as reader:
            return reader.get(catalog_id)

    def search(
        self,
        query: str = "",
        *,
        region: str = "",
        category: Category | None = None,
        lodging: bool | None = False,
        limit: int = 20,
    ) -> list[CatalogPlace]:
        with self.reader() as reader:
            return reader.search(
                query, region=region, category=category, lodging=lodging, limit=limit
            )

    def meal_suggestions(
        self,
        region: str,
        anchors: tuple[tuple[float, float], ...],
        excluded_ids: frozenset[str],
        excluded_points: frozenset[tuple[float, float]],
        *,
        limit: int = 10,
    ) -> list[tuple[CatalogPlace, float | None]]:
        with self.reader() as reader:
            return reader.meal_suggestions(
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
        with self.reader() as reader:
            return reader.recommendation_candidates(
                interests, region=region, category=category, excluded_ids=excluded_ids, limit=limit
            )


class LocalPostgisReader(PostgisReader):
    def __init__(self, settings: LocalCatalogConnection) -> None:
        if not re.fullmatch(r"tabi_catalog_api_[a-z0-9_]{1,40}", settings.username):
            raise ValueError("A dedicated local reader login is required")
        self.settings = settings
        self._slot = BoundedSemaphore(2)

    @contextmanager
    def reader(self) -> Iterator[PostgisCatalog]:
        if not self._slot.acquire(timeout=2):
            raise CatalogUnavailable("Local catalog capacity exceeded")
        try:
            try:
                driver = import_module("psycopg")
            except ImportError:
                raise CatalogUnavailable("Install the reviewed local database driver") from None
            try:
                with driver.connect(
                    host=self.settings.host,
                    hostaddr=self.settings.host,
                    port=self.settings.port,
                    dbname="postgres",
                    user=self.settings.username,
                    password=self.settings.password,
                    sslmode="disable",
                    connect_timeout=5,
                    prepare_threshold=None,
                ) as conn:
                    conn.execute("set transaction read only")
                    conn.execute("set local statement_timeout = '5s'")
                    conn.execute("set local lock_timeout = '2s'")
                    conn.execute("set local idle_in_transaction_session_timeout = '5s'")
                    checked_catalog_role(conn, self.settings.username)
                    yield PostgisCatalog(
                        conn, self.settings.digest, allow_synthetic=self.settings.allow_synthetic
                    )
            except (driver.Error, ValueError):
                raise CatalogUnavailable("Local facility catalog unavailable") from None
        finally:
            self._slot.release()


def configured_local_catalog(app_env: str) -> CatalogReader | None:
    if app_env != "local":
        return None
    url = os.environ.get("LOCAL_PLACE_POSTGRES_URL", "")
    if not url:
        return None
    if (
        os.environ.get("APP_ENV") != "local"
        or os.environ.get("K_SERVICE")
        or os.environ.get("PLACE_CATALOG_PATH")
    ):
        raise ValueError("Choose one explicit local facility catalog")
    allow = os.environ.get("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC", "0")
    if allow not in {"0", "1"}:
        raise ValueError("Invalid local synthetic catalog flag")
    settings = LocalCatalogConnection.parse(
        url, os.environ.get("LOCAL_PLACE_POSTGRES_SHA256", ""), allow_synthetic=allow == "1"
    )
    return LocalPostgisReader(settings)
