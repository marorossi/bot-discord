"""Permission helpers shared by slash commands and the dashboard."""

from __future__ import annotations

from typing import Iterable

import discord

# Discord permission bit values (https://discord.com/developers/docs/topics/permissions)
ADMINISTRATOR = 1 << 3
MANAGE_GUILD = 1 << 5
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
READ_MESSAGE_HISTORY = 1 << 16
CONNECT = 1 << 20
SPEAK = 1 << 21

# Permissions requested by the Phase 1 bot invite link.
PHASE1_INVITE_PERMISSIONS = (
    VIEW_CHANNEL
    | SEND_MESSAGES
    | EMBED_LINKS
    | READ_MESSAGE_HISTORY
    | CONNECT
    | SPEAK
)


def has_manage_guild_permissions(member: discord.Member) -> bool:
    """Return True when a guild member is an administrator or server manager."""

    permissions = getattr(member, "guild_permissions", None)
    if permissions is None:
        return False
    return bool(permissions.administrator or permissions.manage_guild)


def permissions_allow_management(permissions: int) -> bool:
    """Check a raw Discord permission bitfield from OAuth."""

    return bool(permissions & (ADMINISTRATOR | MANAGE_GUILD))


def permission_names(permissions: int, names: Iterable[str]) -> dict[str, bool]:
    """Return selected permission flags from a raw permission bitfield."""

    bit_map = {
        "view_channel": VIEW_CHANNEL,
        "send_messages": SEND_MESSAGES,
        "embed_links": EMBED_LINKS,
        "read_message_history": READ_MESSAGE_HISTORY,
        "connect": CONNECT,
        "speak": SPEAK,
        "manage_guild": MANAGE_GUILD,
        "administrator": ADMINISTRATOR,
    }
    return {name: bool(permissions & bit_map[name]) for name in names if name in bit_map}


def missing_voice_permissions(
    channel: discord.abc.GuildChannel, member: discord.Member
) -> list[str]:
    """Return human-readable voice permissions the bot is missing in a channel."""

    permissions = channel.permissions_for(member)
    missing: list[str] = []
    if not permissions.view_channel:
        missing.append("View Channel")
    if not permissions.connect:
        missing.append("Connect")
    if not permissions.speak:
        missing.append("Speak")
    return missing
