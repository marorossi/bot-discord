"""Tests for configuration loading and validation (no real secrets involved)."""

from __future__ import annotations

import pytest

from config import BASE_DIR, ConfigError, load_settings


def write_env(tmp_path, content: str, name: str = "test.env"):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_defaults_when_env_file_is_empty(tmp_path):
    settings = load_settings(write_env(tmp_path, ""))
    assert settings.dashboard_host == "0.0.0.0"
    assert settings.dashboard_port == 8000
    assert settings.dashboard_base_url == "http://127.0.0.1:8000"
    assert settings.discord_redirect_uri == "http://127.0.0.1:8000/auth/callback"
    assert settings.cookie_secure is False
    assert settings.session_cookie_name == "dm_session"
    assert settings.session_hours == 12
    assert settings.backup_interval_hours == 24
    assert settings.backup_keep == 3
    assert settings.log_level == "INFO"
    assert settings.auto_sync_commands is True
    assert settings.dev_guild_id is None
    assert settings.bot_configured is False
    assert settings.oauth_configured is False
    # Relative paths are resolved against the project directory.
    assert settings.database_path == (BASE_DIR / "database" / "bot.db").resolve()
    assert settings.log_dir == (BASE_DIR / "logs").resolve()
    assert settings.backup_dir == (BASE_DIR / "storage" / "backups").resolve()
    assert settings.public_invite_url() is None


def test_https_base_url_enables_secure_cookies_and_derives_redirect(tmp_path):
    settings = load_settings(
        write_env(tmp_path, "DASHBOARD_BASE_URL=https://bot.example.com/\n")
    )
    assert settings.dashboard_base_url == "https://bot.example.com"
    assert settings.discord_redirect_uri == "https://bot.example.com/auth/callback"
    assert settings.cookie_secure is True


def test_cookie_secure_can_be_overridden(tmp_path):
    settings = load_settings(
        write_env(
            tmp_path,
            "DASHBOARD_BASE_URL=https://bot.example.com\nDASHBOARD_COOKIE_SECURE=false\n",
        )
    )
    assert settings.cookie_secure is False


def test_absolute_paths_are_preserved(tmp_path):
    db_path = (tmp_path / "data" / "custom.db").resolve()
    settings = load_settings(
        write_env(
            tmp_path,
            f"DATABASE_PATH={db_path}\nLOG_DIR={tmp_path / 'mylogs'}\nBACKUP_DIR={tmp_path / 'mybackups'}\n",
        )
    )
    assert settings.database_path == db_path
    assert settings.log_dir == (tmp_path / "mylogs").resolve()
    assert settings.backup_dir == (tmp_path / "mybackups").resolve()


def test_process_environment_overrides_env_file(tmp_path, monkeypatch):
    path = write_env(
        tmp_path,
        "DASHBOARD_PORT=8100\nLOG_LEVEL=WARNING\nBOT_AUTO_SYNC_COMMANDS=false\n",
    )
    monkeypatch.setenv("DASHBOARD_PORT", "9200")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    settings = load_settings(path)
    assert settings.dashboard_port == 9200
    assert settings.log_level == "DEBUG"
    assert settings.auto_sync_commands is False


def test_wispbyte_server_port_and_port_env_resolution(tmp_path, monkeypatch):
    # Wispbyte SERVER_PORT wins over stale .env DASHBOARD_PORT.
    path = write_env(tmp_path, "DASHBOARD_PORT=8000\n")
    monkeypatch.setenv("SERVER_PORT", "25678")
    assert load_settings(path).dashboard_port == 25678

    # PORT is used when SERVER_PORT is absent.
    monkeypatch.delenv("SERVER_PORT")
    monkeypatch.setenv("PORT", "30001")
    assert load_settings(path).dashboard_port == 30001

    # Explicit process-env DASHBOARD_PORT takes highest priority.
    monkeypatch.setenv("DASHBOARD_PORT", "9090")
    assert load_settings(path).dashboard_port == 9090

    # Invalid SERVER_PORT raises a clear ConfigError.
    monkeypatch.delenv("DASHBOARD_PORT")
    monkeypatch.setenv("SERVER_PORT", "not-a-port")
    with pytest.raises(ConfigError, match="SERVER_PORT must be an integer"):
        load_settings(path)


