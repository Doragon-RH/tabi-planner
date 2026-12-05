"""Real Gurobi/OSRM/queue test on a tiny explicitly synthetic local road graph."""

import json
import os
from contextlib import nullcontext
from datetime import date, time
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
from scripts.catalog_login_integration import disposable_catalog
from scripts.queue_integration import disposable_queue, expect

DAY = date(2027, 4, 1)
# These points are nodes in infrastructure/osrm/fixtures/synthetic-roads.osm.
# They do not describe a real itinerary, restaurant, or opening time.
OSRM_FIXTURE = "http://127.0.0.1:15000"


def fixture() -> tuple[TripDraft, JobRequest]:
    depot = Location(name="synthetic depot", latitude=35, longitude=135)
    candidates = [
        VisitCandidate(
            id=uuid4(),
            location=Location(name="synthetic lunch", latitude=35, longitude=135.005),
            category="restaurant",
            priority="must",
            dwell_minutes=30,
        ),
        VisitCandidate(
            id=uuid4(),
            location=Location(name="synthetic sight", latitude=35.005, longitude=135.005),
            priority="must",
            dwell_minutes=30,
        ),
        VisitCandidate(
            id=uuid4(),
            location=Location(name="synthetic dinner", latitude=35.005, longitude=135),
            category="restaurant",
            priority="must",
            dwell_minutes=30,
        ),
    ]
    draft = TripDraft(
        title="Synthetic graph evaluation",
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(12, 15))],
        candidates=candidates,
    )
    lunch, sight, dinner = candidates
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=lunch.id,
                day=DAY,
                kind="lunch",
                opens=540,
                closes=600,
                score=0,
                source="synthetic fixture",
            ),
            ActivityEvidence(
                candidate_id=sight.id,
                day=DAY,
                kind="sightseeing",
                opens=600,
                closes=660,
                score=8,
                source="synthetic fixture",
            ),
            ActivityEvidence(
                candidate_id=dinner.id,
                day=DAY,
                kind="dinner",
                opens=660,
                closes=720,
                score=0,
                source="synthetic fixture",
            ),
        ],
    )
    return draft, request


def catalog_records(draft: TripDraft, request: JobRequest) -> bytes:
    """A separate, explicitly synthetic catalog on exactly the fixture road graph."""
    version = "synthetic-solver-" + uuid4().hex

    def clock(minutes: int) -> str:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    return json.dumps(
        [
            {
                "source": "osm",
                "source_id": f"fixture/{index}",
                "dataset_version": version,
                "license": "test-only",
                "name": candidate.location.name,
                "latitude": candidate.location.latitude,
                "longitude": candidate.location.longitude,
                "category": candidate.category,
                "region": "Synthetic solver region",
                "opening_hours": f"{clock(window.opens)}-{clock(window.closes)}",
            }
            for index, (candidate, window) in enumerate(
                zip(draft.candidates, request.windows, strict=True), start=1
            )
        ]
    ).encode()


def select_catalog_input(
    api: TestClient, draft: TripDraft, request: JobRequest
) -> tuple[TripDraft, JobRequest]:
    selected = []
    windows = []
    for candidate, evidence in zip(draft.candidates, request.windows, strict=True):
        response = expect(
            api.get(
                "/api/v1/places/search",
                params={"q": candidate.location.name, "region": "Synthetic solver region"},
            ),
            200,
            "find synthetic facility",
        ).json()["places"]
        assert len(response) == 1
        place = response[0]
        assert place["license"] == "test-only"
        assert place["category"] == candidate.category
        lookup = expect(
            api.get(
                "/api/v1/places/opening-hours",
                params={"catalog_id": place["catalog_id"], "day": DAY.isoformat()},
            ),
            200,
            "retrieve recorded opening window",
        ).json()
        assert lookup["status"] == "weekly_windows"
        assert lookup["place"] == place
        assert lookup["windows"] == [{"opens": evidence.opens, "closes": evidence.closes}]
        assert lookup["source_label"].startswith("OSM opening_hours")
        # Simulate the user's explicit selection, not an automatic opening-hours guarantee.
        selected.append(
            VisitCandidate(
                id=candidate.id,
                location=Location(
                    name=place["name"],
                    latitude=place["latitude"],
                    longitude=place["longitude"],
                    catalog_id=place["catalog_id"],
                ),
                category=place["category"],
                priority=candidate.priority,
                dwell_minutes=candidate.dwell_minutes,
                added_via="search",
            )
        )
        windows.append(evidence.model_copy(update={"source": lookup["source_label"]}))
    return (
        draft.model_copy(update={"candidates": selected}),
        request.model_copy(update={"windows": windows}),
    )


