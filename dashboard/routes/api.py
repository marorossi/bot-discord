"""Authenticated JSON API for the management dashboard."""

from __future__ import annotations

from typing import Any

import discord
from fastapi import APIRouter, HTTPException, Query, Request

from core.database import utc_now
from core.logger import get_logger
from core.permissions import (
    ADMINISTRATOR,
    PHASE1_INVITE_PERMISSIONS,
    missing_voice_permissions,
)
from dashboard.auth import (
    CsrfSession,
    CurrentSession,
    GuildContextDep,
    OptionalSession,
)
from dashboard.presenters import (
    VOICE_MODULE_KEY,
    build_module_items,
    build_overview,
    build_settings_payload,
    build_voice_runtime,
    build_voice_view,
    ensure_guild_row,
    serialize_activity,
    serialize_guild,
    session_actor_name,
    session_user_payload,
)
from dashboard.schemas import ModuleTogglePayload, VoiceSettingsPayload
from modules.registry import get_module

logger = get_logger("dashboard.api")
router = APIRouter(prefix="/api", tags=["api"])

LOG_CATEGORIES = ("voice", "module", "system", "guild", "dashboard")


# ----------------------------------------------------------------------
# Session and global status
# ----------------------------------------------------------------------
@router.get("/session")
async def session_info(
    request: Request, session: OptionalSession
) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "authenticated": session is not None,
        "oauth_configured": settings.oauth_configured,
        "app_name": settings.app_name,
        "app_version": settings.app_version,
        "invite_url": settings.public_invite_url(PHASE1_INVITE_PERMISSIONS),
    }


@router.get("/me")
async def me(request: Request, session: CurrentSession) -> dict[str, Any]:
    settings = request.app.state.settings
    bot = request.app.state.bot
    manageable = await request.app.state.authorization.get_manageable_guilds(session)
    guilds: list[dict[str, Any]] = []
    for guild_id, permissions in manageable.items():
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        item = serialize_guild(guild)
        item["access"] = {
            "manage_guild": True,
            "administrator": bool(permissions & ADMINISTRATOR),
        }
        guilds.append(item)
    guilds.sort(key=lambda item: item["name"].casefold())
    return {
        "user": session_user_payload(session),
        "csrf_token": session["csrf_token"],
        "guilds": guilds,
        "app_name": settings.app_name,
        "app_version": settings.app_version,
    }


@router.get("/status")
async def status(request: Request, session: CurrentSession) -> dict[str, Any]:
    snapshot = request.app.state.bot.status_snapshot()
    return {"status": snapshot, "server_time": utc_now()}


# ----------------------------------------------------------------------
# Per-guild overview, modules, logs and settings
# ----------------------------------------------------------------------
@router.get("/guilds/{guild_id}/overview")
async def guild_overview(
    guild_id: int, request: Request, session: CurrentSession, ctx: GuildContextDep
) -> dict[str, Any]:
    return await build_overview(request.app.state.bot, request.app.state.db, ctx.guild)


@router.get("/guilds/{guild_id}/modules")
async def guild_modules(
    guild_id: int, request: Request, session: CurrentSession, ctx: GuildContextDep
) -> dict[str, Any]:
    return {"modules": await build_module_items(request.app.state.db, ctx.guild_id)}


@router.patch("/guilds/{guild_id}/modules/{module_key}")
async def toggle_module(
    guild_id: int,
    module_key: str,
    payload: ModuleTogglePayload,
    request: Request,
    session: CsrfSession,
    ctx: GuildContextDep,
) -> dict[str, Any]:
    definition = get_module(module_key)
    if definition is None:
        raise HTTPException(status_code=404, detail="Unknown module.")
    if not definition.available:
        raise HTTPException(
            status_code=409,
            detail=f"{definition.name} is planned for a future phase and cannot be enabled yet.",
        )

    db = request.app.state.db
    bot = request.app.state.bot
    enabled = bool(payload.enabled)
    await ensure_guild_row(db, ctx.guild)
    await db.set_module_enabled(
        ctx.guild_id, definition.key, enabled, updated_by=int(session["user_id"])
    )

    loader = getattr(bot, "module_loader", None)
    if loader is not None:
        await loader.notify_module_toggled(definition.key, ctx.guild_id, enabled)

    await db.log_activity(
        ctx.guild_id,
        "module",
        "module_enabled" if enabled else "module_disabled",
        actor_id=int(session["user_id"]),
        actor_name=session_actor_name(session),
        source="dashboard",
        details=f"{definition.name} {'enabled' if enabled else 'disabled'} for this server.",
    )

    modules = await build_module_items(db, ctx.guild_id)
    module_payload = next((item for item in modules if item["key"] == definition.key), None)
    return {"module": module_payload, "modules": modules}


