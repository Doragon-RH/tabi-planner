"""Offline release configuration validation. Never deploys or calls hosted services."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import Settings, origin

MAX_MANIFEST_BYTES = 64_000


class Frontend(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    origin: str
    NEXT_PUBLIC_API_BASE_URL: str
    NEXT_PUBLIC_SUPABASE_URL: str
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: str = Field(repr=False)
    NEXT_PUBLIC_LOCAL_OPTIMIZATION: str
    NEXT_PUBLIC_PREVIEW_OPTIMIZATION: str = "0"
    NEXT_PUBLIC_PRODUCTION_OPTIMIZATION: str = "0"
    NEXT_PUBLIC_LOCAL_RECOMMENDATIONS: str = "0"
    NEXT_PUBLIC_ACCOUNT_ENROLLMENT: str = "0"


class Backend(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    origin: str
    APP_ENV: str
    CORS_ORIGINS: str
    SUPABASE_URL: str
    SUPABASE_PUBLISHABLE_KEY: str = Field(repr=False)
    HOSTED_QUEUE_API_ENABLED: str = "0"
    HOSTED_PRODUCTION_RELEASE_REVIEWED: str = "0"
    HOSTED_SOLVER_LICENSE_REVIEWED: str = "0"


class Environment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    frontend: Frontend
    backend: Backend
    auth_email_reviewed: bool = False


class ReleaseManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preview: Environment
    production: Environment


def public_origin(value: str) -> str:
    value = origin(value)
    host = urlsplit(value).hostname
    if (
        not host
        or ":" in host
        or "." not in host
        or not any(char.isalpha() for char in host)
        or host.endswith((".localhost", ".local"))
        or len(host) > 253
        or host.rsplit(".", 1)[-1].isdigit()
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
    ):
        raise ValueError("Hosted origins require a DNS hostname")
    return value


def validate_environment(environment: Environment, name: str) -> tuple[str, str, str]:
    front, back = environment.frontend, environment.backend
    frontend = public_origin(front.origin)
    backend = public_origin(back.origin)
    supabase = public_origin(back.SUPABASE_URL)
    settings = Settings(back.APP_ENV, tuple(back.CORS_ORIGINS.split(",")))
    if settings.app_env != name or settings.cors_origins != (frontend,):
        raise ValueError("Incorrect APP_ENV or CORS isolation")
    if (
        public_origin(front.NEXT_PUBLIC_API_BASE_URL) != backend
        or public_origin(front.NEXT_PUBLIC_SUPABASE_URL) != supabase
    ):
        raise ValueError("Frontend and backend endpoints do not agree")
    key = back.SUPABASE_PUBLISHABLE_KEY
    if (
        not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]{1,512}", key)
        or front.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY != key
    ):
        raise ValueError("Use matching publishable keys only")
    if front.NEXT_PUBLIC_LOCAL_OPTIMIZATION != "0":
        raise ValueError("Local optimization must be disabled in hosted builds")
    if front.NEXT_PUBLIC_LOCAL_RECOMMENDATIONS != "0":
        raise ValueError("Local recommendations must be disabled in hosted builds")
    if front.NEXT_PUBLIC_ACCOUNT_ENROLLMENT not in {"0", "1"}:
        raise ValueError("Invalid account enrollment flag")
    if front.NEXT_PUBLIC_ACCOUNT_ENROLLMENT == "1" and not environment.auth_email_reviewed:
        raise ValueError("Account enrollment requires email and abuse-control review")
    preview_flag = front.NEXT_PUBLIC_PREVIEW_OPTIMIZATION
    production_flag = front.NEXT_PUBLIC_PRODUCTION_OPTIMIZATION
    queue_flag = back.HOSTED_QUEUE_API_ENABLED
    review = back.HOSTED_PRODUCTION_RELEASE_REVIEWED
    license_review = back.HOSTED_SOLVER_LICENSE_REVIEWED
    if any(
        flag not in {"0", "1"}
        for flag in (preview_flag, production_flag, queue_flag, review, license_review)
    ):
        raise ValueError("Invalid hosted optimization flag")
    if name == "production":
        if preview_flag != "0":
            raise ValueError("Preview optimization must be disabled in production")
        if production_flag != queue_flag:
            raise ValueError("Frontend and backend production optimization flags must match")
        if queue_flag == "1" and (review != "1" or license_review != "1"):
            raise ValueError("Production optimization requires release and solver license review")
    else:
        if production_flag != "0" or review != "0":
            raise ValueError("Production optimization must be disabled in preview")
        if preview_flag != queue_flag:
            raise ValueError("Frontend and backend preview optimization flags must match")
    if len({frontend, backend, supabase}) != 3:
        raise ValueError("Expected separate frontend, backend and Supabase origins")
    return frontend, backend, supabase


def validate_release(value: object) -> None:
    try:
        manifest = ReleaseManifest.model_validate(value)
    except ValidationError as exc:
        # No values, URLs, unknown field names or keys in diagnostics.
        raise ValueError("Invalid release manifest schema") from exc
    try:
        preview = validate_environment(manifest.preview, "preview")
        production = validate_environment(manifest.production, "production")
    except ValueError as exc:
        raise ValueError(str(exc)) from None
    if set(preview) & set(production):
        raise ValueError("Preview and production origins must be disjoint")
    if (
        manifest.preview.backend.SUPABASE_PUBLISHABLE_KEY
        == manifest.production.backend.SUPABASE_PUBLISHABLE_KEY
    ):
        raise ValueError("Preview and production must use distinct publishable keys")


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest field")
        result[key] = value
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.manifest.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("Manifest exceeds size limit")
        data = json.loads(raw, object_pairs_hook=unique_object)
        validate_release(data)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        parser.error("Unreadable release manifest")
    except ValueError as exc:
        parser.error(str(exc))
    print("Offline release configuration checks passed. No remote verification or deployment.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
