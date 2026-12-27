"""Tests for the Voice Connect cog (registration, persistence hooks, recovery)."""

from __future__ import annotations

import asyncio
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.database import Database
from modules.voiceconnect import voiceconnect as vc_module
from modules.voiceconnect.voiceconnect import MODULE_KEY, VoiceConnect, VoiceError
from tests.helpers import (
    GUILD2_ID,
    GUILD_ID,
    VOICE_CHANNEL2_ID,
    VOICE_CHANNEL_ID,
    make_guild,
    make_voice_channel,
    run,
)

EXPECTED_COMMANDS = {
    "join",
    "leave",
    "reconnect",
    "mute",
    "unmute",
    "deafen",
    "undeafen",
    "voice-status",
}


class CogBot:
    def __init__(self, db: Database, guilds: list[SimpleNamespace]):
        self.db = db
        self._guilds = {guild.id: guild for guild in guilds}

    def get_guild(self, guild_id: int):
        return self._guilds.get(int(guild_id))


async def make_database(tmp_path) -> Database:
    db = Database(tmp_path / "database" / "voice.db")
    await db.initialize()
    return db


def test_cog_metadata_and_slash_command_registration(tmp_path):
    db = run(make_database(tmp_path))
    cog = VoiceConnect(CogBot(db, []))
    assert MODULE_KEY == "voiceconnect"
    assert VoiceConnect.MODULE_KEY == "voiceconnect"
    assert cog.MODULE_KEY == "voiceconnect"

    commands = cog.get_app_commands()
    assert {command.name for command in commands} == EXPECTED_COMMANDS
    assert len(commands) == 8
    by_name = {command.name: command for command in commands}
    for name, command in by_name.items():
        # Slash commands only, guild-only and restricted to Manage Server by default.
        assert command.guild_only is True
        assert command.default_permissions is not None
        assert command.default_permissions.manage_guild is True
        assert command.description

    join = by_name["join"]
    assert {option.name for option in join.parameters} == {"channel"}
    assert join.parameters[0].required is False
    assert all(len(command.parameters) == 0 for name, command in by_name.items() if name != "join")


def test_embed_helpers():
    embed = VoiceConnect._embed(
        "Title",
        "Description",
        color=0x8B5CF6,
        fields=[("Field A", "Value A", True), ("Field B", "Value B", False)],
    )
    assert embed.title == "Title"
    assert embed.description == "Description"
    assert embed.color.value == 0x8B5CF6
    assert [(field.name, field.value, field.inline) for field in embed.fields] == [
        ("Field A", "Value A", True),
        ("Field B", "Value B", False),
    ]
    assert embed.footer.text == "Voice Connect • Phase 1"

    error = VoiceConnect._error_embed("Something went wrong")
    assert error.description == "Something went wrong"
    assert error.color.value == 0xEF4444


def test_resolve_channel_requires_voice_channel(tmp_path):
    db = run(make_database(tmp_path))
    guild = make_guild(GUILD_ID, "Alpha")
    cog = VoiceConnect(CogBot(db, [guild]))

    channel = cog._resolve_channel(guild, VOICE_CHANNEL_ID)
    assert channel is not None and channel.id == VOICE_CHANNEL_ID
    assert cog._resolve_channel(guild, None) is None
    assert cog._resolve_channel(guild, 123456789012345678) is None

    # A channel that resolves to a non-voice channel is rejected.
    guild.get_channel = lambda channel_id: SimpleNamespace(id=channel_id, name="text")
    assert cog._resolve_channel(guild, VOICE_CHANNEL_ID) is None


