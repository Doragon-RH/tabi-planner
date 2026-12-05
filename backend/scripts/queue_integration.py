"""Exercise the Python queue adapter against disposable local PostgreSQL only."""

import os
import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, time
from threading import Barrier
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql

from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.main import create_app
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict
from app.services.optimization.local_worker import process_one
from app.services.optimization.postgres_jobs import PostgresJobStore
from app.services.optimization.queue_contracts import ActivityEvidence, JobRequest
from app.services.optimization.runtime_queue import configured_optimization_jobs


@contextmanager
def disposable_queue(url: str) -> Iterator[PostgresJobStore]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.path != "/postgres"
        or parsed.query
        or parsed.fragment
        or parsed.username != "postgres"
        or not parsed.password
        or not parsed.port
    ):
        raise RuntimeError("Queue integration requires a disposable loopback database")
    settings = {
        "host": parsed.hostname,
        "port": parsed.port,
        "dbname": "postgres",
        "sslmode": "disable",
        "connect_timeout": 5,
        "options": (
            "-c statement_timeout=5000 -c lock_timeout=2000 "
            "-c idle_in_transaction_session_timeout=5000"
        ),
    }
    login = "tabi_queue_ci_" + uuid4().hex
    password = secrets.token_urlsafe(32)
    try:
        with psycopg.connect(
            **settings, user="postgres", password=unquote(parsed.password), autocommit=True
        ) as admin:
            admin.execute(
                sql.SQL(
                    "create role {} login noinherit nosuperuser nobypassrls password {}"
                ).format(sql.Identifier(login), sql.Literal(password))
            )
            try:
                admin.execute(
                    sql.SQL("grant tabi_queue_service to {} with set true").format(
                        sql.Identifier(login)
                    )
                )

                host = parsed.hostname
                authority = f"[{host}]" if ":" in host else host
                local_url = f"postgresql://{login}:{password}@{authority}:{parsed.port}/postgres"
                with patch.dict(
                    os.environ,
                    {
                        "APP_ENV": "local",
                        "LOCAL_OPTIMIZATION_POSTGRES_URL": local_url,
                        "LOCAL_OPTIMIZATION_DB": "",
                        "LOCAL_TEST_GRANTS_DB": "",
                        "OSRM_BASE_URL": "",
                    },
                ):
                    store = configured_optimization_jobs("local")
                    assert isinstance(store, PostgresJobStore)
                    yield store
            finally:
                admin.execute(sql.SQL("drop role {}").format(sql.Identifier(login)))
    except psycopg.Error:
        raise RuntimeError("Disposable queue database setup or cleanup failed") from None


def fixture() -> tuple[TripDraft, JobRequest]:
    day = date(2027, 4, 1)
    depot = Location(name="depot", latitude=35, longitude=135)
    lunch = VisitCandidate(
        id=uuid4(), location=Location(name="lunch", latitude=35.01, longitude=135)
    )
    dinner = VisitCandidate(
        id=uuid4(), location=Location(name="dinner", latitude=35.02, longitude=135)
    )
    draft = TripDraft(
        title="Queue fixture",
        date_start=day,
        date_end=day,
        transport="car",
        start_location=depot,
        end_location=depot,
        days=[TravelDay(date=day, activity_start=time(9), activity_end=time(18))],
        candidates=[lunch, dinner],
    )
    request = JobRequest(
        revision=1,
        windows=[
            ActivityEvidence(
                candidate_id=lunch.id,
                day=day,
                kind="lunch",
                opens=660,
                closes=780,
                score=0,
                source="fixture",
            ),
            ActivityEvidence(
                candidate_id=dinner.id,
                day=day,
                kind="dinner",
                opens=900,
                closes=1080,
                score=0,
                source="fixture",
            ),
        ],
    )
    return draft, request


def expect(response, status: int, label: str):
    if response.status_code != status:
        raise RuntimeError(f"{label}: unexpected HTTP status {response.status_code}")
    return response


