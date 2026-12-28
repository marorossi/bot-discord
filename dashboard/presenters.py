"""Read-only presenters that turn Discord/DB data into safe API payloads."""

from __future__ import annotations

import platform
import re
from datetime import datetime, timezone
from typing import Any

import discord

from config import Settings
from core.database import Database
from core.logger import get_logger
from modules.registry import MODULES, ModuleDefinition

logger = get_logger("dashboard.presenters")

_HEX_RE = re.compile(r"^[a-fA-F0-9]{16,128}$")
_CATEGORY_LABELS = {
    "voice": "Voice",
    "module": "Modules",
    "system": "System",
    "guild": "Server",
    "dashboard": "Dashboard",
}
VOICE_MODULE_KEY = "voiceconnect"


# ----------------------------------------------------------------------
# Formatting helpers
# ----------------------------------------------------------------------
def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _hash_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value if _HEX_RE.match(value) else None
    key = getattr(value, "key", None)
    if isinstance(key, str) and _HEX_RE.match(key):
        return key
    return None


def user_avatar_url(user_id: int | str, avatar_hash: Any) -> str | None:
    valid_hash = _hash_value(avatar_hash)
    if valid_hash is None:
        return None
    return f"https://cdn.discordapp.com/avatars/{int(user_id)}/{valid_hash}.png?size=128"


def default_avatar_url(user_id: int | str) -> str:
    index = (int(user_id) >> 22) % 6
    return f"https://cdn.discordapp.com/embed/avatars/{index}.png"


def guild_icon_url(guild_id: int | str, icon_hash: Any) -> str | None:
    valid_hash = _hash_value(icon_hash)
    if valid_hash is None:
        return None
    return f"https://cdn.discordapp.com/icons/{int(guild_id)}/{valid_hash}.png?size=128"


def session_user_payload(session: dict[str, Any]) -> dict[str, Any]:
    user_id = int(session["user_id"])
    return {
        "id": str(user_id),
        "username": session["username"],
        "global_name": session.get("global_name"),
        "avatar_url": user_avatar_url(user_id, session.get("avatar"))
        or default_avatar_url(user_id),
    }


def session_actor_name(session: dict[str, Any]) -> str:
    return str(session.get("global_name") or session.get("username") or "Dashboard user")


# ----------------------------------------------------------------------
# Guild and module serialization
# ----------------------------------------------------------------------
def _count(items: Any) -> int:
    try:
        return len(items or [])
    except TypeError:
        return 0


def serialize_guild(guild: Any) -> dict[str, Any]:
    guild_id = int(guild.id)
    me = getattr(guild, "me", None)
    owner = None
    try:
        owner = getattr(guild, "owner", None)
    except Exception:  # pragma: no cover - owner lookup is cache based
        owner = None

    owner_id = getattr(guild, "owner_id", None)
    owner_name = getattr(owner, "display_name", None) if owner is not None else None
    if owner_name is None:
        try:
            member = guild.get_member(owner_id) if owner_id is not None else None
            owner_name = getattr(member, "display_name", None) if member is not None else None
        except Exception:  # pragma: no cover
            owner_name = None

    text_channels = list(getattr(guild, "text_channels", []) or [])
    voice_channels = list(getattr(guild, "voice_channels", []) or [])
    categories = list(getattr(guild, "categories", []) or [])
    roles = list(getattr(guild, "roles", []) or [])

    return {
        "id": str(guild_id),
        "name": str(getattr(guild, "name", "Unknown Server")),
        "icon_url": guild_icon_url(guild_id, getattr(guild, "icon", None)),
        "description": getattr(guild, "description", None),
        "owner_id": str(owner_id) if owner_id is not None else None,
        "owner_name": owner_name,
        "member_count": int(getattr(guild, "member_count", 0) or 0),
        "created_at": iso(getattr(guild, "created_at", None)),
        "joined_at": iso(getattr(me, "joined_at", None)),
        "channels": {
            "total": len(text_channels) + len(voice_channels) + len(categories),
            "text": len(text_channels),
            "voice": len(voice_channels),
            "categories": len(categories),
        },
        "roles_count": len(roles),
    }


