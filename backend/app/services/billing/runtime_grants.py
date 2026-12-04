"""Explicit local-only billing ledger reader. No payment or hosted authorization."""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import import_module
from threading import BoundedSemaphore
from urllib.parse import unquote, urlsplit
from uuid import UUID

from app.services.billing.entitlements import PaidGrant
from app.services.billing.ledger import grants_for
from app.services.billing.local_test_grants import configured_test_grants
from app.services.optimization.runtime_queue import LOCAL_HOSTS, QueueConnection

GrantSource = Callable[[UUID, UUID], tuple[PaidGrant, ...]]


class BillingUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class LedgerConnection:
    host: str
    port: int
    login: str
    password: str = field(repr=False)

    @classmethod
    def parse(cls, url: str) -> "LedgerConnection":
        try:
            parsed = urlsplit(url)
            host = LOCAL_HOSTS.get(parsed.hostname or "")
            port = parsed.port
            login = parsed.username or ""
            password = unquote(parsed.password or "", errors="strict")
            if (
                parsed.scheme not in {"postgres", "postgresql"}
                or not host
                or not port
                or parsed.path != "/postgres"
                or parsed.query
                or parsed.fragment
                or not re.fullmatch(r"tabi_billing_api_[a-z0-9_]{1,40}", login)
                or not password
                or any(char.isspace() or ord(char) < 32 for char in url)
                or any(ord(char) < 32 for char in password)
            ):
                raise ValueError()
            return cls(host, port, login, password)
        except (ValueError, UnicodeError):
            raise ValueError("Invalid local billing reader configuration") from None


class LocalLedgerReader:
    def __init__(self, settings: LedgerConnection) -> None:
        self.settings = settings
        self.slot = BoundedSemaphore(2)

    def grants_for(self, owner: UUID, trip: UUID) -> tuple[PaidGrant, ...]:
        if not self.slot.acquire(timeout=2):
            raise BillingUnavailable("Billing reader capacity exceeded")
        try:
            try:
                driver = import_module("psycopg")
            except ImportError:
                raise BillingUnavailable("Install the reviewed local database driver") from None
            try:
                with driver.connect(
                    host=self.settings.host,
                    hostaddr=self.settings.host,
                    port=self.settings.port,
                    dbname="postgres",
                    user=self.settings.login,
                    password=self.settings.password,
                    sslmode="disable",
                    connect_timeout=5,
                    prepare_threshold=None,
                    options=(
                        "-c statement_timeout=5000 -c lock_timeout=2000 "
                        "-c idle_in_transaction_session_timeout=5000"
                    ),
                ) as connection:
                    connection.execute("set transaction read only")
                    identity = connection.execute(
                        "select rolname,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolinherit "
                        "from pg_catalog.pg_roles "
                        "where rolname=session_user and current_user=session_user"
                    ).fetchone()
                    if identity != (self.settings.login, False, False, False, False, False):
                        raise BillingUnavailable("Billing login is not restricted")
                    connection.execute("set local role tabi_billing_reader")
                    role = connection.execute(
                        "select current_user::text,session_user::text"
                    ).fetchone()
                    if role != ("tabi_billing_reader", self.settings.login):
                        raise BillingUnavailable("Billing reader role verification failed")
                    return grants_for(connection, owner, trip, now=datetime.now(UTC))
            except (driver.Error, ValueError):
                raise BillingUnavailable("Local billing ledger unavailable") from None
        finally:
            self.slot.release()


def configured_grant_source(app_env: str, *, jobs_configured: bool) -> GrantSource | None:
    if app_env != "local":
        return None
    url = os.environ.get("LOCAL_BILLING_POSTGRES_URL", "")
    if not url:
        grants = configured_test_grants() if jobs_configured else None
        return grants.grants_for if grants is not None else None
    if (
        os.environ.get("APP_ENV") != "local"
        or os.environ.get("K_SERVICE")
        or os.environ.get("LOCAL_TEST_GRANTS_DB")
        or not jobs_configured
        or not os.environ.get("LOCAL_OPTIMIZATION_POSTGRES_URL")
        or os.environ.get("LOCAL_OPTIMIZATION_DB")
    ):
        raise ValueError("Ledger requires an exclusive local shared-queue configuration")
    queue = QueueConnection.parse(os.environ["LOCAL_OPTIMIZATION_POSTGRES_URL"])
    ledger = LedgerConnection.parse(url)
    if (queue.host, queue.port) != (ledger.host, ledger.port):
        raise ValueError("Local ledger and queue must use the same database")
    return LocalLedgerReader(ledger).grants_for
