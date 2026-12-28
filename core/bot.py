"""Discord bot client, lifecycle events and shared runtime status."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import Settings
from core.database import Database, utc_now
from core.logger import get_logger
from core.module_loader import ModuleLoader

logger = get_logger("bot")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def avatar_url(user: discord.abc.User | None, size: int = 128) -> str | None:
    if user is None:
        return None
    try:
        return user.display_avatar.replace(size=size, format="png").url
    except Exception:  # pragma: no cover - defensive for partial user objects
        return None


def guild_icon_url(guild: discord.Guild, size: int = 128) -> str | None:
    icon = getattr(guild, "icon", None)
    if icon is None:
        return None
    try:
        return icon.replace(size=size, format="png").url
    except Exception:  # pragma: no cover
        return getattr(icon, "url", None)


class ManagementBot(commands.Bot):
    """The shared bot instance used by the bot service and dashboard."""

    def __init__(self, settings: Settings, db: Database) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True

        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            max_messages=None,
            chunk_guilds_at_startup=False,
            allowed_mentions=discord.AllowedMentions.none(),
            activity=discord.Activity(
                type=discord.ActivityType.watching, name="over your server"
            ),
        )
        self.settings = settings
        self.db = db
        self.module_loader = ModuleLoader(self)
        self.started_at = datetime.now(timezone.utc)
        self.ready_at: datetime | None = None
        self._has_been_ready = False
        self.command_sync_info: dict[str, Any] = {
            "ok": None,
            "scope": None,
            "count": 0,
            "at": None,
            "message": "Command sync has not run yet.",
        }
        self.tree.on_error = self.on_tree_error

    # ------------------------------------------------------------------
    # Startup
    # ------------------------------------------------------------------
    async def setup_hook(self) -> None:
        await self.db.initialize()
        logger.info("Loading feature modules...")
        await self.module_loader.load_all()

        if self.settings.auto_sync_commands:
            await self.sync_application_commands()
        else:
            self.command_sync_info = {
                "ok": None,
                "scope": None,
                "count": 0,
                "at": None,
                "message": "Automatic command sync is disabled in configuration.",
            }
            logger.info("Automatic application command sync is disabled.")

    async def sync_application_commands(self) -> bool:
        """Synchronize slash commands globally or to the development guild."""

        scope = "global"
        sync_guild = None
        if self.settings.dev_guild_id:
            scope = "guild"
            sync_guild = discord.Object(id=self.settings.dev_guild_id)
        at = utc_now()
        try:
            if sync_guild is not None:
                self.tree.copy_global_to(guild=sync_guild)
                synced = await self.tree.sync(guild=sync_guild)
            else:
                synced = await self.tree.sync()
        except Exception as exc:  # noqa: BLE001 - sync failure must not stop startup
            message = f"Command sync failed: {type(exc).__name__}: {exc}"
            self.command_sync_info = {
                "ok": False,
                "scope": scope,
                "count": 0,
                "at": at,
                "message": message,
            }
            logger.exception("Failed to synchronize application commands (%s)", scope)
            return False

        if scope == "guild":
            scope_label = f"guild {self.settings.dev_guild_id}"
        else:
            scope_label = "global"
        message = f"Synced {len(synced)} application command(s) ({scope_label})."
        self.command_sync_info = {
            "ok": True,
            "scope": scope,
            "count": len(synced),
            "at": at,
            "message": message,
        }
        logger.info(message)
        try:
            await self.db.set_app_setting("commands_last_synced_at", at)
            await self.db.set_app_setting("commands_sync_scope", scope)
            await self.db.set_app_setting("commands_sync_count", len(synced))
        except Exception:  # noqa: BLE001
            logger.exception("Could not persist command sync metadata.")
        return True

    # ------------------------------------------------------------------
    # Guild cache synchronization
    # ------------------------------------------------------------------
    async def _store_guild(self, guild: discord.Guild) -> None:
        me = guild.me
        await self.db.upsert_guild(
            guild.id,
            name=guild.name,
            icon_url=guild_icon_url(guild),
            owner_id=getattr(guild, "owner_id", None),
            member_count=getattr(guild, "member_count", 0) or 0,
            bot_present=True,
            joined_at=_iso(getattr(me, "joined_at", None)),
        )

    async def _sync_guild_cache(self) -> None:
        try:
            await self.db.mark_guilds_absent(guild.id for guild in self.guilds)
            for guild in self.guilds:
                try:
                    await self._store_guild(guild)
                except Exception:  # noqa: BLE001
                    logger.exception("Could not cache guild %s", guild.id)
        except Exception:  # noqa: BLE001
            logger.exception("Could not synchronize the guild cache with the database.")

    # ------------------------------------------------------------------
    # Discord events
    # ------------------------------------------------------------------
    async def on_ready(self) -> None:
        reconnected = self._has_been_ready
        self._has_been_ready = True
        self.ready_at = datetime.now(timezone.utc)
        user = self.user
        logger.info(
            "%s as %s (ID: %s) | %s guild(s) | latency: %.0f ms",
            "Reconnected to Discord" if reconnected else "Connected to Discord",
            user,
            getattr(user, "id", "unknown"),
            len(self.guilds),
            self.latency * 1000,
        )
        await self._sync_guild_cache()
        try:
            await self.db.log_activity(
                None,
                "system",
                "bot_reconnected" if reconnected else "bot_online",
                actor_id=getattr(user, "id", None),
                actor_name=str(user) if user else None,
                source="system",
                details=f"Connected to {len(self.guilds)} Discord server(s).",
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not write the bot connection activity log.")

    async def on_disconnect(self) -> None:
        logger.warning("Gateway disconnected. discord.py will attempt to reconnect automatically.")

    async def on_resumed(self) -> None:
        logger.info("Gateway session resumed.")

    async def on_guild_join(self, guild: discord.Guild) -> None:
        try:
            await self._store_guild(guild)
            await self.db.log_activity(
                guild.id,
                "guild",
                "bot_joined_guild",
                actor_id=getattr(self.user, "id", None),
                actor_name=str(self.user) if self.user else None,
                source="system",
                details=f"Bot joined {guild.name}.",
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not process guild join for %s", guild.id)
        logger.info(
            "Joined guild %s (%s) - now in %s guild(s)",
            guild.name,
            guild.id,
            len(self.guilds),
        )

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        # Settings are intentionally preserved: only presence is flagged.
        try:
            await self.db.set_guild_presence(guild.id, False)
            await self.db.log_activity(
                guild.id,
                "guild",
                "bot_left_guild",
                actor_id=getattr(self.user, "id", None),
                actor_name=str(self.user) if self.user else None,
                source="system",
                details="Bot was removed from the server. Saved settings were preserved.",
            )
        except Exception:  # noqa: BLE001
            logger.exception("Could not process guild removal for %s", guild.id)
        logger.info("Removed from guild %s (%s); settings preserved.", guild.name, guild.id)

    async def on_guild_update(
        self, before: discord.Guild, after: discord.Guild
    ) -> None:
        try:
            await self._store_guild(after)
            if before.name != after.name:
                await self.db.log_activity(
                    after.id,
                    "guild",
                    "guild_updated",
                    actor_name="Discord",
                    source="system",
                    details=f"Server name changed from {before.name} to {after.name}.",
                )
        except Exception:  # noqa: BLE001
            logger.exception("Could not process guild update for %s", after.id)

    # ------------------------------------------------------------------
    # Slash-command error safety net (cogs can define their own handler)
    # ------------------------------------------------------------------
    async def on_tree_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original: BaseException = error
        if isinstance(error, app_commands.CommandInvokeError):
            original = error.original

        if isinstance(error, app_commands.CheckFailure):
            logger.info(
                "Command check failed for user %s in guild %s: %s",
                getattr(interaction.user, "id", "unknown"),
                interaction.guild_id,
                error,
            )
            message = str(error) or "You do not have permission to use this command."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"Slow down a little. Try again in {error.retry_after:.1f} seconds."
        else:
            command_name = getattr(
                getattr(interaction, "command", None), "qualified_name", "unknown"
            )
            logger.error(
                "Unhandled application command error in /%s: %s",
                command_name,
                original,
                exc_info=(type(original), original, original.__traceback__),
            )
            message = "Something went wrong while running that command. The error has been logged."

        await self.send_interaction_error(interaction, message)

    @staticmethod
    async def send_interaction_error(
        interaction: discord.Interaction, message: str
    ) -> None:
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(message, ephemeral=True)
            elif not interaction.is_expired():
                await interaction.followup.send(message, ephemeral=True)
        except discord.HTTPException:
            logger.warning(
                "Could not deliver an error message for interaction %s",
                getattr(interaction, "id", "unknown"),
            )

    # ------------------------------------------------------------------
    # Dashboard status snapshot
    # ------------------------------------------------------------------
    def status_snapshot(self) -> dict[str, Any]:
        online = bool(self.is_ready() and not self.is_closed())
        now = datetime.now(timezone.utc)
        user = self.user
        return {
            "online": online,
            "user": (
                {
                    "id": str(user.id),
                    "username": user.name,
                    "global_name": getattr(user, "global_name", None),
                    "avatar_url": avatar_url(user),
                }
                if user is not None
                else None
            ),
            "latency_ms": round(self.latency * 1000, 1) if online else None,
            "guild_count": len(self.guilds),
            "uptime_seconds": max(0, int((now - self.started_at).total_seconds())),
            "started_at": _iso(self.started_at),
            "ready_at": _iso(self.ready_at),
            "loaded_modules": self.module_loader.loaded_modules(),
            "module_status": self.module_loader.status(),
            "command_sync": dict(self.command_sync_info),
            "version": self.settings.app_version,
        }
