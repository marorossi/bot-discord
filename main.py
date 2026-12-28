"""Application entry point.

Starts the shared services, the FastAPI dashboard and (when configured) the
Discord bot in the same asyncio event loop. Feature logic lives in modules;
this file only wires the process together.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys

import discord
import uvicorn

from config import ConfigError, Settings, load_settings
from core.bot import ManagementBot
from core.database import Database
from core.logger import configure_logging, get_logger
from core.maintenance import backup_loop
from dashboard.app import create_app

logger = get_logger("main")


async def _run_bot(bot: ManagementBot, token: str) -> None:
    """Run the bot without taking the dashboard down if Discord fails."""

    try:
        await bot.start(token)
    except asyncio.CancelledError:
        raise
    except discord.LoginFailure:
        logger.critical(
            "Discord rejected the bot token. Update DISCORD_TOKEN in .env and restart. "
            "The dashboard remains available without a bot connection."
        )
    except discord.PrivilegedIntentsRequired:
        logger.critical(
            "Discord requires a privileged intent that is not enabled in the Developer Portal. "
            "The dashboard remains available without a bot connection."
        )
    except Exception:  # noqa: BLE001 - keep the dashboard online
        logger.exception(
            "The Discord bot stopped unexpectedly. The dashboard remains available."
        )
    finally:
        if not bot.is_closed():
            with contextlib.suppress(Exception):
                await bot.close()


async def async_main(
    settings: Settings | None = None, *, dashboard_only: bool = False
) -> int:
    if settings is None:
        try:
            settings = load_settings()
        except ConfigError as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2

    configure_logging(settings)
    logger.info("%s v%s starting (Phase 1)...", settings.app_name, settings.app_version)

    db = Database(settings.database_path)
    await db.initialize()
    removed_sessions = await db.cleanup_expired_sessions()
    if removed_sessions:
        logger.info("Removed %s expired dashboard session(s).", removed_sessions)

    if not settings.oauth_configured:
        logger.warning(
            "Discord OAuth is not fully configured. Set DISCORD_CLIENT_ID, "
            "DISCORD_CLIENT_SECRET and a 32+ character DASHBOARD_SECRET_KEY in .env "
            "to enable dashboard sign-in."
        )
    if not settings.bot_configured and not dashboard_only:
        logger.warning(
            "DISCORD_TOKEN is not set. The dashboard will start in offline mode and "
            "the Discord bot will not connect."
        )

    bot = ManagementBot(settings, db)
    app = create_app(settings, db, bot)

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.dashboard_host,
            port=settings.dashboard_port,
            loop="asyncio",
            log_config=None,
            access_log=False,
            server_header=False,
            proxy_headers=False,
            timeout_keep_alive=15,
            timeout_graceful_shutdown=10,
        )
    )

    dashboard_task = asyncio.create_task(server.serve(), name="dashboard-server")
    backup_task = asyncio.create_task(
        backup_loop(
            db,
            settings.backup_dir,
            interval_hours=settings.backup_interval_hours,
            keep=settings.backup_keep,
        ),
        name="database-backups",
    )

    bot_task: asyncio.Task[None] | None = None
    if settings.bot_configured and not dashboard_only:
        bot_task = asyncio.create_task(
            _run_bot(bot, settings.discord_token), name="discord-bot"
        )
        logger.info("Discord bot service starting in the background.")
    else:
        logger.info("Discord bot service is not started (no token or dashboard-only mode).")

    logger.info(
        "Dashboard listening on http://%s:%s (public URL: %s)",
        settings.dashboard_host,
        settings.dashboard_port,
        settings.dashboard_base_url,
    )

    exit_code = 0
    try:
        try:
            await dashboard_task
        except SystemExit as exc:
            logger.error(
                "The dashboard server failed to start. Check that port %s is free and "
                "DASHBOARD_HOST is valid.",
                settings.dashboard_port,
            )
            exit_code = int(exc.code or 1) if isinstance(exc.code, int) else 1
    finally:
        backup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await backup_task
        if bot_task is not None:
            if not bot_task.done():
                bot_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await bot_task
        if not bot.is_closed():
            with contextlib.suppress(Exception):
                await bot.close()
        logger.info("Shutdown complete.")
    return exit_code


def main() -> int:
    try:
        return asyncio.run(async_main())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
