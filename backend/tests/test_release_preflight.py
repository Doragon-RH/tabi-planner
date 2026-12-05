import copy
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.release_preflight import main, validate_release


def environment(name: str) -> dict[str, Any]:
    front = f"https://{name}.example.test"
    api = f"https://api-{name}.example.test"
    auth = f"https://auth-{name}.example.test"
    key = f"sb_publishable_{name}_fixture"
    return {
        "frontend": {
            "origin": front,
            "NEXT_PUBLIC_API_BASE_URL": api,
            "NEXT_PUBLIC_SUPABASE_URL": auth,
            "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY": key,
            "NEXT_PUBLIC_LOCAL_OPTIMIZATION": "0",
        },
        "backend": {
            "origin": api,
            "APP_ENV": name,
            "CORS_ORIGINS": front,
            "SUPABASE_URL": auth,
            "SUPABASE_PUBLISHABLE_KEY": key,
        },
    }


def manifest() -> dict[str, Any]:
    return {"preview": environment("preview"), "production": environment("production")}


def test_separate_release_configuration() -> None:
    validate_release(manifest())


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("backend", "APP_ENV", "local"),
        ("backend", "CORS_ORIGINS", "https://production.example.test"),
        ("backend", "CORS_ORIGINS", "*"),
        ("backend", "SUPABASE_URL", "https://auth-production.example.test"),
        ("backend", "SUPABASE_PUBLISHABLE_KEY", "sb_secret_fixture"),
        ("frontend", "NEXT_PUBLIC_API_BASE_URL", "http://localhost:8080"),
        ("frontend", "NEXT_PUBLIC_SUPABASE_URL", "https://auth-production.example.test"),
        ("frontend", "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "legacy.jwt.value"),
        ("frontend", "NEXT_PUBLIC_LOCAL_OPTIMIZATION", "1"),
        ("frontend", "origin", "https://preview.example.test/path"),
        ("backend", "LOCAL_TEST_GRANTS_DB", "/tmp/grants"),
        ("frontend", "NEXT_PUBLIC_SECRET_KEY", "secret_fixture_do_not_print"),
    ],
)
def test_mismatched_and_unsafe_settings_are_rejected(section: str, key: str, value: str) -> None:
    data = manifest()
    data["preview"][section][key] = value
    with pytest.raises(ValueError) as error:
        validate_release(data)
    assert "secret_fixture_do_not_print" not in str(error.value)
    assert "sb_secret_fixture" not in str(error.value)


def test_shared_origin_or_key_is_rejected() -> None:
    data = manifest()
    data["preview"]["frontend"]["NEXT_PUBLIC_SUPABASE_URL"] = data["production"]["backend"][
        "SUPABASE_URL"
    ]
    data["preview"]["backend"]["SUPABASE_URL"] = data["production"]["backend"]["SUPABASE_URL"]
    with pytest.raises(ValueError, match="disjoint"):
        validate_release(data)
    data = manifest()
    key = data["production"]["backend"]["SUPABASE_PUBLISHABLE_KEY"]
    data["preview"]["backend"]["SUPABASE_PUBLISHABLE_KEY"] = key
    data["preview"]["frontend"]["NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY"] = key
    with pytest.raises(ValueError, match="distinct"):
        validate_release(data)


def test_cli_never_echoes_configuration_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "manifest.json"
    file.write_text(json.dumps(manifest()), encoding="utf-8")
    assert main([str(file)]) == 0
    assert "No remote verification or deployment" in capsys.readouterr().out
    data = copy.deepcopy(manifest())
    data["preview"]["backend"]["SUPABASE_PUBLISHABLE_KEY"] = "sb_secret_never_echo"
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main([str(file)])
    assert exc.value.code == 2
    assert "sb_secret_never_echo" not in capsys.readouterr().err
    file.write_text('{"preview":{},"preview":{}}', encoding="utf-8")
    with pytest.raises(SystemExit):
        main([str(file)])


def test_preview_optimization_flags_are_paired_and_production_is_disabled() -> None:
    data = manifest()
    data["preview"]["frontend"]["NEXT_PUBLIC_PREVIEW_OPTIMIZATION"] = "1"
    with pytest.raises(ValueError, match="must match"):
        validate_release(data)
    data["preview"]["backend"]["HOSTED_QUEUE_API_ENABLED"] = "1"
    validate_release(data)
    data["production"]["frontend"]["NEXT_PUBLIC_PREVIEW_OPTIMIZATION"] = "1"
    data["production"]["backend"]["HOSTED_QUEUE_API_ENABLED"] = "1"
    with pytest.raises(ValueError, match="disabled in production"):
        validate_release(data)


@pytest.mark.parametrize(
    "host",
    [
        ".preview.example.test",
        "preview..example.test",
        "-preview.example.test",
        "preview-.example.test",
        "preview.example.test.",
        "a" * 64 + ".example.test",
        "preview.example.123",
    ],
)
def test_invalid_dns_labels_cannot_pass_even_when_configuration_agrees(host: str) -> None:
    data = manifest()
    frontend = "https://" + host
    data["preview"]["frontend"]["origin"] = frontend
    data["preview"]["backend"]["CORS_ORIGINS"] = frontend
    with pytest.raises(ValueError, match="DNS hostname"):
        validate_release(data)


@pytest.mark.parametrize("name", ["preview", "production"])
@pytest.mark.parametrize("flag", ["1", "invalid"])
def test_local_recommendations_are_disabled_for_hosted_builds(name: str, flag: str) -> None:
    data = manifest()
    data[name]["frontend"]["NEXT_PUBLIC_LOCAL_RECOMMENDATIONS"] = flag
    with pytest.raises(ValueError, match="Local recommendations"):
        validate_release(data)


def test_production_optimization_requires_paired_flags_and_both_reviews() -> None:
    data = manifest()
    front, back = data["production"]["frontend"], data["production"]["backend"]
    front["NEXT_PUBLIC_PRODUCTION_OPTIMIZATION"] = "1"
    with pytest.raises(ValueError, match="must match"):
        validate_release(data)
    back["HOSTED_QUEUE_API_ENABLED"] = "1"
    with pytest.raises(ValueError, match="requires release"):
        validate_release(data)
    back["HOSTED_PRODUCTION_RELEASE_REVIEWED"] = "1"
    with pytest.raises(ValueError, match="requires release"):
        validate_release(data)
    back["HOSTED_SOLVER_LICENSE_REVIEWED"] = "1"
    validate_release(data)
    data["preview"]["frontend"]["NEXT_PUBLIC_PRODUCTION_OPTIMIZATION"] = "1"
    with pytest.raises(ValueError, match="disabled in preview"):
        validate_release(data)


@pytest.mark.parametrize("name", ["preview", "production"])
def test_account_enrollment_requires_reviewed_email_delivery(name: str) -> None:
    data = manifest()
    data[name]["frontend"]["NEXT_PUBLIC_ACCOUNT_ENROLLMENT"] = "1"
    with pytest.raises(ValueError, match="requires email"):
        validate_release(data)
    data[name]["auth_email_reviewed"] = True
    validate_release(data)
    data[name]["frontend"]["NEXT_PUBLIC_ACCOUNT_ENROLLMENT"] = "true"
    with pytest.raises(ValueError, match="Invalid account enrollment"):
        validate_release(data)
