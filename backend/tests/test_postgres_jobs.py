import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
from test_local_jobs import fixture

from app.services.billing.entitlements import PlanAccessDenied
from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, JobNotFound, QueueUnavailable
from app.services.optimization.postgres_jobs import (
    DatabaseFailure,
    Parameters,
    PostgresJobStore,
)
from app.services.optimization.queue_contracts import Claim, JobQueue, checked_request


@dataclass
class Scripted:
    rows: list[tuple[str, ...] | DatabaseFailure]
    calls: list[tuple[str, Parameters]] = field(default_factory=list)
    committed: int = 0
    rolled_back: int = 0

    def query(self, statement: str, parameters: Parameters = ()) -> tuple[str, ...]:
        self.calls.append((statement, parameters))
        value = self.rows.pop(0)
        if isinstance(value, DatabaseFailure):
            raise value
        return value

    @contextmanager
    def transaction(self) -> Iterator["Scripted"]:
        try:
            yield self
        except BaseException:
            self.rolled_back += 1
            raise
        else:
            self.committed += 1


def stored(owner, trip, identity, draft, request, *, state="queued", result=None):
    return json.dumps(
        {
            "id": str(identity),
            "owner_id": str(owner),
            "trip_id": str(trip),
            "revision": request.revision,
            "draft": draft.model_dump(mode="json"),
            "request": checked_request(draft, request).model_dump(mode="json"),
            "requested_plans": request.requested_plans,
            "state": state,
            "result": result,
            "created_at": "2027-01-01T00:00:00Z",
        }
    )


def test_submit_checks_snapshot_and_binds_all_parameters() -> None:
    owner, trip, identity = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    draft.title = "旅程 '); select 1; --"
    row = stored(owner, trip, identity, draft, request)
    db = Scripted([(row,)])
    store: JobQueue = PostgresJobStore(db.transaction)
    result = store.submit(owner, trip, draft, request)
    assert result.id == identity and result.state == "queued"
    assert db.committed == 1
    statement, parameters = db.calls[0]
    assert "tabi_queue.submit" in statement
    assert statement.count("%s") == 5
    assert str(owner) not in statement and draft.title not in statement
    assert parameters[:3] == (str(owner), str(trip), 1)
    assert json.loads(str(parameters[3]))["requested_plans"] == 1

    changed = draft.model_copy(update={"title": "different saved snapshot"})
    db.rows.append((stored(owner, trip, identity, changed, request),))
    with pytest.raises(JobConflict, match="changed"):
        store.submit(owner, trip, draft, request)
    assert db.rolled_back == 1

    with pytest.raises(ValueError, match="authorized"):
        store.submit(owner, trip, draft, request.model_copy(update={"requested_plans": 3}))
    assert len(db.calls) == 2


def test_read_scope_cancel_and_cascade_verification() -> None:
    owner, trip, identity = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    row = stored(owner, trip, identity, draft, request)
    cancelled = stored(owner, trip, identity, draft, request, state="cancelled")
    db = Scripted(
        [
            (row,),
            ("",),
            (),
            ("",),
            (row,),
            ("true",),
            (cancelled,),
            ("false",),
            ("true",),
        ]
    )
    store = PostgresJobStore(db.transaction)
    assert store.for_revision(owner, trip, 1).id == identity
    with pytest.raises(JobNotFound):
        store.get(uuid4(), trip, identity)
    assert store.cancel(owner, trip, identity).state == "cancelled"
    store.purge_trip(owner, trip)
    with pytest.raises(QueueUnavailable, match="cascade"):
        store.purge_trip(owner, trip)
    assert not db.rows
    assert db.committed == 4 and db.rolled_back == 1
    assert all("delete from" not in sql.lower() for sql, _ in db.calls)

    wrong = stored(uuid4(), trip, identity, draft, request)
    db.rows.append((wrong,))
    with pytest.raises(QueueUnavailable, match="owner"):
        store.for_revision(owner, trip, 1)


