"""Explicit hosted queue wiring; production requires a separate release review."""

import os
from pathlib import Path

from app.services.auth.supabase import validate_publishable_key
from app.services.optimization.hosted_queue import HostedQueueConnection, hosted_postgres_store
from app.services.optimization.queue_contracts import JobQueue


def configured_hosted_api_jobs(app_env: str) -> JobQueue | None:
    flag = os.environ.get("HOSTED_QUEUE_API_ENABLED", "0")
    if flag == "0":
        return None
    if (
        flag != "1"
        or app_env not in {"preview", "production"}
        or os.environ.get("APP_ENV") != app_env
    ):
        raise ValueError("Hosted queue API requires explicit matching hosted configuration")
    if app_env == "production" and os.environ.get("HOSTED_PRODUCTION_RELEASE_REVIEWED") != "1":
        raise ValueError("Production queue API requires explicit release review")
    if any(
        os.environ.get(name)
        for name in (
            "LOCAL_OPTIMIZATION_DB",
            "LOCAL_OPTIMIZATION_POSTGRES_URL",
            "LOCAL_TEST_GRANTS_DB",
            "LOCAL_BILLING_POSTGRES_URL",
            "HOSTED_QUEUE_WORKER_ENABLED",
        )
    ):
        raise ValueError("Hosted queue API requires separate API-only configuration")
    if os.environ.get("HOSTED_SOLVER_LICENSE_REVIEWED") != "1":
        raise ValueError("Operator review of solver licensing is required")
    validate_publishable_key(os.environ.get("SUPABASE_PUBLISHABLE_KEY", ""), local=False)
    settings = HostedQueueConnection.parse(
        os.environ.get("HOSTED_QUEUE_DATABASE_URL", ""),
        os.environ.get("SUPABASE_URL", ""),
        Path(os.environ.get("HOSTED_QUEUE_CA_FILE", "")),
    )
    if not settings.login_role.startswith("tabi_queue_api_"):
        raise ValueError("Configure a dedicated API queue login")
    return hosted_postgres_store(settings)
