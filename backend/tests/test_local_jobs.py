import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.trips import create_trips_router
from app.domain.planning import Location, Transport, TravelDay, TripDraft, VisitCandidate
from app.services.auth.supabase import InvalidCredentials, SupabaseAuth
from app.services.billing.entitlements import PaidGrant
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, JobNotFound, QueueUnavailable
from app.services.optimization.local_jobs import (
    JOB_RETENTION_SECONDS,
    LEASE_SECONDS,
    RATE_WINDOW_SECONDS,
    ActivityEvidence,
    JobRequest,
    LocalJobStore,
)
from app.services.optimization.local_worker import process_one
from app.services.persistence.trips import StorageUnavailable, TripStore

DAY = date(2027, 4, 1)


def fixture() -> tuple[TripDraft, JobRequest]:
    depot = Location(name="depot", latitude=35, longitude=135)
    a = VisitCandidate(id=uuid4(), location=Location(name="lunch", latitude=35.01, longitude=135))
    b = VisitCandidate(id=uuid4(), location=Location(name="dinner", latitude=35.02, longitude=135))
    draft = TripDraft(
        date_start=DAY,
        date_end=DAY,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=DAY, activity_start=time(9), activity_end=time(18))],
        candidates=[a, b],
    )
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=a.id,
                day=DAY,
                kind="lunch",
                opens=660,
                closes=780,
                score=0,
                source="fixture",
            ),
            ActivityEvidence(
                candidate_id=b.id,
                day=DAY,
                kind="dinner",
                opens=900,
                closes=1080,
                score=0,
                source="fixture",
            ),
        ],
    )
    return draft, request


@pytest.mark.parametrize("meal_suggestions", [False, True])
def test_queue_persists_and_prevents_duplicate_execution(
    tmp_path: Path, meal_suggestions: bool
) -> None:
    path = tmp_path / "jobs.sqlite"
    first = LocalJobStore(path)
    second = LocalJobStore(path)
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    draft.meal_suggestions = meal_suggestions
    queued = first.submit(owner, trip, draft, request)
    assert second.submit(owner, trip, draft, request) == queued
    claim = second.claim_next()
    assert claim is not None
    assert first.claim_next() is None
    assert first.get(owner, trip, queued.id).state == "running"
    second.finish(claim, SolveResult(status="no_solution_found"))
    finished = LocalJobStore(path).get(owner, trip, queued.id)
    assert finished.state == "completed"
    assert finished.result == SolveResult(status="no_solution_found")
    assert first.submit(owner, trip, draft, request) == finished
    assert second.claim_next() is None


