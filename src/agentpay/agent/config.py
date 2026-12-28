from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Keys(BaseSettings):
    """All the agent holds: a key to fill carts and a key to ask for a checkout."""

    # Only the names given below are read, and errors never repeat a value: two are keys.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    shop_url: str = Field("http://localhost:8100", validation_alias="AGENT_SHOP_URL")
    shop_key: SecretStr = Field(validation_alias="SHOP_AGENT_KEY", min_length=16)
    guard_url: str = Field("http://localhost:8201", validation_alias="AGENT_GUARD_URL")
    guard_key: SecretStr = Field(validation_alias="GUARD_AGENT_KEY", min_length=16)


class ToolSettings(Keys):
    # Chosen by the user, never by the model.
    mandate_id: str = Field(validation_alias="AGENT_MANDATE_ID", pattern=r"^mnd_[0-9a-f]{32}$")


class ModelSettings(Keys):
    """The model that chooses among the tools."""

    # Left unset, the SDK finds a sign-in made with `ant auth login`.
    api_key: SecretStr | None = Field(None, validation_alias="ANTHROPIC_API_KEY")
    model: str = Field("claude-haiku-5-5", validation_alias="AGENT_MODEL")


class ChatSettings(ModelSettings, ToolSettings):
    """For the terminal chat."""


class WebSettings(ModelSettings):
    """For the chat server. Each request's ticket says which mandate to use."""

    ticket_key: SecretStr = Field(validation_alias="GUARD_TICKET_KEY", min_length=32)
    messages_per_hour: int = Field(60, validation_alias="AGENT_MESSAGES_PER_HOUR", ge=1)
