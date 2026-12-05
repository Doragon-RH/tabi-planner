"""Explicit reviewed hosted catalog connections; no automatic publication."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal
from urllib.parse import unquote, urlsplit

from app.services.optimization.hosted_queue import POOLER
from app.services.places.catalog_reader import CatalogReader, CatalogUnavailable
from app.services.places.postgis_catalog import PostgisCatalog
from app.services.places.runtime_catalog import PostgisReader, checked_catalog_role


@dataclass(frozen=True, slots=True)
class HostedCatalogConnection:
    host: str
    username: str
    login_role: str
    password: str = field(repr=False)
    digest: str
    root_certificate: Path

    @classmethod
    def parse(
        cls,
        url: str,
        auth_url: str,
        digest: str,
        certificate: Path,
        *,
        purpose: Literal["api", "import"] = "api",
    ) -> "HostedCatalogConnection":
        try:
            if any(c.isspace() or ord(c) < 32 for c in url + auth_url):
                raise ValueError()
            auth = re.fullmatch(r"https://([a-z0-9]{20})\.supabase\.co/?", auth_url)
            if (
                auth is None
                or not certificate.is_absolute()
                or not certificate.is_file()
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ValueError()
            project = auth[1]
            value = urlsplit(url)
            host = value.hostname or ""
            username = value.username or ""
            password = unquote(value.password or "", errors="strict")
            if (
                value.scheme not in {"postgres", "postgresql"}
                or value.port != 5432
                or value.path != "/postgres"
                or value.query
                or value.fragment
                or not password
                or any(ord(c) < 32 for c in password)
            ):
                raise ValueError()
            if host == f"db.{project}.supabase.co":
                role = username
            elif POOLER.fullmatch(host) and username.endswith("." + project):
                role = username.removesuffix("." + project)
            else:
                raise ValueError()
            if purpose not in {"api", "import"} or not re.fullmatch(
                rf"tabi_catalog_{purpose}_[a-z0-9_]{{1,40}}", role
            ):
                raise ValueError()
            return cls(host, username, role, password, digest, certificate)
        except (OSError, ValueError, UnicodeError):
            raise ValueError("Invalid hosted catalog connection") from None


class HostedPostgisReader(PostgisReader):
    def __init__(self, settings: HostedCatalogConnection) -> None:
        if not re.fullmatch(r"tabi_catalog_api_[a-z0-9_]{1,40}", settings.login_role):
            raise ValueError("A dedicated hosted reader login is required")
        self.settings = settings
        self._slot = BoundedSemaphore(2)

    @contextmanager
    def reader(self) -> Iterator[PostgisCatalog]:
        if not self._slot.acquire(timeout=2):
            raise CatalogUnavailable("Hosted catalog capacity exceeded")
        try:
            try:
                driver = import_module("psycopg")
            except ImportError:
                raise CatalogUnavailable("Install the reviewed database driver") from None
            try:
                with driver.connect(
                    host=self.settings.host,
                    port=5432,
                    dbname="postgres",
                    user=self.settings.username,
                    password=self.settings.password,
                    sslmode="verify-full",
                    sslrootcert=str(self.settings.root_certificate),
                    gssencmode="disable",
                    connect_timeout=5,
                    prepare_threshold=None,
                    application_name="tabi_catalog",
                ) as conn:
                    conn.execute("set transaction read only")
                    conn.execute("set local statement_timeout = '5s'")
                    conn.execute("set local lock_timeout = '2s'")
                    conn.execute("set local idle_in_transaction_session_timeout = '5s'")
                    checked_catalog_role(conn, self.settings.login_role)
                    yield PostgisCatalog(conn, self.settings.digest, require_reviewed=True)
            except (driver.Error, ValueError):
                raise CatalogUnavailable("Hosted facility catalog unavailable") from None
        finally:
            self._slot.release()


def configured_hosted_catalog(app_env: str) -> CatalogReader | None:
    flag = os.environ.get("HOSTED_PLACE_POSTGRES_ENABLED", "0")
    if flag == "0":
        return None
    if (
        flag != "1"
        or app_env not in {"preview", "production"}
        or os.environ.get("APP_ENV") != app_env
    ):
        raise ValueError("Hosted catalog requires explicit matching hosted configuration")
    if app_env == "production" and os.environ.get("HOSTED_PRODUCTION_RELEASE_REVIEWED") != "1":
        raise ValueError("Production catalog requires explicit release review")
    if (
        any(
            os.environ.get(name)
            for name in (
                "PLACE_CATALOG_PATH",
                "PLACE_CATALOG_SHA256",
                "LOCAL_PLACE_POSTGRES_URL",
                "LOCAL_PLACE_POSTGRES_IMPORT_URL",
                "LOCAL_PLACE_POSTGRES_SHA256",
                "HOSTED_PLACE_POSTGRES_IMPORT_URL",
            )
        )
        or os.environ.get("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC", "0") != "0"
    ):
        raise ValueError("Choose one reviewed hosted catalog")
    if os.environ.get("HOSTED_PLACE_CATALOG_REVIEWED") != "1":
        raise ValueError("Operator review of facility provenance is required")
    return HostedPostgisReader(
        HostedCatalogConnection.parse(
            os.environ.get("HOSTED_PLACE_POSTGRES_URL", ""),
            os.environ.get("SUPABASE_URL", ""),
            os.environ.get("HOSTED_PLACE_POSTGRES_SHA256", ""),
            Path(os.environ.get("HOSTED_PLACE_POSTGRES_CA_FILE", "")),
        )
    )
