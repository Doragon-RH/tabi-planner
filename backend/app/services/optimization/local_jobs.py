"""Durable, single-host development queue. Never enable in a public deployment."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time
from uuid import UUID, uuid4

from app.domain.planning import TripDraft
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, JobNotFound
from app.services.optimization.queue_contracts import (
    JOB_RETENTION_SECONDS,
    LEASE_SECONDS,
    validate_job_result,
)
from app.services.optimization.queue_contracts import (
    RATE_WINDOW_SECONDS as RATE_WINDOW_SECONDS,
)
from app.services.optimization.queue_contracts import (
    ActivityEvidence as ActivityEvidence,
)
from app.services.optimization.queue_contracts import (
    Claim as Claim,
)
from app.services.optimization.queue_contracts import (
    JobRequest as JobRequest,
)
from app.services.optimization.queue_contracts import (
    JobView as JobView,
)
from app.services.optimization.queue_contracts import (
    checked_request as checked_request,
)


class LocalJobStore:
    """Local SQLite only. No credentials, network calls or solver execution here."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(self._connect()) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    trip TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    draft TEXT NOT NULL,
                    request TEXT NOT NULL,
                    state TEXT NOT NULL,
                    result TEXT,
                    created REAL NOT NULL,
                    claimed REAL,
                    lease TEXT,
                    UNIQUE (owner, trip, revision)
                )
                """
            )

            db.execute(
                """
                CREATE TABLE IF NOT EXISTS deleted_trips (
                    owner TEXT NOT NULL,
                    trip TEXT NOT NULL,
                    deleted REAL NOT NULL,
                    PRIMARY KEY (owner, trip)
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        return db

    @staticmethod
    def _maintain(db: sqlite3.Connection, now: float) -> None:
        # Keep cancelled leases until the worker exits or the lease expires.
        db.execute(
            """
            UPDATE jobs SET state=CASE WHEN state='running' THEN 'failed' ELSE state END,
              result=CASE WHEN state='running' THEN ? ELSE result END, lease=NULL
            WHERE lease IS NOT NULL AND claimed <= ?
            """,
            (
                SolveResult(status="failed", detail="Worker lease expired").model_dump_json(),
                now - LEASE_SECONDS,
            ),
        )
        db.execute(
            """
            DELETE FROM jobs WHERE lease IS NULL AND (
              created <= ? OR (request='' AND created <= ?)
            )
            """,
            (now - JOB_RETENTION_SECONDS, now - RATE_WINDOW_SECONDS),
        )
        db.execute("DELETE FROM deleted_trips WHERE deleted <= ?", (now - JOB_RETENTION_SECONDS,))

    def purge_trip(self, owner: UUID, trip: UUID) -> None:
        """Call only after successful authenticated trip deletion."""
        now = time()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Fence submissions that read the trip just before its deletion.
            db.execute(
                """
                INSERT INTO deleted_trips (owner,trip,deleted) VALUES (?,?,?)
                ON CONFLICT(owner,trip) DO UPDATE SET deleted=excluded.deleted
                """,
                (str(owner), str(trip), now),
            )
            # Erase sensitive payloads; keep only lease and rate-limit metadata.
            db.execute(
                """
                UPDATE jobs SET state='cancelled', draft='', request='', result=NULL
                WHERE owner=? AND trip=?
                """,
                (str(owner), str(trip)),
            )
            self._maintain(db, now)

    @staticmethod
    def _view(row: sqlite3.Row) -> JobView:
        return JobView(
            id=UUID(row["id"]),
            trip_id=UUID(row["trip"]),
            revision=row["revision"],
            state=row["state"],
            requested_plans=JobRequest.model_validate_json(row["request"]).requested_plans,
            result=SolveResult.model_validate_json(row["result"]) if row["result"] else None,
        )

    @staticmethod
    def _owned(db: sqlite3.Connection, owner: UUID, trip: UUID, job: UUID) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM jobs WHERE owner=? AND trip=? AND id=? AND request<>''",
            (str(owner), str(trip), str(job)),
        ).fetchone()
        if row is None:
            raise JobNotFound("Job not found")
        if not isinstance(row, sqlite3.Row):
            raise RuntimeError("Unexpected job row type")
        return row

    def submit(
        self,
        owner: UUID,
        trip: UUID,
        draft: TripDraft,
        request: JobRequest,
        *,
        authorized_max_plans: int = 1,
    ) -> JobView:
        # This limit comes from the authenticated server, never from the request body.
        if not 1 <= authorized_max_plans <= 3 or request.requested_plans > authorized_max_plans:
            raise ValueError("Requested plans exceed the authorized count (default one plan)")
        request = checked_request(draft, request)
        payload = request.model_dump_json()
        snapshot = draft.model_dump_json()
        now = time()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, now)
            if db.execute(
                "SELECT 1 FROM deleted_trips WHERE owner=? AND trip=?",
                (str(owner), str(trip)),
            ).fetchone():
                raise JobConflict("Trip has been deleted")
            prior = db.execute(
                "SELECT * FROM jobs WHERE owner=? AND trip=? AND revision=?",
                (str(owner), str(trip), request.revision),
            ).fetchone()
            if prior is not None:
                prior_request = JobRequest.model_validate_json(prior["request"])
                if prior_request != request or prior["draft"] != snapshot:
                    raise JobConflict("Save a new revision before changing calculation input")
                return self._view(prior)
            newer = db.execute(
                "SELECT 1 FROM jobs WHERE owner=? AND trip=? AND revision>?",
                (str(owner), str(trip), request.revision),
            ).fetchone()
            if newer is not None:
                raise JobConflict("A newer revision has already been submitted")
            previous = db.execute(
                "SELECT id,trip,revision FROM jobs WHERE owner=? AND state IN ('queued','running')",
                (str(owner),),
            ).fetchone()
            superseded: str | None = None
            if previous is not None:
                if previous["trip"] != str(trip) or previous["revision"] >= request.revision:
                    raise JobConflict("One active job per owner")
                superseded = previous["id"]
            recent = db.execute(
                "SELECT count(*) FROM jobs WHERE owner=? AND created>?",
                (str(owner), now - RATE_WINDOW_SECONDS),
            ).fetchone()[0]
            active = db.execute(
                "SELECT count(*) FROM jobs WHERE state IN ('queued','running')"
            ).fetchone()[0]
            total = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            if recent >= 10 or active - int(superseded is not None) >= 50 or total >= 1000:
                raise JobConflict("Development queue limit reached")
            if superseded is not None:
                # Only replace an older revision of this trip after validating the new request.
                # Keep its running lease until the worker exits, so processes cannot overlap.
                db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (superseded,))
            job = uuid4()
            db.execute(
                """
                INSERT INTO jobs (id,owner,trip,revision,draft,request,state,created)
                VALUES (?,?,?,?,?,?,'queued',?)
                """,
                (str(job), str(owner), str(trip), request.revision, snapshot, payload, now),
            )
            return self._view(self._owned(db, owner, trip, job))

    def for_revision(self, owner: UUID, trip: UUID, revision: int) -> JobView | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, time())
            row = db.execute(
                "SELECT * FROM jobs WHERE owner=? AND trip=? AND revision=? AND request<>''",
                (str(owner), str(trip), revision),
            ).fetchone()
            return None if row is None else self._view(row)

    def get(self, owner: UUID, trip: UUID, job: UUID) -> JobView:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, time())
            row = db.execute(
                "SELECT * FROM jobs WHERE owner=? AND trip=? AND id=? AND request<>''",
                (str(owner), str(trip), str(job)),
            ).fetchone()
        if row is None:
            raise JobNotFound("Job not found")
        return self._view(row)

    def cancel(self, owner: UUID, trip: UUID, job: UUID) -> JobView:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, time())
            row = self._owned(db, owner, trip, job)
            if row["state"] not in {"queued", "running"}:
                raise JobConflict("Job is not active")
            db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (str(job),))
            return self._view(self._owned(db, owner, trip, job))

    def claim_next(self) -> Claim | None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, time())
            if db.execute("SELECT 1 FROM jobs WHERE lease IS NOT NULL").fetchone():
                return None
            row = db.execute(
                "SELECT * FROM jobs WHERE state='queued' ORDER BY created,id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            lease = uuid4()
            db.execute(
                "UPDATE jobs SET state='running', lease=?, claimed=? WHERE id=?",
                (str(lease), time(), row["id"]),
            )
            return Claim(
                UUID(row["id"]),
                lease,
                TripDraft.model_validate_json(row["draft"]),
                JobRequest.model_validate_json(row["request"]),
            )

    def finish(self, claim: Claim, result: SolveResult) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._maintain(db, time())
            row = db.execute(
                "SELECT * FROM jobs WHERE id=? AND lease=?", (str(claim.id), str(claim.lease))
            ).fetchone()
            if row is None:
                # Persist expiry/retention maintenance even when rejecting a late worker.
                db.commit()
                raise JobConflict("Worker lease is no longer valid")
            if row["state"] == "cancelled":
                db.execute("UPDATE jobs SET lease=NULL WHERE id=?", (str(claim.id),))
                return
            if row["state"] != "running":
                raise JobConflict("Job is not running")
            # Validate against the persisted snapshot, not caller-supplied state.
            draft = TripDraft.model_validate_json(row["draft"])
            request = JobRequest.model_validate_json(row["request"])
            validate_job_result(draft, request, result)
            state = "failed" if result.status == "failed" else "completed"
            db.execute(
                "UPDATE jobs SET state=?, result=?, lease=NULL WHERE id=?",
                (state, result.model_dump_json(), str(claim.id)),
            )


def configured_local_jobs() -> LocalJobStore | None:
    if os.environ.get("APP_ENV", "local") != "local":
        return None
    path = os.environ.get("LOCAL_OPTIMIZATION_DB", "")
    return LocalJobStore(Path(path)) if path else None
