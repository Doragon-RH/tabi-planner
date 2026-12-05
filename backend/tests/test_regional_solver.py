from app.services.places.catalog import CatalogPlace
from scripts.regional_solver import DAY, eligible


def place(category, hours):
    return CatalogPlace(
        source="osm",
        source_id="node/1",
        dataset_version="test-only",
        license="test-only",
        name="fixture",
        latitude=35.71,
        longitude=139.77,
        category=category,
        opening_hours=hours,
    )


def test_uses_only_supported_recorded_weekly_windows():
    assert DAY.weekday() == 3
    assert eligible(place("restaurant", "Th 11:00-12:00"), "lunch", 660, 720)
    assert not eligible(place("restaurant", None), "lunch", 660, 720)
    assert not eligible(place("restaurant", "Th 11:30-12:00"), "lunch", 660, 720)
    assert not eligible(place("museum", "24/7"), "dinner", 1020, 1080)
    assert eligible(place("park", "24/7"), "sightseeing", 780, 840)