def exercise_solver(db_url: str, headers: dict[str, str], owner: str) -> None:
    draft, request = fixture()
    catalog_scope = (
        disposable_catalog(db_url, catalog_records(draft, request), len(draft.candidates))
        if os.environ.get("GITHUB_ACTIONS") == "true"
        else nullcontext()
    )
    with (
        disposable_queue(db_url) as store,
        catalog_scope,
        patch.dict("os.environ", {"OSRM_BASE_URL": OSRM_FIXTURE}),
        TestClient(create_app()) as api,
    ):
        if os.environ.get("GITHUB_ACTIONS") == "true":
            draft, request = select_catalog_input(api, draft, request)
        created = expect(
            api.post("/api/v1/trips", headers=headers, json=draft.model_dump(mode="json")),
            201,
            "create synthetic solver trip",
        ).json()
        assert created["draft"] == draft.model_dump(mode="json")
        path = "/api/v1/trips/" + created["id"]
        jobs = path + "/optimization-jobs"
        first = JobView.model_validate(
            expect(
                api.post(jobs, headers=headers, json=request.model_dump(mode="json")),
                202,
                "submit synthetic solver job",
            ).json()
        )
        assert first.state == "queued"
        assert process_one(store)
        finished = JobView.model_validate(
            expect(api.get(jobs, headers=headers), 200, "read solved itinerary").json()
        )
        assert finished.id == first.id and finished.state == "completed"
        assert finished.result is not None and finished.result.status == "feasible"
        validate_job_result(draft, request, finished.result)
        assert len(finished.result.plans) == 1
        plan = finished.result.plans[0]
        assert [visit.candidate_id for visit in plan.visits] == [c.id for c in draft.candidates]
        assert not plan.excluded
        assert plan.travel_legs is not None and len(plan.travel_legs) == 4
        assert all(
            leg.duration_seconds > 0
            and leg.distance_meters is not None
            and leg.distance_meters > 0
            and leg.geometry is not None
            for leg in plan.travel_legs
        )
        for visit, evidence in zip(plan.visits, request.windows, strict=True):
            arrival = visit.arrival.hour * 60 + visit.arrival.minute
            departure = visit.departure.hour * 60 + visit.departure.minute
            assert evidence.opens <= arrival < departure <= evidence.closes

        # A mandatory facility outside the day's opening windows must not be silently dropped.
        changed = draft.model_copy(update={"title": "Synthetic mandatory site closed"})
        expect(
            api.patch(
                path,
                headers=headers,
                json={"revision": 1, "draft": changed.model_dump(mode="json")},
            ),
            200,
            "advance synthetic revision",
        )
        blocked = request.model_copy(
            update={
                "revision": 2,
                "windows": [
                    request.windows[0],
                    request.windows[1].model_copy(update={"opens": 0, "closes": 30}),
                    request.windows[2],
                ],
            }
        )
        expect(
            api.get(jobs + "/" + str(first.id), headers=headers), 409, "reject stale solver result"
        )
        second = JobView.model_validate(
            expect(
                api.post(jobs, headers=headers, json=blocked.model_dump(mode="json")),
                202,
                "submit impossible mandatory site",
            ).json()
        )
        assert process_one(store)
        impossible = JobView.model_validate(
            expect(api.get(jobs, headers=headers), 200, "read infeasible itinerary").json()
        )
        assert impossible.id == second.id and impossible.state == "completed"
        assert impossible.result is not None and impossible.result.status == "infeasible"
        assert not impossible.result.plans
        expect(api.delete(path + "?revision=2", headers=headers), 204, "delete solver trip")
        store.purge_trip(UUID(owner), UUID(created["id"]))
        assert store.claim_next() is None
    print("Real Gurobi, synthetic OSRM Route/Table, Auth and shared queue end-to-end passed")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print("PostGIS search and selected opening hours to saved trip and solver passed")
