"""Explicitly opt-in development grants. Never a payment or production authorization store."""

import argparse
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from app.services.billing.entitlements import PaidGrant

MAX_GRANT_MINUTES = 24 * 60
MAX_ACTIVE_GRANTS = 1000


class LocalTestGrantStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(self._connect()) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS test_grants (
                    owner TEXT NOT NULL,
                    trip TEXT NOT NULL,
                    valid_until REAL NOT NULL,
                    PRIMARY KEY (owner,trip)
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA secure_delete=ON")
        return db

    def grants_for(self, owner: UUID, trip: UUID) -> tuple[PaidGrant, ...]:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT valid_until FROM test_grants WHERE owner=? AND trip=? AND valid_until>?",
                (str(owner), str(trip), datetime.now(UTC).timestamp()),
            ).fetchone()
        if row is None:
            return ()
        return (PaidGrant(owner, trip, datetime.fromtimestamp(row[0], UTC)),)

    def grant(self, owner: UUID, trip: UUID, *, minutes: int) -> datetime:
        if not 1 <= minutes <= MAX_GRANT_MINUTES:
            raise ValueError("Test grant duration must be 1-1440 minutes")
        now = datetime.now(UTC)
        expires = now + timedelta(minutes=minutes)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM test_grants WHERE valid_until<=?", (now.timestamp(),))
            prior = db.execute(
                "SELECT 1 FROM test_grants WHERE owner=? AND trip=?", (str(owner), str(trip))
            ).fetchone()
            total = db.execute("SELECT count(*) FROM test_grants").fetchone()[0]
            if prior is None and total >= MAX_ACTIVE_GRANTS:
                raise ValueError("Development test grant limit reached")
            db.execute(
                """
                INSERT INTO test_grants (owner,trip,valid_until) VALUES (?,?,?)
                ON CONFLICT(owner,trip) DO UPDATE SET valid_until=excluded.valid_until
                """,
                (str(owner), str(trip), expires.timestamp()),
            )
        return expires

    def revoke(self, owner: UUID, trip: UUID) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM test_grants WHERE owner=? AND trip=?", (str(owner), str(trip)))


def configured_test_grants() -> LocalTestGrantStore | None:
    # An explicit local environment is required, not the default development fallback.
    if os.environ.get("APP_ENV") != "local":
        return None
    path = os.environ.get("LOCAL_TEST_GRANTS_DB", "")
    return LocalTestGrantStore(Path(path)) if path else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    grant = sub.add_parser("grant")
    revoke = sub.add_parser("revoke")
    for command in (grant, revoke):
        command.add_argument("--owner", type=UUID, required=True)
        command.add_argument("--trip", type=UUID, required=True)
    grant.add_argument("--minutes", type=int, required=True)
    args = parser.parse_args(argv)
    store = configured_test_grants()
    if store is None:
        parser.error("Set APP_ENV=local and LOCAL_TEST_GRANTS_DB explicitly")
    try:
        if args.command == "grant":
            expires = store.grant(args.owner, args.trip, minutes=args.minutes)
            print(f"Local test grant valid until {expires.isoformat()}; no payment recorded")
        else:
            store.revoke(args.owner, args.trip)
            print("Local test grant revoked; existing job results are not changed")
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
