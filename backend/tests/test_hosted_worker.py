from pathlib import Path

import pytest

from app.services.optimization.hosted_worker import HostedWorkerSettings

PROJECT = "abcdefghijklmnopqrst"


def environment(tmp_path: Path) -> dict[str, str]:
    certificate = tmp_path / "root.crt"
    license_file = tmp_path / "solver.lic"
    certificate.write_text("fixture", encoding="utf-8")
    license_file.write_text("fixture, not a license", encoding="utf-8")
    return {
        "APP_ENV": "preview",
        "HOSTED_QUEUE_WORKER_ENABLED": "1",
        "HOSTED_SOLVER_LICENSE_REVIEWED": "1",
        "GRB_LICENSE_FILE": str(license_file),
        "HOSTED_QUEUE_CA_FILE": str(certificate),
        "HOSTED_QUEUE_DATABASE_URL": (
            f"postgresql://tabi_queue_worker_preview:fixture@db.{PROJECT}.supabase.co:5432/postgres"
        ),
        "SUPABASE_URL": f"https://{PROJECT}.supabase.co",
        "OSRM_BASE_URL": "https://roads.example.test",
        "OTP_BASE_URL": "https://transit.example.test",
    }


def test_hosted_worker_requires_separate_explicit_configuration(tmp_path: Path) -> None:
    env = environment(tmp_path)
    settings = HostedWorkerSettings.from_environment(env)
    assert settings.environment == "preview"
    assert settings.queue.login_role == "tabi_queue_worker_preview"
    assert "fixture" not in repr(settings)


@pytest.mark.parametrize(
    "overrides",
    [
        {"APP_ENV": "local"},
        {"APP_ENV": ""},
        {"HOSTED_QUEUE_WORKER_ENABLED": ""},
        {"HOSTED_SOLVER_LICENSE_REVIEWED": "0"},
        {"GRB_LICENSE_FILE": "relative.lic"},
        {"HOSTED_QUEUE_CA_FILE": ""},
        {"LOCAL_OPTIMIZATION_DB": "jobs.sqlite"},
        {"LOCAL_TEST_GRANTS_DB": "grants.sqlite"},
        {"LOCAL_BILLING_POSTGRES_URL": "fixture"},
        {"HOSTED_QUEUE_API_ENABLED": "1"},
        {"APP_ENV": "production"},
        {"OSRM_BASE_URL": "http://roads.example.test"},
        {"OTP_BASE_URL": "https://transit.example.test?secret=fixture"},
        {"OTP_BASE_URL": "https://localhost"},
        {
            "HOSTED_QUEUE_DATABASE_URL": (
                f"postgresql://tabi_queue_api_preview:fixture@db.{PROJECT}.supabase.co:5432/postgres"
            )
        },
    ],
)
def test_unsafe_worker_settings_are_rejected_without_network(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    with pytest.raises(ValueError) as error:
        HostedWorkerSettings.from_environment(environment(tmp_path) | overrides)
    assert "fixture" not in str(error.value)


def test_production_worker_requires_explicit_release_review(tmp_path: Path) -> None:
    env = environment(tmp_path) | {
        "APP_ENV": "production",
        "HOSTED_PRODUCTION_RELEASE_REVIEWED": "1",
    }
    assert HostedWorkerSettings.from_environment(env).environment == "production"
    with pytest.raises(ValueError, match="release review"):
        HostedWorkerSettings.from_environment(env | {"HOSTED_PRODUCTION_RELEASE_REVIEWED": "0"})
