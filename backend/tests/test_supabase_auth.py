from typing import Any
from uuid import uuid4

import pytest

from app.services.auth.supabase import (
    AuthUnavailable,
    InvalidCredentials,
    SupabaseAuth,
)


def test_identity_is_verified_by_configured_server() -> None:
    user = uuid4()
    other = uuid4()

    def get(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
        assert url == "https://project.example/auth/v1/user"
        assert headers["Authorization"] == "Bearer access-token"
        assert headers["apikey"] == "sb_publishable_fixture"
        assert timeout == 5
        return {
            "id": str(user),
            "role": "authenticated",
            "is_anonymous": False,
            "user_metadata": {"id": str(other), "role": "admin"},
        }

    auth = SupabaseAuth("https://project.example", "sb_publishable_fixture", getter=get)
    assert auth.verify("access-token").id == user


@pytest.mark.parametrize(
    "data",
    [
        {"role": "authenticated", "is_anonymous": True},
        {"role": "anon", "is_anonymous": False},
        {"role": "service_role", "is_anonymous": False},
    ],
)
def test_anonymous_and_privileged_tokens_rejected(data: dict[str, Any]) -> None:
    auth = SupabaseAuth(
        "https://project.example", "sb_publishable_fixture", getter=lambda *_: data
    )
    with pytest.raises(InvalidCredentials):
        auth.verify("access-token")


def test_invalid_server_identity_is_not_accepted() -> None:
    auth = SupabaseAuth(
        "https://project.example",
        "sb_publishable_fixture",
        getter=lambda *_: {"id": "invalid", "role": "authenticated", "is_anonymous": False},
    )
    with pytest.raises(AuthUnavailable):
        auth.verify("access-token")


def test_reject_unsafe_inputs() -> None:
    with pytest.raises(ValueError):
        SupabaseAuth("http://project.example", "sb_publishable_fixture")
    with pytest.raises(ValueError):
        SupabaseAuth("https://project.example", "sb_secret_fixture")
    auth = SupabaseAuth("http://localhost:54321", "sb_publishable_fixture")
    with pytest.raises(InvalidCredentials):
        auth.verify("token\nother")
