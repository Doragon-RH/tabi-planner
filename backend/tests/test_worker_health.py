import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from app.services.optimization.jobs import QueueUnavailable
from app.services.optimization.local_worker import run_worker
from app.services.optimization.queue_contracts import WorkerQueue
from app.services.optimization.worker_health import check_health, write_health

HEALTH = "app.services.optimization.worker_health"
WORKER = "app.services.optimization.local_worker"


def test_heartbeat_separates_liveness_and_readiness(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "worker.json"
    assert not check_health(path)
    monkeypatch.setattr(f"{HEALTH}.monotonic", lambda: 1000.0)
    for state in ("polling", "queue_unavailable", "poll_completed"):
        write_health(path, state)
        assert check_health(path)
        assert check_health(path, require_ready=True) == (state == "poll_completed")
        assert set(json.loads(path.read_bytes())) == {"pid", "state", "updated"}
        assert not list(tmp_path.glob(".tabi-worker-health-*"))
    monkeypatch.setattr(f"{HEALTH}.monotonic", lambda: 1121.0)
    assert not check_health(path)
    write_health(path, "stopping")
    assert not check_health(path)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{}",
        b'{"pid": 1, "state": "polling", "updated": true}',
        b'{"pid": -1, "state": "poll_completed", "updated": 1000}',
        b"x" * 1025,
    ],
)
def test_malformed_heartbeat_fails_closed(tmp_path: Path, raw: bytes) -> None:
    path = tmp_path / "worker.json"
    path.write_bytes(raw)
    assert not check_health(path)


def test_worker_reports_outage_recovery_and_shutdown(monkeypatch) -> None:
    stop = Event()
    store = Mock(spec=WorkerQueue)
    process = Mock(side_effect=[QueueUnavailable("private URL"), False])
    monkeypatch.setattr(f"{WORKER}.process_one", process)
    # Stop the polling loop after the recovered empty poll.
    waits = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        if len(waits) == 2:
            stop.set()
        return stop.is_set()

    monkeypatch.setattr(stop, "wait", wait)
    states: list[str] = []
    run_worker(store, stop=stop, report=states.append)
    assert states == ["polling", "queue_unavailable", "polling", "poll_completed", "stopping"]
    assert waits == [1, 1]
