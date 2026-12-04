import os
from dataclasses import dataclass
from urllib.parse import urlsplit

ENVIRONMENTS = frozenset({"local", "preview", "production"})


def origin(value: str, *, local: bool = False) -> str:
    """Require an exact browser origin, not a URL prefix or wildcard."""
    if not value or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError("Invalid origin")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
        if not host or parsed.username is not None or parsed.password is not None:
            raise ValueError("Invalid origin")
        loopback = host in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (local and loopback and parsed.scheme == "http"):
            raise ValueError("Invalid origin scheme")
        if (
            parsed.path
            or parsed.query
            or parsed.fragment
            or "*" in value
            or "\\" in value
            or (not local and loopback)
            or port == 0
        ):
            raise ValueError("Invalid origin")
        # Browsers normalize default ports and hostname casing before sending Origin.
        default_port = 443 if parsed.scheme == "https" else 80
        authority = f"[{host}]" if ":" in host else host
        if port is not None and port != default_port:
            authority += f":{port}"
        canonical = f"{parsed.scheme}://{authority}"
        if canonical != value:
            raise ValueError("Origin must be canonical")
        return canonical
    except ValueError as exc:
        raise ValueError("Invalid or noncanonical CORS origin") from exc


@dataclass(frozen=True, slots=True)
class Settings:
    app_env: str
    cors_origins: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.app_env not in ENVIRONMENTS:
            raise ValueError("APP_ENV must be local, preview or production")
        for value in self.cors_origins:
            origin(value, local=self.app_env == "local")
        if len(set(self.cors_origins)) != len(self.cors_origins):
            raise ValueError("Duplicate CORS origins")

    @classmethod
    def from_env(cls) -> "Settings":
        app_env = os.environ.get("APP_ENV", "local")
        # Cloud Run injects K_SERVICE; a missing APP_ENV must not enable local features.
        if os.environ.get("K_SERVICE") and app_env not in {"preview", "production"}:
            raise ValueError("Cloud Run requires explicit preview or production APP_ENV")
        default = "http://localhost:3000,http://127.0.0.1:3000" if app_env == "local" else ""
        raw = os.environ.get("CORS_ORIGINS", default)
        origins = tuple(value.strip() for value in raw.split(",") if value.strip())
        return cls(app_env=app_env, cors_origins=origins)
