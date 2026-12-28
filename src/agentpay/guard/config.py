from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GUARD_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: str = "postgresql+asyncpg://agentpay:agentpay@localhost:5436/guard"


class Settings(DatabaseSettings):
    session_hours: int = Field(default=12, ge=1, le=24 * 7)
    # Wrong passwords for one account before it is paused, and for how long.
    login_attempts: int = Field(default=5, ge=1)
    login_pause_seconds: int = Field(default=60, ge=1)