def test_voice_state_hooks_and_feature_flag(tmp_path):
    db = run(make_database(tmp_path))
    guild = make_guild(GUILD_ID, "Alpha")
    cog = VoiceConnect(CogBot(db, [guild]))

    async def scenario():
        await db.ensure_guild(GUILD_ID, name="Alpha")
        assert await cog._is_enabled(GUILD_ID) is True
        await db.set_module_enabled(GUILD_ID, "voiceconnect", False)
        assert await cog._is_enabled(GUILD_ID) is False
        assert await cog._is_enabled(GUILD2_ID) is True  # other guilds unaffected

        # Enabling is a no-op on runtime state.
        await db.set_voice_state(
            GUILD_ID,
            channel_id=VOICE_CHANNEL_ID,
            desired_connected=True,
            self_mute=True,
            self_deafen=True,
        )
        await cog.on_module_toggled(GUILD_ID, True)
        state = await db.get_voice_state(GUILD_ID)
        assert state["desired_connected"] is True
        assert state["channel_id"] == VOICE_CHANNEL_ID

        # Disabling clears persisted runtime intent and disconnects a live client.
        client = SimpleNamespace(
            is_connected=lambda: True,
            channel=guild.get_channel(VOICE_CHANNEL_ID),
            disconnect=AsyncMock(),
        )
        guild.voice_client = client
        cog._last_reconnect_error[GUILD_ID] = "previous failure"
        await cog.on_module_toggled(GUILD_ID, False)
        state = await db.get_voice_state(GUILD_ID)
        assert state["channel_id"] is None
        assert state["desired_connected"] is False
        assert state["self_mute"] is False
        assert state["self_deafen"] is False
        client.disconnect.assert_awaited_once_with(force=True)
        assert GUILD_ID not in cog._last_reconnect_error
        assert GUILD_ID in cog._suppress_until

        # Disabling when the bot cannot see the guild still clears the state.
        await db.ensure_guild(GUILD2_ID, name="Beta")
        await db.set_voice_state(
            GUILD2_ID, channel_id=VOICE_CHANNEL_ID, desired_connected=True
        )
        await cog.on_module_toggled(GUILD2_ID, False)
        assert (await db.get_voice_state(GUILD2_ID))["desired_connected"] is False

    run(scenario())


