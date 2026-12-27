"""Central registry describing available and planned feature modules.

The registry is the single source of truth for the module loader and the
dashboard. A planned module is listed for the roadmap but has no code and
cannot be enabled until a future phase marks it available and ships its cog.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    name: str
    description: str
    icon: str
    page: str
    available: bool
    default_enabled: bool
    version: str
    features: tuple[str, ...] = ()
    extension: str | None = None

    def public_dict(self, enabled: bool | None = None) -> dict[str, Any]:
        data = asdict(self)
        data["features"] = list(self.features)
        data["enabled"] = bool(enabled) if self.available else False
        if not self.available:
            data["enabled"] = False
        return data


MODULES: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        key="voiceconnect",
        name="Voice Connect",
        description=(
            "Keep the bot connected to voice, move between channels, control "
            "mute and deafen state, and recover automatically after drops."
        ),
        icon="mic",
        page="voice",
        available=True,
        default_enabled=True,
        version="0.1.0",
        features=(
            "/join and /leave",
            "/reconnect with automatic retries",
            "/mute, /unmute, /deafen, /undeafen",
            "/voice-status",
            "Persisted per-server configuration",
        ),
        extension="modules.voiceconnect.voiceconnect",
    ),
    ModuleDefinition(
        key="verification",
        name="Verification",
        description="Gate new members behind a verifiable role assignment flow.",
        icon="shield-check",
        page="verification",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Verification panels", "Role assignment", "Join gate"),
    ),
    ModuleDefinition(
        key="tickets",
        name="Ticket System",
        description="Private support channels with staff controls and transcripts.",
        icon="ticket",
        page="tickets",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Ticket panels", "Private threads/channels", "Staff workflows"),
    ),
    ModuleDefinition(
        key="moderation",
        name="Moderation",
        description="Slash-command moderation with case history and clear audit trails.",
        icon="gavel",
        page="moderation",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Warn, timeout, kick, ban", "Case history", "Audit trail"),
    ),
    ModuleDefinition(
        key="welcome",
        name="Welcome System",
        description="Greet new members with configurable embeds and direct messages.",
        icon="sparkles",
        page="welcome",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Welcome channel", "Embed builder", "Direct messages"),
    ),
    ModuleDefinition(
        key="autorole",
        name="Auto Roles",
        description="Assign roles automatically when members join or receive another role.",
        icon="user-plus",
        page="autoroles",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Join roles", "Role grants", "Safe hierarchy checks"),
    ),
    ModuleDefinition(
        key="automod",
        name="Auto Moderation",
        description="Detect and act on unwanted messages with configurable rules.",
        icon="shield-alert",
        page="automod",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Keyword and spam rules", "Escalation actions", "Exemptions"),
    ),
    ModuleDefinition(
        key="logs",
        name="Server Logs",
        description="Send curated Discord event logs to dedicated channels.",
        icon="scroll",
        page="logs",
        available=False,
        default_enabled=False,
        version="planned",
        features=("Event log channels", "Message and member events", "Filters"),
    ),
)

MODULES_BY_KEY: dict[str, ModuleDefinition] = {module.key: module for module in MODULES}


def get_module(key: str) -> ModuleDefinition | None:
    return MODULES_BY_KEY.get(key)


def available_modules() -> tuple[ModuleDefinition, ...]:
    return tuple(module for module in MODULES if module.available)


def planned_modules() -> tuple[ModuleDefinition, ...]:
    return tuple(module for module in MODULES if not module.available)
