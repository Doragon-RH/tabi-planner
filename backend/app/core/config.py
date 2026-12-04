import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    app_env: str
    cors_origins: tuple[str, ...]

    @classmethod
    def from_env(cls) -> "Settings":
        app_env = os.environ.get("APP_ENV", "local")
        default = "http://localhost:3000,http://127.0.0.1:3000" if app_env == "local" else ""
        raw = os.environ.get("CORS_ORIGINS", default)
        origins = tuple(origin.strip() for origin in raw.split(",") if origin.strip())
        if "*" in origins:
            raise ValueError("Wildcard CORS origins are not permitted")
        return cls(app_env=app_env, cors_origins=origins)
