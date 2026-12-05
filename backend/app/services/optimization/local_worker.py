"""Run a single development worker in a separate process from FastAPI."""

import logging
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from multiprocessing import get_context
from pathlib import Path
from signal import SIGINT, SIGTERM, signal
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from app.core.config import Settings
from app.domain.planning import Transport
from app.services.optimization.contracts import SolveResult
from app.services.optimization.draft_time_cell import DraftTimeCellSolver
from app.services.optimization.jobs import JobConflict, QueueUnavailable
from app.services.optimization.queue_contracts import Claim, WorkerQueue
from app.services.optimization.runtime_queue import configured_optimization_jobs
from app.services.routing.contracts import RoutingProvider, RoutingUnavailable
from app.services.routing.osrm import OsrmProvider
from app.services.routing.otp import OtpProvider

logger = logging.getLogger(__name__)
QUEUE_FAILURES = (QueueUnavailable, sqlite3.OperationalError)
MAX_POLL_BACKOFF = 30
CALCULATION_TIMEOUT = 45
PROCESS_POLL_SECONDS = 0.25


def configured_worker_provider(transport: Transport | None) -> RoutingProvider:
    try:
        if transport == "car":
            return OsrmProvider(os.environ.get("OSRM_BASE_URL", ""), timeout=5)
        if transport == "public_transport":
            return OtpProvider(os.environ.get("OTP_BASE_URL", ""), timeout=5)
    except ValueError as exc:
        raise RoutingUnavailable("Selected routing engine is not configured") from exc
    raise RoutingUnavailable("Transport is not specified")


def solve_claim(claim: Claim, *, provider: RoutingProvider | None = None) -> SolveResult:
    """Use the saved transport, never the other engine as a fallback."""
    try:
        engine = (
            provider if provider is not None else configured_worker_provider(claim.draft.transport)
        )
        solver = DraftTimeCellSolver(
            claim.draft,
            tuple(w.window() for w in claim.request.windows),
            engine,
            lodging_options=tuple(claim.request.lodging_options),
        )
        return solver.solve(
            claim.draft, max_plans=claim.request.requested_plans, deadline=monotonic() + 30
        )
    except RoutingUnavailable:
        return SolveResult(status="failed", detail="Selected routing engine unavailable")
    except Exception:
        return SolveResult(status="failed", detail="Development worker failed")


MAX_RESULT_BYTES = 1_000_000


def encode_result(result: SolveResult) -> bytes:
    payload = result.model_dump_json().encode("utf-8")
    if len(payload) <= MAX_RESULT_BYTES:
        return payload
    # Drop optional shapes before transit directions when the IPC budget is exceeded.
    reduced = result.model_copy(deep=True)
    for plan in reduced.plans:
        for leg in plan.travel_legs or []:
            leg.geometry = None
    payload = reduced.model_dump_json().encode("utf-8")
    if len(payload) <= MAX_RESULT_BYTES:
        return payload
    for plan in reduced.plans:
        for leg in plan.travel_legs or []:
            leg.transit_details = None
    payload = reduced.model_dump_json().encode("utf-8")
    if len(payload) <= MAX_RESULT_BYTES:
        return payload
    failure = SolveResult(status="failed", detail="Result size limit exceeded")
    return failure.model_dump_json().encode("utf-8")


def calculate(claim: Claim, destination: Path) -> None:
    # The parent reads only after a successful child exit. No unbounded pipe receive.
    # The enclosing TemporaryDirectory is private and deleted after each calculation.
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(encode_result(solve_claim(claim)))


def publish_result(store: WorkerQueue, claim: Claim, result: SolveResult) -> None:
    """Retry only publication, never calculation; the database still owns lease validity."""
    for attempt in range(3):
        try:
            store.finish(claim, result)
            return
        except QUEUE_FAILURES:
            if attempt == 2:
                raise
            # No job contents, credential-bearing exception or user identifiers in logs.
            logger.warning("Optimization queue temporarily unavailable during publication")
            sleep(2**attempt)


