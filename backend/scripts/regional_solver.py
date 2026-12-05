"""Bounded end-to-end development test with real regional OSM data and OSRM."""

import json
from datetime import date, time
from itertools import product
from math import isfinite
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.main import create_app
from app.services.optimization.local_worker import process_one
from app.services.optimization.queue_contracts import (
    ActivityEvidence,
    JobRequest,
    JobView,
    validate_job_result,
)
from app.services.optimization.time_cell import Kind
from app.services.places.catalog import CatalogPlace, distance_km
from app.services.places.opening_hours import weekly_windows
from app.services.routing.contracts import Coordinate
from app.services.routing.osrm import OsrmProvider, coordinate_string, get_json
from scripts.regional_osm import LOCAL_OSRM, REGION
from scripts.regional_postgis import read_snapshot

DAY = date(2027, 4, 1)
DEPOT = Coordinate(35.710, 139.773)
# These are evaluation visit-time preferences, not independently verified opening hours.
ROLES: tuple[tuple[Kind, int, int], ...] = (
    ("lunch", 660, 720),
    ("sightseeing", 780, 840),
    ("dinner", 1020, 1080),
)
MAX_PER_ROLE = 8


def eligible(place: CatalogPlace, kind: Kind, opens: int, closes: int) -> bool:
    if place.is_lodging or place.source != "osm":
        return False
    if kind == "sightseeing":
        if place.category not in {"sightseeing", "museum", "park"}:
            return False
    elif place.category != "restaurant":
        return False
    windows = weekly_windows(place.opening_hours, DAY)
    return windows is not None and any(a <= opens and closes <= b for a, b in windows)


def near_road(point: Coordinate) -> bool:
    url = LOCAL_OSRM + "/nearest/v1/driving/" + coordinate_string([point]) + "?number=1"
    result = get_json(url, 5)
    if result.get("code") != "Ok":
        raise ValueError("Regional road snap query unavailable")
    distance = result["waypoints"][0]["distance"]
    return type(distance) in {int, float} and isfinite(distance) and 0 <= distance <= 100


def choose_sites(records: tuple[CatalogPlace, ...]) -> tuple[CatalogPlace, ...]:
    ranked = sorted(
        records,
        key=lambda p: (
            distance_km((DEPOT.latitude, DEPOT.longitude), (p.latitude, p.longitude)),
            p.catalog_id,
        ),
    )
    if not near_road(DEPOT):
        raise ValueError("Regional evaluation depot is too far from a road")
    points = [DEPOT]
    sites: list[CatalogPlace] = []
    groups: list[list[int]] = []
    # Bound each role scan; do not retry a global search or fabricate opening evidence.
    for kind, opens, closes in ROLES:
        group: list[int] = []
        for place in [p for p in ranked if eligible(p, kind, opens, closes)][:40]:
            point = Coordinate(place.latitude, place.longitude)
            if point == DEPOT:
                continue
            if place in sites:
                group.append(sites.index(place) + 1)
            elif point not in points and near_road(point):
                sites.append(place)
                points.append(point)
                group.append(len(sites))
            if len(group) >= MAX_PER_ROLE:
                break
        if not group:
            raise ValueError("No reviewed regional site with a matching recorded weekly window")
        groups.append(group)
    matrix = OsrmProvider(LOCAL_OSRM, timeout=5).matrix(points)
    for indices in product(*groups):
        if len(set(indices)) != 3:
            continue
        route = (0, *indices, 0)
        costs = [matrix[a][b] for a, b in zip(route, route[1:], strict=False)]
        if all(
            cost is not None
            and 0 < cost.duration_seconds <= 1800
            and cost.distance_meters is not None
            and cost.distance_meters > 0
            for cost in costs
        ):
            return tuple(sites[index - 1] for index in indices)
    raise ValueError("No bounded distinct-site route with usable regional road costs")