def test_oauth_configured_requires_all_credentials(tmp_path):
    complete = load_settings(
        write_env(
            tmp_path,
            "\n".join(
                [
                    "DISCORD_CLIENT_ID=123456789012345678",
                    "DISCORD_CLIENT_SECRET=super-secret-client-value",
                    "DASHBOARD_SECRET_KEY=" + "x" * 40,
                ]
            ),
        )
    )
    assert complete.oauth_configured is True

    short_key = load_settings(
        write_env(
            tmp_path,
            "\n".join(
                [
                    "DISCORD_CLIENT_ID=123456789012345678",
                    "DISCORD_CLIENT_SECRET=super-secret-client-value",
                    "DASHBOARD_SECRET_KEY=too-short",
                ]
            ),
            name="short.env",
        )
    )
    assert short_key.oauth_configured is False

    missing_secret = load_settings(
        write_env(
            tmp_path,
            "DISCORD_CLIENT_ID=123456789012345678\nDASHBOARD_SECRET_KEY=" + "x" * 40 + "\n",
            name="nosecret.env",
        )
    )
    assert missing_secret.oauth_configured is False


def test_public_invite_url_contains_phase1_permissions(tmp_path):
    settings = load_settings(
        write_env(tmp_path, "DISCORD_CLIENT_ID=123456789012345678\n")
    )
    url = settings.public_invite_url()
    assert url is not None
    assert "client_id=123456789012345678" in url
    assert "permissions=3230720" in url
    assert "scope=bot%20applications.commands" in url
    # Custom permission values are honoured.
    assert "permissions=8" in settings.public_invite_url(8)


def test_secrets_property_excludes_short_values(tmp_path):
    settings = load_settings(
        write_env(
            tmp_path,
            "\n".join(
                [
                    "DISCORD_TOKEN=bot-token-value-1234567890",
                    "DISCORD_CLIENT_SECRET=client-secret-value-123456",
                    "DASHBOARD_SECRET_KEY=" + "z" * 48,
                    "DISCORD_CLIENT_ID=123456789012345678",
                ]
            ),
        )
    )
    secrets = settings.secrets
    assert "bot-token-value-1234567890" in secrets
    assert "client-secret-value-123456" in secrets
    assert "z" * 48 in secrets
    assert "123456789012345678" not in secrets


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("DASHBOARD_PORT=0\n", "DASHBOARD_PORT must be at least 1"),
        ("DASHBOARD_PORT=70000\n", "DASHBOARD_PORT must be at most 65535"),
        ("DASHBOARD_PORT=abc\n", "DASHBOARD_PORT must be an integer"),
        ("LOG_LEVEL=TRACE\n", "LOG_LEVEL must be one of"),
        ("BOT_AUTO_SYNC_COMMANDS=maybe\n", "BOT_AUTO_SYNC_COMMANDS must be a boolean"),
        ("DASHBOARD_COOKIE_SECURE=sometimes\n", "DASHBOARD_COOKIE_SECURE must be a boolean"),
        ("DASHBOARD_BASE_URL=ftp://example.com\n", "DASHBOARD_BASE_URL must start with http"),
        ("DISCORD_REDIRECT_URI=not-a-url\n", "DISCORD_REDIRECT_URI must be a full http"),
        ("DISCORD_CLIENT_ID=abc123\n", "DISCORD_CLIENT_ID must contain only digits"),
        ("DASHBOARD_SESSION_HOURS=0\n", "DASHBOARD_SESSION_HOURS must be at least 1"),
        ("DASHBOARD_SESSION_HOURS=999\n", "DASHBOARD_SESSION_HOURS must be at most 168"),
        ("BACKUP_KEEP=0\n", "BACKUP_KEEP must be at least 1"),
        ("BACKUP_INTERVAL_HOURS=-1\n", "BACKUP_INTERVAL_HOURS must be at least 0"),
        ("DISCORD_GUILD_ID=not-a-number\n", "DISCORD_GUILD_ID must be a numeric Discord ID"),
        ("DISCORD_GUILD_ID=-5\n", "DISCORD_GUILD_ID must be a positive Discord ID"),
    ],
)
def test_invalid_values_raise_config_error(tmp_path, content, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(write_env(tmp_path, content))


def test_boolean_spellings(tmp_path):
    for raw, expected in (("true", True), ("1", True), ("yes", True), ("on", True), ("false", False), ("0", False), ("no", False), ("off", False)):
        settings = load_settings(
            write_env(tmp_path, f"BOT_AUTO_SYNC_COMMANDS={raw}\n")
        )
        assert settings.auto_sync_commands is expected
