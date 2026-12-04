"""Run a single development worker in a separate process from FastAPI."""

import logging
import os
import sqlite3
from multiprocessing import get_context
from multiprocessing.connection import Connection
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


def calculate(claim: Claim, sender: Connection) -> None:
    with sender:
        sender.send_bytes(encode_result(solve_claim(claim)))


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


def process_one(store: WorkerQueue) -> bool:
    claim = store.claim_next()
    if claim is None:
        return False
    context = get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=calculate, args=(claim, sender))
    result = SolveResult(status="failed", detail="Worker process failed")
    try:
        child.start()
        sender.close()
        if receiver.poll(45):
            result = SolveResult.model_validate_json(receiver.recv_bytes(MAX_RESULT_BYTES))
        else:
            result = SolveResult(status="no_solution_found", detail="Hard worker timeout")
    except (EOFError, OSError, ValueError):
        pass
    finally:
        sender.close()
        receiver.close()
        if child.pid is not None:
            child.join(timeout=1)
            if child.is_alive():
                child.kill()
                child.join()
    try:
        publish_result(store, claim, result)
    except ValueError:
        try:
            failure = SolveResult(status="failed", detail="Invalid solver result")
            publish_result(store, claim, failure)
        except JobConflict:
            pass
    except JobConflict:
        pass  # An expired lease must never overwrite a newer state.
    return True


def run_worker(store: WorkerQueue) -> None:
    """Recover polling after a queue outage without replaying an ambiguous claim or finish."""
    delay = 1
    unavailable = False
    while True:
        try:
            processed = process_one(store)
        except (QueueUnavailable, sqlite3.OperationalError, JobConflict):
            # A lost commit acknowledgement can leave an active lease. Do not
            # requeue that job; normal lease expiry handles abandoned claims.
            logger.warning("Optimization queue unavailable; retrying in %d seconds", delay)
            unavailable = True
            sleep(delay)
            delay = min(delay * 2, MAX_POLL_BACKOFF)
            continue
        if unavailable:
            logger.info("Optimization queue polling recovered")
            unavailable = False
        delay = 1
        if not processed:
            sleep(1)


def main() -> None:
    store = configured_optimization_jobs(Settings.from_env().app_env)
    if store is None:
        raise SystemExit("Configure a local SQLite or PostgreSQL optimization queue")
    logging.basicConfig(level=logging.INFO)
    run_worker(store)


if __name__ == "__main__":
    main()
