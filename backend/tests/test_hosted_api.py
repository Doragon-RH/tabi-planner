from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.optimization.hosted_api import configured_hosted_api_jobs
from app.services.optimization.queue_contracts import JobQueue

PROJECT = "abcdefghijklmnopqrst"
AUTH_URL = f"https://{PROJECT}.supabase.co"


@pytest.fixture
def configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cert = tmp_path / "root.crt"
    cert.write_text("fixture", encoding="utf-8")
    for key, value in {
        "APP_ENV": "preview",
        "HOSTED_QUEUE_API_ENABLED": "1",
        "HOSTED_SOLVER_LICENSE_REVIEWED": "1",
        "HOSTED_QUEUE_CA_FILE": str(cert),
        "SUPABASE_URL": AUTH_URL,
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_fixture",
        "HOSTED_QUEUE_DATABASE_URL": (
            f"postgresql://tabi_queue_api_preview:fixture@db.{PROJECT}.supabase.co:5432/postgres"
        ),
    }.items():
        monkeypatch.setenv(key, value)
    for key in (
        "LOCAL_OPTIMIZATION_DB",
        "LOCAL_OPTIMIZATION_POSTGRES_URL",
        "LOCAL_TEST_GRANTS_DB",
        "HOSTED_QUEUE_WORKER_ENABLED",
        "HOSTED_PRODUCTION_RELEASE_REVIEWED",
        "LOCAL_BILLING_POSTGRES_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_preview_opt_in_registers_authenticated_job_routes(configured: None) -> None:
    store = Mock(spec=JobQueue)
    with patch(
        "app.services.optimization.hosted_api.hosted_postgres_store", return_value=store
    ) as factory:
        app = create_app(Settings("preview", ()))
        settings = factory.call_args.args[0]
        assert settings.login_role == "tabi_queue_api_preview"
        assert "fixture" not in repr(settings)
        with TestClient(app) as client:
            path = f"/api/v1/trips/{uuid4()}/optimization-jobs"
            assert client.get(path).status_code == 401
            assert client.get("/openapi.json").status_code == 404
        store.for_revision.assert_not_called()


@pytest.mark.parametrize("environment", ["local", "production"])
def test_preview_feature_cannot_be_enabled_elsewhere(configured: None, environment: str) -> None:
    with pytest.raises(ValueError, match="explicit matching hosted"):
        configured_hosted_api_jobs(environment)


@pytest.mark.parametrize(
    "name,value",
    [
        ("APP_ENV", "production"),
        ("HOSTED_QUEUE_API_ENABLED", "true"),
        ("HOSTED_QUEUE_WORKER_ENABLED", "1"),
        ("LOCAL_OPTIMIZATION_DB", "jobs.sqlite"),
        ("LOCAL_TEST_GRANTS_DB", "grants.sqlite"),
        ("LOCAL_BILLING_POSTGRES_URL", "fixture"),
        ("HOSTED_SOLVER_LICENSE_REVIEWED", "0"),
        ("SUPABASE_PUBLISHABLE_KEY", "sb_secret_fixture"),
        ("HOSTED_QUEUE_CA_FILE", "relative.pem"),
        (
            "HOSTED_QUEUE_DATABASE_URL",
            f"postgresql://tabi_queue_worker_preview:fixture"
            f"@db.{PROJECT}.supabase.co:5432/postgres",
        ),
    ],
)
def test_invalid_preview_configuration_never_connects(
    configured: None, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with patch("app.services.optimization.hosted_api.hosted_postgres_store") as factory:
        with pytest.raises(ValueError) as error:
            configured_hosted_api_jobs("preview")
        assert "fixture" not in str(error.value)
        factory.assert_not_called()


def test_default_is_disabled_even_with_hosted_credentials(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HOSTED_QUEUE_API_ENABLED")
    assert configured_hosted_api_jobs("preview") is None
    assert configured_hosted_api_jobs("production") is None
    with TestClient(create_app(Settings("preview", ()))) as client:
        assert client.get(f"/api/v1/trips/{uuid4()}/optimization-jobs").status_code == 404


def test_production_requires_separate_review_and_keeps_authentication(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "HOSTED_QUEUE_DATABASE_URL",
        f"postgresql://tabi_queue_api_production:fixture@db.{PROJECT}.supabase.co:5432/postgres",
    )
    with patch("app.services.optimization.hosted_api.hosted_postgres_store") as factory:
        with pytest.raises(ValueError, match="release review"):
            configured_hosted_api_jobs("production")
        factory.assert_not_called()
        monkeypatch.setenv("HOSTED_PRODUCTION_RELEASE_REVIEWED", "1")
        store = Mock(spec=JobQueue)
        factory.return_value = store
        with TestClient(create_app(Settings("production", ()))) as client:
            assert client.get(f"/api/v1/trips/{uuid4()}/optimization-jobs").status_code == 401
            assert client.get("/openapi.json").status_code == 404
        assert factory.call_args.args[0].login_role == "tabi_queue_api_production"
        store.for_revision.assert_not_called()
        monkeypatch.setenv("HOSTED_SOLVER_LICENSE_REVIEWED", "0")
        with pytest.raises(ValueError, match="licensing"):
            configured_hosted_api_jobs("production")
