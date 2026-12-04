import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_local_jobs import fixture

from app.api.trips import create_trips_router
from app.core.config import Settings
from app.main import create_app
from app.services.auth.supabase import SupabaseAuth
from app.services.billing.entitlements import resolve_entitlement
from app.services.billing.local_test_grants import LocalTestGrantStore, configured_test_grants, main
from app.services.optimization.local_jobs import LocalJobStore
from app.services.persistence.trips import TripStore


def test_local_grant_persists_and_is_scoped_expiring_and_revocable(tmp_path: Path) -> None:
    store = LocalTestGrantStore(tmp_path / "test-grants.sqlite")
    owner, trip = uuid4(), uuid4()
    assert store.grants_for(owner, trip) == ()
    expires = store.grant(owner, trip, minutes=60)
    reopened = LocalTestGrantStore(store.path)
    grants = reopened.grants_for(owner, trip)
    assert len(grants) == 1
    assert grants[0].valid_until == expires
    assert resolve_entitlement(owner, trip, grants, now=datetime.now(UTC)).max_plans == 3
    assert reopened.grants_for(owner, uuid4()) == ()
    assert reopened.grants_for(uuid4(), trip) == ()
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute(
            "UPDATE test_grants SET valid_until=?",
            ((datetime.now(UTC) - timedelta(seconds=1)).timestamp(),),
        )
    assert reopened.grants_for(owner, trip) == ()
    reopened.grant(owner, trip, minutes=1)
    store.revoke(owner, trip)
    assert reopened.grants_for(owner, trip) == ()
    with pytest.raises(ValueError, match="duration"):
        store.grant(owner, trip, minutes=1441)


def test_explicit_local_configuration_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "test-grants.sqlite"
    monkeypatch.setenv("LOCAL_TEST_GRANTS_DB", str(path))
    monkeypatch.setenv("LOCAL_OPTIMIZATION_DB", str(tmp_path / "jobs.sqlite"))
    monkeypatch.delenv("APP_ENV", raising=False)
    assert configured_test_grants() is None
    monkeypatch.setenv("APP_ENV", "production")
    assert configured_test_grants() is None
    assert not path.exists()
    with TestClient(create_app(Settings("production", ()))) as client:
        assert client.get(f"/api/v1/trips/{uuid4()}/optimization-entitlement").status_code == 404
    assert not path.exists()
    monkeypatch.setenv("APP_ENV", "local")
    owner, trip = uuid4(), uuid4()
    args = ["--owner", str(owner), "--trip", str(trip)]
    assert main(["grant", *args, "--minutes", "60"]) == 0
    store = configured_test_grants()
    assert store is not None and store.grants_for(owner, trip)
    assert main(["revoke", *args]) == 0
    assert store.grants_for(owner, trip) == ()
    # Even an explicitly set local grant path cannot enable optimization in production.
    with TestClient(create_app(Settings("production", ()))) as client:
        assert client.get(f"/api/v1/trips/{trip}/optimization-entitlement").status_code == 404


def test_persistent_test_grant_controls_job_creation(tmp_path: Path) -> None:
    owner, other, trip = uuid4(), uuid4(), uuid4()
    draft, request = fixture()
    store = LocalTestGrantStore(tmp_path / "test-grants.sqlite")
    jobs = LocalJobStore(tmp_path / "jobs.sqlite")

    def verify(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        identity = owner if headers["Authorization"] == "Bearer owner" else other
        return {"id": str(identity), "role": "authenticated", "is_anonymous": False}

    def rows(
        method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        filters = parse_qs(urlsplit(url).query)
        if (
            headers["Authorization"] != "Bearer owner"
            or filters["id"] != [f"eq.{trip}"]
            or filters["owner_id"] != [f"eq.{owner}"]
        ):
            return []
        return [
            {
                "id": str(trip),
                "owner_id": str(owner),
                "revision": 1,
                "draft": draft.model_dump(mode="json"),
            }
        ]

    auth = SupabaseAuth("https://fixture.example", "sb_publishable_test", getter=verify)
    trips = TripStore("https://fixture.example", "sb_publishable_test", request=rows)
    app = FastAPI()
    app.include_router(
        create_trips_router(lambda: (auth, trips), jobs=jobs, grant_source=store.grants_for)
    )
    base = f"/api/v1/trips/{trip}"
    token = {"Authorization": "Bearer owner"}
    stranger = {"Authorization": "Bearer other"}
    payload = request.model_copy(update={"requested_plans": 3}).model_dump(mode="json")
    with TestClient(app) as client:
        access = base + "/optimization-entitlement"
        path = base + "/optimization-jobs"
        assert client.get(access, headers=token).json()["max_plans"] == 1
        assert client.post(path, headers=token, json=payload).status_code == 403
        store.grant(owner, uuid4(), minutes=60)
        store.grant(other, trip, minutes=60)
        assert client.get(access, headers=token).json()["max_plans"] == 1
        assert client.get(access, headers=stranger).status_code == 404
        store.grant(owner, trip, minutes=60)
        assert client.get(access, headers=token).json()["max_plans"] == 3
        created = client.post(path, headers=token, json=payload)
        assert created.status_code == 202
        assert created.json()["requested_plans"] == 3
        store.revoke(owner, trip)
        assert client.get(access, headers=token).json()["max_plans"] == 1
        assert client.post(path, headers=token, json=payload).status_code == 403
        assert client.get(path, headers=token).json() == created.json()
