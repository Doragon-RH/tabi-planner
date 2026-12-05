import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.places.hosted_import import checked_file, import_file

PROJECT = "abcdefghijklmnopqrst"


@pytest.fixture
def configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    # Mock-only structural record, never uploaded or returned by a real service.
    path = tmp_path / "catalog.json"
    raw = json.dumps(
        [
            {
                "source": "osm",
                "source_id": "node/999999999",
                "name": "Structural sample",
                "latitude": 35,
                "longitude": 135,
                "dataset_version": "2026-12-01",
                "license": "ODbL-1.0",
                "region": "sample",
            }
        ]
    ).encode()
    path.write_bytes(raw)
    cert = tmp_path / "ca.crt"
    cert.write_text("mock")
    for key, value in {
        "APP_ENV": "preview",
        "HOSTED_PLACE_CATALOG_REVIEWED": "1",
        "SUPABASE_URL": f"https://{PROJECT}.supabase.co",
        "HOSTED_PLACE_POSTGRES_IMPORT_URL": (
            f"postgresql://tabi_catalog_import_preview:mock@db.{PROJECT}.supabase.co:5432/postgres"
        ),
        "HOSTED_PLACE_POSTGRES_CA_FILE": str(cert),
    }.items():
        monkeypatch.setenv(key, value)
    for key in (
        "K_SERVICE",
        "HOSTED_PRODUCTION_RELEASE_REVIEWED",
        "LOCAL_PLACE_POSTGRES_IMPORT_URL",
        "LOCAL_PLACE_POSTGRES_URL",
        "LOCAL_PLACE_POSTGRES_SHA256",
        "LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC",
        "HOSTED_PLACE_POSTGRES_URL",
        "HOSTED_PLACE_POSTGRES_ENABLED",
        "PLACE_CATALOG_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return path, hashlib.sha256(raw).hexdigest()


def test_offline_check_and_hosted_import_use_separate_tls_login(
    configured: tuple[Path, str],
) -> None:
    path, digest = configured
    driver = MagicMock()
    driver.Error = RuntimeError
    conn = driver.connect.return_value.__enter__.return_value
    with (
        patch("app.services.places.hosted_import.import_module", return_value=driver) as loader,
        patch("app.services.places.hosted_import.checked_catalog_role") as role,
        patch("app.services.places.hosted_import.import_snapshot", return_value=digest) as insert,
    ):
        assert checked_file(path, digest)[1].digest == digest
        loader.assert_not_called()
        assert import_file(path, digest) == (digest, 1)
        kwargs = driver.connect.call_args.kwargs
        assert kwargs["sslmode"] == "verify-full"
        assert kwargs["port"] == 5432
        assert kwargs["user"] == "tabi_catalog_import_preview"
        role.assert_called_once_with(conn, "tabi_catalog_import_preview", importing=True)
        insert.assert_called_once_with(conn, path.read_bytes(), synthetic=False)


@pytest.mark.parametrize(
    "key,value",
    [
        ("APP_ENV", "production"),
        ("K_SERVICE", "fixture"),
        ("HOSTED_PLACE_CATALOG_REVIEWED", "0"),
        ("LOCAL_PLACE_POSTGRES_ALLOW_SYNTHETIC", "1"),
        ("HOSTED_PLACE_POSTGRES_ENABLED", "1"),
        ("HOSTED_PLACE_POSTGRES_URL", "fixture"),
        ("HOSTED_PLACE_POSTGRES_IMPORT_URL", "invalid"),
    ],
)
def test_rejected_config_does_not_connect(
    configured: tuple[Path, str], monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(key, value)
    with patch("app.services.places.hosted_import.import_module") as loader:
        with pytest.raises(ValueError):
            import_file(*configured)
        loader.assert_not_called()


def test_digest_mismatch_does_not_connect(configured: tuple[Path, str]) -> None:
    with patch("app.services.places.hosted_import.import_module") as loader:
        with pytest.raises(ValueError, match="digest"):
            import_file(configured[0], "a" * 64)
        loader.assert_not_called()
