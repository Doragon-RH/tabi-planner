from pathlib import Path
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_local_jobs import fixture

from app.services.optimization.contracts import SolveResult
from app.services.optimization.jobs import QueueUnavailable
from app.services.optimization.local_worker import (
    calculate_in_child,
    process_one,
    run_worker,
)
from app.services.optimization.queue_contracts import Claim, WorkerQueue

MODULE = "app.services.optimization.local_worker"


def claim() -> Claim:
    draft, request = fixture()
    return Claim(uuid4(), uuid4(), draft, request)


def test_worker_stops_before_claiming() -> None:
    stop = Event()
    stop.set()
    store = Mock(spec=WorkerQueue)
    assert not process_one(store, stop=stop)
    run_worker(store, stop=stop)
    store.claim_next.assert_not_called()


def test_signal_during_claim_records_failed_without_starting_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = Event()
    store = Mock(spec=WorkerQueue)
    item = claim()

    def claimed() -> Claim:
        stop.set()
        return item

    store.claim_next.side_effect = claimed
    context = Mock()
    monkeypatch.setattr(f"{MODULE}.get_context", context)
    run_worker(store, stop=stop)
    store.claim_next.assert_called_once()
    context.assert_not_called()
    saved = store.finish.call_args.args
    assert saved[0] == item
    assert saved[1] == SolveResult(
        status="failed", detail="Worker shutdown interrupted calculation"
    )


def test_failed_shutdown_publication_does_not_claim_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = Event()
    store = Mock(spec=WorkerQueue)
    store.claim_next.return_value = claim()
    store.finish.side_effect = QueueUnavailable("unavailable")

    def interrupted(*args: object, **kwargs: object) -> SolveResult:
        stop.set()
        return SolveResult(status="failed", detail="Worker shutdown interrupted calculation")

    monkeypatch.setattr(f"{MODULE}.calculate_in_child", interrupted)
    run_worker(store, stop=stop)
    store.claim_next.assert_called_once()
    store.finish.assert_called_once()


def test_child_shutdown_kills_process_and_removes_private_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = Event()
    child = Mock()
    child.pid = 123
    child.is_alive.side_effect = [True, True, False]
    child.start.side_effect = stop.set
    context = Mock()
    context.Process.return_value = child
    monkeypatch.setattr(f"{MODULE}.get_context", lambda _: context)
    result = calculate_in_child(claim(), stop=stop)
    assert result == SolveResult(status="failed", detail="Worker shutdown interrupted calculation")
    child.kill.assert_called_once()
    child.join.assert_called_once_with(timeout=1)
    child.close.assert_called_once()
    destination = context.Process.call_args.kwargs["args"][1]
    assert isinstance(destination, Path) and not destination.parent.exists()


def test_successful_child_result_read_only_after_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    child = Mock()
    child.pid = 123
    child.exitcode = 0
    child.is_alive.return_value = False
    context = Mock()
    expected = SolveResult(status="no_solution_found", detail="fixture")

    def process(*args: object, **kwargs: object) -> Mock:
        return child

    context.Process.side_effect = process

    def start() -> None:
        target = context.Process.call_args.kwargs["args"][1]
        target.write_text(expected.model_dump_json(), encoding="utf-8")

    child.start.side_effect = start
    monkeypatch.setattr(f"{MODULE}.get_context", lambda _: context)
    assert calculate_in_child(claim()) == expected
    child.kill.assert_not_called()
    child.close.assert_called_once()
    destination = context.Process.call_args.kwargs["args"][1]
    assert not destination.parent.exists()
