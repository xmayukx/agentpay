import base64

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GUARD_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: str = "postgresql+asyncpg://agentpay:guard-local-only@localhost:5436/guard"


class AuditSettings(DatabaseSettings):
    # 32 random bytes in base64 (openssl rand -base64 32). Signs the audit checkpoints.
    audit_key: SecretStr
    audit_file: str = "audit-checkpoints.jsonl"

    @field_validator("audit_key")
    @classmethod
    def thirty_two_bytes(cls, value: SecretStr) -> SecretStr:
        try:
            raw = base64.b64decode(value.get_secret_value(), validate=True)
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise ValueError("must be 32 bytes in base64")
        return value


class Settings(AuditSettings):
    session_hours: int = Field(default=12, ge=1, le=24 * 7)
    # Wrong passwords from one client for one account before it is paused, and for how long.
    # Counted per client so that a stranger cannot lock the owner out.
    login_attempts: int = Field(default=5, ge=1)
    login_pause_seconds: int = Field(default=60, ge=1)
    # New accounts from one client within that same window.
    signup_attempts: int = Field(default=10, ge=1)


class AgentSettings(AuditSettings):
    """For the checkout app. The keys have no default on purpose."""

    agent_key: SecretStr = Field(min_length=16)  # what the agent presents to the Guard
    shop_key: SecretStr = Field(min_length=16)  # the Shop's guard key
    shop_id: str = "demo-shop"  # the name mandates use for it
    shop_url: str = "http://localhost:8100"
    opa_url: str = "http://localhost:8181"
    conduit_url: str = "http://localhost:8000"
    conduit_key: SecretStr = Field(min_length=16)  # a Conduit key with write scope
    conduit_provider: str | None = None  # None or empty lets Conduit choose

    @model_validator(mode="after")
    def keys_differ(self):
        # Otherwise the agent's key would have the Guard's powers in the Shop.
        others = (self.shop_key.get_secret_value(), self.conduit_key.get_secret_value())
        if self.agent_key.get_secret_value() in others:
            raise ValueError("the agent key must be different from the Shop's and Conduit's")
        return self
