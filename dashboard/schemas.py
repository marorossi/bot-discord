"""Validated request models for dashboard API mutations."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

MAX_SNOWFLAKE = (1 << 63) - 1


def normalize_snowflake(value: Any, *, field_name: str = "ID") -> str | None:
    """Validate a Discord snowflake and return it as a decimal string.

    Strings are preferred end-to-end because Discord snowflakes exceed
    JavaScript's safe integer range. Integers are accepted for API clients.
    """

    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(f"{field_name} must be a Discord ID string or null.")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        if not text or not text.isdigit() or len(text) > 20:
            raise ValueError(f"{field_name} must contain only digits.")
        number = int(text)
    else:
        raise ValueError(f"{field_name} must be a Discord ID string or null.")
    if number <= 0 or number > MAX_SNOWFLAKE:
        raise ValueError(f"{field_name} is outside the valid Discord ID range.")
    return str(number)


class ModuleTogglePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class VoiceSettingsPayload(BaseModel):
    """Full replacement payload for a guild's Voice Connect configuration."""

    model_config = ConfigDict(extra="forbid")

    default_channel_id: str | None
    auto_reconnect: StrictBool
    reconnect_delay_seconds: StrictInt = Field(ge=1, le=60)
    reconnect_max_attempts: StrictInt = Field(ge=1, le=10)
    default_mute: StrictBool
    default_deafen: StrictBool

    @field_validator("default_channel_id", mode="before")
    @classmethod
    def _validate_default_channel(cls, value: Any) -> str | None:
        return normalize_snowflake(value, field_name="Default channel ID")
