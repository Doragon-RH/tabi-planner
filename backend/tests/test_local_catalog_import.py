import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.services.places.local_import import import_file
from app.services.places.runtime_catalog import LocalCatalogConnection, LocalPostgisReader

URL = "postgresql://tabi_catalog_import_fixture:fixture@127.0.0.1:54322/postgres"


def test_import_credentials_cannot_be_used_by_the_reader() -> None:
    settings = LocalCatalogConnection.parse(URL, "a" * 64, purpose="import")
    with pytest.raises(ValueError):
        LocalPostgisReader(settings)
    with pytest.raises(ValueError):
        LocalCatalogConnection.parse(URL, "a" * 64)
    with pytest.raises(ValueError):
        LocalCatalogConnection.parse(URL.replace("_import_", "_api_"), "a" * 64, purpose="import")


def test_invalid_local_input_never_opens_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.setenv("LOCAL_PLACE_POSTGRES_IMPORT_URL", URL)
    driver = Mock()
    monkeypatch.setattr("app.services.places.local_import.import_module", driver)
    path = tmp_path / "catalog.json"
    raw = json.dumps(
        [
            {
                "source": "osm",
                "source_id": "node/1",
                "name": "Fixture",
                "latitude": 35,
                "longitude": 135,
                "dataset_version": "fixture",
                "license": "test-only",
                "region": "fixture",
            }
        ]
    ).encode()
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        import_file(path, "a" * 64, synthetic=True)
    with pytest.raises(ValueError):
        import_file(path, hashlib.sha256(raw).hexdigest())
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError):
        import_file(path, hashlib.sha256(raw).hexdigest(), synthetic=True)
    driver.assert_not_called()