def test_finish_validates_database_snapshot_and_commits_stale_lease_cleanup() -> None:
    owner, trip, identity, lease = uuid4(), uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    claim_json = json.dumps(
        {
            "job_id": str(identity),
            "token": str(lease),
            "draft": draft.model_dump(mode="json"),
            "request": request.model_dump(mode="json"),
            "expires_at": "2027-01-01T00:02:00Z",
        }
    )
    row = stored(owner, trip, identity, draft, request, state="running")
    db = Scripted([(claim_json,), ("",), (row,), ("true",), ("",), (), ("false",)])
    store = PostgresJobStore(db.transaction)
    claim = store.claim_next()
    assert claim is not None and claim.id == identity and claim.lease == lease
    # The worker copy is not a trusted result-validation source.
    forged = Claim(identity, lease, draft, request.model_copy(update={"requested_plans": 3}))
    store.finish(forged, SolveResult(status="infeasible"))
    with pytest.raises(JobConflict, match="lease"):
        store.finish(forged, SolveResult(status="infeasible"))
    assert db.committed == 3
    assert db.rolled_back == 0
    assert "for update of j" in db.calls[2][0]
    assert db.calls[3][1][:2] == (str(identity), str(lease))
    assert json.loads(str(db.calls[-1][1][2]))["status"] == "failed"


@pytest.mark.parametrize(
    ("state", "exception"),
    [
        ("P0002", JobConflict),
        ("23505", JobConflict),
        ("54000", JobConflict),
        ("22023", ValueError),
        ("42501", QueueUnavailable),
        (None, QueueUnavailable),
    ],
)
def test_database_errors_are_sanitized_and_rolled_back(state, exception) -> None:
    owner, trip = uuid4(), uuid4()
    draft, request = fixture()
    db = Scripted([DatabaseFailure(state)])
    with pytest.raises(exception) as exc:
        PostgresJobStore(db.transaction).submit(owner, trip, draft, request)
    assert "database operation failed" not in str(exc.value)
    assert db.rolled_back == 1 and db.committed == 0


def test_malformed_database_row_does_not_become_a_valid_job() -> None:
    db = Scripted([('{"id":"not-a-uuid"}',)])
    with pytest.raises(QueueUnavailable, match="Invalid stored"):
        PostgresJobStore(db.transaction).for_revision(uuid4(), uuid4(), 1)


def test_paid_admission_rechecks_grant_inside_submit_transaction() -> None:
    owner, trip, identity = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    request = request.model_copy(update={"requested_plans": 2})
    db = Scripted([("",), ("",), ("false",)])
    store = PostgresJobStore(db.transaction, ledger_authorization=True)
    with pytest.raises(PlanAccessDenied):
        store.submit(owner, trip, draft, request, authorized_max_plans=3)
    assert db.rolled_back == 1 and db.committed == 0
    assert len(db.calls) == 3
    assert "maintain()" in db.calls[0][0]
    assert "pg_advisory_xact_lock(84109,2)" in db.calls[1][0]
    assert "order by revision desc limit 1" in db.calls[2][0]
    assert db.calls[2][1] == (str(owner), str(trip))
    assert not any("tabi_queue.submit(" in statement for statement, _ in db.calls)
    db.rows.extend([("",), ("",), ("true",), (stored(owner, trip, identity, draft, request),)])
    assert store.submit(owner, trip, draft, request, authorized_max_plans=3).id == identity
    assert db.committed == 1


def test_ledger_disabled_keeps_free_submission_boundary() -> None:
    owner, trip, identity = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    db = Scripted([(stored(owner, trip, identity, draft, request),)])
    store = PostgresJobStore(db.transaction, ledger_authorization=True)
    assert store.submit(owner, trip, draft, request).id == identity
    assert len(db.calls) == 1 and "tabi_queue.submit(" in db.calls[0][0]
