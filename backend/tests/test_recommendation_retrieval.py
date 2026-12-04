from app.services.places.catalog import CatalogPlace, PlaceCatalog


def place(
    index: int, *, category: str = "sightseeing", region: str = "地域A", lodging: bool = False
) -> CatalogPlace:
    return CatalogPlace.model_validate(
        {
            "source": "osm",
            "source_id": f"node/{index:04d}",
            "dataset_version": "fixture",
            "license": "test-only",
            "name": f"施設{index}",
            "latitude": 35,
            "longitude": 135,
            "category": category,
            "region": region,
            "is_lodging": lodging,
        }
    )


def test_interest_shortlist_can_retrieve_matching_places_after_first_fifty() -> None:
    early = [place(i) for i in range(100)]
    museum = place(100, category="museum", region="地域B")
    hotel = place(101, category="museum", region="地域B", lodging=True)
    catalog = PlaceCatalog([*early, museum, hotel])
    assert museum not in catalog.search(limit=50)
    selected = catalog.recommendation_candidates("美術館に興味があります")
    assert len(selected) == 50
    assert selected[0] == museum
    assert hotel not in selected
    assert museum not in catalog.recommendation_candidates(
        "美術館", excluded_ids=frozenset({museum.catalog_id})
    )
    assert catalog.recommendation_candidates("美術館", region="地域A", category="museum") == []


def test_equal_relevance_shortlist_diversifies_regions_and_categories() -> None:
    first = [place(i) for i in range(60)]
    park = place(60, category="park", region="地域A")
    other = place(61, category="sightseeing", region="地域B")
    catalog = PlaceCatalog([*first, park, other])
    result = catalog.recommendation_candidates("のんびり", limit=3)
    assert {(p.region, p.category) for p in result} == {
        ("地域A", "sightseeing"),
        ("地域A", "park"),
        ("地域B", "sightseeing"),
    }
    assert result == PlaceCatalog(reversed([*first, park, other])).recommendation_candidates(
        "のんびり", limit=3
    )
