"""Verify user access tokens against the configured Supabase Auth server."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID


class InvalidCredentials(RuntimeError):
    pass


class AuthUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        return None


UserGetter = Callable[[str, dict[str, str], float], dict[str, Any]]


def get_user(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    try:
        opener = build_opener(NoRedirect())
        with opener.open(Request(url, headers=headers), timeout=timeout) as response:
            raw = response.read(262145)
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise InvalidCredentials("invalid or expired access token") from exc
        raise AuthUnavailable("auth server rejected request") from exc
    except (URLError, OSError) as exc:
        raise AuthUnavailable("auth server unavailable") from exc
    if len(raw) > 262144:
        raise AuthUnavailable("auth response too large")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise AuthUnavailable("invalid auth response") from exc
    if not isinstance(data, dict):
        raise AuthUnavailable("invalid auth response")
    return data


class SupabaseAuth:
    def __init__(
        self,
        url: str,
        publishable_key: str,
        *,
        getter: UserGetter = get_user,
        timeout: float = 5,
    ) -> None:
        parsed = urlsplit(url)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname
            or (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("invalid Supabase project URL")
        if not publishable_key or publishable_key.startswith("sb_secret_") or timeout <= 0:
            raise ValueError("a publishable key and positive timeout are required")
        self._url = url.rstrip("/") + "/auth/v1/user"
        self._key = publishable_key
        self._getter = getter
        self._timeout = timeout

    def verify(self, token: str) -> AuthenticatedUser:
        if not token or len(token) > 16384 or any(char.isspace() for char in token):
            raise InvalidCredentials("invalid bearer token")
        data = self._getter(
            self._url,
            {"apikey": self._key, "Authorization": f"Bearer {token}", "Accept": "application/json"},
            self._timeout,
        )
        # Auth server, not unverified JWT claims or user_metadata, is the source of identity.
        if data.get("role") != "authenticated" or data.get("is_anonymous") is not False:
            raise InvalidCredentials("a signed-in non-anonymous user is required")
        try:
            user_id = UUID(data["id"])
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise AuthUnavailable("invalid user identity from auth server") from exc
        return AuthenticatedUser(user_id)
