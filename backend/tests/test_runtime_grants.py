from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.services.billing.runtime_grants import (
    BillingUnavailable,
    LedgerConnection,
    LocalLedgerReader,
    configured_grant_source,
)

URL = "postgresql://tabi_billing_api_fixture:fixture@127.0.0.1:54322/postgres"
QUEUE = "postgresql://tabi_queue_fixture:fixture@127.0.0.1:54322/postgres"


@pytest.mark.parametrize(
    "value",
    [
        URL.replace("127.0.0.1", "example.test"),
        URL.replace("tabi_billing_api_fixture", "postgres"),
        URL.replace("tabi_billing_api_fixture", "tabi_billing_writer"),
        URL + "?sslmode=disable",
        URL + "#fragment",
    ],
)
def test_reader_configuration_rejects_unsafe_url(value: str) -> None:
    with pytest.raises(ValueError) as error:
        LedgerConnection.parse(value)
    assert "fixture" not in str(error.value)


def test_ledger_is_exclusive_local_and_same_database(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "APP_ENV": "local",
        "LOCAL_BILLING_POSTGRES_URL": URL,
        "LOCAL_OPTIMIZATION_POSTGRES_URL": QUEUE,
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("K_SERVICE", "LOCAL_OPTIMIZATION_DB", "LOCAL_TEST_GRANTS_DB"):
        monkeypatch.delenv(key, raising=False)
    assert configured_grant_source("local", jobs_configured=True) is not None
    assert configured_grant_source("preview", jobs_configured=True) is None
    assert configured_grant_source("production", jobs_configured=True) is None
    with pytest.raises(ValueError):
        configured_grant_source("local", jobs_configured=False)
    monkeypatch.setenv("LOCAL_BILLING_POSTGRES_URL", URL.replace("54322", "54323"))
    with pytest.raises(ValueError, match="same database"):
        configured_grant_source("local", jobs_configured=True)
    monkeypatch.setenv("LOCAL_TEST_GRANTS_DB", "fixture.sqlite")
    with pytest.raises(ValueError, match="exclusive"):
        configured_grant_source("local", jobs_configured=True)


def test_privileged_login_and_driver_failure_are_not_free_access() -> None:
    reader = LocalLedgerReader(LedgerConnection.parse(URL))
    driver = MagicMock()
    driver.Error = RuntimeError
    conn = driver.connect.return_value.__enter__.return_value
    conn.execute.return_value.fetchone.return_value = (
        "tabi_billing_api_fixture",
        True,
        False,
        False,
        False,
        False,
    )
    with patch("app.services.billing.runtime_grants.import_module", return_value=driver):
        with pytest.raises(BillingUnavailable):
            reader.grants_for(uuid4(), uuid4())
        assert not any(
            "tabi_billing.events" in call.args[0] for call in conn.execute.call_args_list
        )
        driver.connect.side_effect = RuntimeError("fixture credentials")
        for _ in range(3):
            with pytest.raises(BillingUnavailable) as error:
                reader.grants_for(uuid4(), uuid4())
            assert "fixture" not in str(error.value)
