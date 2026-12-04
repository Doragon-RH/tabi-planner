from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.optimization.local_jobs import LocalJobStore
from app.services.optimization.runtime_queue import (
    QueueConnection,
    configured_optimization_jobs,
)

URL = "postgresql://tabi_queue_dev:fixture%40secret@127.0.0.1:54322/postgres"


def test_connection_parameters_do_not_disclose_password() -> None:
    settings = QueueConnection.parse(URL)
    assert (settings.host, settings.port, settings.login) == (
        "127.0.0.1",
        54322,
        "tabi_queue_dev",
    )
    assert settings.password == "fixture@secret"
    assert "secret" not in repr(settings)
    assert QueueConnection.parse(URL.replace("127.0.0.1", "localhost")).host == "127.0.0.1"


@pytest.mark.parametrize(
    "url",
    [
        URL.replace("127.0.0.1", "remote.example"),
        URL.replace("tabi_queue_dev", "postgres"),
        URL.replace("tabi_queue_dev", "tabi_queue_service"),
        URL.replace("54322", "0"),
        URL.replace("/postgres", "/other"),
        URL + "?sslmode=disable",
        URL + "#fragment",
        URL.replace("fixture%40secret", "%00"),
    ],
)
def test_invalid_connection_is_rejected_without_credentials(url: str) -> None:
    with pytest.raises(ValueError, match="Invalid local queue") as error:
        QueueConnection.parse(url)
    assert "fixture" not in str(error.value)


def test_local_selector_and_exclusivity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("LOCAL_OPTIMIZATION_POSTGRES_URL", raising=False)
    monkeypatch.delenv("LOCAL_OPTIMIZATION_DB", raising=False)
    assert configured_optimization_jobs("local") is None
    monkeypatch.setenv("LOCAL_OPTIMIZATION_DB", str(tmp_path / "jobs.sqlite"))
    assert isinstance(configured_optimization_jobs("local"), LocalJobStore)
    monkeypatch.setenv("LOCAL_OPTIMIZATION_POSTGRES_URL", URL)
    with pytest.raises(ValueError, match="exactly one"):
        configured_optimization_jobs("local")


def test_postgres_selector_rejects_remote_auth_and_implicit_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_OPTIMIZATION_POSTGRES_URL", URL)
    monkeypatch.delenv("LOCAL_OPTIMIZATION_DB", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    with pytest.raises(ValueError, match="explicit"):
        configured_optimization_jobs("local")
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("SUPABASE_URL", "https://remote.example")
    with pytest.raises(ValueError, match="local Supabase"):
        configured_optimization_jobs("local")


@pytest.mark.parametrize("environment", ["preview", "production"])
def test_hosted_queue_stays_disabled(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_OPTIMIZATION_POSTGRES_URL", URL)
    assert configured_optimization_jobs(environment) is None
    with TestClient(create_app(Settings(environment, ()))) as client:
        path = "/api/v1/trips/00000000-0000-0000-0000-000000000000/optimization-jobs"
        assert client.get(path).status_code == 404
