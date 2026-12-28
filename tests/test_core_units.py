"""Unit tests for logging, permissions, registry, module loader and OAuth helpers."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import dashboard.auth as auth_module
from dashboard.auth import (
    OAuthService,
    _normalized_origin,
    hash_session_token,
)
from core.module_loader import ModuleLoader
from core.permissions import (
    ADMINISTRATOR,
    MANAGE_GUILD,
    PHASE1_INVITE_PERMISSIONS,
    has_manage_guild_permissions,
    missing_voice_permissions,
    permission_names,
    permissions_allow_management,
)
from modules.registry import MODULES, available_modules, get_module, planned_modules
from tests.helpers import make_oauth_settings, make_settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def test_logging_writes_app_error_and_dashboard_logs_with_redaction(tmp_path):
    script = r"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from tests.helpers import make_settings
from core.logger import configure_logging, get_logger

tmp = Path(sys.argv[1])
settings = make_settings(
    tmp,
    discord_token="bot-secret-token-abcdef",
    discord_client_secret="client-secret-abcdef",
    dashboard_secret_key="k" * 40,
)
configure_logging(settings)
get_logger("unit").info(
    "token=%s client=%s key=%s",
    settings.discord_token,
    settings.discord_client_secret,
    settings.dashboard_secret_key,
)
get_logger("unit").error("visible-error-marker")
get_logger("dashboard").info("dashboard-marker")
loggers = [
    logging.getLogger(),
    logging.getLogger("discord_manager"),
    logging.getLogger("discord_manager.dashboard"),
]
for logger in loggers:
    for handler in list(logger.handlers):
        handler.flush()
        logger.removeHandler(handler)
        handler.close()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), str(PROJECT_ROOT)],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr

    logs = tmp_path / "logs"
    app_log = (logs / "app.log").read_text(encoding="utf-8")
    error_log = (logs / "error.log").read_text(encoding="utf-8")
    dashboard_log = (logs / "dashboard.log").read_text(encoding="utf-8")

    assert "token=[REDACTED]" in app_log
    assert "client=[REDACTED]" in app_log
    assert "key=[REDACTED]" in app_log
    assert "bot-secret-token-abcdef" not in app_log
    assert "client-secret-abcdef" not in app_log
    assert "k" * 40 not in app_log
    assert "visible-error-marker" in app_log
    assert "visible-error-marker" in error_log
    assert "dashboard-marker" in dashboard_log
    assert "dashboard-marker" in app_log  # dashboard records also reach app.log
    assert "visible-error-marker" not in dashboard_log
    # Console output is redacted too.
    assert "bot-secret-token-abcdef" not in result.stdout
    assert "[REDACTED]" in result.stdout


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------
def test_phase1_invite_permission_value():
    assert PHASE1_INVITE_PERMISSIONS == 3230720


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        (0, False),
        (MANAGE_GUILD, True),
        (ADMINISTRATOR, True),
        (MANAGE_GUILD | ADMINISTRATOR, True),
        (PHASE1_INVITE_PERMISSIONS, False),
    ],
)
def test_permissions_allow_management(permissions, expected):
    assert permissions_allow_management(permissions) is expected


def test_has_manage_guild_permissions():
    def member(**flags):
        return SimpleNamespace(guild_permissions=SimpleNamespace(**flags))

    assert has_manage_guild_permissions(member(administrator=False, manage_guild=True)) is True
    assert has_manage_guild_permissions(member(administrator=True, manage_guild=False)) is True
    assert has_manage_guild_permissions(member(administrator=False, manage_guild=False)) is False
    assert has_manage_guild_permissions(SimpleNamespace()) is False
    assert has_manage_guild_permissions(SimpleNamespace(guild_permissions=None)) is False


def test_missing_voice_permissions():
    channel = MagicMock()
    channel.permissions_for.return_value = SimpleNamespace(view_channel=True, connect=True, speak=True)
    assert missing_voice_permissions(channel, MagicMock()) == []

    channel.permissions_for.return_value = SimpleNamespace(view_channel=False, connect=False, speak=True)
    assert missing_voice_permissions(channel, MagicMock()) == ["View Channel", "Connect"]

    channel.permissions_for.return_value = SimpleNamespace(view_channel=True, connect=True, speak=False)
    assert missing_voice_permissions(channel, MagicMock()) == ["Speak"]


def test_permission_names_extracts_requested_bits():
    value = PHASE1_INVITE_PERMISSIONS
    flags = permission_names(value, ["view_channel", "connect", "speak", "manage_guild", "unknown"])
    assert flags == {
        "view_channel": True,
        "connect": True,
        "speak": True,
        "manage_guild": False,
    }


# ---------------------------------------------------------------------------
# Registry and module loader
# ---------------------------------------------------------------------------
def test_registry_lists_only_voice_connect_as_available():
    assert len(MODULES) == 8
    assert [module.key for module in available_modules()] == ["voiceconnect"]
    planned = {module.key for module in planned_modules()}
    assert planned == {
        "verification",
        "tickets",
        "moderation",
        "welcome",
        "autorole",
        "automod",
        "logs",
    }
    voice = get_module("voiceconnect")
    assert voice is not None
    assert voice.available is True
    assert voice.extension == "modules.voiceconnect.voiceconnect"
    assert voice.page == "voice"
    assert get_module("does-not-exist") is None

    keys = [module.key for module in MODULES]
    assert len(keys) == len(set(keys))
    pages = [module.page for module in MODULES]
    assert len(pages) == len(set(pages))
    for module in MODULES:
        assert module.name and module.description and module.icon
        assert module.features
        if not module.available:
            assert module.public_dict()["enabled"] is False
            assert module.public_dict(True)["enabled"] is False


class StubDiscordBot:
    def __init__(self) -> None:
        self.extensions: dict[str, object] = {}
        self.cogs: dict[str, object] = {}
        self.fail_on: set[str] = set()

    async def load_extension(self, extension: str) -> None:
        if extension in self.fail_on:
            raise RuntimeError("boom-load")
        self.extensions[extension] = object()

    async def unload_extension(self, extension: str) -> None:
        if extension in self.fail_on:
            raise RuntimeError("boom-unload")
        self.extensions.pop(extension, None)

    async def reload_extension(self, extension: str) -> None:
        if extension in self.fail_on:
            raise RuntimeError("boom-reload")
        self.extensions[extension] = object()


def test_module_loader_load_unload_reload_and_isolation():
    import asyncio

    bot = StubDiscordBot()
    loader = ModuleLoader(bot)
    assert loader.available_keys() == ["voiceconnect"]
    assert loader.loaded_modules() == []
    assert loader.extension_for("verification") is None

    async def scenario():
        results = await loader.load_all()
        assert results == {"voiceconnect": True}
        assert loader.is_loaded("voiceconnect") is True
        assert loader.loaded_modules() == ["voiceconnect"]
        assert loader.status() == [
            {
                "key": "voiceconnect",
                "name": "Voice Connect",
                "version": "0.1.0",
                "loaded": True,
                "error": None,
            }
        ]

        # Unknown, planned and path-like keys are rejected without touching the bot.
        assert await loader.load("verification") is False
        assert await loader.load("../../etc/passwd") is False
        assert await loader.unload("tickets") is False
        assert await loader.reload("nope") is False
        assert list(bot.extensions) == ["modules.voiceconnect.voiceconnect"]

        assert await loader.unload("voiceconnect") is True
        assert loader.loaded_modules() == []
        assert await loader.unload("voiceconnect") is True  # already unloaded

        assert await loader.reload("voiceconnect") is True
        assert loader.is_loaded("voiceconnect") is True

        # A failing extension is reported, isolated and leaves other state intact.
        await loader.unload("voiceconnect")
        bot.fail_on.add("modules.voiceconnect.voiceconnect")
        assert await loader.load("voiceconnect") is False
        assert loader.is_loaded("voiceconnect") is False
        assert "RuntimeError: boom-load" in loader.errors()["voiceconnect"]
        entry = loader.status()[0]
        assert entry["loaded"] is False
        assert entry["error"] == "RuntimeError: boom-load"
        assert await loader.reload("voiceconnect") is False
        assert "RuntimeError: boom-reload" in loader.errors()["voiceconnect"]

    asyncio.run(scenario())


def test_module_loader_notify_hooks_are_optional_and_isolated():
    import asyncio

    bot = StubDiscordBot()
    loader = ModuleLoader(bot)

    async def scenario():
        # No cog loaded: hooks are no-ops returning False.
        assert await loader.notify_module_toggled("voiceconnect", 123, True) is False
        assert await loader.notify_config_changed("voiceconnect", 123) is False
        assert await loader.get_module_runtime("voiceconnect", 123) is None

        calls = []

        class GoodCog:
            MODULE_KEY = "voiceconnect"

            async def on_module_toggled(self, guild_id, enabled):
                calls.append(("toggle", guild_id, enabled))

            async def on_config_changed(self, guild_id):
                calls.append(("config", guild_id))

            async def dashboard_runtime(self, guild_id):
                return {"connected": True, "guild_id": guild_id}

        bot.cogs["VoiceConnect"] = GoodCog()
        assert await loader.notify_module_toggled("voiceconnect", "456", False) is True
        assert await loader.notify_config_changed("voiceconnect", 456) is True
        assert await loader.get_module_runtime("voiceconnect", 456) == {
            "connected": True,
            "guild_id": 456,
        }
        assert calls == [("toggle", 456, False), ("config", 456)]

        class BadCog:
            MODULE_KEY = "voiceconnect"

            async def on_module_toggled(self, guild_id, enabled):
                raise RuntimeError("hook exploded")

            async def on_config_changed(self, guild_id):
                raise RuntimeError("hook exploded")

            async def dashboard_runtime(self, guild_id):
                raise RuntimeError("runtime exploded")

        bot.cogs["VoiceConnect"] = BadCog()
        assert await loader.notify_module_toggled("voiceconnect", 456, True) is False
        assert await loader.notify_config_changed("voiceconnect", 456) is False
        assert await loader.get_module_runtime("voiceconnect", 456) is None

        class NonDictCog:
            MODULE_KEY = "voiceconnect"

            async def dashboard_runtime(self, guild_id):
                return ["not", "a", "dict"]

        bot.cogs["VoiceConnect"] = NonDictCog()
        assert await loader.get_module_runtime("voiceconnect", 456) is None

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# OAuth helpers
# ---------------------------------------------------------------------------
def test_oauth_state_roundtrip_and_rejections(tmp_path, monkeypatch):
    settings = make_oauth_settings(tmp_path)
    oauth = OAuthService(settings)
    assert oauth.configured is True

    state = oauth.make_state()
    assert oauth.verify_state(state, state) is True
    assert oauth.verify_state(state, state + "x") is False
    assert oauth.verify_state(state, None) is False
    assert oauth.verify_state(None, state) is False
    assert oauth.verify_state("", "") is False
    assert oauth.verify_state(state.replace(state[-1], "0" if state[-1] != "0" else "1"), state) is False
    assert oauth.verify_state("a.b.c", "a.b.c") is False
    assert oauth.verify_state(state, oauth.make_state()) is False  # different nonce
    assert oauth.make_state() != oauth.make_state()

    # Expired state (older than the 10 minute TTL).
    now = int(auth_module.time.time())
    monkeypatch.setattr(auth_module.time, "time", lambda: now + 601)
    assert oauth.verify_state(state, state) is False
    monkeypatch.setattr(auth_module.time, "time", lambda: now - 5)
    assert oauth.verify_state(state, state) is False


def test_oauth_authorization_url_contains_required_parameters(tmp_path):
    settings = make_oauth_settings(
        tmp_path, discord_redirect_uri="https://bot.example.com/auth/callback"
    )
    oauth = OAuthService(settings)
    state = oauth.make_state()
    url = oauth.authorization_url(state)
    assert url.startswith("https://discord.com/oauth2/authorize?")
    assert "client_id=123456789012345678" in url
    assert "redirect_uri=https%3A%2F%2Fbot.example.com%2Fauth%2Fcallback" in url
    assert "response_type=code" in url
    assert "scope=identify+guilds" in url
    assert f"state={state}" in url
    # The client secret is never part of the browser redirect.
    assert settings.discord_client_secret not in url


def test_unconfigured_oauth_reports_false(tmp_path):
    oauth = OAuthService(make_settings(tmp_path))
    assert oauth.configured is False


def test_hash_session_token_and_origin_normalization():
    digest = hash_session_token("raw-session-token")
    assert digest == hashlib.sha256(b"raw-session-token").hexdigest()
    assert len(digest) == 64
    assert digest != hash_session_token("other-token")

    assert _normalized_origin("HTTPS://Bot.Example.com:443/path") == "https://bot.example.com"
    assert _normalized_origin("http://bot.example.com:80") == "http://bot.example.com"
    assert _normalized_origin("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    with pytest.raises(ValueError):
        _normalized_origin("not-a-url")


# ---------------------------------------------------------------------------
# Slash command sync
# ---------------------------------------------------------------------------
def test_sync_application_commands_copies_global_to_dev_guild(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock

    from core.bot import ManagementBot
    from core.database import Database
    from tests.helpers import GUILD_ID

    calls: list[tuple[str, int | None]] = []

    async def scenario():
        settings = make_settings(tmp_path, dev_guild_id=GUILD_ID)
        db = Database(settings.database_path)
        await db.initialize()
        bot = ManagementBot(settings, db)

        def fake_copy_global_to(*, guild):
            calls.append(("copy", guild.id))

        async def fake_sync(*, guild=None):
            calls.append(("sync", guild.id if guild is not None else None))
            return [SimpleNamespace(name="join")]

        bot.tree.copy_global_to = fake_copy_global_to
        bot.tree.sync = fake_sync

        assert await bot.sync_application_commands() is True
        assert calls == [("copy", GUILD_ID), ("sync", GUILD_ID)]
        assert bot.command_sync_info["ok"] is True
        assert bot.command_sync_info["scope"] == "guild"
        assert bot.command_sync_info["count"] == 1

        # Global sync should not call copy_global_to.
        calls.clear()
        global_settings = make_settings(tmp_path, dev_guild_id=None)
        global_bot = ManagementBot(global_settings, db)
        global_bot.tree.copy_global_to = fake_copy_global_to
        global_bot.tree.sync = AsyncMock(side_effect=fake_sync)
        assert await global_bot.sync_application_commands() is True
        assert calls == [("sync", None)]
        assert global_bot.command_sync_info["scope"] == "global"

    asyncio.run(scenario())
