"""Exercise real local Auth + PostgREST + FastAPI, never a hosted project."""

import base64
import json
import os
import secrets
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.main import create_app
from scripts.billing_api_integration import exercise_ledger
from scripts.queue_integration import exercise_queue


def check(response: httpx.Response, status: int | tuple[int, ...], label: str) -> None:
    expected = (status,) if isinstance(status, int) else status
    if response.status_code not in expected:
        # Never print auth response payloads, credentials, or tokens.
        raise RuntimeError(f"{label}: unexpected HTTP status {response.status_code}")


def main() -> None:
    if not (
        len(sys.argv) == 2
        or (len(sys.argv) == 3 and sys.argv[2] == "--solver-fixture")
        or (len(sys.argv) == 4 and sys.argv[2] == "--regional-solver")
    ):
        raise SystemExit(
            "Pass a local Supabase status JSON file [--solver-fixture | --regional-solver DIR]"
        )
    status = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    env = status.get("env", status)
    url = env["API_URL"].rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Integration test requires loopback Supabase")
    publishable = env.get("PUBLISHABLE_KEY") or env.get("ANON_KEY")
    service_role = env.get("SERVICE_ROLE_KEY")
    secret = env.get("SECRET_KEY")
    if not publishable or not (secret or service_role):
        raise RuntimeError("Missing disposable local keys")
    admin = {"apikey": secret or service_role}
    if not secret:
        admin["Authorization"] = "Bearer " + service_role
    os.environ["SUPABASE_URL"] = url
    os.environ["SUPABASE_PUBLISHABLE_KEY"] = publishable
    os.environ["APP_ENV"] = "local"

    users: list[str] = []
    with httpx.Client(base_url=url, timeout=20, follow_redirects=False, trust_env=False) as http:
        try:

            def signup() -> dict[str, str]:
                email = f"test-{uuid4().hex}@example.test"
                password = secrets.token_urlsafe(24) + "Aa1!"
                created = http.post(
                    "/auth/v1/admin/users",
                    headers=admin,
                    json={"email": email, "password": password, "email_confirm": True},
                )
                check(created, (200, 201), "local test user creation")
                user_id = created.json()["id"]
                users.append(user_id)
                login = http.post(
                    "/auth/v1/token?grant_type=password",
                    headers={"apikey": publishable},
                    json={"email": email, "password": password},
                )
                check(login, 200, "password login")
                data = login.json()
                assert data["user"]["id"] == user_id
                return {
                    "id": user_id,
                    "access": data["access_token"],
                    "refresh": data["refresh_token"],
                }

            one, two = signup(), signup()
            h1 = {"Authorization": "Bearer " + one["access"]}
            h2 = {"Authorization": "Bearer " + two["access"]}
            with TestClient(create_app()) as api:
                check(api.get("/api/v1/account/me"), 401, "anonymous API access")
                current = api.get("/api/v1/account/me", headers=h1)
                check(current, 200, "real Auth token verification")
                assert current.json()["id"] == one["id"]
                check(
                    api.get("/api/v1/account/me", headers={"Authorization": "Bearer invalid"}),
                    401,
                    "invalid access token",
                )
                # Change a signature character, not a padding bit. The payload
                # still passes the local checks; real Auth must reject the token.
                header, payload, signature = one["access"].split(".")
                bad_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
                tampered = f"{header}.{payload}.{bad_signature}"
                check(
                    api.get("/api/v1/account/me", headers={"Authorization": "Bearer " + tampered}),
                    401,
                    "tampered signature rejected by real Auth",
                )
                claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
                assert claims["iss"] == url + "/auth/v1"
                # Real issued JWT, simulated API time at the expiry boundary.
                with patch("app.services.auth.supabase.time", return_value=claims["exp"]):
                    check(api.get("/api/v1/account/me", headers=h1), 401, "expiry boundary")
                created = api.post("/api/v1/trips", headers=h1, json={"title": "Local fixture"})
                check(created, 201, "create trip through FastAPI and PostgREST")
                record = created.json()
                assert record["owner_id"] == one["id"] and record["revision"] == 1
                path = "/api/v1/trips/" + record["id"]
                check(api.get(path, headers=h1), 200, "owner can read")
                check(api.get(path, headers=h2), 404, "other user cannot read")
                update = {"revision": 1, "draft": {"title": "Updated fixture"}}
                check(api.patch(path, headers=h2, json=update), 409, "other user cannot update")
                check(api.delete(path + "?revision=1", headers=h2), 409, "other user cannot delete")
                changed = api.patch(path, headers=h1, json=update)
                check(changed, 200, "owner can update")
                assert changed.json()["revision"] == 2
                check(api.patch(path, headers=h1, json=update), 409, "stale revision rejected")
                # Direct Data API checks RLS independently of the API's owner filter.
                raw = http.get(
                    "/rest/v1/trips",
                    headers={"apikey": publishable, **h2},
                    params={"id": "eq." + record["id"], "select": "id"},
                )
                check(raw, 200, "direct RLS read")
                assert raw.json() == []
                check(api.delete(path + "?revision=2", headers=h1), 204, "owner can delete")
                check(api.get(path, headers=h1), 404, "deleted trip is absent")

            exercise_queue(env["DB_URL"], h1, h2, one["id"])
            if os.environ.get("GITHUB_ACTIONS") == "true" and len(sys.argv) == 2:
                exercise_ledger(env["DB_URL"], h1, h2, one["id"])
            if len(sys.argv) == 3:
                from scripts.queue_paid_integration import exercise_paid_comparison
                from scripts.queue_solver_integration import exercise_solver

                exercise_solver(env["DB_URL"], h1, one["id"])
                exercise_paid_comparison(env["DB_URL"], h2, h1, two["id"], one["id"])
            if len(sys.argv) == 4:
                from scripts.regional_solver import exercise_regional_solver

                exercise_regional_solver(env["DB_URL"], h1, one["id"], Path(sys.argv[3]))

            logout = http.post("/auth/v1/logout?scope=local", headers={"apikey": publishable, **h1})
            check(logout, (200, 204), "logout")
            refreshed = http.post(
                "/auth/v1/token?grant_type=refresh_token",
                headers={"apikey": publishable},
                json={"refresh_token": one["refresh"]},
            )
            check(refreshed, (400, 401, 403), "logged-out refresh token rejected")
            # Existing access JWTs can remain valid until expiry; do not claim immediate revocation.
            print("Real local Auth, PostgREST, CRUD, RLS, revision and logout checks passed")
        finally:
            for user_id in users:
                http.delete("/auth/v1/admin/users/" + user_id, headers=admin)


if __name__ == "__main__":
    main()