async def ensure_guild_row(db: Database, guild: Any) -> None:
    await db.ensure_guild(
        int(guild.id),
        name=str(getattr(guild, "name", "")),
        icon_url=guild_icon_url(guild.id, getattr(guild, "icon", None)),
        owner_id=getattr(guild, "owner_id", None),
        member_count=int(getattr(guild, "member_count", 0) or 0),
    )


async def build_module_items(db: Database, guild_id: int) -> list[dict[str, Any]]:
    states = await db.get_guild_modules(guild_id)
    items: list[dict[str, Any]] = []
    for module in MODULES:
        enabled = (
            states.get(module.key, module.default_enabled) if module.available else False
        )
        item = module.public_dict(enabled)
        if not module.available:
            item["enabled"] = False
        items.append(item)
    return items


def _module_item(definition: ModuleDefinition, enabled: bool) -> dict[str, Any]:
    item = definition.public_dict(enabled)
    if not definition.available:
        item["enabled"] = False
    return item


def serialize_activity(row: dict[str, Any]) -> dict[str, Any]:
    guild_id = row.get("guild_id")
    actor_id = row.get("actor_id")
    return {
        "id": int(row["id"]),
        "guild_id": str(guild_id) if guild_id is not None else None,
        "category": row["category"],
        "category_label": _CATEGORY_LABELS.get(row["category"], row["category"].title()),
        "action": row["action"],
        "actor_id": str(actor_id) if actor_id is not None else None,
        "actor_name": row.get("actor_name"),
        "source": row.get("source", "system"),
        "details": row.get("details"),
        "created_at": row["created_at"],
    }


