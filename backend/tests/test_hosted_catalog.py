from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.places.hosted_catalog import (
    HostedCatalogConnection,
    HostedPostgisReader,
    configured_hosted_catalog,
)

PROJECT = "abcdefghijklmnopqrst"
AUTH = f"https://{PROJECT}.supabase.co"
URL = f"postgresql://tabi_catalog_api_preview:secret@db.{PROJECT}.supabase.co:5432/postgres"
DIGEST = "a" * 64


@pytest.fixture
def configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ca = tmp_path / "root.crt"
    ca.write_text("fixture")
    for key, value in {
        "APP_ENV": "preview",
        "HOSTED_PLACE_POSTGRES_ENABLED": "1",
        "HOSTED_PLACE_CATALOG_REVIEWED": "1",
        "HOSTED_PLACE_POSTGRES_URL": URL,
        "HOSTED_PLACE_POSTGRES_SHA256": DIGEST,
        "HOSTED_PLACE_POSTGRES_CA_FILE": str(ca),
        "SUPABASE_URL": AUTH,
    }.items():
        monkeypatch.setenv(key, value)
    for key in (
        "PLACE_CATALOG_PATH",
        "PLACE_CATALOG_SHA256",
        "LOCAL_PLACE_POSTGRES_URL",
        "LOCAL_PLACE_POSTGRES_IMPORT_URL",
        "LOCAL_PLACE_POSTGRES_SHA256",
        "LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC",
        "HOSTED_QUEUE_API_ENABLED",
        "HOSTED_PRODUCTION_RELEASE_REVIEWED",
        "HOSTED_PLACE_POSTGRES_IMPORT_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    return ca


def test_preview_only_and_explicit_review(
    configured: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert isinstance(configured_hosted_catalog("preview"), HostedPostgisReader)
    for env in ("production", "local"):
        with pytest.raises(ValueError):
            configured_hosted_catalog(env)
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC", "1")
    with pytest.raises(ValueError):
        configured_hosted_catalog("preview")
    monkeypatch.delenv("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC")
    monkeypatch.setenv("HOSTED_PLACE_CATALOG_REVIEWED", "0")
    with pytest.raises(ValueError):
        configured_hosted_catalog("preview")
    monkeypatch.delenv("HOSTED_PLACE_POSTGRES_ENABLED")
    assert configured_hosted_catalog("production") is None


@pytest.mark.parametrize(
    "url",
    [
        URL.replace("tabi_catalog_api_preview", "tabi_catalog_importer"),
        URL.replace("tabi_catalog_api_preview", "postgres"),
        URL.replace(PROJECT, "z" * 20),
        URL.replace("5432", "6543"),
        URL + "?sslmode=disable",
    ],
)
def test_unsafe_database_identity_is_rejected(configured: Path, url: str) -> None:
    with pytest.raises(ValueError) as error:
        HostedCatalogConnection.parse(url, AUTH, DIGEST, configured)
    assert "secret" not in str(error.value)


def test_preview_reader_uses_tls_and_rejects_synthetic_snapshot(
    configured: Path,
) -> None:
    driver = MagicMock()
    driver.Error = RuntimeError
    conn = driver.connect.return_value.__enter__.return_value

    def query(statement, parameters=()):
        row = MagicMock()
        if "from pg_catalog.pg_roles" in statement:
            row.fetchone.return_value = (
                "tabi_catalog_api_preview",
                False,
                False,
                False,
                False,
                False,
            )
        elif "current_user::text" in statement:
            row.fetchone.return_value = ("tabi_catalog_reader", "tabi_catalog_api_preview")
        elif "from tabi_catalog.snapshots" in statement:
            row.fetchone.return_value = (True, 1, 1)
        return row

    conn.execute.side_effect = query
    with patch("app.services.places.hosted_catalog.import_module", return_value=driver):
        with TestClient(create_app(Settings("preview", ()))) as client:
            rejected = client.get("/api/v1/places/search", params={"q": "fixture"})
            assert rejected.status_code == 503
            assert "secret" not in rejected.text
    kwargs = driver.connect.call_args.kwargs
    assert kwargs["sslmode"] == "verify-full"
    assert kwargs["sslrootcert"] == str(configured)
    assert kwargs["port"] == 5432
    assert kwargs["prepare_threshold"] is None
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert "set transaction read only" in statements
    assert "set local role tabi_catalog_reader" in statements
    assert not any("select record from tabi_catalog.places" in stmt for stmt in statements)


def test_production_catalog_requires_separate_release_review(
    configured: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError, match="release review"):
        configured_hosted_catalog("production")
    monkeypatch.setenv("HOSTED_PRODUCTION_RELEASE_REVIEWED", "1")
    assert isinstance(configured_hosted_catalog("production"), HostedPostgisReader)
    monkeypatch.setenv("HOSTED_PLACE_CATALOG_REVIEWED", "0")
    with pytest.raises(ValueError, match="provenance"):
        configured_hosted_catalog("production")


def test_import_and_search_logins_are_not_interchangeable(configured: Path) -> None:
    url = URL.replace("_api_", "_import_")
    settings = HostedCatalogConnection.parse(url, AUTH, DIGEST, configured, purpose="import")
    with pytest.raises(ValueError):
        HostedPostgisReader(settings)
    with pytest.raises(ValueError):
        HostedCatalogConnection.parse(url, AUTH, DIGEST, configured)
    with pytest.raises(ValueError):
        HostedCatalogConnection.parse(URL, AUTH, DIGEST, configured, purpose="import")