def test_on_config_changed_cancels_reconnect_when_auto_reconnect_disabled(tmp_path):
    db = run(make_database(tmp_path))
    cog = VoiceConnect(CogBot(db, [make_guild(GUILD_ID, "Alpha")]))

    async def scenario():
        await db.ensure_guild(GUILD_ID, name="Alpha")
        # Auto-reconnect enabled: an existing task is left alone.
        task = asyncio.create_task(asyncio.sleep(30))
        cog._reconnect_tasks[GUILD_ID] = task
        cog._reconnect_attempts[GUILD_ID] = 2
        await cog.on_config_changed(GUILD_ID)
        assert not task.cancelled()
        assert GUILD_ID in cog._reconnect_tasks

        # Disabling auto-reconnect cancels the pending recovery task.
        await db.save_voice_config(
            GUILD_ID,
            default_channel_id=None,
            auto_reconnect=False,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
        await cog.on_config_changed(GUILD_ID)
        await asyncio.sleep(0)
        assert task.cancelled()
        assert GUILD_ID not in cog._reconnect_tasks
        assert GUILD_ID not in cog._reconnect_attempts

    run(scenario())


def test_dashboard_runtime_reports_connected_and_disconnected_states(tmp_path):
    db = run(make_database(tmp_path))
    channel = make_voice_channel(VOICE_CHANNEL_ID, "General Voice", members=2)
    guild = make_guild(GUILD_ID, "Alpha", voice_channels=[channel])
    cog = VoiceConnect(CogBot(db, [guild]))

    async def scenario():
        await db.ensure_guild(GUILD_ID, name="Alpha")
        await db.set_voice_state(
            GUILD_ID,
            channel_id=VOICE_CHANNEL_ID,
            desired_connected=True,
            self_mute=True,
            self_deafen=False,
        )

        # Disconnected: flags and desired state come from the database.
        runtime = await cog.dashboard_runtime(GUILD_ID)
        assert runtime["connected"] is False
        assert runtime["channel_id"] is None
        assert runtime["channel_name"] is None
        assert runtime["latency_ms"] is None
        assert runtime["desired_connected"] is True
        assert runtime["self_mute"] is True
        assert runtime["self_deafen"] is False
        assert runtime["server_mute"] is False
        assert runtime["server_deafen"] is False
        assert runtime["reconnecting"] is False
        assert runtime["reconnect_attempt"] is None
        assert runtime["last_reconnect_error"] is None
        assert runtime["cog_loaded"] is True

        # Connected: live voice client and member voice state are authoritative.
        guild.voice_client = SimpleNamespace(
            is_connected=lambda: True, channel=channel, latency=0.05
        )
        guild.me.voice = SimpleNamespace(
            channel=channel, self_mute=False, self_deaf=True, mute=True, deaf=False
        )
        runtime = await cog.dashboard_runtime(GUILD_ID)
        assert runtime["connected"] is True
        assert runtime["channel_id"] == VOICE_CHANNEL_ID
        assert runtime["channel_name"] == "General Voice"
        assert runtime["latency_ms"] == 50.0
        assert runtime["self_mute"] is False
        assert runtime["self_deafen"] is True
        assert runtime["server_mute"] is True
        assert runtime["server_deafen"] is False

        # Unknown guild does not raise.
        runtime = await cog.dashboard_runtime(999)
        assert runtime["connected"] is False

    run(scenario())


def test_restore_connections_respects_module_flag_and_auto_reconnect(tmp_path):
    db = run(make_database(tmp_path))
    guild_a = make_guild(GUILD_ID, "Alpha")
    guild_b = make_guild(GUILD2_ID, "Beta")
    cog = VoiceConnect(CogBot(db, [guild_a, guild_b]))
    scheduled = []

    def fake_spawn(self, guild_id, channel_id, *, reason):
        scheduled.append((guild_id, channel_id, reason))

    cog._spawn_reconnect = types.MethodType(fake_spawn, cog)

    async def scenario():
        for guild in (guild_a, guild_b):
            await db.ensure_guild(guild.id, name=guild.name)

        # Guild A: eligible for restore.
        await db.set_voice_state(
            GUILD_ID,
            channel_id=VOICE_CHANNEL_ID,
            desired_connected=True,
            self_mute=True,
            self_deafen=False,
        )
        # Guild B: module disabled -> skipped.
        await db.set_voice_state(
            GUILD2_ID, channel_id=VOICE_CHANNEL2_ID, desired_connected=True
        )
        await db.set_module_enabled(GUILD2_ID, "voiceconnect", False)

        await cog._restore_connections()
        assert scheduled == [(GUILD_ID, VOICE_CHANNEL_ID, "startup")]

        # Auto-reconnect disabled -> skipped.
        scheduled.clear()
        await db.save_voice_config(
            GUILD_ID,
            default_channel_id=VOICE_CHANNEL2_ID,
            auto_reconnect=False,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
        await cog._restore_connections()
        assert scheduled == []

        # Not desired anymore -> skipped.
        await db.save_voice_config(
            GUILD_ID,
            default_channel_id=None,
            auto_reconnect=True,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
        await db.set_voice_state(
            GUILD_ID, channel_id=None, desired_connected=False
        )
        await cog._restore_connections()
        assert scheduled == []

    run(scenario())


def test_reconnect_loop_stops_after_max_attempts_and_logs_failure(tmp_path):
    db = run(make_database(tmp_path))
    # No voice channels: every attempt fails with the "channel no longer exists" error.
    guild = make_guild(GUILD_ID, "Alpha", voice_channels=[])
    cog = VoiceConnect(CogBot(db, [guild]))

    async def scenario():
        await db.ensure_guild(GUILD_ID, name="Alpha")
        await db.save_voice_config(
            GUILD_ID,
            default_channel_id=None,
            auto_reconnect=True,
            reconnect_delay_seconds=1,
            reconnect_max_attempts=1,
            default_mute=False,
            default_deafen=False,
        )
        await db.set_voice_state(
            GUILD_ID, channel_id=None, desired_connected=True, self_mute=False, self_deafen=False
        )
        await cog._reconnect_loop(GUILD_ID, None, "unexpected-disconnect")

        assert cog._last_reconnect_error[GUILD_ID].startswith(
            "The voice channel no longer exists"
        )
        assert GUILD_ID not in cog._reconnect_tasks
        assert cog._reconnect_attempts.get(GUILD_ID) == 1
        rows = await db.list_activity(GUILD_ID, limit=5, category="voice")
        assert [row["action"] for row in rows] == ["voice_reconnect_failed"]
        assert "after 1 attempt(s)" in rows[0]["details"]
        assert rows[0]["source"] == "system"

    run(scenario())


def test_reconnect_loop_success_updates_state_and_logs(tmp_path):
    db = run(make_database(tmp_path))
    channel = make_voice_channel(VOICE_CHANNEL_ID, "General Voice", members=1)
    guild = make_guild(GUILD_ID, "Alpha", voice_channels=[channel])
    client = SimpleNamespace(
        is_connected=lambda: True,
        channel=channel,
        latency=0.03,
        move_to=AsyncMock(),
        disconnect=AsyncMock(),
    )
    guild.voice_client = client
    guild.me.voice = SimpleNamespace(
        channel=channel, self_mute=False, self_deaf=False, mute=False, deaf=False
    )
    guild.change_voice_state = AsyncMock()
    cog = VoiceConnect(CogBot(db, [guild]))
    cog._last_reconnect_error[GUILD_ID] = "old error"

    async def scenario():
        await db.ensure_guild(GUILD_ID, name="Alpha")
        await db.save_voice_config(
            GUILD_ID,
            default_channel_id=VOICE_CHANNEL_ID,
            auto_reconnect=True,
            reconnect_delay_seconds=1,
            reconnect_max_attempts=2,
            default_mute=False,
            default_deafen=False,
        )
        await db.set_voice_state(
            GUILD_ID,
            channel_id=VOICE_CHANNEL_ID,
            desired_connected=True,
            self_mute=False,
            self_deafen=False,
        )
        await cog._reconnect_loop(GUILD_ID, VOICE_CHANNEL_ID, "health-check")

        state = await db.get_voice_state(GUILD_ID)
        assert state["desired_connected"] is True
        assert state["channel_id"] == VOICE_CHANNEL_ID
        assert GUILD_ID not in cog._last_reconnect_error
        rows = await db.list_activity(GUILD_ID, limit=5, category="voice")
        assert [row["action"] for row in rows] == ["voice_reconnected"]
        assert "attempt 1" in rows[0]["details"]
        # Flags already matched, so no redundant voice state update was sent.
        guild.change_voice_state.assert_not_awaited()
        client.move_to.assert_not_awaited()

    run(scenario())


def test_connect_locked_checks_permissions_and_errors(tmp_path):
    db = run(make_database(tmp_path))
    blocked = make_voice_channel(VOICE_CHANNEL_ID, "Blocked Voice", connect=False)
    guild = make_guild(GUILD_ID, "Alpha", voice_channels=[blocked])
    cog = VoiceConnect(CogBot(db, [guild]))

    async def scenario():
        with pytest.raises(VoiceError, match="Connect"):
            await cog._connect_locked(
                guild, blocked, self_mute=False, self_deafen=False
            )

        guild.me = None
        with pytest.raises(VoiceError, match="member profile"):
            await cog._connect_locked(
                guild, blocked, self_mute=False, self_deafen=False
            )

    run(scenario())


def test_cog_unload_cancels_tasks(tmp_path):
    db = run(make_database(tmp_path))
    cog = VoiceConnect(CogBot(db, [make_guild(GUILD_ID, "Alpha")]))

    async def scenario():
        reconnect = asyncio.create_task(asyncio.sleep(30))
        supervisor = asyncio.create_task(asyncio.sleep(30))
        cog._reconnect_tasks[GUILD_ID] = reconnect
        cog._reconnect_attempts[GUILD_ID] = 3
        cog._supervisor_task = supervisor
        await cog.cog_unload()
        await asyncio.sleep(0)
        assert reconnect.cancelled()
        assert supervisor.cancelled()
        assert cog._unloaded is True
        assert cog._supervisor_task is None
        assert cog._reconnect_tasks == {}
        assert cog._reconnect_attempts == {}

    run(scenario())
