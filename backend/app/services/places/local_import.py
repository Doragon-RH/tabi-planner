"""Explicit local import into an initialized, private catalog schema; no hosted use."""

import argparse
import hashlib
import os
from importlib import import_module
from pathlib import Path

from app.services.places.catalog_reader import CatalogUnavailable
from app.services.places.postgis_catalog import CatalogSnapshot, import_snapshot
from app.services.places.runtime_catalog import LocalCatalogConnection, checked_catalog_role
from app.services.places.snapshot import MAX_CATALOG_BYTES


def import_file(path: Path, expected_digest: str, *, synthetic: bool = False) -> tuple[str, int]:
    if os.environ.get("APP_ENV") != "local" or os.environ.get("K_SERVICE"):
        raise ValueError("Explicit local environment required for catalog import")
    settings = LocalCatalogConnection.parse(
        os.environ.get("LOCAL_PLACE_POSTGRES_IMPORT_URL", ""),
        expected_digest,
        allow_synthetic=synthetic,
        purpose="import",
    )
    with path.open("rb") as stream:
        raw = stream.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES or hashlib.sha256(raw).hexdigest() != settings.digest:
        raise ValueError("Catalog size or independently supplied digest mismatch")
    snapshot = CatalogSnapshot.parse(raw, synthetic=synthetic)
    try:
        driver = import_module("psycopg")
    except ImportError:
        raise CatalogUnavailable("Install the reviewed local database driver") from None
    try:
        with driver.connect(
            host=settings.host,
            hostaddr=settings.host,
            port=settings.port,
            dbname="postgres",
            user=settings.username,
            password=settings.password,
            sslmode="disable",
            connect_timeout=5,
            prepare_threshold=None,
        ) as conn:
            conn.execute("set local statement_timeout = '30s'")
            conn.execute("set local lock_timeout = '2s'")
            conn.execute("set local idle_in_transaction_session_timeout = '30s'")
            checked_catalog_role(conn, settings.username, importing=True)
            if import_snapshot(conn, raw, synthetic=synthetic) != snapshot.digest:
                raise CatalogUnavailable("Unexpected imported catalog identity")
    except driver.Error:
        raise CatalogUnavailable(
            "Catalog import failed or the immutable version already exists"
        ) from None
    return snapshot.digest, len(snapshot.records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="Independently reviewed snapshot digest")
    parser.add_argument("--synthetic-fixture", action="store_true")
    args = parser.parse_args()
    try:
        digest, count = import_file(args.catalog, args.sha256, synthetic=args.synthetic_fixture)
    except (CatalogUnavailable, OSError, ValueError):
        raise SystemExit("Local catalog import failed; no new version committed") from None
    print(f"Imported {count} local records; sha256={digest}; synthetic={args.synthetic_fixture}")


if __name__ == "__main__":
    main()
