"""Verify user access tokens against the configured Supabase Auth server."""

import base64
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from time import time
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


# Inspect bounded JWT fields without attempting cryptographic verification.
# Only the configured Auth server may accept the original signature.
def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JWT field")
        result[key] = value
    return result


def decode_segment(segment: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        raise ValueError("Invalid JWT encoding")
    return base64.b64decode(segment + "=" * (-len(segment) % 4), altchars=b"-_", validate=True)


def jwt_fields(token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not token or len(token) > 16384:
        raise ValueError("Invalid JWT length")
    header, payload, signature = token.split(".")
    decode_segment(signature)
    h = json.loads(decode_segment(header).decode("utf-8"), object_pairs_hook=unique_object)
    p = json.loads(decode_segment(payload).decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(h, dict) or not isinstance(p, dict):
        raise ValueError("Invalid JWT fields")
    if h.get("alg") not in ("HS256", "ES256", "RS256"):
        raise ValueError("Unsupported JWT algorithm")
    return h, p


def validate_publishable_key(key: str, *, local: bool) -> None:
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]{1,512}", key):
        return
    # Local CLI compatibility only; never accept a legacy service-role key.
    if local:
        try:
            header, payload = jwt_fields(key)
            if (
                header["alg"] == "HS256"
                and payload.get("role") == "anon"
                and not payload.get("sub")
            ):
                return
        except (ValueError, RecursionError):
            pass
    raise ValueError("A publishable key is required")


def checked_claims(token: str, issuer: str) -> UUID:
    """Reject unsuitable claims. This is not a signature verification function."""
    try:
        _, claims = jwt_fields(token)
        audience = claims.get("aud")
        expires = claims.get("exp")
        not_before = claims.get("nbf")
        now = time()
        if (
            claims.get("iss") != issuer
            or audience not in ("authenticated", ["authenticated"])
            or type(expires) is not int
            or expires <= now
            or (not_before is not None and (type(not_before) is not int or not_before > now))
            or claims.get("role") != "authenticated"
            or claims.get("is_anonymous") is not False
        ):
            raise ValueError("Invalid access token claims")
        subject = claims.get("sub")
        if not isinstance(subject, str):
            raise ValueError("Invalid JWT subject")
        return UUID(subject)
    except (ValueError, RecursionError) as exc:
        raise InvalidCredentials("invalid or expired access token") from exc


# The injectable getter represents the complete trusted verification boundary.
# Production always uses get_user below.
UserGetter = Callable[[str, dict[str, str], float], dict[str, Any]]


def get_user(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    token = headers["Authorization"].removeprefix("Bearer ")
    issuer = url.removesuffix("/user")
    subject = checked_claims(token, issuer)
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
    # Auth has accepted the original token. Recheck expiry after the network
    # call and bind the verified response to the JWT subject.
    if checked_claims(token, issuer) != subject:
        raise InvalidCredentials("access token subject changed")
    try:
        identity = UUID(data["id"])
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise AuthUnavailable("invalid user identity from auth server") from exc
    if identity != subject:
        raise InvalidCredentials("auth identity does not match JWT subject")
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
        validate_publishable_key(publishable_key, local=local)
        if timeout <= 0:
            raise ValueError("positive timeout is required")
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