# ----------------------------------------------------------------------
# Voice Connect view
# ----------------------------------------------------------------------
def _vc_is_connected(voice_client: Any) -> bool:
    if voice_client is None:
        return False
    checker = getattr(voice_client, "is_connected", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:  # pragma: no cover
            return False
    return bool(checker)


def _resolve_voice_channel(guild: Any, channel_id: Any) -> Any | None:
    if channel_id is None:
        return None
    getter = getattr(guild, "get_channel", None)
    if not callable(getter):
        return None
    try:
        channel = getter(int(channel_id))
    except Exception:  # pragma: no cover
        return None
    if isinstance(channel, discord.VoiceChannel):
        return channel
    return None


def build_voice_channels(guild: Any) -> list[dict[str, Any]]:
    me = getattr(guild, "me", None)
    channels = list(getattr(guild, "voice_channels", []) or [])

    def sort_key(channel: Any) -> tuple[Any, ...]:
        category = getattr(channel, "category", None)
        category_position = getattr(category, "position", -1) if category is not None else -1
        category_id = getattr(category, "id", 0) if category is not None else 0
        return (
            int(category_position if category_position is not None else -1),
            int(category_id or 0),
            int(getattr(channel, "position", 0) or 0),
            str(getattr(channel, "name", "")).casefold(),
        )

    result: list[dict[str, Any]] = []
    for channel in sorted(channels, key=sort_key):
        permissions = None
        if me is not None:
            try:
                permissions = channel.permissions_for(me)
            except Exception:  # pragma: no cover
                permissions = None
        view_channel = bool(getattr(permissions, "view_channel", False)) if permissions else False
        connect = bool(getattr(permissions, "connect", False)) if permissions else False
        speak = bool(getattr(permissions, "speak", False)) if permissions else False
        category = getattr(channel, "category", None)
        result.append(
            {
                "id": str(channel.id),
                "name": str(getattr(channel, "name", "voice")),
                "category": str(getattr(category, "name", "")) if category is not None else None,
                "member_count": _count(getattr(channel, "members", [])),
                "user_limit": int(getattr(channel, "user_limit", 0) or 0),
                "permissions": {
                    "view_channel": view_channel,
                    "connect": connect,
                    "speak": speak,
                    "usable": view_channel and connect and speak,
                },
            }
        )
    return result


def build_voice_config_public(config: dict[str, Any]) -> dict[str, Any]:
    default_channel_id = config.get("default_channel_id")
    return {
        "default_channel_id": str(default_channel_id) if default_channel_id is not None else None,
        "auto_reconnect": bool(config.get("auto_reconnect", True)),
        "reconnect_delay_seconds": int(config.get("reconnect_delay_seconds", 5)),
        "reconnect_max_attempts": int(config.get("reconnect_max_attempts", 5)),
        "default_mute": bool(config.get("default_mute", False)),
        "default_deafen": bool(config.get("default_deafen", False)),
        "updated_at": config.get("updated_at"),
    }


async def build_voice_runtime(
    bot: Any,
    loader: Any,
    guild: Any,
    state: dict[str, Any],
    config: dict[str, Any],
    module_enabled: bool,
) -> dict[str, Any]:
    guild_id = int(guild.id)
    live: dict[str, Any] | None = None
    if loader is not None:
        live = await loader.get_module_runtime(VOICE_MODULE_KEY, guild_id)

    voice_client = getattr(guild, "voice_client", None)
    vc_connected = _vc_is_connected(voice_client)
    connected = bool(live.get("connected")) if live is not None else vc_connected

    reconnecting = bool(live.get("reconnecting")) if live is not None else False
    channel = None
    if connected and voice_client is not None:
        channel = getattr(voice_client, "channel", None)
    if channel is None and connected and live is not None and live.get("channel_id") is not None:
        channel = _resolve_voice_channel(guild, live.get("channel_id"))
    if channel is None and reconnecting:
        target_id = None
        if live is not None:
            target_id = live.get("channel_id")
        if target_id is None:
            target_id = state.get("channel_id") or config.get("default_channel_id")
        channel = _resolve_voice_channel(guild, target_id)

    channel_id = getattr(channel, "id", None) if channel is not None else None
    channel_name = getattr(channel, "name", None) if channel is not None else None
    if channel_id is None and live is not None and live.get("channel_id") is not None:
        channel_id = live.get("channel_id")
        channel_name = live.get("channel_name") or channel_name

    me = getattr(guild, "me", None)
    voice_state = getattr(me, "voice", None) if me is not None else None
    fallback_mute = bool(voice_state.self_mute) if voice_state is not None else bool(state.get("self_mute"))
    fallback_deaf = bool(voice_state.self_deaf) if voice_state is not None else bool(state.get("self_deafen"))
    fallback_server_mute = bool(getattr(voice_state, "mute", False)) if voice_state is not None else False
    fallback_server_deaf = bool(getattr(voice_state, "deaf", False)) if voice_state is not None else False

    def pick(name: str, fallback: Any) -> Any:
        if live is not None and name in live:
            return live[name]
        return fallback

    latency_ms = pick("latency_ms", None)
    if latency_ms is None and vc_connected and voice_client is not None:
        try:
            latency_ms = round(float(voice_client.latency) * 1000, 1)
        except Exception:  # pragma: no cover
            latency_ms = None
    if latency_ms is not None:
        try:
            latency_ms = round(float(latency_ms), 1)
        except (TypeError, ValueError):
            latency_ms = None

    return {
        "connected": connected,
        "channel_id": str(channel_id) if channel_id is not None else None,
        "channel_name": channel_name,
        "latency_ms": latency_ms,
        "desired_connected": bool(state.get("desired_connected")),
        "self_mute": bool(pick("self_mute", fallback_mute)),
        "self_deafen": bool(pick("self_deafen", fallback_deaf)),
        "server_mute": bool(pick("server_mute", fallback_server_mute)),
        "server_deafen": bool(pick("server_deafen", fallback_server_deaf)),
        "reconnecting": reconnecting,
        "reconnect_attempt": pick("reconnect_attempt", None),
        "last_reconnect_error": pick("last_reconnect_error", None),
        "cog_loaded": bool(pick("cog_loaded", False)),
        "updated_at": state.get("updated_at"),
        "module_enabled": module_enabled,
    }


async def build_voice_view(bot: Any, db: Database, guild: Any) -> dict[str, Any]:
    guild_id = int(guild.id)
    loader = getattr(bot, "module_loader", None)
    config = await db.get_voice_config(guild_id)
    state = await db.get_voice_state(guild_id)
    module_enabled = await db.is_module_enabled(
        guild_id, VOICE_MODULE_KEY, default=True
    )
    runtime = await build_voice_runtime(
        bot, loader, guild, state, config, module_enabled
    )
    channels = build_voice_channels(guild)
    public_config = build_voice_config_public(config)
    default_id = public_config["default_channel_id"]
    default_available = True if default_id is None else any(
        channel["id"] == default_id for channel in channels
    )
    return {
        "module_enabled": module_enabled,
        "config": public_config,
        "runtime": runtime,
        "channels": channels,
        "default_channel_available": default_available,
    }


def _voice_warnings(voice_view: dict[str, Any]) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    if not voice_view.get("module_enabled"):
        return warnings
    default_id = voice_view["config"].get("default_channel_id")
    if default_id is not None and not voice_view.get("default_channel_available"):
        warnings.append(
            {
                "severity": "warning",
                "title": "Default voice channel is missing",
                "message": "The saved default voice channel no longer exists. Choose a new one in Voice Management.",
                "page": "voice",
            }
        )
    elif default_id is not None:
        channel = next(
            (item for item in voice_view["channels"] if item["id"] == default_id), None
        )
        if channel is not None and not channel["permissions"]["usable"]:
            missing: list[str] = []
            if not channel["permissions"]["view_channel"]:
                missing.append("View Channel")
            if not channel["permissions"]["connect"]:
                missing.append("Connect")
            if not channel["permissions"]["speak"]:
                missing.append("Speak")
            warnings.append(
                {
                    "severity": "warning",
                    "title": "Default voice channel needs permissions",
                    "message": f"The bot is missing {', '.join(missing) or 'required permissions'} in #{channel['name']}.",
                    "page": "voice",
                }
            )
    return warnings


# ----------------------------------------------------------------------
# Overview
# ----------------------------------------------------------------------
async def build_overview(bot: Any, db: Database, guild: Any) -> dict[str, Any]:
    guild_id = int(guild.id)
    guild_payload = serialize_guild(guild)
    modules = await build_module_items(db, guild_id)
    voice_view = await build_voice_view(bot, db, guild)

    now = datetime.now(timezone.utc)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")
    activity_today = await db.count_activity_since(guild_id, midnight)
    recent_rows = await db.list_activity(guild_id, limit=6)
    recent_activity = [serialize_activity(row) for row in recent_rows]

    available = [item for item in modules if item["available"]]
    planned = [item for item in modules if not item["available"]]
    active_modules = sum(1 for item in available if item["enabled"])
    voice_channel_members = sum(
        _count(getattr(channel, "members", []))
        for channel in (getattr(guild, "voice_channels", []) or [])
    )

    warnings = _voice_warnings(voice_view)
    sync_info = dict(getattr(bot, "command_sync_info", {}) or {})
    if sync_info.get("ok") is False:
        warnings.append(
            {
                "severity": "error",
                "title": "Slash command sync failed",
                "message": "The last application command sync did not complete. Check Bot Settings and the logs.",
                "page": "settings",
            }
        )
    runtime = voice_view["runtime"]
    if voice_view["module_enabled"] and runtime.get("last_reconnect_error"):
        warnings.append(
            {
                "severity": "warning",
                "title": "Voice reconnect needs attention",
                "message": str(runtime["last_reconnect_error"]),
                "page": "voice",
            }
        )

    try:
        snapshot = bot.status_snapshot()
    except Exception:  # pragma: no cover - defensive for partial bot objects
        snapshot = {"online": False, "latency_ms": None, "user": None}

    return {
        "guild": guild_payload,
        "bot": {
            "online": bool(snapshot.get("online")),
            "latency_ms": snapshot.get("latency_ms"),
            "user": snapshot.get("user"),
        },
        "stats": {
            "members": guild_payload["member_count"],
            "voice_members": voice_channel_members,
            "active_modules": active_modules,
            "available_modules": len(available),
            "planned_modules": len(planned),
            "activity_today": activity_today,
            "voice_connected": bool(runtime.get("connected")),
            "voice_reconnecting": bool(runtime.get("reconnecting")),
        },
        "modules": modules,
        "voice": voice_view,
        "recent_activity": recent_activity,
        "warnings": warnings,
    }


# ----------------------------------------------------------------------
# Bot settings / diagnostics
# ----------------------------------------------------------------------
def _permission_value(permissions: Any, name: str) -> bool:
    if permissions is None:
        return False
    try:
        value = getattr(permissions, name)
    except Exception:  # pragma: no cover
        return False
    return bool(value)


async def build_settings_payload(
    settings: Settings, bot: Any, db: Database, guild: Any
) -> dict[str, Any]:
    guild_id = int(guild.id)
    snapshot = bot.status_snapshot()

    commands: list[dict[str, str]] = []
    tree = getattr(bot, "tree", None)
    get_commands = getattr(tree, "get_commands", None)
    if callable(get_commands):
        try:
            seen_commands: set[str] = set()
            guild_commands = list(get_commands(guild=guild))
            try:
                global_commands = list(get_commands())
            except TypeError:
                global_commands = []
            for command in (*guild_commands, *global_commands):
                name = getattr(command, "qualified_name", None) or getattr(
                    command, "name", None
                )
                if not name or str(name) in seen_commands:
                    continue
                seen_commands.add(str(name))
                commands.append(
                    {
                        "name": str(name),
                        "description": str(getattr(command, "description", "") or ""),
                    }
                )
        except Exception:  # noqa: BLE001
            logger.exception("Could not list application commands for the settings page.")
    commands.sort(key=lambda item: item["name"])

    me = getattr(guild, "me", None)
    guild_permissions = getattr(me, "guild_permissions", None)
    required = [
        ("view_channel", "View Channels"),
        ("send_messages", "Send Messages"),
        ("embed_links", "Embed Links"),
        ("read_message_history", "Read Message History"),
        ("connect", "Connect"),
        ("speak", "Speak"),
    ]
    permissions: dict[str, Any] = {
        key: {"label": label, "granted": _permission_value(guild_permissions, key)}
        for key, label in required
    }
    permissions["meets_phase1"] = all(
        permissions[key]["granted"] for key, _ in required
    )

    db_stats = await db.get_database_stats()
    last_backup_at = await db.get_app_setting("last_backup_at")
    last_backup_file = await db.get_app_setting("last_backup_file")
    return {
        "guild": serialize_guild(guild),
        "runtime": snapshot,
        "commands": commands,
        "permissions": permissions,
        "diagnostics": {
            "app_version": settings.app_version,
            "python_version": platform.python_version(),
            "discord_py_version": getattr(discord, "__version__", "unknown"),
            "database_schema_version": db_stats.get("schema_version", 0),
            "database_size_bytes": db_stats.get("size_bytes", 0),
            "last_backup_at": last_backup_at,
            "last_backup_file": last_backup_file,
            "backup_interval_hours": settings.backup_interval_hours,
            "backup_keep": settings.backup_keep,
            "command_sync": snapshot.get("command_sync", {}),
            "oauth_scopes": ["identify", "guilds"],
            "session_hours": settings.session_hours,
            "oauth_configured": settings.oauth_configured,
        },
        "planned_module_count": sum(1 for module in MODULES if not module.available),
    }
