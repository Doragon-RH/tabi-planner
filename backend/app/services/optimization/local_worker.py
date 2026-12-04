"""Run a single development worker in a separate process from FastAPI."""

import os
from multiprocessing import get_context
from multiprocessing.connection import Connection
from time import monotonic, sleep

from app.services.optimization.contracts import SolveResult
from app.services.optimization.draft_time_cell import DraftTimeCellSolver
from app.services.optimization.jobs import JobConflict
from app.services.optimization.local_jobs import Claim, LocalJobStore, configured_local_jobs
from app.services.routing.osrm import OsrmProvider


def calculate(claim: Claim, sender: Connection) -> None:
    with sender:
        try:
            provider = OsrmProvider(os.environ.get("OSRM_BASE_URL", ""), timeout=5)
            solver = DraftTimeCellSolver(
                claim.draft,
                tuple(w.window() for w in claim.request.windows),
                provider,
                lodging_options=tuple(claim.request.lodging_options),
            )
            result = solver.solve(
                claim.draft, max_plans=claim.request.requested_plans, deadline=monotonic() + 30
            )
        except Exception:
            result = SolveResult(status="failed", detail="Development worker failed")
        sender.send_bytes(result.model_dump_json().encode("utf-8"))


def process_one(store: LocalJobStore) -> bool:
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
            result = SolveResult.model_validate_json(receiver.recv_bytes(1_000_000))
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
        store.finish(claim, result)
    except ValueError:
        store.finish(claim, SolveResult(status="failed", detail="Invalid solver result"))
    except JobConflict:
        pass  # An expired lease must never overwrite a newer state.
    return True


def main() -> None:
    store = configured_local_jobs()
    if store is None:
        raise SystemExit("Set LOCAL_OPTIMIZATION_DB in a local development environment")
    while True:
        if not process_one(store):
            sleep(1)


if __name__ == "__main__":
    main()
