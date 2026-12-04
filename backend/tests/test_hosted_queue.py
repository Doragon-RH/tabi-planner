from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.optimization.hosted_queue import HostedQueueConnection, hosted_postgres_store
from app.services.optimization.jobs import QueueUnavailable

PROJECT = "abcdefghijklmnopqrst"
AUTH = f"https://{PROJECT}.supabase.co"
DIRECT = f"postgresql://tabi_queue_api:fixture%40secret@db.{PROJECT}.supabase.co:5432/postgres"
POOL = (
    f"postgresql://tabi_queue_api.{PROJECT}:fixture"
    "@aws-0-ap-northeast-1.pooler.supabase.com:5432/postgres"
)


@pytest.fixture
def ca(tmp_path: Path) -> Path:
    path = tmp_path / "ca.crt"
    path.write_text("fixture only", encoding="utf-8")
    return path


def test_direct_and_session_pooler_are_project_bound(ca: Path) -> None:
    direct = HostedQueueConnection.parse(DIRECT, AUTH, ca)
    pool = HostedQueueConnection.parse(POOL, AUTH, ca)
    assert direct.login_role == pool.login_role == "tabi_queue_api"
    assert pool.username == f"tabi_queue_api.{PROJECT}"
    assert direct.password == "fixture@secret"
    assert "secret" not in repr(direct)


@pytest.mark.parametrize(
    "url",
    [
        DIRECT.replace(":5432/", ":6543/"),
        DIRECT.replace("tabi_queue_api", "postgres"),
        DIRECT.replace("tabi_queue_api", "tabi_queue_service"),
        DIRECT.replace(PROJECT, "zzzzzzzzzzzzzzzzzzzz"),
        DIRECT.replace(f"db.{PROJECT}.supabase.co", "127.0.0.1"),
        DIRECT + "?sslmode=disable",
        DIRECT + "#fragment",
        DIRECT.replace("fixture%40secret", "%00"),
        POOL.replace(f"tabi_queue_api.{PROJECT}", "tabi_queue_api.other"),
        POOL.replace("pooler.supabase.com", "example.test"),
    ],
)
def test_insecure_or_unbound_connections_are_refused(ca: Path, url: str) -> None:
    with pytest.raises(ValueError, match="Invalid hosted queue") as error:
        HostedQueueConnection.parse(url, AUTH, ca)
    assert "fixture" not in str(error.value)


def test_unverified_auth_or_certificate_is_rejected(ca: Path) -> None:
    for auth, root in (
        (AUTH.replace("https:", "http:"), ca),
        (AUTH + "/auth/v1", ca),
        (AUTH, Path("relative.crt")),
        (AUTH, ca.with_name("missing.crt")),
    ):
        with pytest.raises(ValueError):
            HostedQueueConnection.parse(DIRECT, auth, root)


class DriverError(Exception):
    pass


def fake_driver(*, privileged: bool = False) -> MagicMock:
    driver = MagicMock()
    driver.Error = DriverError
    conn = driver.connect.return_value.__enter__.return_value

    # The first query that reads pg_roles checks all privilege bits.
    def execute(statement: str, parameters=()):
        cursor = MagicMock()
        if "pg_catalog.pg_roles" in statement:
            cursor.fetchone.return_value = (
                "tabi_queue_api",
                privileged,
                False,
                False,
                False,
                False,
            )
        elif "current_user::text" in statement:
            cursor.fetchone.return_value = ("tabi_queue_service", "tabi_queue_api")
        elif "claim_next" in statement:
            cursor.__enter__.return_value.fetchall.return_value = []
        return cursor

    conn.execute.side_effect = execute
    return driver


def test_driver_uses_tls_and_checked_transaction(ca: Path) -> None:
    settings = HostedQueueConnection.parse(DIRECT, AUTH, ca)
    driver = fake_driver()
    with patch("app.services.optimization.hosted_queue.import_module", return_value=driver):
        store = hosted_postgres_store(settings)
        assert store.claim_next() is None
        assert store.claim_next() is None
    assert driver.connect.call_count == 2
    kwargs = driver.connect.call_args.kwargs
    assert kwargs["sslmode"] == "verify-full"
    assert kwargs["sslrootcert"] == str(ca)
    assert kwargs["gssencmode"] == "disable"
    assert kwargs["prepare_threshold"] is None
    assert kwargs["user"] == "tabi_queue_api"
    assert kwargs["connect_timeout"] == 5
    conn = driver.connect.return_value.__enter__.return_value
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert "set local statement_timeout = '5s'" in statements
    assert "set local role tabi_queue_service" in statements


def test_privileged_login_is_rejected_before_queue_query(ca: Path) -> None:
    driver = fake_driver(privileged=True)
    with patch("app.services.optimization.hosted_queue.import_module", return_value=driver):
        store = hosted_postgres_store(HostedQueueConnection.parse(DIRECT, AUTH, ca))
        with pytest.raises(QueueUnavailable):
            store.claim_next()
    conn = driver.connect.return_value.__enter__.return_value
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert not any("claim_next" in statement for statement in statements)
    assert "set local role tabi_queue_service" not in statements


def test_driver_errors_are_sanitized_and_connection_slot_recovers(ca: Path) -> None:
    driver = fake_driver()
    connection = driver.connect.return_value
    driver.connect.side_effect = [DriverError("fixture secret URL"), connection]
    with patch("app.services.optimization.hosted_queue.import_module", return_value=driver):
        store = hosted_postgres_store(HostedQueueConnection.parse(DIRECT, AUTH, ca))
        with pytest.raises(QueueUnavailable) as error:
            store.claim_next()
        assert "fixture" not in str(error.value)
        assert store.claim_next() is None
