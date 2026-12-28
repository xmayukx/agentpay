from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """All that migrations need: they should not require the API keys."""

    model_config = SettingsConfigDict(
        env_prefix="SHOP_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,  # a startup error must not print the keys
    )

    database_url: str = "postgresql+asyncpg://agentpay:agentpay@localhost:5435/shop"


class Settings(DatabaseSettings):
    """Every value is read from SHOP_... variables. The keys have no default on purpose."""

    # The agent's side may browse and fill carts.
    agent_key: SecretStr = Field(min_length=16)
    # Only the Guard may lock a price and mark an order paid.
    guard_key: SecretStr = Field(min_length=16)

    @model_validator(mode="after")
    def keys_differ(self):
        if self.agent_key.get_secret_value() == self.guard_key.get_secret_value():
            raise ValueError("SHOP_AGENT_KEY and SHOP_GUARD_KEY must differ")
        return self
