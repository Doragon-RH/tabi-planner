"""Explicit local-only shared queue selection and psycopg transaction boundary."""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from typing import Any
from urllib.parse import unquote, urlsplit

from app.services.optimization.local_jobs import configured_local_jobs
from app.services.optimization.postgres_jobs import (
    DatabaseFailure,
    Parameters,
    PostgresJobStore,
    QuerySession,
)
from app.services.optimization.queue_contracts import JobQueue

LOCAL_HOSTS = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}


@dataclass(frozen=True, slots=True)
class QueueConnection:
    host: str
    port: int
    login: str
    password: str = field(repr=False)

    @classmethod
    def parse(cls, url: str) -> "QueueConnection":
        try:
            if any(char.isspace() or ord(char) < 32 for char in url):
                raise ValueError()
            value = urlsplit(url)
            host = LOCAL_HOSTS.get(value.hostname or "")
            port = value.port
            login = value.username or ""
            password = unquote(value.password or "", errors="strict")
            if (
                value.scheme not in {"postgres", "postgresql"}
                or not host
                or not port
                or value.path != "/postgres"
                or value.query
                or value.fragment
                or not re.fullmatch(r"tabi_queue_[a-z0-9_]{1,48}", login)
                or login == "tabi_queue_service"
                or not password
                or any(ord(char) < 32 for char in password)
            ):
                raise ValueError()
            return cls(host, port, login, password)
        except (ValueError, UnicodeError):
            raise ValueError("Invalid local queue database configuration") from None


class Session:
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def query(self, statement: str, parameters: Parameters = ()) -> tuple[str, ...]:
        with self.connection.execute(statement, parameters) as cursor:
            result: list[str] = []
            for row in cursor.fetchall():
                if len(row) != 1 or not isinstance(row[0], str):
                    raise DatabaseFailure()
                result.append(row[0])
            return tuple(result)


def checked_queue_role(connection: Any, login_name: str) -> Session:
    # Verify the real authenticated role; never trust the username string alone.
    login = connection.execute(
        "select rolname, rolsuper, rolbypassrls, rolcreaterole, "
        "rolcreatedb, rolinherit from pg_catalog.pg_roles "
        "where rolname = session_user and current_user = session_user"
    ).fetchone()
    if login != (login_name, False, False, False, False, False):
        raise DatabaseFailure()
    connection.execute("set local role tabi_queue_service")
    identity = connection.execute("select current_user::text, session_user::text").fetchone()
    if identity != ("tabi_queue_service", login_name):
        raise DatabaseFailure()
    return Session(connection)


def local_postgres_store(
    settings: QueueConnection, *, ledger_authorization: bool = False
) -> PostgresJobStore:
    # Optional, hash-pinned development driver. Normal backend/container builds
    # do not require or load it. Import only after validating explicit local configuration.
    try:
        driver = import_module("psycopg")
    except ImportError:
        raise RuntimeError("Install the pinned local queue driver before enabling it") from None

    @contextmanager
    def transaction() -> Iterator[QuerySession]:
        try:
            with driver.connect(
                host=settings.host,
                hostaddr=settings.host,
                port=settings.port,
                dbname="postgres",
                user=settings.login,
                password=settings.password,
                sslmode="disable",
                connect_timeout=5,
                options=(
                    "-c statement_timeout=5000 -c lock_timeout=2000 "
                    "-c idle_in_transaction_session_timeout=5000"
                ),
                prepare_threshold=None,
            ) as connection:
                if ledger_authorization:
                    connection.execute("set transaction isolation level read committed")
                yield checked_queue_role(connection, settings.login)
        except driver.Error as exc:
            state = getattr(exc, "sqlstate", None)
            raise DatabaseFailure(state if isinstance(state, str) else None) from None

    return PostgresJobStore(transaction, ledger_authorization=ledger_authorization)


def configured_optimization_jobs(app_env: str) -> JobQueue | None:
    # Effective application settings win over inherited local environment variables.
    if app_env != "local":
        return None
    url = os.environ.get("LOCAL_OPTIMIZATION_POSTGRES_URL", "")
    if not url:
        return configured_local_jobs()
    if os.environ.get("APP_ENV") != "local" or os.environ.get("K_SERVICE"):
        raise ValueError("Shared local queue requires explicit APP_ENV=local")
    if os.environ.get("LOCAL_OPTIMIZATION_DB"):
        raise ValueError("Choose exactly one local optimization queue")
    try:
        api = urlsplit(os.environ.get("SUPABASE_URL", ""))
        if (
            api.scheme not in {"http", "https"}
            or api.hostname not in LOCAL_HOSTS
            or api.username is not None
            or api.password is not None
            or api.query
            or api.fragment
            or api.path not in {"", "/"}
        ):
            raise ValueError()
    except ValueError:
        raise ValueError("Shared local queue requires local Supabase Auth and Data API") from None
    return local_postgres_store(
        QueueConnection.parse(url),
        ledger_authorization=bool(os.environ.get("LOCAL_BILLING_POSTGRES_URL")),
    )
