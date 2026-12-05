import json
from pathlib import Path

import pytest
from test_release_preflight import manifest

from scripts.release_bundle import RuntimeOptions, bundle, main

DIGEST = "a" * 64


def enable_production(data):
    data["production"]["frontend"]["NEXT_PUBLIC_PRODUCTION_OPTIMIZATION"] = "1"
    data["production"]["backend"].update(
        HOSTED_QUEUE_API_ENABLED="1",
        HOSTED_SOLVER_LICENSE_REVIEWED="1",
        HOSTED_PRODUCTION_RELEASE_REVIEWED="1",
    )


def test_enabled_bundle_separates_api_worker_and_catalog_credentials() -> None:
    data = manifest()
    enable_production(data)
    settings = bundle(
        data,
        "production",
        RuntimeOptions(DIGEST, True, "https://roads.example.test", "https://otp.example.test"),
    )
    assert settings["frontend"]["TABI_HOSTED_BUILD"] == "production"
    assert settings["frontend"]["NEXT_PUBLIC_LOCAL_OPTIMIZATION"] == "0"
    assert settings["api"]["HOSTED_PLACE_POSTGRES_SHA256"] == DIGEST
    assert settings["api"]["HOSTED_QUEUE_API_ENABLED"] == "1"
    assert "HOSTED_QUEUE_WORKER_ENABLED" not in settings["api"]
    assert "HOSTED_QUEUE_API_ENABLED" not in settings["worker"]
    assert "SUPABASE_PUBLISHABLE_KEY" not in settings["worker"]
    assert "HOSTED_QUEUE_DATABASE_URL" not in settings["api"]
    assert "GRB_LICENSE_FILE" not in settings["worker"]
    assert settings["plan"]["free_planning_configuration_present"]
    assert settings["plan"]["api_dockerfile"].endswith("Dockerfile.queue-api")
    assert settings["plan"]["deployment_verified"] is False


def test_bundle_rejects_unreviewed_or_mixed_configuration() -> None:
    data = manifest()
    with pytest.raises(ValueError, match="supplied together"):
        bundle(data, "preview", RuntimeOptions(catalog_digest=DIGEST))
    with pytest.raises(ValueError, match="resource limits"):
        bundle(data, "preview", RuntimeOptions(api_concurrency=17))
    with pytest.raises(ValueError, match="release review"):
        bundle(data, "production", RuntimeOptions(DIGEST, True))
    enable_production(data)
    with pytest.raises(ValueError, match="both reviewed routing"):
        bundle(data, "production", RuntimeOptions())
    with pytest.raises(ValueError, match="must not be"):
        bundle(
            data,
            "production",
            RuntimeOptions(
                osrm_origin=data["preview"]["backend"]["origin"],
                otp_origin="https://otp.example.test",
            ),
        )


def test_cli_writes_fresh_non_secret_directory_without_overwriting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "manifest.json"
    source.write_text(json.dumps(manifest()), encoding="utf-8")
    output = tmp_path / "bundle"
    args = [str(source), "--environment", "preview", "--output", str(output)]
    assert main(args) == 0
    assert "no deployment" in capsys.readouterr().out
    assert not (output / "worker.env").exists()
    assert "export TABI_HOSTED_BUILD=preview" in (output / "frontend.env.sh").read_text()
    assert "HOSTED_PLACE_POSTGRES_ENABLED=0" in (output / "api.env").read_text()
    assert json.loads((output / "plan.json").read_text())["api_min_instances"] == 0
    with pytest.raises(SystemExit):
        main(args)
