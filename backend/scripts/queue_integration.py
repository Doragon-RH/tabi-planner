"""Exercise the Python queue adapter against disposable local PostgreSQL only."""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, time
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql

from app.api.trips import create_trips_router
from app.domain.planning import Location, TravelDay, TripDraft, VisitCandidate
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict
from app.services.optimization.postgres_jobs import (
    DatabaseFailure,
    Parameters,
    PostgresJobStore,
    QuerySession,
)
from app.services.optimization.queue_contracts import ActivityEvidence, JobRequest


class Session:
    def __init__(self, connection):
        self.connection = connection

    def query(self, statement: str, parameters: Parameters = ()) -> tuple[str, ...]:
        with self.connection.execute(statement, parameters) as cursor:
            rows = cursor.fetchall()
            if any(len(row) != 1 or not isinstance(row[0], str) for row in rows):
                raise DatabaseFailure()
            return tuple(row[0] for row in rows)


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

                @contextmanager
                def transaction() -> Iterator[QuerySession]:
                    try:
                        with psycopg.connect(
                            **settings, user=login, password=password, prepare_threshold=None
                        ) as conn:
                            conn.execute("set local role tabi_queue_service")
                            identity = conn.execute(
                                "select current_user::text, session_user::text"
                            ).fetchone()
                            if identity != ("tabi_queue_service", login):
                                raise DatabaseFailure()
                            yield Session(conn)
                    except psycopg.Error as exc:
                        raise DatabaseFailure(exc.sqlstate) from None

                yield PostgresJobStore(transaction)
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


def exercise_queue(
    db_url: str, h1: dict[str, str], h2: dict[str, str], owner: str
) -> None:
    with disposable_queue(db_url) as store:
        app = FastAPI()
        app.include_router(create_trips_router(jobs=store))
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
            first = expect(api.post(jobs, headers=h1, json=body), 202, "submit").json()
            assert first["state"] == "queued"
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
            expect(api.delete(path + "?revision=2", headers=h1), 204, "cascade delete")
            store.purge_trip(UUID(owner), UUID(trip["id"]))
            assert store.claim_next() is None
        print("Real Python/PostgreSQL queue, Auth API, worker boundary and deletion passed")