def test_ownership_revision_and_cancel(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    job = store.submit(owner, trip, draft, request)
    with pytest.raises(JobNotFound):
        store.get(uuid4(), trip, job.id)
    with pytest.raises(JobNotFound):
        store.cancel(owner, uuid4(), job.id)
    with pytest.raises(JobConflict):
        store.submit(owner, trip, draft.model_copy(update={"title": "changed"}), request)
    with pytest.raises(JobConflict):
        store.submit(owner, uuid4(), draft, request)
    claim = store.claim_next()
    assert claim is not None
    assert store.cancel(owner, trip, job.id).state == "cancelled"
    assert store.claim_next() is None
    store.finish(claim, SolveResult(status="infeasible"))
    assert store.get(owner, trip, job.id).result is None
    with pytest.raises(JobConflict):
        store.finish(claim, SolveResult(status="infeasible"))
    updated = request.model_copy(update={"revision": 2})
    assert store.submit(owner, trip, draft, updated).state == "queued"


def test_input_and_plan_limit(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    with pytest.raises(ValueError, match="one plan"):
        store.submit(owner, trip, draft, request.model_copy(update={"requested_plans": 2}))
    with pytest.raises(ValueError, match="candidate"):
        missing = request.model_copy(update={"windows": request.windows[:1]})
        store.submit(owner, trip, draft, missing)
    assert store.claim_next() is None


@pytest.mark.parametrize("grant_mode", ["none", "paid", "expired", "wrong_owner", "wrong_trip"])
def test_authenticated_job_api(tmp_path: Path, grant_mode: str) -> None:
    draft, request = fixture()
    owner, other, trip = uuid4(), uuid4(), uuid4()
    revision = 1
    token = {"Authorization": "Bearer owner"}
    stranger = {"Authorization": "Bearer other"}

    def verify(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        user = {"Bearer owner": owner, "Bearer other": other}.get(headers["Authorization"])
        if user is None:
            raise InvalidCredentials("invalid")
        return {"id": str(user), "role": "authenticated", "is_anonymous": False}

    def rows(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        filters = parse_qs(urlsplit(url).query)
        if headers["Authorization"] != "Bearer owner":
            return []
        if filters["id"] != [f"eq.{trip}"] or filters["owner_id"] != [f"eq.{owner}"]:
            return []
        return [
            {
                "id": str(trip),
                "owner_id": str(owner),
                "revision": revision,
                "draft": draft.model_dump(mode="json"),
            }
        ]

    auth = SupabaseAuth("https://fixture.example", "sb_publishable_test", getter=verify)
    trips = TripStore("https://fixture.example", "sb_publishable_test", request=rows)
    jobs = LocalJobStore(tmp_path / "jobs.sqlite")
    app = FastAPI()

    def grants(owner_id: UUID, trip_id: UUID) -> tuple[PaidGrant, ...]:
        if grant_mode == "none":
            return ()
        return (
            PaidGrant(
                other if grant_mode == "wrong_owner" else owner,
                uuid4() if grant_mode == "wrong_trip" else trip,
                datetime.now(UTC) + timedelta(days=-1 if grant_mode == "expired" else 1),
            ),
        )

    app.include_router(
        create_trips_router(
            lambda: (auth, trips), jobs=jobs, grant_source=None if grant_mode == "none" else grants
        )
    )
    with TestClient(app) as api:
        path = f"/api/v1/trips/{trip}/optimization-jobs"
        payload = request.model_dump(mode="json")
        assert api.get(path, headers=token).json() is None
        assert api.get(path, headers=stranger).status_code == 404
        assert api.post(path, json=payload).status_code == 401
        assert api.post(path, headers=stranger, json=payload).status_code == 404
        assert api.post(path, headers=token, json={**payload, "revision": 2}).status_code == 409
        access_path = f"/api/v1/trips/{trip}/optimization-entitlement"
        assert api.get(access_path, headers=stranger).status_code == 404
        assert api.get(access_path, headers=token).json()["max_plans"] == (
            3 if grant_mode == "paid" else 1
        )
        assert (
            api.post(path, headers=token, json={**payload, "authorized_max_plans": 3}).status_code
            == 422
        )
        if grant_mode == "paid":
            payload["requested_plans"] = 2
        else:
            assert (
                api.post(path, headers=token, json={**payload, "requested_plans": 2}).status_code
                == 403
            )
        created = api.post(path, headers=token, json=payload)
        assert created.status_code == 202
        job = created.json()
        assert job["state"] == "queued"
        assert job["requested_plans"] == payload["requested_plans"]
        assert api.get(path, headers=token).json() == job
        assert api.post(path, headers=token, json=payload).json() == job
        detail = path + "/" + job["id"]
        assert api.get(detail, headers=stranger).status_code == 404
        assert api.delete(detail, headers=stranger).status_code == 404
        claim = jobs.claim_next()
        assert claim is not None
        assert claim.request.requested_plans == payload["requested_plans"]
        jobs.finish(claim, SolveResult(status="infeasible"))
        assert api.get(detail, headers=token).json()["result"]["status"] == "infeasible"
        revision = 2
        assert api.get(detail, headers=token).status_code == 409
        assert api.get(path, headers=token).json() is None


@pytest.mark.parametrize("transport", ["car", "public_transport"])
def test_worker_process_failure_is_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: Transport
) -> None:
    monkeypatch.setenv("OSRM_BASE_URL", "")
    monkeypatch.setenv("OTP_BASE_URL", "")
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    draft, request = fixture()
    draft.transport = transport
    owner, trip = uuid4(), uuid4()
    job = store.submit(owner, trip, draft, request)
    assert process_one(store)
    result = store.get(owner, trip, job.id)
    assert result.state == "failed"
    assert result.result is not None and result.result.status == "failed"
    assert result.result.detail == "Selected routing engine unavailable"
    assert not process_one(store)


@pytest.mark.parametrize("running", [False, True])
def test_new_revision_replaces_only_older_job_of_same_trip(tmp_path: Path, running: bool) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    other_store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    old = store.submit(owner, trip, draft, request)
    claim = store.claim_next() if running else None
    updated = draft.model_copy(deep=True)
    updated.candidates[1].priority = "must"
    request2 = request.model_copy(update={"revision": 2})
    with pytest.raises(JobConflict, match="One active job"):
        store.submit(owner, uuid4(), updated, request2)
    with pytest.raises(ValueError, match="candidate"):
        missing = request2.model_copy(update={"windows": request.windows[:1]})
        store.submit(owner, trip, updated, missing)
    assert store.get(owner, trip, old.id).state == ("running" if running else "queued")
    with pytest.raises(ValueError, match="one plan"):
        store.submit(owner, trip, updated, request2.model_copy(update={"requested_plans": 2}))
    new = other_store.submit(owner, trip, updated, request2)
    assert new.id != old.id and new.revision == 2
    assert store.get(owner, trip, old.id).state == "cancelled"
    assert store.for_revision(owner, trip, 2) == new
    assert other_store.submit(owner, trip, updated, request2) == new
    assert store.submit(owner, trip, draft, request).state == "cancelled"
    if claim is not None:
        assert other_store.claim_next() is None
        store.finish(claim, SolveResult(status="infeasible"))
        assert store.get(owner, trip, old.id).result is None
    next_claim = other_store.claim_next()
    assert next_claim is not None and next_claim.id == new.id
    assert next_claim.draft.candidates[1].priority == "must"
    other_store.finish(next_claim, SolveResult(status="infeasible"))
    assert store.get(owner, trip, new.id).state == "completed"


def test_older_unsubmitted_revision_cannot_replace_newer_job(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    new = store.submit(owner, trip, draft, request.model_copy(update={"revision": 2}))
    with pytest.raises(JobConflict, match="newer revision"):
        store.submit(owner, trip, draft, request)
    assert store.get(owner, trip, new.id).state == "queued"


def test_expiration_reclaims_capacity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = 2_000_000.0
    monkeypatch.setattr("app.services.optimization.local_jobs.time", lambda: now)
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    draft, request = fixture()
    owner, trip = uuid4(), uuid4()
    first = store.submit(owner, trip, draft, request)
    claim = store.claim_next()
    assert claim is not None
    store.finish(claim, SolveResult(status="infeasible"))
    now += JOB_RETENTION_SECONDS - 1
    assert store.get(owner, trip, first.id).result is not None
    now += 1
    assert store.for_revision(owner, trip, 1) is None
    with pytest.raises(JobNotFound):
        store.get(owner, trip, first.id)
    replacement = store.submit(owner, trip, draft, request)
    assert replacement.id != first.id
    now += JOB_RETENTION_SECONDS
    assert store.claim_next() is None
    assert store.for_revision(owner, trip, 1) is None


def test_trip_purge_scrubs_payload_and_preserves_fence_and_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 2_000_000.0
    monkeypatch.setattr("app.services.optimization.local_jobs.time", lambda: now)
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    draft, request = fixture()
    owner, other, trip = uuid4(), uuid4(), uuid4()
    job = store.submit(owner, trip, draft, request)
    claim = store.claim_next()
    assert claim is not None
    unrelated = store.submit(other, trip, draft, request)
    store.purge_trip(owner, trip)
    assert store.for_revision(owner, trip, 1) is None
    with pytest.raises(JobNotFound):
        store.get(owner, trip, job.id)
    with pytest.raises(JobConflict, match="deleted"):
        store.submit(owner, trip, draft, request)
    assert store.get(other, trip, unrelated.id) == unrelated
    with closing(sqlite3.connect(store.path)) as db:
        row = db.execute(
            "SELECT draft,request,result,state,lease FROM jobs WHERE id=?", (str(job.id),)
        ).fetchone()
        assert row == ("", "", None, "cancelled", str(claim.lease))
    assert store.claim_next() is None
    store.finish(claim, SolveResult(status="infeasible"))
    next_claim = store.claim_next()
    assert next_claim is not None and next_claim.id == unrelated.id
    store.finish(next_claim, SolveResult(status="infeasible"))
    for _ in range(9):
        next_trip = uuid4()
        store.submit(owner, next_trip, draft, request)
        store.purge_trip(owner, next_trip)
    with pytest.raises(JobConflict, match="queue limit"):
        store.submit(owner, uuid4(), draft, request)
    now += RATE_WINDOW_SECONDS + 1
    assert store.submit(owner, uuid4(), draft, request).state == "queued"
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE request=''").fetchone()[0] == 0


def test_purge_fences_race_even_without_existing_job(tmp_path: Path) -> None:
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    store.purge_trip(owner, trip)
    with pytest.raises(JobConflict, match="deleted"):
        LocalJobStore(store.path).submit(owner, trip, draft, request)


@pytest.mark.parametrize("mode", ["success", "conflict", "unavailable", "cleanup_failure"])
def test_authenticated_trip_delete_coordinates_job_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    owner, other, trip = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    jobs = LocalJobStore(tmp_path / "jobs.sqlite")
    job = jobs.submit(owner, trip, draft, request)
    deleted = False

    def verify(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        identity = owner if headers["Authorization"] == "Bearer owner" else other
        return {"id": str(identity), "role": "authenticated", "is_anonymous": False}

    def rows(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        nonlocal deleted
        filters = parse_qs(urlsplit(url).query)
        if (
            deleted
            or headers["Authorization"] != "Bearer owner"
            or filters["id"] != [f"eq.{trip}"]
            or filters["owner_id"] != [f"eq.{owner}"]
        ):
            return []
        if method == "DELETE":
            if mode == "unavailable":
                raise StorageUnavailable("fixture")
            if mode == "conflict" or filters["revision"] != ["eq.1"]:
                return []
            deleted = True
        return [
            {
                "id": str(trip),
                "owner_id": str(owner),
                "revision": 1,
                "draft": draft.model_dump(mode="json"),
            }
        ]

    if mode == "cleanup_failure":

        def unavailable(*_: object) -> None:
            raise sqlite3.OperationalError("fixture")

        monkeypatch.setattr(jobs, "purge_trip", unavailable)
    auth = SupabaseAuth("https://fixture.example", "sb_publishable_test", getter=verify)
    trips = TripStore("https://fixture.example", "sb_publishable_test", request=rows)
    app = FastAPI()
    app.include_router(create_trips_router(lambda: (auth, trips), jobs=jobs))
    path = f"/api/v1/trips/{trip}"
    token = {"Authorization": "Bearer owner"}
    with TestClient(app) as client:
        assert client.delete(path, params={"revision": 1}).status_code == 401
        stranger = {"Authorization": "Bearer other"}
        assert client.delete(path, headers=stranger, params={"revision": 1}).status_code == 409
        assert jobs.get(owner, trip, job.id) == job
        response = client.delete(path, headers=token, params={"revision": 1})
        expected = {"success": 204, "conflict": 409, "unavailable": 503, "cleanup_failure": 503}
        assert response.status_code == expected[mode]
        if mode == "success":
            assert deleted
            assert jobs.for_revision(owner, trip, 1) is None
            assert client.get(path + "/optimization-jobs", headers=token).status_code == 404
        else:
            assert jobs.get(owner, trip, job.id) == job
            assert deleted == (mode == "cleanup_failure")
            if mode == "cleanup_failure":
                assert response.json()["detail"] == "Trip deleted; local job cleanup failed"
                assert client.get(path, headers=token).status_code == 404


@pytest.mark.parametrize("cancelled", [False, True])
def test_finish_at_exact_lease_expiry_cannot_publish_even_without_prior_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    now = 2_000_000.0
    monkeypatch.setattr("app.services.optimization.local_jobs.time", lambda: now)
    store = LocalJobStore(tmp_path / "jobs.sqlite")
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    first = store.submit(owner, trip, draft, request)
    claim = store.claim_next()
    assert claim is not None
    if cancelled:
        store.cancel(owner, trip, first.id)
    now += LEASE_SECONDS
    with pytest.raises(JobConflict, match="lease"):
        store.finish(claim, SolveResult(status="infeasible"))
    # Check persisted state without invoking another maintenance call.
    with closing(sqlite3.connect(store.path)) as db:
        row = db.execute(
            "SELECT state,lease,result FROM jobs WHERE id=?", (str(first.id),)
        ).fetchone()
    assert row is not None and row[1] is None
    if cancelled:
        assert row == ("cancelled", None, None)
    else:
        assert row[0] == "failed"
        assert SolveResult.model_validate_json(row[2]).detail == "Worker lease expired"
    next_job = store.submit(owner, trip, draft, request.model_copy(update={"revision": 2}))
    next_claim = store.claim_next()
    assert next_claim is not None and next_claim.id == next_job.id
    with pytest.raises(JobConflict, match="lease"):
        store.finish(claim, SolveResult(status="infeasible"))
    store.finish(next_claim, SolveResult(status="infeasible"))


def test_queue_failure_is_not_reported_as_missing_or_invalid_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    jobs = LocalJobStore(tmp_path / "jobs.sqlite")
    job = jobs.submit(owner, trip, draft, request)

    def verify(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        return {"id": str(owner), "role": "authenticated", "is_anonymous": False}

    def rows(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": str(trip),
                "owner_id": str(owner),
                "revision": 1,
                "draft": draft.model_dump(mode="json"),
            }
        ]

    def unavailable(*args: object, **kwargs: object) -> None:
        raise QueueUnavailable("internal fixture detail")

    for method in ("submit", "for_revision", "get", "cancel"):
        monkeypatch.setattr(jobs, method, unavailable)
    auth = SupabaseAuth("https://fixture.example", "sb_publishable_test", getter=verify)
    trips = TripStore("https://fixture.example", "sb_publishable_test", request=rows)
    app = FastAPI()
    app.include_router(create_trips_router(lambda: (auth, trips), jobs=jobs))
    base = f"/api/v1/trips/{trip}/optimization-jobs"
    headers = {"Authorization": "Bearer owner"}
    with TestClient(app) as client:
        responses = [
            client.post(base, headers=headers, json=request.model_dump(mode="json")),
            client.get(base, headers=headers),
            client.get(f"{base}/{job.id}", headers=headers),
            client.delete(f"{base}/{job.id}", headers=headers),
        ]
    for response in responses:
        assert response.status_code == 503
        assert response.json()["detail"] == "Optimization queue unavailable"


def test_concurrent_retry_at_quota_boundary_consumes_only_one_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite"
    first, second = LocalJobStore(path), LocalJobStore(path)
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    for _ in range(9):
        first.submit(owner, uuid4(), draft, request)
        claim = first.claim_next()
        assert claim is not None
        first.finish(claim, SolveResult(status="no_solution_found"))

    gate = Barrier(2, timeout=5)

    def submit(store: LocalJobStore) -> UUID:
        gate.wait()
        return store.submit(owner, trip, draft, request).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(submit, first)
        two = pool.submit(submit, second)
        identity = one.result(timeout=10)
        assert two.result(timeout=10) == identity

    claim = first.claim_next()
    assert claim is not None and claim.id == identity
    assert second.claim_next() is None
    first.finish(claim, SolveResult(status="no_solution_found"))
    assert second.submit(owner, trip, draft, request).id == identity
    with pytest.raises(JobConflict, match="queue limit"):
        second.submit(owner, uuid4(), draft, request)
    assert second.submit(uuid4(), uuid4(), draft, request).state == "queued"
