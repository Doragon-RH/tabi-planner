import logging
import sqlite3
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_local_jobs import fixture

from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import JobConflict, QueueUnavailable
from app.services.optimization.local_worker import publish_result, run_worker
from app.services.optimization.queue_contracts import Claim, WorkerQueue

MODULE = "app.services.optimization.local_worker"


def test_publication_retries_same_result_without_recalculation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    draft, request = fixture()
    claim = Claim(uuid4(), uuid4(), draft, request)
    result = SolveResult(status="no_solution_found")
    store = Mock(spec=WorkerQueue)
    store.finish.side_effect = [
        QueueUnavailable("secret database URL"),
        sqlite3.OperationalError("secret database path"),
        None,
    ]
    delays: list[int] = []
    monkeypatch.setattr(f"{MODULE}.sleep", delays.append)
    publish_result(store, claim, result)
    assert delays == [1, 2]
    assert store.finish.call_count == 3
    for call in store.finish.call_args_list:
        assert call.args[0] is claim and call.args[1] is result
    assert "secret database" not in caplog.text
    store.claim_next.assert_not_called()


@pytest.mark.parametrize("error", [JobConflict("expired lease"), ValueError("invalid result")])
def test_publication_does_not_retry_rejected_result(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    draft, request = fixture()
    store = Mock(spec=WorkerQueue)
    store.finish.side_effect = error
    sleep = Mock()
    monkeypatch.setattr(f"{MODULE}.sleep", sleep)
    with pytest.raises(type(error)):
        publish_result(store, Claim(uuid4(), uuid4(), draft, request), SolveResult(status="failed"))
    assert store.finish.call_count == 1
    sleep.assert_not_called()


def test_publication_stops_after_three_database_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    draft, request = fixture()
    store = Mock(spec=WorkerQueue)
    store.finish.side_effect = QueueUnavailable("unavailable")
    delays: list[int] = []
    monkeypatch.setattr(f"{MODULE}.sleep", delays.append)
    with pytest.raises(QueueUnavailable):
        publish_result(store, Claim(uuid4(), uuid4(), draft, request), SolveResult(status="failed"))
    assert store.finish.call_count == 3
    assert delays == [1, 2]


def test_polling_backoff_is_capped_and_resets_after_recovery(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    store = Mock(spec=WorkerQueue)
    step = Mock(
        side_effect=[
            *[QueueUnavailable("secret URL")] * 7,
            False,
            sqlite3.OperationalError("secret path"),
            JobConflict("secret conflict"),
            True,
            False,
            KeyboardInterrupt,
        ]
    )
    delays: list[int] = []
    monkeypatch.setattr(f"{MODULE}.process_one", step)
    monkeypatch.setattr(f"{MODULE}.sleep", delays.append)
    with caplog.at_level(logging.INFO), pytest.raises(KeyboardInterrupt):
        run_worker(store)
    assert delays == [1, 2, 4, 8, 16, 30, 30, 1, 1, 2, 1]
    assert caplog.text.count("polling recovered") == 2
    assert "secret" not in caplog.text
    assert step.call_count == 13
    for call in step.call_args_list:
        assert call.args == (store,)


def test_unexpected_programming_error_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Mock(spec=WorkerQueue)
    monkeypatch.setattr(f"{MODULE}.process_one", Mock(side_effect=TypeError("bug")))
    with pytest.raises(TypeError):
        run_worker(store)
