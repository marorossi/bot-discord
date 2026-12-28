"""Application configuration loaded from environment variables and ``.env``.

Environment variables always take precedence over values in the ``.env`` file.
Only the public OAuth client id may ever be sent to the browser; every other
credential in this module stays on the server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from dotenv import dotenv_values

APP_NAME = "Discord Management"
APP_VERSION = "0.1.0"
BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"

_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(ValueError):
    """Raised when a configuration value is present but invalid."""


def _read_bool(env: Mapping[str, Any], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    value = str(raw).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be a boolean value (true/false).")


def _read_int(
    env: Mapping[str, Any],
    name: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        value = default
    else:
        try:
            value = int(str(raw).strip())
        except ValueError as exc:
            raise ConfigError(f"{name} must be an integer.") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}.")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be at most {maximum}.")
    return value


def _read_optional_int(env: Mapping[str, Any], name: str) -> int | None:
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = int(str(raw).strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a numeric Discord ID.") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be a positive Discord ID.")
    return value


def _read_text(env: Mapping[str, Any], name: str, default: str = "") -> str:
    raw = env.get(name)
    if raw is None:
        return default
    return str(raw).strip()


def _resolve_path(raw: str, base_dir: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    base_dir: Path
    discord_token: str
    discord_client_id: str
    discord_client_secret: str
    discord_redirect_uri: str
    dashboard_base_url: str
    dashboard_host: str
    dashboard_port: int
    dashboard_secret_key: str
    session_cookie_name: str
    session_hours: int
    cookie_secure: bool
    database_path: Path
    log_dir: Path
    backup_dir: Path
    backup_interval_hours: int
    backup_keep: int
    log_level: str
    auto_sync_commands: bool
    dev_guild_id: int | None
    app_name: str = APP_NAME
    app_version: str = APP_VERSION

    @property
    def bot_configured(self) -> bool:
        return bool(self.discord_token)

    @property
    def oauth_configured(self) -> bool:
        client_id_ok = self.discord_client_id.isdigit()
        secret_key_ok = len(self.dashboard_secret_key) >= 32
        return bool(
            self.discord_client_id
            and client_id_ok
            and self.discord_client_secret
            and self.discord_redirect_uri
            and secret_key_ok
        )

    @property
    def secrets(self) -> tuple[str, ...]:
        """Values that must never appear in log output."""

        candidates = (
            self.discord_token,
            self.discord_client_secret,
            self.dashboard_secret_key,
        )
        return tuple(value for value in candidates if len(value) >= 8)

    def public_invite_url(self, permissions: int = 3230720) -> str | None:
        """Return a bot invite URL when the client id is a valid snowflake.

        The default permission value covers Phase 1 needs: View Channel, Send
        Messages, Embed Links, Read Message History, Connect and Speak.
        """

        if not self.discord_client_id.isdigit():
            return None
        return (
            "https://discord.com/oauth2/authorize"
            f"?client_id={self.discord_client_id}"
            f"&permissions={int(permissions)}"
            "&integration_type=0"
            "&scope=bot%20applications.commands"
        )


def _load_env(
    env_file: str | os.PathLike[str] | None,
) -> tuple[dict[str, str], dict[str, str]]:
    path = Path(env_file) if env_file is not None else ENV_PATH
    file_values: dict[str, str] = {}
    if path.exists():
        for key, value in dotenv_values(path).items():
            if value is not None:
                file_values[key] = value
    # Process environment variables win over the .env file.
    merged = dict(file_values)
    for key in (
        "DISCORD_TOKEN",
        "DISCORD_CLIENT_ID",
        "DISCORD_CLIENT_SECRET",
        "DISCORD_REDIRECT_URI",
        "DISCORD_GUILD_ID",
        "DASHBOARD_BASE_URL",
        "DASHBOARD_HOST",
        "DASHBOARD_PORT",
        "SERVER_PORT",
        "PORT",
        "DASHBOARD_SECRET_KEY",
        "DASHBOARD_COOKIE_SECURE",
        "DASHBOARD_SESSION_COOKIE",
        "DASHBOARD_SESSION_HOURS",
        "DATABASE_PATH",
        "LOG_DIR",
        "BACKUP_DIR",
        "BACKUP_INTERVAL_HOURS",
        "BACKUP_KEEP",
        "LOG_LEVEL",
        "BOT_AUTO_SYNC_COMMANDS",
    ):
        if key in os.environ:
            merged[key] = os.environ[key]
    return merged, file_values


def _resolve_dashboard_port(file_values: Mapping[str, Any]) -> int:
    """Resolve the HTTP port with Wispbyte/container env vars supported.

    Priority:
    1. Process env: ``DASHBOARD_PORT`` -> ``SERVER_PORT`` -> ``PORT``
    2. ``.env`` file: ``DASHBOARD_PORT`` -> ``SERVER_PORT`` -> ``PORT``
    3. Fallback: ``8000``
    """

    candidates = (
        (os.environ, "DASHBOARD_PORT"),
        (os.environ, "SERVER_PORT"),
        (os.environ, "PORT"),
        (file_values, "DASHBOARD_PORT"),
        (file_values, "SERVER_PORT"),
        (file_values, "PORT"),
    )
    for source, key in candidates:
        raw = source.get(key)
        if raw is not None and str(raw).strip() != "":
            return _read_int(source, key, 8000, minimum=1, maximum=65535)
    return 8000


def load_settings(env_file: str | os.PathLike[str] | None = None) -> Settings:
    """Build :class:`Settings` from ``.env`` and process environment variables."""

    env, file_values = _load_env(env_file)

    dashboard_host = _read_text(env, "DASHBOARD_HOST", "0.0.0.0")
    dashboard_port = _resolve_dashboard_port(file_values)

    dashboard_base_url = _read_text(
        env, "DASHBOARD_BASE_URL", f"http://127.0.0.1:{dashboard_port}"
    ).rstrip("/")
    if not (
        dashboard_base_url.startswith("http://")
        or dashboard_base_url.startswith("https://")
    ):
        raise ConfigError(
            "DASHBOARD_BASE_URL must start with http:// or https:// (no trailing slash needed)."
        )

    redirect_uri = _read_text(
        env, "DISCORD_REDIRECT_URI", f"{dashboard_base_url}/auth/callback"
    )
    if not (
        redirect_uri.startswith("http://") or redirect_uri.startswith("https://")
    ):
        raise ConfigError("DISCORD_REDIRECT_URI must be a full http(s) URL.")

    cookie_secure_default = dashboard_base_url.startswith("https://")
    cookie_secure = _read_bool(env, "DASHBOARD_COOKIE_SECURE", cookie_secure_default)

    log_level = _read_text(env, "LOG_LEVEL", "INFO").upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigError(
            "LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL."
        )

    client_id = _read_text(env, "DISCORD_CLIENT_ID")
    if client_id and not client_id.isdigit():
        raise ConfigError("DISCORD_CLIENT_ID must contain only digits.")

    base_dir = BASE_DIR
    return Settings(
        base_dir=base_dir,
        discord_token=_read_text(env, "DISCORD_TOKEN"),
        discord_client_id=client_id,
        discord_client_secret=_read_text(env, "DISCORD_CLIENT_SECRET"),
        discord_redirect_uri=redirect_uri,
        dashboard_base_url=dashboard_base_url,
        dashboard_host=dashboard_host,
        dashboard_port=dashboard_port,
        dashboard_secret_key=_read_text(env, "DASHBOARD_SECRET_KEY"),
        session_cookie_name=_read_text(env, "DASHBOARD_SESSION_COOKIE", "dm_session"),
        session_hours=_read_int(
            env, "DASHBOARD_SESSION_HOURS", 12, minimum=1, maximum=168
        ),
        cookie_secure=cookie_secure,
        database_path=_resolve_path(
            _read_text(env, "DATABASE_PATH", "database/bot.db"), base_dir
        ),
        log_dir=_resolve_path(_read_text(env, "LOG_DIR", "logs"), base_dir),
        backup_dir=_resolve_path(
            _read_text(env, "BACKUP_DIR", "storage/backups"), base_dir
        ),
        backup_interval_hours=_read_int(
            env, "BACKUP_INTERVAL_HOURS", 24, minimum=0, maximum=168
        ),
        backup_keep=_read_int(env, "BACKUP_KEEP", 3, minimum=1, maximum=60),
        log_level=log_level,
        auto_sync_commands=_read_bool(env, "BOT_AUTO_SYNC_COMMANDS", True),
        dev_guild_id=_read_optional_int(env, "DISCORD_GUILD_ID"),
    )
