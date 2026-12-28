"""Voice Connect - persistent voice connection management.

Responsibilities
----------------
* Slash commands: /join, /leave, /reconnect, /mute, /unmute, /deafen,
  /undeafen and /voice-status.
* Persisted runtime intent (which channel the bot should be in) so a restart
  can restore active connections.
* Automatic recovery after unexpected disconnects, channel deletions and
  temporary network interruptions, with bounded retries.
* Dashboard configuration hooks and a read-only runtime snapshot.

The module never reads or logs credentials. It uses the shared ``Database``
and exposes optional hooks consumed by ``ModuleLoader`` instead of importing
the dashboard or any other feature module.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from core.logger import get_logger
from core.permissions import has_manage_guild_permissions, missing_voice_permissions

logger = get_logger("voiceconnect")

MODULE_KEY = "voiceconnect"

# Accent colours for ephemeral responses.
_COLOR_ACCENT = 0x8B5CF6
_COLOR_SUCCESS = 0x22C55E
_COLOR_INFO = 0x64748B
_COLOR_WARNING = 0xF59E0B
_COLOR_ERROR = 0xEF4444

_HEALTH_CHECK_INTERVAL = 60.0
_SUPPRESS_SECONDS = 10.0


class VoiceError(Exception):
    """User-facing error raised by Voice Connect operations."""


class VoiceConnect(commands.Cog):
    """Voice connection commands, listeners and background recovery."""

    MODULE_KEY = MODULE_KEY

    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.db = bot.db
        self._reconnect_tasks: dict[int, asyncio.Task[None]] = {}
        self._reconnect_attempts: dict[int, int] = {}
        self._last_reconnect_error: dict[int, str] = {}
        self._suppress_until: dict[int, float] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._supervisor_task: asyncio.Task[None] | None = None
        self._unloaded = False

    # ------------------------------------------------------------------
    # Cog lifecycle
    # ------------------------------------------------------------------
    async def cog_load(self) -> None:
        self._unloaded = False
        self._supervisor_task = asyncio.create_task(
            self._supervisor_loop(), name="voiceconnect-supervisor"
        )
        logger.info("Voice Connect cog loaded; background supervisor started.")

    async def cog_unload(self) -> None:
        self._unloaded = True
        if self._supervisor_task is not None:
            self._supervisor_task.cancel()
            self._supervisor_task = None
        for guild_id in list(self._reconnect_tasks):
            self._cancel_reconnect(guild_id)
        logger.info("Voice Connect cog unloaded; background tasks cancelled.")

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------
    def _lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock

    async def _is_enabled(self, guild_id: int) -> bool:
        return await self.db.is_module_enabled(guild_id, MODULE_KEY, default=True)

    async def _get_config(self, guild_id: int) -> dict[str, Any]:
        return await self.db.get_voice_config(guild_id)

    async def _get_state(self, guild_id: int) -> dict[str, Any]:
        return await self.db.get_voice_state(guild_id)

    async def _log_voice(
        self,
        guild_id: int,
        action: str,
        user: Optional[discord.abc.User],
        details: str,
    ) -> None:
        try:
            await self.db.log_activity(
                guild_id,
                "voice",
                action,
                actor_id=getattr(user, "id", None) if user is not None else None,
                actor_name=str(user) if user is not None else None,
                source="discord" if user is not None else "system",
                details=details,
            )
        except Exception:  # noqa: BLE001 - audit logging must not break commands
            logger.exception("Could not write a voice activity log for guild %s", guild_id)

    @staticmethod
    def _resolve_channel(guild: discord.Guild, channel_id: int | None) -> discord.VoiceChannel | None:
        if channel_id is None:
            return None
        channel = guild.get_channel(int(channel_id))
        if isinstance(channel, discord.VoiceChannel):
            return channel
        return None

    # ------------------------------------------------------------------
    # Embeds
    # ------------------------------------------------------------------
    @staticmethod
    def _embed(
        title: str,
        description: str,
        *,
        color: int,
        fields: list[tuple[str, str, bool]] | None = None,
    ) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=color)
        for name, value, inline in fields or []:
            embed.add_field(name=name, value=value, inline=inline)
        embed.set_footer(text="Voice Connect • Phase 1")
        return embed

    @classmethod
    def _error_embed(cls, description: str) -> discord.Embed:
        return cls._embed(
            "Voice Connect", description, color=_COLOR_ERROR, fields=None
        )

    # ------------------------------------------------------------------
    # Background supervisor and automatic recovery
    # ------------------------------------------------------------------
    async def _supervisor_loop(self) -> None:
        try:
            await self.bot.wait_until_ready()
            await self._restore_connections()
            while not self.bot.is_closed():
                await asyncio.sleep(_HEALTH_CHECK_INTERVAL)
                try:
                    await self._health_check()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - keep supervising
                    logger.exception("Voice connection health check failed.")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Voice supervisor stopped unexpectedly.")

    async def _restore_connections(self) -> None:
        try:
            rows = await self.db.list_desired_voice_guilds()
        except Exception:  # noqa: BLE001
            logger.exception("Could not read persisted voice connections for restore.")
            return
        restored = 0
        for row in rows:
            guild_id = int(row["guild_id"])
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                continue
            try:
                if not await self._is_enabled(guild_id):
                    continue
                config = await self._get_config(guild_id)
                if not config["auto_reconnect"]:
                    continue
            except Exception:  # noqa: BLE001
                logger.exception("Could not prepare voice restore for guild %s", guild_id)
                continue
            channel_id = row.get("channel_id") or config.get("default_channel_id")
            if channel_id is None:
                continue
            self._spawn_reconnect(guild_id, int(channel_id), reason="startup")
            restored += 1
        if restored:
            logger.info(
                "Scheduled restore for %s persisted voice connection(s).", restored
            )

    async def _health_check(self) -> None:
        if self.bot.user is None:
            return
        try:
            desired_rows = await self.db.list_desired_voice_guilds()
        except Exception:  # noqa: BLE001
            logger.exception("Could not read desired voice connections during health check.")
            return
        if not desired_rows:
            return
        for row in desired_rows:
            guild_id = int(row["guild_id"])
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                continue
            existing_task = self._reconnect_tasks.get(guild_id)
            if existing_task is not None and not existing_task.done():
                continue
            voice_client = guild.voice_client
            if voice_client is not None and voice_client.is_connected():
                continue
            if time.monotonic() < self._suppress_until.get(guild_id, 0.0):
                continue
            try:
                if not await self._is_enabled(guild_id):
                    continue
                config = await self._get_config(guild_id)
                if not config["auto_reconnect"]:
                    continue
                target_id = row.get("channel_id") or config.get("default_channel_id")
                if target_id is None:
                    continue
            except Exception:  # noqa: BLE001
                logger.exception("Could not evaluate voice health for guild %s", guild_id)
                continue
            logger.info(
                "Health check found guild %s should be in voice but is not; scheduling recovery.",
                guild_id,
            )
            self._spawn_reconnect(guild_id, int(target_id), reason="health-check")

    def _spawn_reconnect(self, guild_id: int, channel_id: int | None, *, reason: str) -> None:
        existing = self._reconnect_tasks.get(guild_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(
            self._reconnect_loop(guild_id, channel_id, reason),
            name=f"voice-reconnect-{guild_id}",
        )
        self._reconnect_tasks[guild_id] = task
        task.add_done_callback(
            lambda finished, gid=guild_id: self._reconnect_task_done(gid, finished)
        )

    def _reconnect_task_done(self, guild_id: int, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:  # pragma: no cover - defensive; loop catches errors
            logger.error(
                "Voice reconnect task for guild %s crashed: %s",
                guild_id,
                error,
                exc_info=(type(error), error, error.__traceback__),
            )

    def _cancel_reconnect(self, guild_id: int) -> bool:
        task = self._reconnect_tasks.pop(guild_id, None)
        self._reconnect_attempts.pop(guild_id, None)
        if task is None or task.done() or task is asyncio.current_task():
            return False
        task.cancel()
        return True

    async def _reconnect_loop(
        self, guild_id: int, preferred_channel_id: int | None, reason: str
    ) -> None:
        attempt = 0
        last_error = "Unknown reconnect error."
        current_task = asyncio.current_task()
        try:
            while True:
                guild = self.bot.get_guild(guild_id)
                if guild is None:
                    return
                if self._unloaded or not await self._is_enabled(guild_id):
                    return
                config = await self._get_config(guild_id)
                state = await self._get_state(guild_id)
                if not state["desired_connected"]:
                    return
                if not config["auto_reconnect"]:
                    logger.info(
                        "Auto-reconnect is disabled for guild %s; stopping recovery.",
                        guild_id,
                    )
                    return
                max_attempts = int(config["reconnect_max_attempts"])
                if attempt >= max_attempts:
                    self._last_reconnect_error[guild_id] = last_error
                    logger.error(
                        "Gave up reconnecting voice in guild %s after %s attempt(s): %s",
                        guild_id,
                        max_attempts,
                        last_error,
                    )
                    await self._log_voice(
                        guild_id,
                        "voice_reconnect_failed",
                        None,
                        f"Automatic reconnection stopped after {max_attempts} attempt(s). Last error: {last_error}",
                    )
                    return

                delay = max(1, int(config["reconnect_delay_seconds"]))
                await asyncio.sleep(delay)
                attempt += 1
                self._reconnect_attempts[guild_id] = attempt

                try:
                    async with self._lock(guild_id):
                        if self._unloaded or not await self._is_enabled(guild_id):
                            return
                        config = await self._get_config(guild_id)
                        state = await self._get_state(guild_id)
                        if not state["desired_connected"] or not config["auto_reconnect"]:
                            return
                        guild = self.bot.get_guild(guild_id)
                        if guild is None:
                            return

                        channel = (
                            self._resolve_channel(guild, preferred_channel_id)
                            or self._resolve_channel(guild, state.get("channel_id"))
                            or self._resolve_channel(guild, config.get("default_channel_id"))
                        )
                        if channel is None:
                            raise VoiceError(
                                "The voice channel no longer exists and no valid default channel is configured."
                            )

                        await self._connect_locked(
                            guild,
                            channel,
                            self_mute=bool(state["self_mute"]),
                            self_deafen=bool(state["self_deafen"]),
                        )
                        await self.db.set_voice_state(
                            guild_id,
                            channel_id=channel.id,
                            desired_connected=True,
                            self_mute=bool(state["self_mute"]),
                            self_deafen=bool(state["self_deafen"]),
                        )
                        self._last_reconnect_error.pop(guild_id, None)
                        self._suppress_until.pop(guild_id, None)
                        logger.info(
                            "Reconnected voice in guild %s to channel %s on attempt %s (%s).",
                            guild_id,
                            channel.id,
                            attempt,
                            reason,
                        )
                        await self._log_voice(
                            guild_id,
                            "voice_reconnected",
                            None,
                            f"Reconnected to {channel.name} on attempt {attempt}.",
                        )
                        return
                except asyncio.CancelledError:
                    raise
                except VoiceError as exc:
                    last_error = str(exc)
                    self._last_reconnect_error[guild_id] = last_error
                    logger.warning(
                        "Voice reconnect attempt %s/%s failed for guild %s: %s",
                        attempt,
                        max_attempts,
                        guild_id,
                        last_error,
                    )
                except Exception as exc:  # noqa: BLE001 - never let recovery die silently
                    last_error = f"Unexpected error ({type(exc).__name__})."
                    self._last_reconnect_error[guild_id] = last_error
                    logger.exception(
                        "Unexpected error during voice reconnect attempt %s in guild %s",
                        attempt,
                        guild_id,
                    )
        except asyncio.CancelledError:
            raise
        finally:
            if self._reconnect_tasks.get(guild_id) is current_task:
                self._reconnect_tasks.pop(guild_id, None)
                self._reconnect_attempts.pop(guild_id, None)

    # ------------------------------------------------------------------
    # Connection primitives (caller must hold the per-guild lock)
    # ------------------------------------------------------------------
    async def _apply_flags_if_needed(
        self,
        guild: discord.Guild,
        channel: discord.VoiceChannel,
        *,
        self_mute: bool,
        self_deafen: bool,
    ) -> None:
        me = guild.me
        live = me.voice if me is not None else None
        if (
            live is not None
            and live.channel is not None
            and live.channel.id == channel.id
            and bool(live.self_mute) == bool(self_mute)
            and bool(live.self_deaf) == bool(self_deafen)
        ):
            return
        try:
            await guild.change_voice_state(
                channel=channel, self_mute=bool(self_mute), self_deaf=bool(self_deafen)
            )
        except discord.HTTPException:
            logger.warning(
                "Connected to voice in guild %s but could not apply mute/deafen flags.",
                guild.id,
            )

    async def _connect_locked(
        self,
        guild: discord.Guild,
        channel: discord.VoiceChannel,
        *,
        self_mute: bool,
        self_deafen: bool,
    ) -> discord.VoiceClient:
        me = guild.me
        if me is None:
            raise VoiceError("I could not resolve my server member profile. Please try again.")
        missing = missing_voice_permissions(channel, me)
        if missing:
            raise VoiceError(
                f"I need the {', '.join(missing)} permission(s) in {channel.mention} to connect. "
                "Update the channel permissions and try again."
            )

        voice_client = guild.voice_client
        if voice_client is not None and voice_client.is_connected():
            if voice_client.channel is not None and voice_client.channel.id == channel.id:
                await self._apply_flags_if_needed(
                    guild, channel, self_mute=self_mute, self_deafen=self_deafen
                )
                return voice_client
            try:
                await voice_client.move_to(channel, timeout=20.0)
            except asyncio.TimeoutError as exc:
                raise VoiceError(
                    f"Timed out while moving to {channel.mention}. Please try again."
                ) from exc
            except discord.HTTPException as exc:
                logger.warning(
                    "Discord rejected voice move in guild %s (HTTP %s).",
                    guild.id,
                    getattr(exc, "status", "unknown"),
                )
                raise VoiceError(
                    "Discord rejected the channel move. Check my permissions and try again."
                ) from exc
            except discord.ClientException as exc:
                logger.warning("Voice move failed in guild %s: %s", guild.id, exc)
                raise VoiceError("I could not move to that voice channel. Please try again.") from exc
            await self._apply_flags_if_needed(
                guild, channel, self_mute=self_mute, self_deafen=self_deafen
            )
            return voice_client

        if voice_client is not None:
            try:
                await voice_client.disconnect(force=True)
            except Exception:  # noqa: BLE001 - clearing a stale client
                logger.warning(
                    "Could not cleanly discard a stale voice client in guild %s.",
                    guild.id,
                )

        try:
            return await channel.connect(
                timeout=20.0,
                reconnect=True,
                self_mute=bool(self_mute),
                self_deaf=bool(self_deafen),
            )
        except asyncio.TimeoutError as exc:
            raise VoiceError(
                f"Connecting to {channel.mention} timed out. Check the channel and try again."
            ) from exc
        except discord.Forbidden as exc:
            raise VoiceError(
                f"Discord denied access to {channel.mention}. Check View Channel, Connect and Speak."
            ) from exc
        except discord.HTTPException as exc:
            logger.warning(
                "Voice connect HTTP error in guild %s (HTTP %s).",
                guild.id,
                getattr(exc, "status", "unknown"),
            )
            raise VoiceError(
                f"Discord rejected the voice connection (HTTP {getattr(exc, 'status', 'error')}). "
                "Please try again in a moment."
            ) from exc
        except discord.ClientException as exc:
            logger.warning("Voice connect failed in guild %s: %s", guild.id, exc)
            raise VoiceError(
                "Discord could not complete the voice connection. Please try again."
            ) from exc

    def _select_join_channel(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: Optional[discord.VoiceChannel],
        config: dict[str, Any],
    ) -> discord.VoiceChannel:
        if channel is not None:
            if channel.guild.id != guild.id:
                raise VoiceError("That voice channel belongs to a different server.")
            return channel

        default_channel_id = config.get("default_channel_id")
        if default_channel_id is not None:
            configured = self._resolve_channel(guild, int(default_channel_id))
            if configured is None:
                raise VoiceError(
                    "The configured default voice channel no longer exists. "
                    "Pass a channel to `/join` or choose a new default in the dashboard."
                )
            return configured

        voice_state = getattr(interaction.user, "voice", None)
        member_channel = getattr(voice_state, "channel", None) if voice_state else None
        if isinstance(member_channel, discord.VoiceChannel):
            return member_channel

        raise VoiceError(
            "There is no default voice channel configured. Join a voice channel first, "
            "pass the `channel` option, or set a default in the dashboard."
        )

    # ------------------------------------------------------------------
    # Slash commands
    # ------------------------------------------------------------------
    @app_commands.command(name="join", description="Connect or move Voice Connect to a voice channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(
        channel="Voice channel to join. Defaults to the configured channel or your current channel."
    )
    async def join(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.VoiceChannel] = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            raise VoiceError("Voice Connect commands can only be used inside a server.")

        config = await self._get_config(guild.id)
        target = self._select_join_channel(interaction, guild, channel, config)

        async with self._lock(guild.id):
            self._cancel_reconnect(guild.id)
            state = await self._get_state(guild.id)
            existing = guild.voice_client
            was_connected = bool(existing is not None and existing.is_connected())
            previous_channel = existing.channel if was_connected and existing is not None else None

            if was_connected and previous_channel is not None and previous_channel.id == target.id:
                live = guild.me.voice if guild.me is not None else None
                self_mute = bool(live.self_mute) if live is not None else bool(state["self_mute"])
                self_deafen = bool(live.self_deaf) if live is not None else bool(state["self_deafen"])
                await self.db.set_voice_state(
                    guild.id,
                    channel_id=target.id,
                    desired_connected=True,
                    self_mute=self_mute,
                    self_deafen=self_deafen,
                )
                self._last_reconnect_error.pop(guild.id, None)
                embed = self._embed(
                    "Already connected",
                    f"Voice Connect is already in {target.mention}.",
                    color=_COLOR_INFO,
                    fields=[
                        ("Channel", target.mention, True),
                        ("Self mute", "Yes" if self_mute else "No", True),
                        ("Self deafen", "Yes" if self_deafen else "No", True),
                    ],
                )
                await interaction.followup.send(embed=embed, ephemeral=True)
                return

            await self._connect_locked(
                guild,
                target,
                self_mute=bool(config["default_mute"]),
                self_deafen=bool(config["default_deafen"]),
            )
            await self.db.set_voice_state(
                guild.id,
                channel_id=target.id,
                desired_connected=True,
                self_mute=bool(config["default_mute"]),
                self_deafen=bool(config["default_deafen"]),
            )
            self._last_reconnect_error.pop(guild.id, None)
            self._suppress_until.pop(guild.id, None)

        moved = was_connected and previous_channel is not None and previous_channel.id != target.id
        action = "voice_moved" if moved else "voice_joined"
        details = f"{'Moved' if moved else 'Connected'} to {target.name}."
        await self._log_voice(guild.id, action, interaction.user, details)

        reconnect_summary = (
            f"On • {config['reconnect_delay_seconds']}s delay • "
            f"{config['reconnect_max_attempts']} max attempts"
            if config["auto_reconnect"]
            else "Off"
        )
        embed = self._embed(
            "Moved voice connection" if moved else "Connected to voice",
            f"Voice Connect is now in {target.mention}.",
            color=_COLOR_SUCCESS,
            fields=[
                ("Channel", target.mention, True),
                ("Self mute", "Yes" if config["default_mute"] else "No", True),
                ("Self deafen", "Yes" if config["default_deafen"] else "No", True),
                ("Auto reconnect", reconnect_summary, False),
            ],
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="leave", description="Disconnect Voice Connect and stop reconnecting.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def leave(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            raise VoiceError("Voice Connect commands can only be used inside a server.")

        had_connection = False
        async with self._lock(guild.id):
            cancelled = self._cancel_reconnect(guild.id)
            await self.db.set_voice_state(
                guild.id,
                channel_id=None,
                desired_connected=False,
                self_mute=False,
                self_deafen=False,
            )
            self._last_reconnect_error.pop(guild.id, None)
            voice_client = guild.voice_client
            if voice_client is not None:
                had_connection = True
                self._suppress_until[guild.id] = time.monotonic() + _SUPPRESS_SECONDS
                try:
                    await voice_client.disconnect(force=True)
                except Exception:  # noqa: BLE001 - state is already cleared
                    logger.warning(
                        "Discord did not confirm the voice disconnect in guild %s.",
                        guild.id,
                    )
            self._suppress_until[guild.id] = time.monotonic() + _SUPPRESS_SECONDS

        if had_connection:
            await self._log_voice(guild.id, "voice_left", interaction.user, "Disconnected from voice.")
            embed = self._embed(
                "Disconnected",
                "Voice Connect left the voice channel and will not reconnect automatically.",
                color=_COLOR_ACCENT,
            )
        elif cancelled:
            embed = self._embed(
                "Reconnect stopped",
                "The pending reconnection was cancelled. Voice Connect is not connected.",
                color=_COLOR_ACCENT,
            )
        else:
            embed = self._embed(
                "Not connected",
                "Voice Connect is not connected to a voice channel.",
                color=_COLOR_INFO,
            )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="reconnect", description="Reconnect Voice Connect to its current or default channel.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def reconnect(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            raise VoiceError("Voice Connect commands can only be used inside a server.")

        config = await self._get_config(guild.id)
        scheduled_retry = False
        target_name = ""
        attempt_error = ""

        async with self._lock(guild.id):
            self._cancel_reconnect(guild.id)
            state = await self._get_state(guild.id)
            voice_client = guild.voice_client
            current_channel = (
                voice_client.channel
                if voice_client is not None and voice_client.is_connected()
                else None
            )
            target_id = (
                (current_channel.id if current_channel is not None else None)
                or state.get("channel_id")
                or config.get("default_channel_id")
            )
            target = self._resolve_channel(guild, target_id)

            if target is None and target_id is None:
                voice_state = getattr(interaction.user, "voice", None)
                member_channel = getattr(voice_state, "channel", None) if voice_state else None
                if isinstance(member_channel, discord.VoiceChannel):
                    target = member_channel

            if target is None:
                if target_id is not None:
                    raise VoiceError(
                        "The previous voice channel no longer exists. Run `/join` to choose a new one."
                    )
                raise VoiceError("There is no voice channel to reconnect to. Run `/join` first.")

            target_name = target.name
            if bool(state["desired_connected"]):
                self_mute = bool(state["self_mute"])
                self_deafen = bool(state["self_deafen"])
            else:
                self_mute = bool(config["default_mute"])
                self_deafen = bool(config["default_deafen"])

            if voice_client is not None:
                self._suppress_until[guild.id] = time.monotonic() + _SUPPRESS_SECONDS
                try:
                    await voice_client.disconnect(force=True)
                except Exception:  # noqa: BLE001 - a fresh connection follows
                    logger.warning(
                        "Could not cleanly close the existing voice client in guild %s during reconnect.",
                        guild.id,
                    )

            try:
                await self._connect_locked(
                    guild, target, self_mute=self_mute, self_deafen=self_deafen
                )
            except VoiceError as exc:
                if bool(config["auto_reconnect"]):
                    attempt_error = str(exc)
                    self._last_reconnect_error[guild.id] = attempt_error
                    await self.db.set_voice_state(
                        guild.id,
                        channel_id=target.id,
                        desired_connected=True,
                        self_mute=self_mute,
                        self_deafen=self_deafen,
                    )
                    self._spawn_reconnect(
                        guild.id, target.id, reason="manual-reconnect-failed"
                    )
                    scheduled_retry = True
                else:
                    raise
            else:
                self._suppress_until.pop(guild.id, None)
                self._last_reconnect_error.pop(guild.id, None)
                await self.db.set_voice_state(
                    guild.id,
                    channel_id=target.id,
                    desired_connected=True,
                    self_mute=self_mute,
                    self_deafen=self_deafen,
                )
            finally:
                # Do not leave a stale suppression window after this command.
                if not scheduled_retry:
                    self._suppress_until.pop(guild.id, None)

        if scheduled_retry:
            await self._log_voice(
                guild.id,
                "voice_reconnect_failed",
                interaction.user,
                f"Manual reconnect to {target_name} failed; automatic retry started. {attempt_error}",
            )
            embed = self._embed(
                "Reconnect failed — retrying",
                f"{attempt_error}\n\nAutomatic retry is now active "
                f"({config['reconnect_max_attempts']} attempt(s), {config['reconnect_delay_seconds']}s delay).",
                color=_COLOR_WARNING,
                fields=[("Target channel", target_name, True)],
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        await self._log_voice(
            guild.id, "voice_reconnected", interaction.user, f"Reconnected to {target_name}."
        )
        embed = self._embed(
            "Reconnected",
            f"Voice Connect is connected to **{discord.utils.escape_markdown(target_name)}** again.",
            color=_COLOR_SUCCESS,
            fields=[
                ("Channel", target_name, True),
                ("Self mute", "Yes" if self_mute else "No", True),
                ("Self deafen", "Yes" if self_deafen else "No", True),
            ],
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def _change_flags(
        self,
        interaction: discord.Interaction,
        *,
        mute: bool | None = None,
        deaf: bool | None = None,
        action: str,
        success_title: str,
        success_description: str,
        already_description: str,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            raise VoiceError("Voice Connect commands can only be used inside a server.")

        changed = False
        channel_name = ""
        new_mute = False
        new_deaf = False

        async with self._lock(guild.id):
            voice_client = guild.voice_client
            if (
                voice_client is None
                or not voice_client.is_connected()
                or voice_client.channel is None
            ):
                raise VoiceError("I'm not connected to a voice channel. Run `/join` first.")
            channel = voice_client.channel
            if not isinstance(channel, discord.VoiceChannel):
                raise VoiceError("I'm connected to an unsupported channel type.")
            channel_name = channel.name

            state = await self._get_state(guild.id)
            me = guild.me
            live = me.voice if me is not None else None
            if live is not None and live.channel is not None and live.channel.id == channel.id:
                current_mute = bool(live.self_mute)
                current_deaf = bool(live.self_deaf)
            else:
                current_mute = bool(state["self_mute"])
                current_deaf = bool(state["self_deafen"])

            new_mute = current_mute if mute is None else bool(mute)
            new_deaf = current_deaf if deaf is None else bool(deaf)
            try:
                await guild.change_voice_state(
                    channel=channel, self_mute=new_mute, self_deaf=new_deaf
                )
            except discord.HTTPException as exc:
                logger.warning(
                    "Discord rejected a voice state update in guild %s (HTTP %s).",
                    guild.id,
                    getattr(exc, "status", "unknown"),
                )
                raise VoiceError(
                    "Discord rejected the voice state change. Please try again."
                ) from exc

            changed = (new_mute != current_mute) or (new_deaf != current_deaf)
            await self.db.set_voice_state(
                guild.id,
                channel_id=channel.id,
                desired_connected=True,
                self_mute=new_mute,
                self_deafen=new_deaf,
            )

        if changed:
            await self._log_voice(
                guild.id,
                action,
                interaction.user,
                f"{success_description} (channel: {channel_name}).",
            )
            embed = self._embed(
                success_title,
                success_description,
                color=_COLOR_SUCCESS,
                fields=[
                    ("Channel", channel_name, True),
                    ("Self mute", "Yes" if new_mute else "No", True),
                    ("Self deafen", "Yes" if new_deaf else "No", True),
                ],
            )
        else:
            embed = self._embed(
                "No change",
                already_description,
                color=_COLOR_INFO,
                fields=[
                    ("Self mute", "Yes" if new_mute else "No", True),
                    ("Self deafen", "Yes" if new_deaf else "No", True),
                ],
            )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="mute", description="Mute Voice Connect's microphone.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def mute(self, interaction: discord.Interaction) -> None:
        await self._change_flags(
            interaction,
            mute=True,
            action="voice_muted",
            success_title="Microphone muted",
            success_description="Voice Connect is now self-muted.",
            already_description="Voice Connect is already self-muted.",
        )

    @app_commands.command(name="unmute", description="Unmute Voice Connect's microphone.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def unmute(self, interaction: discord.Interaction) -> None:
        await self._change_flags(
            interaction,
            mute=False,
            action="voice_unmuted",
            success_title="Microphone unmuted",
            success_description="Voice Connect is no longer self-muted.",
            already_description="Voice Connect is already unmuted.",
        )

    @app_commands.command(name="deafen", description="Deafen Voice Connect's audio output.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def deafen(self, interaction: discord.Interaction) -> None:
        await self._change_flags(
            interaction,
            deaf=True,
            action="voice_deafened",
            success_title="Audio deafened",
            success_description="Voice Connect is now self-deafened.",
            already_description="Voice Connect is already self-deafened.",
        )

    @app_commands.command(name="undeafen", description="Undeafen Voice Connect's audio output.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def undeafen(self, interaction: discord.Interaction) -> None:
        await self._change_flags(
            interaction,
            deaf=False,
            action="voice_undeafened",
            success_title="Audio undeafened",
            success_description="Voice Connect is no longer self-deafened.",
            already_description="Voice Connect is already undeafened.",
        )

    @app_commands.command(name="voice-status", description="Show Voice Connect's current connection state.")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def voice_status(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            raise VoiceError("Voice Connect commands can only be used inside a server.")

        runtime = await self.dashboard_runtime(guild.id)
        config = await self._get_config(guild.id)
        state = await self._get_state(guild.id)

        if runtime.get("connected"):
            status_text = "Connected"
            color = _COLOR_SUCCESS
        elif runtime.get("reconnecting"):
            status_text = "Reconnecting"
            color = _COLOR_WARNING
        else:
            status_text = "Not connected"
            color = _COLOR_INFO

        channel_id = runtime.get("channel_id")
        if channel_id:
            channel_label = f"<#{channel_id}>"
        else:
            channel_label = "—"

        latency = runtime.get("latency_ms")
        latency_label = f"{round(latency)} ms" if latency is not None else "—"
        reconnect_summary = (
            f"On • {config['reconnect_delay_seconds']}s delay • "
            f"{config['reconnect_max_attempts']} attempt(s)"
            if config["auto_reconnect"]
            else "Off"
        )
        fields: list[tuple[str, str, bool]] = [
            ("Connection", status_text, True),
            ("Channel", channel_label, True),
            ("Latency", latency_label, True),
            ("Self mute", "Yes" if runtime.get("self_mute") else "No", True),
            ("Self deafen", "Yes" if runtime.get("self_deafen") else "No", True),
            (
                "Server mute / deafen",
                f"{'Yes' if runtime.get('server_mute') else 'No'} / "
                f"{'Yes' if runtime.get('server_deafen') else 'No'}",
                True,
            ),
            ("Desired state", "Connected" if state["desired_connected"] else "Disconnected", True),
            ("Auto reconnect", reconnect_summary, False),
        ]
        if runtime.get("reconnecting"):
            fields.append(
                (
                    "Reconnect attempt",
                    f"{runtime.get('reconnect_attempt') or 0} / {config['reconnect_max_attempts']}",
                    True,
                )
            )
        last_error = runtime.get("last_reconnect_error")
        if last_error:
            fields.append(("Last reconnect error", last_error[:1000], False))

        embed = self._embed(
            "Voice status",
            f"Current state for **{discord.utils.escape_markdown(guild.name)}**.",
            color=color,
            fields=fields,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ------------------------------------------------------------------
    # Permission / module gates for all slash commands
    # ------------------------------------------------------------------
    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        if interaction.guild is None or interaction.guild_id is None:
            raise app_commands.CheckFailure(
                "Voice Connect commands can only be used inside a server."
            )
        try:
            enabled = await self._is_enabled(interaction.guild_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Could not check the Voice Connect module toggle.")
            raise app_commands.CheckFailure(
                "Voice Connect could not verify the module settings. Please try again."
            ) from exc
        if not enabled:
            raise app_commands.CheckFailure(
                "Voice Connect is disabled for this server. Enable it from the dashboard first."
            )
        if not isinstance(interaction.user, discord.Member) or not has_manage_guild_permissions(
            interaction.user
        ):
            raise app_commands.CheckFailure(
                "You need the **Manage Server** permission to use Voice Connect."
            )
        return True

    # ------------------------------------------------------------------
    # Module error handling
    # ------------------------------------------------------------------
    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original: BaseException = error
        if isinstance(error, app_commands.CommandInvokeError):
            original = error.original

        if isinstance(original, VoiceError):
            await self._send_error(interaction, str(original))
            return

        if isinstance(error, app_commands.CheckFailure):
            logger.info(
                "Voice command check failed for user %s in guild %s: %s",
                getattr(interaction.user, "id", "unknown"),
                interaction.guild_id,
                error,
            )
            await self._send_error(
                interaction,
                str(error) or "You do not have permission to use this command.",
            )
            return

        if isinstance(error, app_commands.CommandOnCooldown):
            await self._send_error(
                interaction,
                f"Slow down a little. Try again in {error.retry_after:.1f} seconds.",
            )
            return

        command_name = getattr(
            getattr(interaction, "command", None), "qualified_name", "voice"
        )
        logger.error(
            "Unexpected error in voice command /%s: %s",
            command_name,
            original,
            exc_info=(type(original), original, original.__traceback__),
        )
        await self._send_error(
            interaction,
            "Something went wrong while running that Voice Connect command. "
            "The error has been logged.",
        )

    @staticmethod
    async def _send_error(interaction: discord.Interaction, message: str) -> None:
        embed = VoiceConnect._error_embed(message)
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed, ephemeral=True)
            elif not interaction.is_expired():
                await interaction.followup.send(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning(
                "Could not deliver a Voice Connect error response for interaction %s.",
                getattr(interaction, "id", "unknown"),
            )

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if self._unloaded or self.bot.user is None or member.id != self.bot.user.id:
            return
        if not self.bot.is_ready() or self.bot.is_closed():
            return
        guild = member.guild
        try:
            if after.channel is None:
                state = await self._get_state(guild.id)
                if not state["desired_connected"]:
                    return
                if time.monotonic() < self._suppress_until.get(guild.id, 0.0):
                    return
                if not await self._is_enabled(guild.id):
                    return
                config = await self._get_config(guild.id)
                if not config["auto_reconnect"]:
                    logger.warning(
                        "Voice client disconnected unexpectedly in guild %s; auto-reconnect is disabled.",
                        guild.id,
                    )
                    return
                logger.warning(
                    "Unexpected voice disconnect in guild %s; scheduling automatic reconnect.",
                    guild.id,
                )
                await self._log_voice(
                    guild.id,
                    "voice_disconnected",
                    None,
                    "Voice connection dropped unexpectedly. Automatic reconnect started.",
                )
                target_id = state.get("channel_id") or config.get("default_channel_id")
                self._spawn_reconnect(
                    guild.id,
                    int(target_id) if target_id is not None else None,
                    reason="unexpected-disconnect",
                )
                return

            state = await self._get_state(guild.id)
            if not state["desired_connected"]:
                return
            channel_changed = before.channel is None or before.channel.id != after.channel.id
            flags_changed = (
                bool(state["self_mute"]) != bool(after.self_mute)
                or bool(state["self_deafen"]) != bool(after.self_deaf)
            )
            if channel_changed or flags_changed:
                await self.db.set_voice_state(
                    guild.id,
                    channel_id=after.channel.id,
                    desired_connected=True,
                    self_mute=bool(after.self_mute),
                    self_deafen=bool(after.self_deaf),
                )
                if channel_changed:
                    self._suppress_until.pop(guild.id, None)
                    logger.info(
                        "Voice channel for guild %s is now %s (channel %s).",
                        guild.id,
                        after.channel.name,
                        after.channel.id,
                    )
        except Exception:  # noqa: BLE001 - voice events must not crash the cog
            logger.exception("Error while processing a voice state update in guild %s", guild.id)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild) -> None:
        try:
            self._cancel_reconnect(guild.id)
            self._last_reconnect_error.pop(guild.id, None)
            self._suppress_until.pop(guild.id, None)
            await self.db.set_voice_state(
                guild.id,
                channel_id=None,
                desired_connected=False,
                self_mute=False,
                self_deafen=False,
            )
            self._locks.pop(guild.id, None)
        except Exception:  # noqa: BLE001
            logger.exception("Could not clear voice runtime state after leaving guild %s", guild.id)

    # ------------------------------------------------------------------
    # Hooks used by the dashboard through ModuleLoader
    # ------------------------------------------------------------------
    async def on_module_toggled(self, guild_id: int, enabled: bool) -> None:
        if enabled:
            logger.info("Voice Connect enabled for guild %s.", guild_id)
            return

        self._cancel_reconnect(guild_id)
        self._last_reconnect_error.pop(guild_id, None)
        guild = self.bot.get_guild(guild_id)
        async with self._lock(guild_id):
            await self.db.set_voice_state(
                guild_id,
                channel_id=None,
                desired_connected=False,
                self_mute=False,
                self_deafen=False,
            )
            if guild is not None:
                voice_client = guild.voice_client
                if voice_client is not None:
                    self._suppress_until[guild_id] = time.monotonic() + _SUPPRESS_SECONDS
                    try:
                        await voice_client.disconnect(force=True)
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            "Could not disconnect voice while disabling Voice Connect in guild %s.",
                            guild_id,
                        )
        logger.info("Voice Connect disabled for guild %s; connection cleared.", guild_id)

    async def on_config_changed(self, guild_id: int) -> None:
        config = await self._get_config(guild_id)
        if not bool(config["auto_reconnect"]):
            self._cancel_reconnect(guild_id)

    async def dashboard_runtime(self, guild_id: int) -> dict[str, Any]:
        guild = self.bot.get_guild(guild_id)
        state = await self._get_state(guild_id)
        voice_client = guild.voice_client if guild is not None else None
        live = guild.me.voice if guild is not None and guild.me is not None else None
        task = self._reconnect_tasks.get(guild_id)
        reconnecting = bool(task is not None and not task.done())
        connected = bool(voice_client is not None and voice_client.is_connected())
        channel = voice_client.channel if connected and voice_client is not None else None
        if channel is None and reconnecting and guild is not None:
            target_id = state.get("channel_id")
            if target_id is not None:
                channel = self._resolve_channel(guild, int(target_id))

        if live is not None and live.channel is not None:
            self_mute = bool(live.self_mute)
            self_deafen = bool(live.self_deaf)
            server_mute = bool(live.mute)
            server_deafen = bool(live.deaf)
        else:
            self_mute = bool(state["self_mute"])
            self_deafen = bool(state["self_deafen"])
            server_mute = False
            server_deafen = False

        latency: float | None = None
        if connected and voice_client is not None:
            try:
                latency = round(float(voice_client.latency) * 1000, 1)
            except Exception:  # pragma: no cover - latency unavailable while connecting
                latency = None

        return {
            "connected": connected,
            "channel_id": channel.id if channel is not None else None,
            "channel_name": channel.name if channel is not None else None,
            "latency_ms": latency,
            "self_mute": self_mute,
            "self_deafen": self_deafen,
            "server_mute": server_mute,
            "server_deafen": server_deafen,
            "desired_connected": bool(state["desired_connected"]),
            "reconnecting": reconnecting,
            "reconnect_attempt": self._reconnect_attempts.get(guild_id),
            "last_reconnect_error": self._last_reconnect_error.get(guild_id),
            "cog_loaded": True,
        }


async def setup(bot: Any) -> None:
    await bot.add_cog(VoiceConnect(bot))
