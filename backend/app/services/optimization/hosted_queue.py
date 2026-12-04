"""Prepared hosted transaction boundary; not enabled by API or worker configuration."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import unquote, urlsplit

from app.services.optimization.postgres_jobs import DatabaseFailure, PostgresJobStore, QuerySession
from app.services.optimization.runtime_queue import checked_queue_role

ROLE = re.compile(r"tabi_queue_[a-z0-9_]{1,48}")
POOLER = re.compile(r"[a-z][a-z0-9]*-[0-9]+-[a-z0-9-]+\.pooler\.supabase\.com")


@dataclass(frozen=True, slots=True)
class HostedQueueConnection:
    host: str
    username: str
    login_role: str
    password: str = field(repr=False)
    root_certificate: Path

    @classmethod
    def parse(cls, url: str, auth_url: str, root_certificate: Path) -> "HostedQueueConnection":
        try:
            if any(char.isspace() or ord(char) < 32 for char in url + auth_url):
                raise ValueError()
            auth = re.fullmatch(r"https://([a-z0-9]{20})\.supabase\.co/?", auth_url)
            if auth is None or not root_certificate.is_absolute() or not root_certificate.is_file():
                raise ValueError()
            project = auth[1]
            value = urlsplit(url)
            host = value.hostname or ""
            username = value.username or ""
            password = unquote(value.password or "", errors="strict")
            if (
                value.scheme not in {"postgres", "postgresql"}
                or value.port != 5432
                or value.path != "/postgres"
                or value.query
                or value.fragment
                or not password
                or any(ord(char) < 32 for char in password)
            ):
                raise ValueError()
            if host == f"db.{project}.supabase.co":
                login_role = username
            elif POOLER.fullmatch(host) and username.endswith("." + project):
                login_role = username.removesuffix("." + project)
            else:
                raise ValueError()
            if not ROLE.fullmatch(login_role) or login_role == "tabi_queue_service":
                raise ValueError()
            return cls(host, username, login_role, password, root_certificate)
        except (OSError, ValueError, UnicodeError):
            raise ValueError("Invalid hosted queue database configuration") from None


def hosted_postgres_store(settings: HostedQueueConnection) -> PostgresJobStore:
    """Use only direct/session mode, certificate verification, and one concurrent connection."""
    try:
        driver = import_module("psycopg")
    except ImportError:
        raise RuntimeError("Install the reviewed hosted queue driver") from None
    slot = BoundedSemaphore(1)

    @contextmanager
    def transaction() -> Iterator[QuerySession]:
        if not slot.acquire(timeout=5):
            raise DatabaseFailure()
        try:
            with driver.connect(
                host=settings.host,
                port=5432,
                dbname="postgres",
                user=settings.username,
                password=settings.password,
                sslmode="verify-full",
                sslrootcert=str(settings.root_certificate),
                gssencmode="disable",
                connect_timeout=5,
                prepare_threshold=None,
                application_name="tabi_queue",
            ) as connection:
                # Never depend on session settings surviving a previous operation.
                connection.execute("set local statement_timeout = '5s'")
                connection.execute("set local lock_timeout = '2s'")
                connection.execute("set local idle_in_transaction_session_timeout = '5s'")
                yield checked_queue_role(connection, settings.login_role)
        except driver.Error as exc:
            state = getattr(exc, "sqlstate", None)
            raise DatabaseFailure(state if isinstance(state, str) else None) from None
        finally:
            slot.release()

    return PostgresJobStore(transaction)
