"""Offline review or explicitly approved hosted import of an immutable facility snapshot."""

import argparse
import hashlib
import os
from importlib import import_module
from pathlib import Path

from app.services.places.catalog_reader import CatalogUnavailable
from app.services.places.hosted_catalog import HostedCatalogConnection
from app.services.places.postgis_catalog import CatalogSnapshot, import_snapshot
from app.services.places.runtime_catalog import checked_catalog_role
from app.services.places.snapshot import MAX_CATALOG_BYTES


def checked_file(path: Path, expected_digest: str) -> tuple[bytes, CatalogSnapshot]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES or hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("Catalog size or independently reviewed digest mismatch")
    return raw, CatalogSnapshot.parse(raw, synthetic=False)


def import_file(path: Path, expected_digest: str) -> tuple[str, int]:
    environment = os.environ.get("APP_ENV")
    if environment not in {"preview", "production"} or os.environ.get("K_SERVICE"):
        raise ValueError("Hosted import requires an explicit operator environment")
    if os.environ.get("HOSTED_PLACE_CATALOG_REVIEWED") != "1":
        raise ValueError("Operator review of provenance is required")
    if environment == "production" and os.environ.get("HOSTED_PRODUCTION_RELEASE_REVIEWED") != "1":
        raise ValueError("Production import requires explicit release review")
    if (
        any(
            os.environ.get(name)
            for name in (
                "LOCAL_PLACE_POSTGRES_IMPORT_URL",
                "LOCAL_PLACE_POSTGRES_URL",
                "LOCAL_PLACE_POSTGRES_SHA256",
                "HOSTED_PLACE_POSTGRES_URL",
                "PLACE_CATALOG_PATH",
            )
        )
        or os.environ.get("HOSTED_PLACE_POSTGRES_ENABLED", "0") != "0"
    ):
        raise ValueError("Hosted import must use separate importer-only configuration")
    if os.environ.get("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC", "0") != "0":
        raise ValueError("Hosted import cannot permit synthetic records")
    raw, snapshot = checked_file(path, expected_digest)
    settings = HostedCatalogConnection.parse(
        os.environ.get("HOSTED_PLACE_POSTGRES_IMPORT_URL", ""),
        os.environ.get("SUPABASE_URL", ""),
        expected_digest,
        Path(os.environ.get("HOSTED_PLACE_POSTGRES_CA_FILE", "")),
        purpose="import",
    )
    try:
        driver = import_module("psycopg")
    except ImportError:
        raise CatalogUnavailable("Install the reviewed database driver") from None
    try:
        with driver.connect(
            host=settings.host,
            port=5432,
            dbname="postgres",
            user=settings.username,
            password=settings.password,
            sslmode="verify-full",
            sslrootcert=str(settings.root_certificate),
            gssencmode="disable",
            connect_timeout=5,
            prepare_threshold=None,
            application_name="tabi_catalog_import",
        ) as conn:
            conn.execute("set local statement_timeout = '30s'")
            conn.execute("set local lock_timeout = '2s'")
            conn.execute("set local idle_in_transaction_session_timeout = '30s'")
            checked_catalog_role(conn, settings.login_role, importing=True)
            if import_snapshot(conn, raw, synthetic=False) != snapshot.digest:
                raise CatalogUnavailable("Unexpected imported catalog identity")
    except driver.Error:
        raise CatalogUnavailable("Hosted catalog transaction failed; verify its outcome") from None
    return snapshot.digest, len(snapshot.records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        if args.check:
            _, snapshot = checked_file(args.catalog, args.sha256)
            print(f"Offline snapshot check passed: {len(snapshot.records)} records; no DB access")
        else:
            digest, count = import_file(args.catalog, args.sha256)
            print(f"Imported immutable snapshot: {count} records; sha256={digest}; not activated")
    except (CatalogUnavailable, OSError, ValueError):
        raise SystemExit("Catalog operation failed; check the snapshot before retrying") from None


if __name__ == "__main__":
    main()
