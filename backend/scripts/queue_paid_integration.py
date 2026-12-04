"""Verify actual paid comparison authorization through the local durable queue."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.domain.planning import Location, TripDraft, VisitCandidate
from app.main import create_app
from app.services.billing.local_test_grants import LocalTestGrantStore
from app.services.optimization.local_worker import process_one
from app.services.optimization.queue_contracts import JobRequest, JobView, validate_job_result
from scripts.queue_integration import disposable_queue, expect
from scripts.queue_solver_integration import OSRM_FIXTURE, fixture


def comparison_fixture() -> tuple[TripDraft, JobRequest]:
    draft, request = fixture()
    lunch, sight, dinner = draft.candidates
    lunch = lunch.model_copy(update={"priority": "want"})
    alternative = VisitCandidate(
        id=uuid4(),
        location=Location(name="synthetic alternative lunch", latitude=35, longitude=135.01),
        category="restaurant",
        priority="want",
        dwell_minutes=30,
    )
    draft = draft.model_copy(update={"candidates": [lunch, sight, dinner, alternative]})
    window = request.windows[0].model_copy(update={"candidate_id": alternative.id})
    request = request.model_copy(
        update={"requested_plans": 3, "windows": [*request.windows, window]}
    )
    return draft, request


def exercise_paid_comparison(
    db_url: str,
    headers: dict[str, str],
    other_headers: dict[str, str],
    owner: str,
    other_owner: str,
) -> None:
    draft, request = comparison_fixture()
    payload = request.model_dump(mode="json")
    trip_payload = draft.model_dump(mode="json")
    with TemporaryDirectory(prefix="tabi-grants-") as directory, disposable_queue(db_url) as store:
        grant_path = Path(directory) / "test-grants.sqlite"
        grants = LocalTestGrantStore(grant_path)
        with (
            patch.dict(
                "os.environ",
                {
                    "OSRM_BASE_URL": OSRM_FIXTURE,
                    "LOCAL_TEST_GRANTS_DB": str(grant_path),
                },
            ),
            TestClient(create_app()) as api,
        ):
            trip = expect(
                api.post("/api/v1/trips", headers=headers, json=trip_payload),
                201,
                "create paid comparison fixture",
            ).json()
            second_trip = expect(
                api.post("/api/v1/trips", headers=headers, json=trip_payload),
                201,
                "create separate free fixture",
            ).json()
            trip_id = UUID(trip["id"])
            other_trip = UUID(second_trip["id"])
            identity = UUID(owner)
            path = f"/api/v1/trips/{trip_id}"
            access = path + "/optimization-entitlement"
            jobs = path + "/optimization-jobs"
            expect(api.get(access), 401, "anonymous entitlement")
            assert expect(api.get(access, headers=headers), 200, "free entitlement").json() == {
                "tier": "free",
                "max_plans": 1,
            }
            expect(api.post(jobs, headers=headers, json=payload), 403, "free cannot compare")
            grants.grant(UUID(other_owner), trip_id, minutes=10)
            grants.grant(identity, uuid4(), minutes=10)
            expect(api.post(jobs, headers=headers, json=payload), 403, "unrelated grants rejected")
            grants.grant(identity, trip_id, minutes=10)
            assert expect(api.get(access, headers=headers), 200, "paid entitlement").json() == {
                "tier": "paid",
                "max_plans": 3,
            }
            expect(api.get(access, headers=other_headers), 404, "other owner entitlement")
            expect(api.post(jobs, headers=other_headers, json=payload), 404, "other owner submit")
            expect(
                api.post(
                    f"/api/v1/trips/{other_trip}/optimization-jobs", headers=headers, json=payload
                ),
                403,
                "grant is trip scoped",
            )
            submitted = JobView.model_validate(
                expect(api.post(jobs, headers=headers, json=payload), 202, "paid submit").json()
            )
            assert submitted.requested_plans == 3 and submitted.state == "queued"
            repeated = expect(api.post(jobs, headers=headers, json=payload), 202, "paid duplicate")
            assert repeated.json()["id"] == str(submitted.id)
            assert process_one(store)
            completed = JobView.model_validate(
                expect(api.get(jobs, headers=headers), 200, "paid result").json()
            )
            assert completed.state == "completed" and completed.id == submitted.id
            assert completed.result is not None and completed.result.status == "feasible"
            validate_job_result(draft, request, completed.result)
            # There are exactly two possible physical routes, not three padded variants.
            assert len(completed.result.plans) == 2
            assert completed.result.alternative_search == "exhausted"
            signatures = {
                tuple(visit.candidate_id for visit in plan.visits)
                for plan in completed.result.plans
            }
            lunch, sight, dinner, alternative = draft.candidates
            assert signatures == {
                (lunch.id, sight.id, dinner.id),
                (alternative.id, sight.id, dinner.id),
            }
            grants.revoke(identity, trip_id)
            assert expect(api.get(access, headers=headers), 200, "revoked entitlement").json() == {
                "tier": "free",
                "max_plans": 1,
            }
            expect(api.post(jobs, headers=headers, json=payload), 403, "revoked cannot compare")
            assert expect(
                api.get(jobs, headers=headers), 200, "existing result after revoke"
            ).json()["id"] == str(submitted.id)
            expect(api.delete(path + "?revision=1", headers=headers), 204, "delete paid fixture")
            expect(
                api.delete(f"/api/v1/trips/{other_trip}?revision=1", headers=headers),
                204,
                "delete free fixture",
            )
            assert store.claim_next() is None
    print("Real Auth, PostgreSQL, Gurobi paid comparison and revoked grant checks passed")
