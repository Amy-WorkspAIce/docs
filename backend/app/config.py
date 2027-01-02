"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    data_dir: Path = Path("/data")

    api_key: str | None = None

    hub_secret: str | None = None

    ai_url: str | None = None
    ai_key: str | None = None
    directory_url: str | None = None
    directory_key: str | None = None
    calendar_url: str | None = None
    calendar_key: str | None = None

    trash_days: int = 30

    static_dir: Path = Path("/app/static")


@lru_cache
def get_settings() -> Settings:
    return Settings()
