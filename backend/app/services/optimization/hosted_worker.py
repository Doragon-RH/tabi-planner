"""Explicit hosted worker entrypoint. No public API or automatic deployment."""

import argparse
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from app.services.optimization.hosted_queue import HostedQueueConnection, hosted_postgres_store
from app.services.optimization.local_worker import run_worker, shutdown_event
from app.services.optimization.worker_health import HEALTH_PATH, check_health, write_health

GUROBI_VERSION = "14.0.0"
PSYCOPG_VERSION = "3.3.4"


def absolute_file(value: str) -> Path:
    path = Path(value)
    if not value or not path.is_absolute() or not path.is_file():
        raise ValueError("Required absolute credential or certificate file missing")
    return path


def routing_url(value: str) -> None:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or any(char.isspace() or ord(char) < 32 for char in value)
            or parsed.port == 0
        ):
            raise ValueError()
    except ValueError:
        raise ValueError("Hosted routing requires an explicitly configured HTTPS origin") from None


@dataclass(frozen=True, slots=True)
class HostedWorkerSettings:
    environment: str
    queue: HostedQueueConnection

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> "HostedWorkerSettings":
        environment = env.get("APP_ENV", "")
        if environment not in {"preview", "production"}:
            raise ValueError("Hosted worker requires explicit preview or production")
        if environment == "production" and env.get("HOSTED_PRODUCTION_RELEASE_REVIEWED") != "1":
            raise ValueError("Production worker requires explicit release review")
        if env.get("HOSTED_QUEUE_WORKER_ENABLED") != "1":
            raise ValueError("Hosted worker is disabled")
        if any(
            env.get(name)
            for name in (
                "LOCAL_OPTIMIZATION_DB",
                "LOCAL_OPTIMIZATION_POSTGRES_URL",
                "LOCAL_TEST_GRANTS_DB",
                "LOCAL_BILLING_POSTGRES_URL",
                "HOSTED_QUEUE_API_ENABLED",
            )
        ):
            raise ValueError("Hosted worker must not inherit local queue or grant configuration")
        if env.get("HOSTED_SOLVER_LICENSE_REVIEWED") != "1":
            raise ValueError("Operator review of solver license is required")
        absolute_file(env.get("GRB_LICENSE_FILE", ""))
        routing_url(env.get("OSRM_BASE_URL", ""))
        routing_url(env.get("OTP_BASE_URL", ""))
        queue = HostedQueueConnection.parse(
            env.get("HOSTED_QUEUE_DATABASE_URL", ""),
            env.get("SUPABASE_URL", ""),
            absolute_file(env.get("HOSTED_QUEUE_CA_FILE", "")),
        )
        # The API login must not be reused for a worker process.
        if not queue.login_role.startswith("tabi_queue_worker_"):
            raise ValueError("Configure a dedicated worker login")
        return cls(environment, queue)


def check_dependencies() -> None:
    try:
        if version("psycopg") != PSYCOPG_VERSION or version("gurobipy") != GUROBI_VERSION:
            raise RuntimeError()
        import_module("psycopg")
        import_module("gurobipy")
    except Exception:
        raise RuntimeError("Pinned hosted worker dependencies unavailable") from None


def check_solver_start() -> None:
    """Check a tiny solve before claiming jobs; this cannot verify commercial entitlement."""
    try:
        gp = import_module("gurobipy")
        with gp.Env(empty=True) as environment:
            environment.setParam("OutputFlag", 0)
            environment.start()
            with gp.Model(env=environment) as model:
                model.Params.OutputFlag = 0
                model.Params.Threads = 1
                model.Params.TimeLimit = 5
                x = model.addVar(vtype=gp.GRB.BINARY)
                model.setObjective(x, gp.GRB.MAXIMIZE)
                model.optimize()
                if model.Status != gp.GRB.OPTIMAL or x.X < 0.5:
                    raise RuntimeError()
    except Exception:
        raise RuntimeError("Configured solver startup check failed") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check-config", action="store_true")
    action.add_argument("--run", action="store_true")
    action.add_argument("--check-health", action="store_true")
    action.add_argument("--check-ready", action="store_true")
    args = parser.parse_args()
    if args.check_health or args.check_ready:
        if not check_health(HEALTH_PATH, require_ready=args.check_ready):
            raise SystemExit("Worker health check failed")
        print("Worker health check passed")
        return
    try:
        settings = HostedWorkerSettings.from_environment(os.environ)
        check_dependencies()
        if not args.run:
            print("Hosted worker configuration accepted; database and license not tested")
            return
        # Only the explicit run mode can open a solver license or database connection.
        check_solver_start()
        store = hosted_postgres_store(settings.queue)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
    logging.basicConfig(level=logging.INFO)
    with shutdown_event() as stop:
        try:
            run_worker(store, stop=stop, report=lambda state: write_health(HEALTH_PATH, state))
        finally:
            write_health(HEALTH_PATH, "stopping")


if __name__ == "__main__":
    main()
