from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.places import create_places_router
from app.services.places.catalog import CatalogPlace, PlaceCatalog
from app.services.places.opening_hours import weekly_windows

MONDAY = date(2027, 4, 5)
SATURDAY = date(2027, 4, 10)
SUNDAY = date(2027, 4, 11)


def test_weekly_hours_and_multiple_intervals() -> None:
    raw = "Mo-Fr 09:00-12:00,13:00-17:00; Sa 10:00-14:00; Su off"
    assert weekly_windows(raw, MONDAY) == ((540, 720), (780, 1020))
    assert weekly_windows(raw, SATURDAY) == ((600, 840),)
    assert weekly_windows(raw, SUNDAY) == ()
    assert weekly_windows("24/7", MONDAY) == ((0, 1440),)
    assert weekly_windows("09:00-12:00,12:00-17:00", MONDAY) == ((540, 1020),)
    assert weekly_windows("Mo,We,Fr 09:00-17:00", MONDAY) == ((540, 1020),)
    assert weekly_windows("Mo-Fr 09:00-17:00", SUNDAY) == ()


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "Mo-Fr 09:00-17:00; PH off",
        "Mo-Fr 09:00-17:00; We off",
        "Mo-Fr 09:00-17:00; Dec 25 off",
        "Jan-Mar 09:00-17:00",
        "Mo-Fr 09:00-17:00 || unknown",
        'Mo-Fr 09:00-17:00 "予約制"',
        "Mo-Fr 22:00-02:00",
        "Mo-Fr 09:00-17:00,16:00-20:00",
        "Mo-Fr 25:00-26:00",
        "Mo-Fr 09:60-17:00",
        "Mo-Fr 09:00-17:00;",
        "Fr-Mo 09:00-17:00",
        "sunrise-sunset",
    ],
)
def test_unsupported_rule_never_returns_partial_hours(raw: str | None) -> None:
    assert weekly_windows(raw, MONDAY) is None


def test_opening_hours_api_provenance_and_unknown() -> None:
    def record(identity: int, raw: str | None, *, lodging: bool = False) -> CatalogPlace:
        return CatalogPlace(
            source="osm",
            source_id=f"node/{identity}",
            dataset_version="fixture",
            license="test-only",
            name=f"Facility {identity}",
            latitude=35,
            longitude=135,
            opening_hours=raw,
            is_lodging=lodging,
        )

    app = FastAPI()
    app.include_router(
        create_places_router(
            PlaceCatalog(
                [
                    record(1, "Mo-Fr 09:00-17:00"),
                    record(2, "Mo-Fr 09:00-17:00; PH off"),
                    record(3, None),
                    record(4, "24/7", lodging=True),
                ]
            )
        )
    )
    client = TestClient(app)
    path = "/api/v1/places/opening-hours"

    def lookup(identity: int, day: date = MONDAY):
        params = {"catalog_id": f"osm:node/{identity}", "day": day.isoformat()}
        return client.get(path, params=params)

    response = lookup(1)
    assert response.status_code == 200
    data = response.json()
    assert data["place"]["catalog_id"] == "osm:node/1"
    assert data["day"] == MONDAY.isoformat()
    assert data["status"] == "weekly_windows"
    assert data["windows"] == [{"opens": 540, "closes": 1020}]
    assert "未確認" in data["source_label"]
    assert "fixture" in data["source_label"]
    assert lookup(1, SUNDAY).json()["status"] == "no_weekly_window"
    for identity, reason in [(2, "unsupported_syntax"), (3, "missing"), (4, "unsupported_source")]:
        unknown = lookup(identity).json()
        assert unknown["status"] == "unknown"
        assert unknown["reason"] == reason
        assert unknown["windows"] == []
        assert unknown["source_label"] is None
    assert lookup(5).status_code == 404
    invalid = client.get(path, params={"catalog_id": "osm:node/1", "day": "not-a-date"})
    assert invalid.status_code == 422
