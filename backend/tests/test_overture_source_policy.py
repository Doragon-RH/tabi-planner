import json
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.places.import_catalog import convert, load_overture_policy, main


def policy() -> dict[str, Any]:
    return {
        "dataset_version": "fixture",
        "reviewed_license": "test-only",
        "sources": [
            {"dataset": "fixture-source", "license": None},
            {"dataset": "fixture-field", "license": "fixture-label"},
        ],
    }


def feature(identity: str, sources: object) -> dict[str, Any]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [135, 35]},
        "properties": {
            "id": identity,
            "names": {"primary": "Fixture cafe"},
            "basic_category": "cafe",
            "sources": sources,
        },
    }


def root_source() -> dict[str, Any]:
    return {"property": "", "dataset": "fixture-source", "license": None}


def test_reviewed_source_policy_rejects_unreviewed_and_missing_provenance() -> None:
    approved = load_overture_policy(policy(), dataset_version="fixture", license_name="test-only")
    field = {"property": "/names/primary", "dataset": "fixture-field", "license": "fixture-label"}
    rows = [
        feature("valid", [root_source(), field]),
        feature("mixed", [root_source(), {**field, "dataset": "unreviewed"}]),
        feature("wrong-license", [{**root_source(), "license": "unreviewed"}]),
        feature("no-root", [field]),
        feature("no-sources", None),
        feature("bad-shape", [root_source(), {"property": "/geometry", "dataset": []}]),
    ]
    places, skipped = convert(
        "overture",
        {"type": "FeatureCollection", "features": rows},
        dataset_version="fixture",
        license_name="test-only",
        region="fixture",
        approved_overture_sources=approved,
    )
    assert [place.catalog_id for place in places] == ["overture:valid"]
    assert skipped == {"unapproved_provenance": 5}


@pytest.mark.parametrize(
    "bad",
    [
        {"dataset_version": "other-release"},
        {"reviewed_license": "other-license"},
        {"sources": []},
        {"sources": [{"dataset": "fixture-source"}]},
        {"sources": [{"dataset": "fixture-source", "license": []}]},
    ],
)
def test_policy_requires_exact_release_and_explicit_source_pairs(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        load_overture_policy(
            {**policy(), **bad}, dataset_version="fixture", license_name="test-only"
        )


def test_cli_requires_policy_and_reports_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    input_path, output_path = tmp_path / "input.json", tmp_path / "output.json"
    policy_path = tmp_path / "policy.json"
    input_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": [feature("valid", [root_source()])]}),
        encoding="utf-8",
    )
    policy_path.write_text(json.dumps(policy()), encoding="utf-8")
    argv = [
        "import_catalog",
        "--source",
        "overture",
        "--input",
        str(input_path),
        "--output",
        str(output_path),
        "--dataset-version",
        "fixture",
        "--reviewed-license",
        "test-only",
        "--region",
        "fixture",
        "--min-records",
        "1",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main()
    assert not output_path.exists()
    monkeypatch.setattr(sys, "argv", [*argv, "--overture-source-policy", str(policy_path)])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["accepted"] == 1
    assert len(report["source_policy_sha256"]) == 64
    assert json.loads(output_path.read_text(encoding="utf-8"))[0]["source_id"] == "valid"
