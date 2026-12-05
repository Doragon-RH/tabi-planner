import json

import pytest

from scripts.regional_overture import LICENSE, feature_document, verify


def row(index: int, *, source: str = "meta", lon: float = 139.775) -> tuple:
    return (
        str(index),
        json.dumps({"primary": f"検証カフェ{index}"}),
        "cafe",
        None,
        "open",
        json.dumps([{"property": "", "dataset": source, "license": None}]),
        json.dumps({"type": "Point", "coordinates": [lon, 35.715]}),
    )


def test_reviewed_extract_preserves_ids_and_excludes_other_sources() -> None:
    document = feature_document([*(row(i) for i in range(1, 6)), row(6, source="other")])
    result = verify(json.dumps(document).encode())
    assert result["accepted"] == 5
    assert result["rejected"] == {"unapproved_provenance": 1}
    assert result["license"] == LICENSE
    assert result["representative_searches"] == 1
    assert result["commercial_use_approved"] is False


def test_outside_bbox_and_empty_approved_extract_fail() -> None:
    with pytest.raises(ValueError, match="outside"):
        feature_document([row(1, lon=140)])
    with pytest.raises(ValueError):
        verify(json.dumps(feature_document([row(1, source="other")])).encode())
