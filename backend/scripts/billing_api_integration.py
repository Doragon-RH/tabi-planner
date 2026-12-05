"""Real local Auth and shared queue with the provider-independent ledger reader."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql

from app.main import create_app
from app.services.billing.entitlements import PlanAccessDenied
from app.services.billing.ledger import GrantEvent, append_verified_event
from scripts.queue_integration import disposable_queue, expect, fixture


def exercise_ledger(
    db_url: str, headers: dict[str, str], other_headers: dict[str, str], owner: str
) -> None:
    parsed = urlsplit(db_url)
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.port != 54322
        or parsed.path != "/postgres"
        or parsed.username != "postgres"
        or not parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Use only the disposable local CI database")
    host = parsed.hostname
    authority = f"[{host}]" if ":" in host else host
    login = "tabi_billing_api_" + uuid4().hex
    password = secrets.token_urlsafe(32)
    reader_url = f"postgresql://{login}:{password}@{authority}:54322/postgres"
    try:
        with psycopg.connect(
            host=host,
            port=54322,
            dbname="postgres",
            user="postgres",
            password=unquote(parsed.password),
            sslmode="disable",
            connect_timeout=5,
        ) as admin:
            with admin.transaction():
                admin.execute("set local statement_timeout = '30s'")
                admin.execute("grant tabi_billing_writer to postgres with set true")
                admin.execute(
                    sql.SQL(
                        "create role {} login noinherit nosuperuser nobypassrls password {}"
                    ).format(sql.Identifier(login), sql.Literal(password))
                )
                admin.execute(
                    sql.SQL("grant tabi_billing_reader to {} with set true").format(
                        sql.Identifier(login)
                    )
                )

            created_grants: set[UUID] = set()

            def record(event: GrantEvent) -> None:
                with admin.transaction():
                    admin.execute("set local role tabi_billing_writer")
                    assert append_verified_event(admin, event)
                created_grants.add(event.grant_id)

            try:
                with (
                    patch.dict(os.environ, {"LOCAL_BILLING_POSTGRES_URL": reader_url}),
                    disposable_queue(db_url) as atomic_store,
                    TestClient(create_app()) as client,
                ):
                    draft, request = fixture()
                    trip = expect(
                        client.post(
                            "/api/v1/trips", headers=headers, json=draft.model_dump(mode="json")
                        ),
                        201,
                        "create ledger fixture",
                    ).json()
                    identity, trip_id = UUID(owner), UUID(trip["id"])
                    path = f"/api/v1/trips/{trip_id}"
                    access, jobs = path + "/optimization-entitlement", path + "/optimization-jobs"
                    payload = request.model_dump(mode="json") | {"requested_plans": 2}
                    try:
                        expect(client.get(access), 401, "anonymous ledger")
                        expect(client.get(access, headers=other_headers), 404, "other user")
                        assert expect(client.get(access, headers=headers), 200, "free").json() == {
                            "tier": "free",
                            "max_plans": 1,
                        }
                        expect(client.post(jobs, headers=headers, json=payload), 403, "free limit")
                        now = datetime.now(UTC)
                        granted = GrantEvent(
                            uuid4(),
                            uuid4(),
                            identity,
                            trip_id,
                            1,
                            True,
                            now - timedelta(seconds=1),
                            now + timedelta(minutes=10),
                        )
                        unrelated = replace(
                            granted, event_id=uuid4(), grant_id=uuid4(), trip_id=uuid4()
                        )
                        record(unrelated)
                        denied = client.post(jobs, headers=headers, json=payload)
                        expect(denied, 403, "unrelated grant")
                        record(granted)
                        assert expect(client.get(access, headers=headers), 200, "paid").json() == {
                            "tier": "paid",
                            "max_plans": 3,
                        }
                        # Force the old API decision to race with a revocation. The
                        # queue transaction must wait for the writer and then deny.
                        paid = request.model_copy(update={"requested_plans": 2})
                        revocation = replace(
                            granted,
                            event_id=uuid4(),
                            revision=2,
                            active=False,
                            valid_from=None,
                            valid_until=None,
                        )
                        with ThreadPoolExecutor(max_workers=1) as executor:
                            with admin.transaction():
                                admin.execute("set local role tabi_billing_writer")
                                assert append_verified_event(admin, revocation)
                                pending = executor.submit(
                                    atomic_store.submit,
                                    identity,
                                    trip_id,
                                    draft,
                                    paid,
                                    authorized_max_plans=3,
                                )
                                deadline = monotonic() + 1.5
                                while monotonic() < deadline:
                                    waiting = admin.execute(
                                        "select exists(select 1 from pg_locks "
                                        "where locktype='advisory' and classid=84109 "
                                        "and objid=2 and not granted)"
                                    ).fetchone()
                                    if waiting == (True,):
                                        break
                                    sleep(0.02)
                                else:
                                    raise AssertionError("Paid submit did not wait for revocation")
                            try:
                                pending.result(timeout=5)
                            except PlanAccessDenied:
                                pass
                            else:
                                raise AssertionError("Stale paid authorization accepted")
                        assert atomic_store.for_revision(identity, trip_id, 1) is None
                        # Restore a newer active revision, then exercise the normal API.
                        record(replace(granted, event_id=uuid4(), revision=3))
                        result = expect(
                            client.post(jobs, headers=headers, json=payload), 202, "paid submit"
                        ).json()
                        assert result["requested_plans"] == 2
                        denied = client.post(jobs, headers=other_headers, json=payload)
                        expect(denied, 404, "other submit")
                        record(
                            replace(
                                granted,
                                event_id=uuid4(),
                                revision=5,
                                active=False,
                                valid_from=None,
                                valid_until=None,
                            )
                        )
                        record(replace(granted, event_id=uuid4(), revision=4))
                        expect(client.post(jobs, headers=headers, json=payload), 403, "revoked")
                        tier = expect(client.get(access, headers=headers), 200, "revoked tier")
                        assert tier.json() == {"tier": "free", "max_plans": 1}
                        with admin.transaction():
                            admin.execute(
                                sql.SQL("revoke tabi_billing_reader from {}").format(
                                    sql.Identifier(login)
                                )
                            )
                        expect(client.get(access, headers=headers), 503, "ledger unavailable")
                        expect(client.post(jobs, headers=headers, json=payload), 503, "fail closed")
                    finally:
                        expect(client.delete(path + "?revision=1", headers=headers), 204, "cleanup")
            finally:
                with admin.transaction():
                    for grant_id in created_grants:
                        admin.execute(
                            "delete from tabi_billing.events where grant_id=%s", (grant_id,)
                        )
                        admin.execute(
                            "delete from tabi_billing.grants where grant_id=%s", (grant_id,)
                        )
                    admin.execute(sql.SQL("drop role {}").format(sql.Identifier(login)))
    except psycopg.Error:
        raise RuntimeError("Disposable billing integration database operation failed") from None
    print("Real Auth, billing ledger, atomic paid admission and revocation checks passed")
