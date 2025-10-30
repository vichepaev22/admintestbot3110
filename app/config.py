"""Configuration for the Telegram membership bot.

This module centralises all configuration parameters.  Values are read from
environment variables with sensible defaults where appropriate.  A
`Settings` instance can be imported anywhere in the project to access
configuration values.  The module uses pydantic's `BaseSettings` to
validate and parse environment variables.
"""

from __future__ import annotations

import os
from typing import List

from pydantic import BaseSettings, Field, validator


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    telegram_token: str = Field(..., env="TELEGRAM_TOKEN")
    admin_ids: List[int] = Field(default_factory=list, env="ADMIN_IDS")
    owner_id: int = Field(..., env="OWNER_ID")
    timezone: str = Field(default="UTC", env="TIMEZONE")
    database_url: str = Field(default="sqlite:///./bot.db", env="DATABASE_URL")
    default_duration_days: int = Field(default=30, env="DEFAULT_DURATION_DAYS")

    class Config:
        case_sensitive = False

    @validator("admin_ids", pre=True)
    def split_admin_ids(cls, v: str | List[int]) -> List[int]:
        """Parse a comma‑separated list of admin IDs into integers."""
        if isinstance(v, list):
            return v
        if not v:
            return []
        ids: List[int] = []
        for part in v.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                ids.append(int(part))
            except ValueError:
                raise ValueError(f"Invalid admin id '{part}' in ADMIN_IDS") from None
        return ids


settings = Settings()


def get_timezone() -> str:
    """Return the configured time zone string.

    Exposed as a function because pydantic will resolve it once at import
    time; using a function makes it easy to override in tests.
    """
    return settings.timezone
