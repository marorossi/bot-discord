"""Test factories for settings, Discord-like objects and the dashboard bot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import MagicMock

import discord

from config import Settings
from core.permissions import PHASE1_INVITE_PERMISSIONS

# Discord snowflakes used across tests (all valid positive 18-digit IDs).
GUILD_ID = 100000000000000001
GUILD2_ID = 100000000000000002
UNMANAGED_GUILD_ID = 100000000000000003
ABSENT_GUILD_ID = 100000000000000004
VOICE_CHANNEL_ID = 200000000000000001
VOICE_CHANNEL2_ID = 200000000000000002
BLOCKED_CHANNEL_ID = 200000000000000003
MISSING_CHANNEL_ID = 200000000000000009
PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEXT_CHANNEL_ID = 300000000000000001
USER_ID = 555555555555555555
USER_ID_INT = 555555555555555555
BOT_USER_ID = 999999999999999999


def run(coro):
    """Run a coroutine from a synchronous pytest test."""

    return asyncio.run(coro)


def make_settings(tmp_path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "base_dir": tmp_path,
        "discord_token": "",
        "discord_client_id": "",
        "discord_client_secret": "",
        "discord_redirect_uri": "http://testserver/auth/callback",
        "dashboard_base_url": "http://testserver",
        "dashboard_host": "127.0.0.1",
        "dashboard_port": 8000,
        "dashboard_secret_key": "k" * 48,
        "session_cookie_name": "dm_session",
        "session_hours": 12,
        "cookie_secure": False,
        "database_path": tmp_path / "database" / "bot.db",
        "log_dir": tmp_path / "logs",
        "backup_dir": tmp_path / "storage" / "backups",
        "backup_interval_hours": 24,
        "backup_keep": 3,
        "log_level": "INFO",
        "auto_sync_commands": True,
        "dev_guild_id": None,
    }
    values.update(overrides)
    return Settings(**values)


def make_oauth_settings(tmp_path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "discord_client_id": "123456789012345678",
        "discord_client_secret": "client-secret-value-123456",
        "dashboard_secret_key": "k" * 48,
    }
    values.update(overrides)
    return make_settings(tmp_path, **values)


def make_voice_channel(
    channel_id: int,
    name: str,
    *,
    category: str | None = None,
    members: int = 0,
    user_limit: int = 0,
    view: bool = True,
    connect: bool = True,
    speak: bool = True,
    position: int = 0,
) -> MagicMock:
    # MagicMock(spec=discord.VoiceChannel) passes isinstance(..., discord.VoiceChannel).
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = channel_id
    channel.name = name
    channel.position = position
    channel.category = (
        SimpleNamespace(name=category, position=0, id=900 + position)
        if category
        else None
    )
    channel.members = [SimpleNamespace(id=7000 + index) for index in range(members)]
    channel.user_limit = user_limit
    permissions = SimpleNamespace(view_channel=view, connect=connect, speak=speak)
    channel.permissions_for = MagicMock(return_value=permissions)
    channel.mention = f"<#{channel_id}>"
    return channel


def make_member_permissions(**overrides: bool) -> discord.Permissions:
    values = {
        "view_channel": True,
        "send_messages": True,
        "embed_links": True,
        "read_message_history": True,
        "connect": True,
        "speak": True,
        "manage_guild": True,
    }
    values.update(overrides)
    return discord.Permissions(**values)


def make_guild(
    guild_id: int,
    name: str,
    *,
    member_count: int = 42,
    voice_channels: list[MagicMock] | None = None,
    me_permissions: discord.Permissions | None = None,
    owner_name: str = "Server Owner",
    voice_client: Any = None,
    me_voice: Any = None,
) -> SimpleNamespace:
    channels = (
        list(voice_channels)
        if voice_channels is not None
        else [
            make_voice_channel(VOICE_CHANNEL_ID, "General Voice", category="Voice", members=2, position=0),
            make_voice_channel(VOICE_CHANNEL2_ID, "Quiet Room", category="Voice", members=0, user_limit=10, position=1),
        ]
    )
    channel_map = {channel.id: channel for channel in channels}
    text_channels = [SimpleNamespace(id=TEXT_CHANNEL_ID, name="general")]
    me = SimpleNamespace(
        id=BOT_USER_ID,
        joined_at=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
        guild_permissions=me_permissions or make_member_permissions(),
        voice=me_voice,
    )
    owner = SimpleNamespace(id=USER_ID, display_name=owner_name)

    guild = SimpleNamespace(
        id=guild_id,
        name=name,
        icon=None,
        description=None,
        owner_id=USER_ID,
        owner=owner,
        member_count=member_count,
        created_at=datetime(2024, 1, 2, 3, 4, tzinfo=timezone.utc),
        me=me,
        text_channels=text_channels,
        voice_channels=channels,
        categories=[],
        roles=[SimpleNamespace(id=1), SimpleNamespace(id=2), SimpleNamespace(id=3)],
        voice_client=voice_client,
    )
    guild.get_channel = lambda channel_id: channel_map.get(int(channel_id))
    guild.get_member = lambda member_id: owner if int(member_id) == USER_ID else None
    return guild


@dataclass
class FakeLoader:
    module_toggles: list[tuple[str, int, bool]] = field(default_factory=list)
    config_changes: list[tuple[str, int]] = field(default_factory=list)
    runtime: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)

    async def notify_module_toggled(self, key: str, guild_id: int, enabled: bool) -> bool:
        self.module_toggles.append((key, int(guild_id), bool(enabled)))
        return True

    async def notify_config_changed(self, key: str, guild_id: int) -> bool:
        self.config_changes.append((key, int(guild_id)))
        return True

    async def get_module_runtime(self, key: str, guild_id: int) -> dict[str, Any] | None:
        return self.runtime.get((key, int(guild_id)))


@dataclass
class FakeBot:
    settings: Settings
    guilds_map: dict[int, Any]
    db: Any = None
    online: bool = True
    latency_ms: float | None = 42.5
    uptime_seconds: int = 3661
    command_sync_info: dict[str, Any] = field(
        default_factory=lambda: {
            "ok": True,
            "scope": "global",
            "count": 8,
            "at": "2026-01-01T00:00:00Z",
            "message": "Synced 8 application command(s) (global).",
        }
    )
    module_loader: FakeLoader = field(default_factory=FakeLoader)
    commands: list[Any] = field(
        default_factory=lambda: [
            SimpleNamespace(qualified_name=name, name=name, description=f"{name} command")
            for name in (
                "deafen",
                "join",
                "leave",
                "mute",
                "reconnect",
                "undeafen",
                "unmute",
                "voice-status",
            )
        ]
    )

    def __post_init__(self) -> None:
        self.tree = SimpleNamespace(get_commands=self._get_commands)

    def _get_commands(self, guild: Any = None) -> list[Any]:
        return list(self.commands)

    def get_guild(self, guild_id: int) -> Any:
        return self.guilds_map.get(int(guild_id))

    @property
    def guilds(self) -> list[Any]:
        return list(self.guilds_map.values())

    @property
    def user(self) -> Any:
        if not self.online:
            return None
        return SimpleNamespace(id=BOT_USER_ID, name="ManagerBot", global_name="Manager Bot")

    def is_ready(self) -> bool:
        return bool(self.online)

    @property
    def latency(self) -> float:
        return float(self.latency_ms or 0) / 1000.0

    def status_snapshot(self) -> dict[str, Any]:
        return {
            "online": bool(self.online),
            "user": (
                {
                    "id": str(BOT_USER_ID),
                    "username": "ManagerBot",
                    "global_name": "Manager Bot",
                    "avatar_url": None,
                }
                if self.online
                else None
            ),
            "latency_ms": self.latency_ms if self.online else None,
            "guild_count": len(self.guilds_map),
            "uptime_seconds": self.uptime_seconds,
            "started_at": "2026-01-01T00:00:00Z",
            "ready_at": "2026-01-01T00:00:05Z" if self.online else None,
            "loaded_modules": ["voiceconnect"],
            "module_status": [],
            "command_sync": dict(self.command_sync_info),
            "version": self.settings.app_version,
        }


def default_guilds() -> list[SimpleNamespace]:
    alpha_channels = [
        make_voice_channel(VOICE_CHANNEL_ID, "General Voice", category="Voice", members=2, position=0),
        make_voice_channel(VOICE_CHANNEL2_ID, "Quiet Room", category="Voice", members=0, user_limit=10, position=1),
        make_voice_channel(BLOCKED_CHANNEL_ID, "Locked Voice", category="Restricted", connect=False, position=2),
    ]
    return [
        make_guild(GUILD_ID, "Alpha Server", member_count=42, voice_channels=alpha_channels),
        make_guild(GUILD2_ID, "Beta Server", member_count=17, me_permissions=make_member_permissions(connect=False)),
        make_guild(UNMANAGED_GUILD_ID, "Gamma Server", member_count=5),
    ]
