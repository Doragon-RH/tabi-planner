"""Generate environment-isolated, non-secret release configuration. Never deploys."""

import argparse
import json
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.core.http_limits import MAX_ACTIVE_REQUESTS
from scripts.release_preflight import (
    MAX_MANIFEST_BYTES,
    ReleaseManifest,
    public_origin,
    unique_object,
    validate_release,
)


@dataclass(frozen=True)
class RuntimeOptions:
    catalog_digest: str | None = None
    catalog_reviewed: bool = False
    osrm_origin: str | None = None
    otp_origin: str | None = None
    api_max_instances: int = 2
    api_concurrency: int = 8


def bundle(
    value: object, name: Literal["preview", "production"], options: RuntimeOptions
) -> dict[str, Any]:
    validate_release(value)
    manifest = ReleaseManifest.model_validate(value)
    if name not in {"preview", "production"}:
        raise ValueError("Invalid release environment")
    environment = manifest.preview if name == "preview" else manifest.production
    if (
        not 1 <= options.api_max_instances <= 10
        or not 1 <= options.api_concurrency <= MAX_ACTIVE_REQUESTS
    ):
        raise ValueError("Invalid initial API resource limits")
    frontend = environment.frontend.model_dump(exclude={"origin"})
    frontend.update(TABI_HOSTED_BUILD=name, TABI_STATIC_EXPORT="1")
    frontend.setdefault("NEXT_PUBLIC_ACCOUNT_ENROLLMENT", "0")
    email_review = bool(getattr(environment, "auth_email_reviewed", False))
    frontend["TABI_AUTH_EMAIL_REVIEWED"] = "1" if email_review else "0"
    api = environment.backend.model_dump(exclude={"origin"})
    api["HOSTED_PLACE_POSTGRES_ENABLED"] = "0"
    api["HOSTED_PLACE_CATALOG_REVIEWED"] = "0"
    api_secrets = []
    worker_secrets = []
    worker: dict[str, str] | None = None
    has_catalog = options.catalog_digest is not None
    if has_catalog != options.catalog_reviewed:
        raise ValueError("Catalog digest and provenance review must be supplied together")
    if options.catalog_digest is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", options.catalog_digest):
            raise ValueError("Invalid catalog digest")
        if name == "production" and api["HOSTED_PRODUCTION_RELEASE_REVIEWED"] != "1":
            raise ValueError("Production catalog requires release review")
        api.update(
            HOSTED_PLACE_POSTGRES_ENABLED="1",
            HOSTED_PLACE_CATALOG_REVIEWED="1",
            HOSTED_PLACE_POSTGRES_SHA256=options.catalog_digest,
        )
        api_secrets.extend(["HOSTED_PLACE_POSTGRES_URL", "HOSTED_PLACE_POSTGRES_CA_FILE"])
    queue = api["HOSTED_QUEUE_API_ENABLED"] == "1"
    if queue:
        if api["HOSTED_SOLVER_LICENSE_REVIEWED"] != "1":
            raise ValueError("Hosted queue requires solver license review")
        if not options.osrm_origin or not options.otp_origin:
            raise ValueError("Queue requires both reviewed routing origins")
        roads, transit = public_origin(options.osrm_origin), public_origin(options.otp_origin)
        occupied = {
            manifest.preview.frontend.origin,
            manifest.preview.backend.origin,
            manifest.preview.backend.SUPABASE_URL,
            manifest.production.frontend.origin,
            manifest.production.backend.origin,
            manifest.production.backend.SUPABASE_URL,
        }
        if roads in occupied or transit in occupied:
            raise ValueError("Routing origins must not be frontend, API or auth origins")
        worker = {
            "APP_ENV": name,
            "HOSTED_QUEUE_WORKER_ENABLED": "1",
            "HOSTED_PRODUCTION_RELEASE_REVIEWED": api["HOSTED_PRODUCTION_RELEASE_REVIEWED"],
            "HOSTED_SOLVER_LICENSE_REVIEWED": "1",
            "SUPABASE_URL": api["SUPABASE_URL"],
            "OSRM_BASE_URL": roads,
            "OTP_BASE_URL": transit,
        }
        api_secrets.extend(["HOSTED_QUEUE_DATABASE_URL", "HOSTED_QUEUE_CA_FILE"])
        worker_secrets.extend(
            ["HOSTED_QUEUE_DATABASE_URL", "HOSTED_QUEUE_CA_FILE", "GRB_LICENSE_FILE"]
        )
    elif options.osrm_origin or options.otp_origin:
        raise ValueError("Routing origins are only used by an enabled worker")

    return {
        "frontend": frontend,
        "api": api,
        "worker": worker,
        "plan": {
            "environment": name,
            "frontend_config": f"frontend/wrangler.{name}.jsonc",
            "api_dockerfile": (
                "backend/Dockerfile.queue-api" if queue or has_catalog else "backend/Dockerfile"
            ),
            "worker_dockerfile": "backend/Dockerfile.worker" if queue else None,
            "worker_arguments": ["--run"] if queue else [],
            "api_min_instances": 0,
            "api_max_instances": options.api_max_instances,
            "api_concurrency": options.api_concurrency,
            "required_separate_api_secret_settings": api_secrets,
            "required_separate_worker_secret_settings": worker_secrets,
            "free_planning_configuration_present": queue and has_catalog,
            "deployment_verified": False,
        },
    }


def private_write(path: Path, content: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)


def env_text(values: dict[str, str], *, shell: bool = False) -> str:
    # Only validated public configuration is emitted; shell sourcing is quoted.
    return "".join(
        f"{'export ' if shell else ''}{key}={shlex.quote(value)}\n"
        for key, value in sorted(values.items())
    )


def write_bundle(path: Path, data: dict[str, Any]) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    private_write(path / "frontend.env.sh", env_text(data["frontend"], shell=True))
    private_write(path / "api.env", env_text(data["api"]))
    if data["worker"] is not None:
        private_write(path / "worker.env", env_text(data["worker"]))
    private_write(path / "plan.json", json.dumps(data["plan"], indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--environment", choices=["preview", "production"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--catalog-sha256")
    parser.add_argument("--catalog-reviewed", action="store_true")
    parser.add_argument("--osrm-origin")
    parser.add_argument("--otp-origin")
    parser.add_argument("--api-max-instances", type=int, default=2)
    parser.add_argument("--api-concurrency", type=int, default=8)
    args = parser.parse_args(argv)
    try:
        with args.manifest.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("Manifest exceeds size limit")
        data = bundle(
            json.loads(raw, object_pairs_hook=unique_object),
            args.environment,
            RuntimeOptions(
                args.catalog_sha256,
                args.catalog_reviewed,
                args.osrm_origin,
                args.otp_origin,
                args.api_max_instances,
                args.api_concurrency,
            ),
        )
        write_bundle(args.output, data)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        parser.error("Unreadable manifest or output directory already exists")
    except ValueError as exc:
        parser.error(str(exc))
    print("Non-secret release configuration generated; no deployment or cloud access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
