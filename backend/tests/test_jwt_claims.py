import base64
import json
from io import BytesIO
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

import pytest

from app.services.auth.supabase import InvalidCredentials, SupabaseAuth
from app.services.persistence.trips import TripStore

PROJECT = "https://fixture.example"
USER = uuid4()
NOW = 2_000_000_000


def segment(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def jwt(payload: dict[str, Any], algorithm: str = "HS256") -> str:
    header = segment(json.dumps({"alg": algorithm, "typ": "JWT"}).encode())
    encoded = segment(json.dumps(payload).encode())
    return header + "." + encoded + "." + segment(b"fixture-signature")


def claims() -> dict[str, Any]:
    return {
        "iss": PROJECT + "/auth/v1",
        "aud": "authenticated",
        "exp": NOW + 60,
        "sub": str(USER),
        "role": "authenticated",
        "is_anonymous": False,
    }


class AuthServer:
    def __init__(self, identity: str = str(USER), *, reject: bool = False) -> None:
        self.identity = identity
        self.reject = reject
        self.calls = 0
        self.expected: str | None = None

    def open(self, req: Request, timeout: float) -> BytesIO:
        self.calls += 1
        assert req.full_url == PROJECT + "/auth/v1/user"
        if self.expected is not None:
            assert req.get_header("Authorization") == "Bearer " + self.expected
        if self.reject:
            raise HTTPError(req.full_url, 401, "fixture rejected signature", {}, None)
        data = {"id": self.identity, "role": "authenticated", "is_anonymous": False}
        return BytesIO(json.dumps(data).encode())


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> AuthServer:
    server = AuthServer()
    monkeypatch.setattr("app.services.auth.supabase.time", lambda: NOW)
    monkeypatch.setattr("app.services.auth.supabase.build_opener", lambda *_: server)
    return server


def test_claims_and_online_signature_verification_are_both_required(server: AuthServer) -> None:
    token = jwt(claims())
    server.expected = token
    auth = SupabaseAuth(PROJECT, "sb_publishable_fixture")
    assert auth.verify(token).id == USER
    assert server.calls == 1
    server.reject = True
    with pytest.raises(InvalidCredentials):
        auth.verify(token)
    assert server.calls == 2


@pytest.mark.parametrize(
    "patch",
    [
        {"iss": "https://different.example/auth/v1"},
        {"iss": None},
        {"aud": "anon"},
        {"aud": ["authenticated", "other"]},
        {"aud": None},
        {"exp": NOW},
        {"exp": NOW - 1},
        {"exp": True},
        {"exp": str(NOW + 60)},
        {"exp": None},
        {"nbf": NOW + 1},
        {"role": "service_role"},
        {"is_anonymous": True},
        {"sub": "not-a-uuid"},
    ],
)
def test_invalid_claims_are_rejected_before_network(
    server: AuthServer, patch: dict[str, Any]
) -> None:
    token = jwt(claims() | patch)
    with pytest.raises(InvalidCredentials):
        SupabaseAuth(PROJECT, "sb_publishable_fixture").verify(token)
    assert server.calls == 0


def test_wrong_subject_and_expiry_during_request_are_rejected(
    server: AuthServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = SupabaseAuth(PROJECT, "sb_publishable_fixture")
    token = jwt(claims())
    server.identity = str(uuid4())
    with pytest.raises(InvalidCredentials):
        auth.verify(token)
    server.identity = str(USER)
    times = iter([NOW, NOW + 60])
    monkeypatch.setattr("app.services.auth.supabase.time", lambda: next(times))
    with pytest.raises(InvalidCredentials):
        auth.verify(token)


def test_invalid_jwt_shape_never_reaches_auth(server: AuthServer) -> None:
    good = jwt(claims())
    header, payload, _ = good.split(".")
    duplicate = segment(b'{"exp":1,"exp":2}')
    bad = [
        jwt(claims(), "none"),
        f"{header}.{payload}.",
        "bad.token",
        f"{header}.{duplicate}.c2ln",
        "a" * 16385,
    ]
    for token in bad:
        with pytest.raises(InvalidCredentials):
            SupabaseAuth(PROJECT, "sb_publishable_fixture").verify(token)
    assert server.calls == 0


@pytest.mark.parametrize("constructor", [SupabaseAuth, TripStore])
def test_privileged_keys_are_never_accepted(constructor: Any) -> None:
    for key in ["sb_secret_fixture", jwt({"role": "service_role"}), "random"]:
        for url in (PROJECT, "http://127.0.0.1:54321"):
            with pytest.raises(ValueError, match="publishable"):
                constructor(url, key)
    anon = jwt({"role": "anon"})
    with pytest.raises(ValueError, match="publishable"):
        constructor(PROJECT, anon)
    constructor("http://127.0.0.1:54321", anon)
