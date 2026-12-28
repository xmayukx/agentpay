from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ToolSettings(BaseSettings):
    """All the agent holds: a key to fill carts and a key to ask for a checkout."""

    # Only the names given below are read, and errors never repeat a value: two are keys.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    shop_url: str = Field("http://localhost:8100", validation_alias="AGENT_SHOP_URL")
    shop_key: SecretStr = Field(validation_alias="SHOP_AGENT_KEY", min_length=16)
    guard_url: str = Field("http://localhost:8201", validation_alias="AGENT_GUARD_URL")
    guard_key: SecretStr = Field(validation_alias="GUARD_AGENT_KEY", min_length=16)
    # Chosen by the user, never by the model.
    mandate_id: str = Field(validation_alias="AGENT_MANDATE_ID", pattern=r"^mnd_[0-9a-f]{32}$")
