"""Container-local worker heartbeat. Never contains job data or credentials."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

HEALTH_PATH = Path("/tmp/tabi-worker-health.json")
MAX_AGE_SECONDS = 120
STATES = {"polling", "poll_completed", "queue_unavailable", "stopping"}


def write_health(path: Path, state: str) -> None:
    if state not in STATES:
        raise ValueError("Invalid worker health state")
    # Atomic replacement keeps concurrent health checks from seeing a partial write.
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".tabi-worker-health-", delete=False, mode="w"
        ) as stream:
            temporary = Path(stream.name)
            json.dump({"state": state, "updated": monotonic(), "pid": os.getpid()}, stream)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def check_health(path: Path, *, require_ready: bool = False) -> bool:
    try:
        with path.open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            return False
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"state", "updated", "pid"}:
            return False
        state, updated, pid = data["state"], data["updated"], data["pid"]
        if (
            not isinstance(state, str)
            or state not in STATES
            or state == "stopping"
            or type(updated) not in {int, float}
            or not 0 <= monotonic() - updated <= MAX_AGE_SECONDS
            or type(pid) is not int
            or pid < 1
        ):
            return False
        # Same container/PID namespace; do not signal or terminate the worker.
        os.kill(pid, 0)
        # An outage remains live to avoid restart storms. Readiness distinguishes it.
        return not require_ready or state == "poll_completed"
    except (OSError, ValueError, OverflowError):
        return False