def select_from_api(
    api: TestClient, places: tuple[CatalogPlace, ...]
) -> tuple[TripDraft, JobRequest]:
    from scripts.queue_integration import expect

    candidates = []
    evidence = []
    for record, (kind, opens, closes) in zip(places, ROLES, strict=True):
        response = expect(
            api.get(
                "/api/v1/places/search",
                params={
                    "q": record.name,
                    "region": REGION,
                    "category": record.category,
                    "limit": 50,
                },
            ),
            200,
            "regional facility search",
        ).json()["places"]
        found = next(p for p in response if p["catalog_id"] == record.catalog_id)
        assert found["name"] == record.name
        assert (found["latitude"], found["longitude"]) == (record.latitude, record.longitude)
        assert found["license"] == record.license
        assert found["dataset_version"] == record.dataset_version
        hours = expect(
            api.get(
                "/api/v1/places/opening-hours",
                params={"catalog_id": record.catalog_id, "day": DAY.isoformat()},
            ),
            200,
            "regional recorded opening window",
        ).json()
        assert hours["status"] == "weekly_windows" and hours["place"] == found
        assert any(w["opens"] <= opens and closes <= w["closes"] for w in hours["windows"])
        assert hours["source_label"].startswith("OSM opening_hours")
        candidate = VisitCandidate(
            id=uuid4(),
            location=Location(
                name=found["name"],
                latitude=found["latitude"],
                longitude=found["longitude"],
                catalog_id=found["catalog_id"],
            ),
            category=record.category,
            priority="must",
            dwell_minutes=30,
            added_via="search",
        )
        candidates.append(candidate)
        evidence.append(
            ActivityEvidence(
                candidate_id=candidate.id,
                day=DAY,
                kind=kind,
                opens=opens,
                closes=closes,
                score=8 if kind == "sightseeing" else 0,
                source=hours["source_label"],
            )
        )
    depot = Location(
        name="Regional evaluation depot", latitude=DEPOT.latitude, longitude=DEPOT.longitude
    )
    draft = TripDraft(
        title="Regional development evaluation",
        region=REGION,
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=DAY, activity_start=time(10), activity_end=time(19))],
        candidates=candidates,
    )
    return draft, JobRequest(revision=1, windows=evidence)


def exercise_regional_solver(
    db_url: str, headers: dict[str, str], owner: str, directory: Path
) -> None:
    from scripts.catalog_login_integration import disposable_catalog
    from scripts.queue_integration import disposable_queue, expect

    raw, snapshot = read_snapshot(directory)
    places = choose_sites(snapshot.records)
    with (
        disposable_queue(db_url) as store,
        disposable_catalog(db_url, raw, len(snapshot.records), synthetic=False),
        patch.dict("os.environ", {"OSRM_BASE_URL": LOCAL_OSRM}),
        TestClient(create_app()) as api,
    ):
        draft, request = select_from_api(api, places)
        created = expect(
            api.post("/api/v1/trips", headers=headers, json=draft.model_dump(mode="json")),
            201,
            "save regional trip",
        ).json()
        path = "/api/v1/trips/" + created["id"]
        jobs = path + "/optimization-jobs"
        first = JobView.model_validate(
            expect(
                api.post(jobs, headers=headers, json=request.model_dump(mode="json")),
                202,
                "submit regional calculation",
            ).json()
        )
        try:
            assert first.state == "queued"
            assert process_one(store)
            # A fresh application must recover the same saved job and its evidence.
            with TestClient(create_app()) as reopened:
                finished = JobView.model_validate(
                    expect(reopened.get(jobs, headers=headers), 200, "recover regional job").json()
                )
                assert finished.id == first.id and finished.state == "completed"
                assert finished.result is not None and finished.result.status == "feasible"
                validate_job_result(draft, request, finished.result)
                plan = finished.result.plans[0]
                assert [v.candidate_id for v in plan.visits] == [c.id for c in draft.candidates]
                assert not plan.excluded
                assert plan.travel_legs is not None and len(plan.travel_legs) == 4
                assert all(
                    leg.duration_seconds > 0
                    and leg.distance_meters is not None
                    and leg.distance_meters > 0
                    and leg.geometry is not None
                    for leg in plan.travel_legs
                )
                print(
                    json.dumps(
                        {
                            "regional_catalog_records": len(snapshot.records),
                            "catalog_sha256": snapshot.digest,
                            "recorded_opening_windows": len(request.windows),
                            "visits": len(plan.visits),
                            "route_legs": len(plan.travel_legs),
                            "status": finished.result.status,
                            "real_local_services": True,
                            "independent_opening_hours_verified": False,
                            "commercial_use_approved": False,
                        }
                    )
                )
        finally:
            expect(api.delete(path + "?revision=1", headers=headers), 204, "delete regional trip")
            store.purge_trip(UUID(owner), UUID(created["id"]))