@router.get("/guilds/{guild_id}/logs")
async def guild_logs(
    guild_id: int,
    request: Request,
    session: CurrentSession,
    ctx: GuildContextDep,
    category: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    if category is not None and category not in LOG_CATEGORIES:
        raise HTTPException(status_code=422, detail="Unknown log category.")
    rows = await request.app.state.db.list_activity(
        ctx.guild_id, limit=limit + 1, before_id=before_id, category=category
    )
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [serialize_activity(row) for row in page_rows]
    return {
        "items": items,
        "has_more": has_more,
        "next_before_id": items[-1]["id"] if has_more and items else None,
        "categories": list(LOG_CATEGORIES),
    }


@router.get("/guilds/{guild_id}/settings")
async def guild_settings(
    guild_id: int, request: Request, session: CurrentSession, ctx: GuildContextDep
) -> dict[str, Any]:
    return await build_settings_payload(
        request.app.state.settings,
        request.app.state.bot,
        request.app.state.db,
        ctx.guild,
    )


# ----------------------------------------------------------------------
# Voice Connect configuration and runtime
# ----------------------------------------------------------------------
@router.get("/guilds/{guild_id}/voice")
async def get_voice(
    guild_id: int, request: Request, session: CurrentSession, ctx: GuildContextDep
) -> dict[str, Any]:
    return await build_voice_view(
        request.app.state.bot, request.app.state.db, ctx.guild
    )


@router.get("/guilds/{guild_id}/voice/runtime")
async def get_voice_runtime(
    guild_id: int, request: Request, session: CurrentSession, ctx: GuildContextDep
) -> dict[str, Any]:
    db = request.app.state.db
    bot = request.app.state.bot
    config = await db.get_voice_config(ctx.guild_id)
    state = await db.get_voice_state(ctx.guild_id)
    module_enabled = await db.is_module_enabled(
        ctx.guild_id, VOICE_MODULE_KEY, default=True
    )
    runtime = await build_voice_runtime(
        bot, getattr(bot, "module_loader", None), ctx.guild, state, config, module_enabled
    )
    return {"runtime": runtime, "module_enabled": module_enabled}


def _channel_label(guild: Any, channel_id: int | None) -> str:
    if channel_id is None:
        return "None"
    channel = guild.get_channel(int(channel_id))
    name = getattr(channel, "name", None)
    return f"#{name}" if name else f"Deleted channel ({channel_id})"


def _voice_changes(
    old: dict[str, Any], new: dict[str, Any], guild: Any
) -> list[str]:
    changes: list[str] = []
    old_channel = old.get("default_channel_id")
    new_channel = int(new["default_channel_id"]) if new["default_channel_id"] is not None else None
    if old_channel != new_channel:
        changes.append(
            f"Default channel: {_channel_label(guild, old_channel)} -> {_channel_label(guild, new_channel)}"
        )
    if bool(old.get("auto_reconnect", True)) != bool(new["auto_reconnect"]):
        changes.append(f"Auto reconnect: {'On' if new['auto_reconnect'] else 'Off'}")
    if int(old.get("reconnect_delay_seconds", 5)) != int(new["reconnect_delay_seconds"]):
        changes.append(
            f"Reconnect delay: {old.get('reconnect_delay_seconds', 5)}s -> {new['reconnect_delay_seconds']}s"
        )
    if int(old.get("reconnect_max_attempts", 5)) != int(new["reconnect_max_attempts"]):
        changes.append(
            f"Max attempts: {old.get('reconnect_max_attempts', 5)} -> {new['reconnect_max_attempts']}"
        )
    if bool(old.get("default_mute", False)) != bool(new["default_mute"]):
        changes.append(f"Default mute: {'On' if new['default_mute'] else 'Off'}")
    if bool(old.get("default_deafen", False)) != bool(new["default_deafen"]):
        changes.append(f"Default deafen: {'On' if new['default_deafen'] else 'Off'}")
    return changes


@router.put("/guilds/{guild_id}/voice")
async def save_voice(
    guild_id: int,
    payload: VoiceSettingsPayload,
    request: Request,
    session: CsrfSession,
    ctx: GuildContextDep,
) -> dict[str, Any]:
    db = request.app.state.db
    bot = request.app.state.bot
    guild = ctx.guild
    channel_id = int(payload.default_channel_id) if payload.default_channel_id is not None else None

    if channel_id is not None:
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.VoiceChannel):
            raise HTTPException(
                status_code=422,
                detail="The selected voice channel no longer exists in this server. Refresh and choose another.",
            )
        me = getattr(guild, "me", None)
        if me is not None:
            missing = missing_voice_permissions(channel, me)
            if missing:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"The bot cannot use #{channel.name}: missing "
                        f"{', '.join(missing)} permission(s)."
                    ),
                )

    old_config = await db.get_voice_config(ctx.guild_id)
    new_config = {
        "default_channel_id": payload.default_channel_id,
        "auto_reconnect": bool(payload.auto_reconnect),
        "reconnect_delay_seconds": int(payload.reconnect_delay_seconds),
        "reconnect_max_attempts": int(payload.reconnect_max_attempts),
        "default_mute": bool(payload.default_mute),
        "default_deafen": bool(payload.default_deafen),
    }
    changes = _voice_changes(old_config, new_config, guild)

    await ensure_guild_row(db, guild)
    await db.save_voice_config(
        ctx.guild_id,
        default_channel_id=channel_id,
        auto_reconnect=new_config["auto_reconnect"],
        reconnect_delay_seconds=new_config["reconnect_delay_seconds"],
        reconnect_max_attempts=new_config["reconnect_max_attempts"],
        default_mute=new_config["default_mute"],
        default_deafen=new_config["default_deafen"],
        updated_by=int(session["user_id"]),
    )

    loader = getattr(bot, "module_loader", None)
    if loader is not None:
        await loader.notify_config_changed(VOICE_MODULE_KEY, ctx.guild_id)

    if changes:
        await db.log_activity(
            ctx.guild_id,
            "module",
            "voice_settings_updated",
            actor_id=int(session["user_id"]),
            actor_name=session_actor_name(session),
            source="dashboard",
            details="Updated Voice Connect: " + "; ".join(changes) + ".",
        )

    view = await build_voice_view(bot, db, guild)
    view["changed"] = bool(changes)
    view["changes"] = changes
    return view
