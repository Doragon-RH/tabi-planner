from app.services.places.catalog import CatalogPlace
from scripts.regional_ai_evaluation import cases_for
from scripts.regional_overture import REGION


def test_regional_cases_use_catalog_labels_and_exclude_registered_ids() -> None:
    records = [
        CatalogPlace(
            source="overture",
            source_id=str(i),
            dataset_version="fixture",
            license="test-only",
            name=name,
            latitude=35,
            longitude=135,
            category=category,
            region=REGION,
        )
        for i, (name, category) in enumerate(
            [
                ("青葉美術館", "museum"),
                ("桜川博物館", "museum"),
                ("若葉食事処", "restaurant"),
                ("白樺食堂", "restaurant"),
                ("空山庭園", "park"),
                ("朝雲公園", "park"),
            ]
        )
    ]
    cases = {case.name: case for case in cases_for(records)}
    assert len(cases) == 7
    assert cases["exact_museum"].relevant == frozenset({"overture:0"})
    assert cases["exclude_registered"].excluded == frozenset({"overture:2"})
    assert cases["exclude_registered"].relevant == frozenset({"overture:3"})
    assert cases["negative_category"].relevant == frozenset({"overture:4", "overture:5"})
    assert not cases["empty_region"].relevant