def exercise_queue(db_url: str, h1: dict[str, str], h2: dict[str, str], owner: str) -> None:
    with disposable_queue(db_url) as store:
        app = create_app()
        draft, request = fixture()
        with TestClient(app) as api:
            trip = expect(
                api.post("/api/v1/trips", headers=h1, json=draft.model_dump(mode="json")),
                201,
                "create queue trip",
            ).json()
            path = "/api/v1/trips/" + trip["id"]
            jobs = path + "/optimization-jobs"
            body = request.model_dump(mode="json")
            expect(api.post(jobs, json=body), 401, "anonymous submit")
            expect(api.post(jobs, headers=h2, json=body), 404, "other owner submit")
            expect(
                api.post(jobs, headers=h1, json={**body, "requested_plans": 2}),
                403,
                "free plan limit",
            )
            # Two independent API apps share the same PostgreSQL queue, not an in-memory lock.
            barrier = Barrier(2)

            def submit(client: TestClient):
                barrier.wait(timeout=10)
                return expect(client.post(jobs, headers=h1, json=body), 202, "concurrent submit")

            with TestClient(create_app()) as other_api, ThreadPoolExecutor(max_workers=2) as pool:
                submissions = [pool.submit(submit, client) for client in (api, other_api)]
                first, duplicate = [
                    submission.result(timeout=20).json() for submission in submissions
                ]
            assert first["state"] == duplicate["state"] == "queued"
            assert first["id"] == duplicate["id"]

            # Verify duplicate submissions consume a single shared quota event.
            with psycopg.connect(db_url, connect_timeout=5) as conn:
                count = conn.execute(
                    "select count(*) from tabi_queue.usage_events where job_id = %s",
                    (UUID(first["id"]),),
                ).fetchone()
                assert count == (1,)
            repeated = expect(api.post(jobs, headers=h1, json=body), 202, "idempotent submit")
            assert repeated.json()["id"] == first["id"]
            job_path = jobs + "/" + first["id"]
            expect(api.get(job_path, headers=h2), 404, "other owner get")
            expect(api.delete(job_path, headers=h2), 404, "other owner cancel")
            claim = store.claim_next()
            assert claim is not None and str(claim.id) == first["id"]
            assert store.claim_next() is None
            running = expect(api.get(job_path, headers=h1), 200, "running").json()
            assert running["state"] == "running"
            store.finish(claim, SolveResult(status="no_solution_found"))
            completed = expect(api.get(jobs, headers=h1), 200, "completed").json()
            assert completed["state"] == "completed"
            assert completed["result"]["status"] == "no_solution_found"

            changed = {"revision": 1, "draft": {**draft.model_dump(mode="json"), "title": "New"}}
            expect(api.patch(path, headers=h1, json=changed), 200, "advance revision")
            expect(api.get(job_path, headers=h1), 409, "stale result")
            expect(api.post(jobs, headers=h1, json=body), 409, "stale submit")
            second = expect(
                api.post(jobs, headers=h1, json={**body, "revision": 2}), 202, "new submit"
            ).json()
            claim2 = store.claim_next()
            assert claim2 is not None and str(claim2.id) == second["id"]
            second_path = jobs + "/" + second["id"]
            cancelled = expect(api.delete(second_path, headers=h1), 200, "cancel running")
            assert cancelled.json()["state"] == "cancelled"
            try:
                store.finish(claim2, SolveResult(status="no_solution_found"))
            except JobConflict:
                pass
            else:
                raise AssertionError("Cancelled lease published a result")
            cancelled = expect(api.get(second_path, headers=h1), 200, "cancelled state")
            assert cancelled.json()["state"] == "cancelled"
            changed["revision"] = 2
            expect(api.patch(path, headers=h1, json=changed), 200, "third revision")
            third = expect(
                api.post(jobs, headers=h1, json={**body, "revision": 3}), 202, "worker submit"
            ).json()
            # The real worker child must publish a controlled failure when routing is absent.
            # No solver license or external routing service is required for this check.
            assert process_one(store)
            failed = expect(api.get(jobs, headers=h1), 200, "worker failure").json()
            assert failed["id"] == third["id"] and failed["state"] == "failed"
            assert failed["result"]["status"] == "failed"
            expect(api.delete(path + "?revision=3", headers=h1), 204, "cascade delete")
            store.purge_trip(UUID(owner), UUID(trip["id"]))
            assert store.claim_next() is None
        print("Real Python/PostgreSQL queue, Auth API, worker boundary and deletion passed")
