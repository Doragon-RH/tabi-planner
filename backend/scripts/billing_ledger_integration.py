"""Exercise billing ledger draft in disposable local PostgreSQL; no payment provider."""

import json
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import psycopg

from app.services.billing.entitlements import resolve_entitlement
from app.services.billing.ledger import GrantConflict, GrantEvent, append_verified_event, grants_for


def verify(db_url: str) -> None:
    url = urlsplit(db_url)
    if (
        url.scheme not in {"postgresql", "postgres"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.port != 54322
        or url.username != "postgres"
        or url.path != "/postgres"
        or url.query
        or url.fragment
        or not url.password
    ):
        raise ValueError("Use the disposable local CLI database only")
    now = datetime(2027, 4, 1, tzinfo=UTC)
    owner, trip, other = uuid4(), uuid4(), uuid4()
    grant = GrantEvent(uuid4(), uuid4(), owner, trip, 1, True, now, now + timedelta(days=1))
    revoked = replace(
        grant, event_id=uuid4(), revision=3, active=False, valid_from=None, valid_until=None
    )
    late = replace(grant, event_id=uuid4(), revision=2, valid_until=now + timedelta(days=2))
    future = replace(grant, event_id=uuid4(), revision=4, valid_from=now + timedelta(hours=1))
    with psycopg.connect(
        host=url.hostname,
        port=url.port,
        dbname="postgres",
        user="postgres",
        password=unquote(url.password),
        sslmode="disable",
        connect_timeout=5,
    ) as conn:
        try:
            conn.execute("set local statement_timeout = '30s'")
            ddl = Path("../supabase/schema-drafts/billing.sql").read_text(encoding="utf-8")
            conn.execute(ddl)
            conn.execute("grant tabi_billing_writer to postgres with set true")
            conn.execute("grant tabi_billing_reader to postgres with set true")
            conn.execute("set local role tabi_billing_writer")

            def tier(account: UUID = owner, target: UUID = trip, at: datetime = now) -> str:
                return resolve_entitlement(
                    account, target, grants_for(conn, account, target, now=at), now=at
                ).tier

            assert tier() == "free"
            assert append_verified_event(conn, grant)
            assert not append_verified_event(conn, grant)
            assert tier() == "paid"
            assert tier(other) == "free"
            assert tier(owner, uuid4()) == "free"
            assert tier(at=now + timedelta(days=1)) == "free"

            for conflict in (
                replace(grant, valid_until=now + timedelta(days=3)),
                replace(grant, event_id=uuid4()),
                replace(grant, event_id=uuid4(), revision=2, owner_id=other),
            ):
                try:
                    with conn.transaction():
                        append_verified_event(conn, conflict)
                except GrantConflict:
                    pass
                else:
                    raise AssertionError("Conflicting event accepted")

            assert append_verified_event(conn, revoked)
            assert append_verified_event(conn, late)
            assert not append_verified_event(conn, grant)
            assert tier() == "free"
            assert append_verified_event(conn, future)
            assert tier() == "free" and tier(at=now + timedelta(hours=1)) == "paid"
            assert tier(at=now + timedelta(days=1)) == "free"
            account = replace(grant, event_id=uuid4(), grant_id=uuid4(), trip_id=None)
            assert append_verified_event(conn, account)
            assert tier(owner, uuid4()) == "paid" and tier(other) == "free"
            conn.execute("reset role")
            conn.execute("set local role tabi_billing_reader")
            assert tier() == "paid"
            for statement in (
                "delete from tabi_billing.events",
                "update tabi_billing.grants set trip_id=null",
            ):
                try:
                    with conn.transaction():
                        conn.execute(statement)
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("Reader could modify ledger")
            conn.execute("reset role")
            conn.execute("set local role tabi_billing_writer")
            try:
                with conn.transaction():
                    conn.execute("delete from tabi_billing.events")
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Writer could delete audit evidence")
            conn.execute("reset role")
            for role in ("anon", "authenticated", "service_role"):
                conn.execute("set local role " + role)
                try:
                    with conn.transaction():
                        conn.execute("select * from tabi_billing.events").fetchall()
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("Data API role could read private ledger")
                conn.execute("reset role")
        finally:
            conn.rollback()
    print("Real local billing ledger: replay, revocation, expiry, scope and role checks passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the disposable local Supabase status JSON")
    status = json.loads(Path(sys.argv[1]).read_text())
    verify(status.get("env", status)["DB_URL"])
