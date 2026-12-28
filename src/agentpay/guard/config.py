from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GUARD_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: str = "postgresql+asyncpg://agentpay:guard-local-only@localhost:5436/guard"


class Settings(DatabaseSettings):
    session_hours: int = Field(default=12, ge=1, le=24 * 7)
    # Wrong passwords from one client for one account before it is paused, and for how long.
    # Counted per client so that a stranger cannot lock the owner out.
    login_attempts: int = Field(default=5, ge=1)
    login_pause_seconds: int = Field(default=60, ge=1)
    # New accounts from one client within that same window.
    signup_attempts: int = Field(default=10, ge=1)


class AgentSettings(DatabaseSettings):
    """For the checkout app. The keys have no default on purpose."""

    agent_key: SecretStr = Field(min_length=16)  # what the agent presents to the Guard
    shop_key: SecretStr = Field(min_length=16)  # the Shop's guard key
    shop_id: str = "demo-shop"  # the name mandates use for it
    shop_url: str = "http://localhost:8100"
    opa_url: str = "http://localhost:8181"