def calculate_in_child(claim: Claim, *, stop: Event | None = None) -> SolveResult:
    if stop is not None and stop.is_set():
        return SolveResult(status="failed", detail="Worker shutdown interrupted calculation")
    deadline = monotonic() + CALCULATION_TIMEOUT
    with TemporaryDirectory(prefix="tabi-worker-result-") as directory:
        destination = Path(directory) / "result.json"
        child = get_context("spawn").Process(target=calculate, args=(claim, destination))
        try:
            child.start()
            while child.is_alive():
                if stop is not None and stop.is_set():
                    return SolveResult(
                        status="failed", detail="Worker shutdown interrupted calculation"
                    )
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return SolveResult(status="no_solution_found", detail="Hard worker timeout")
                child.join(timeout=min(PROCESS_POLL_SECONDS, remaining))
            if child.exitcode == 0:
                with destination.open("rb") as stream:
                    raw = stream.read(MAX_RESULT_BYTES + 1)
                if len(raw) <= MAX_RESULT_BYTES:
                    return SolveResult.model_validate_json(raw)
        except (OSError, ValueError):
            pass
        finally:
            if child.pid is not None:
                if child.is_alive():
                    child.kill()
                child.join(timeout=1)
                if child.is_alive():
                    # Do not continue claiming jobs if a previous child cannot be stopped.
                    raise RuntimeError("Optimization child could not be stopped")
                child.close()
    return SolveResult(status="failed", detail="Worker process failed")


def process_one(store: WorkerQueue, *, stop: Event | None = None) -> bool:
    if stop is not None and stop.is_set():
        return False
    claim = store.claim_next()
    if claim is None:
        return False
    result = calculate_in_child(claim, stop=stop)
    try:
        # On shutdown make one bounded publication attempt; never re-run a calculation.
        if stop is not None and stop.is_set():
            store.finish(claim, result)
        else:
            publish_result(store, claim, result)
    except ValueError:
        try:
            failure = SolveResult(status="failed", detail="Invalid solver result")
            if stop is not None and stop.is_set():
                store.finish(claim, failure)
            else:
                publish_result(store, claim, failure)
        except JobConflict:
            pass
    except JobConflict:
        pass  # An expired lease must never overwrite a newer state.
    return True


def run_worker(
    store: WorkerQueue,
    *,
    stop: Event | None = None,
    report: Callable[[str], None] | None = None,
) -> None:
    """Recover polling after a queue outage without replaying an ambiguous claim or finish."""
    delay = 1
    unavailable = False

    def wait(seconds: int) -> None:
        if stop is None:
            sleep(seconds)
        else:
            stop.wait(seconds)

    def progress(state: str) -> None:
        if report is not None:
            report(state)

    while stop is None or not stop.is_set():
        progress("polling")
        try:
            processed = process_one(store) if stop is None else process_one(store, stop=stop)
        except (QueueUnavailable, sqlite3.OperationalError, JobConflict):
            # A lost commit acknowledgement can leave an active lease. Do not
            # requeue that job; normal lease expiry handles abandoned claims.
            logger.warning("Optimization queue unavailable; retrying in %d seconds", delay)
            unavailable = True
            progress("queue_unavailable")
            wait(delay)
            delay = min(delay * 2, MAX_POLL_BACKOFF)
            continue
        if unavailable:
            logger.info("Optimization queue polling recovered")
            unavailable = False
        delay = 1
        progress("poll_completed")
        if not processed:
            wait(1)
    progress("stopping")


@contextmanager
def shutdown_event() -> Iterator[Event]:
    """Install only in the main worker process, not when importing the module."""
    stop = Event()

    def request_stop(*_: object) -> None:
        stop.set()

    previous_term = signal(SIGTERM, request_stop)
    previous_int = signal(SIGINT, request_stop)
    try:
        yield stop
    finally:
        signal(SIGTERM, previous_term)
        signal(SIGINT, previous_int)


def main() -> None:
    store = configured_optimization_jobs(Settings.from_env().app_env)
    if store is None:
        raise SystemExit("Configure a local SQLite or PostgreSQL optimization queue")
    logging.basicConfig(level=logging.INFO)
    with shutdown_event() as stop:
        run_worker(store, stop=stop)


if __name__ == "__main__":
    main()
