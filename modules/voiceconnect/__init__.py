"""Voice Connect extension entry point."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .voiceconnect import VoiceConnect

if TYPE_CHECKING:
    from core.bot import ManagementBot


async def setup(bot: "ManagementBot") -> None:
    await bot.add_cog(VoiceConnect(bot))
