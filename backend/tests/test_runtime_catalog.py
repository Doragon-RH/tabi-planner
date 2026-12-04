from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.places.catalog_reader import CatalogUnavailable
from app.services.places.runtime_catalog import (
    LocalCatalogConnection,
    LocalPostgisReader,
    configured_local_catalog,
)

URL = "postgresql://tabi_catalog_api_fixture:fixture%40secret@127.0.0.1:54322/postgres"
DIGEST = "a" * 64


@pytest.mark.parametrize(
    "url",
    [
        URL.replace("127.0.0.1", "example.test"),
        URL.replace("tabi_catalog_api_fixture", "postgres"),
        URL.replace("tabi_catalog_api_fixture", "tabi_catalog_importer"),
        URL + "?sslmode=disable",
        URL + "#fragment",
    ],
)
def test_local_catalog_refuses_remote_and_privileged_configuration(url: str) -> None:
    with pytest.raises(ValueError) as exc:
        LocalCatalogConnection.parse(url, DIGEST)
    assert "secret" not in str(exc.value)


def test_local_database_opt_in_and_no_hosted_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_URL", URL)
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_SHA256", DIGEST)
    monkeypatch.delenv("PLACE_CATALOG_PATH", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    assert isinstance(configured_local_catalog("local"), LocalPostgisReader)
    assert configured_local_catalog("preview") is None
    assert configured_local_catalog("production") is None
    monkeypatch.setenv("PLACE_CATALOG_PATH", "fixture.json")
    with pytest.raises(ValueError):
        configured_local_catalog("local")


def test_reader_role_and_failure_are_checked_before_data_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_URL", URL)
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_SHA256", DIGEST)
    monkeypatch.delenv("PLACE_CATALOG_PATH", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    driver = MagicMock()
    driver.Error = RuntimeError
    conn = driver.connect.return_value.__enter__.return_value
    conn.execute.return_value.fetchone.return_value = (
        "tabi_catalog_api_fixture",
        True,
        False,
        False,
        False,
        False,
    )
    with patch("app.services.places.runtime_catalog.import_module", return_value=driver):
        with TestClient(create_app(Settings("local", ()))) as client:
            result = client.get("/api/v1/places/search", params={"q": "美術館"})
    assert result.status_code == 503 and "secret" not in result.text
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert "set transaction read only" in statements
    assert "set local role tabi_catalog_reader" not in statements
    assert not any("tabi_catalog.places" in statement for statement in statements)


def test_driver_error_releases_capacity_and_masks_credentials() -> None:
    reader = LocalPostgisReader(LocalCatalogConnection.parse(URL, DIGEST))
    driver = MagicMock()
    driver.Error = RuntimeError
    driver.connect.side_effect = RuntimeError("secret")
    with patch("app.services.places.runtime_catalog.import_module", return_value=driver):
        for _ in range(3):
            with pytest.raises(CatalogUnavailable) as error:
                reader.search("美術館")
            assert "secret" not in str(error.value)
    assert driver.connect.call_count == 3
