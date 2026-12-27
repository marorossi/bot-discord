"""Background maintenance tasks (database backups)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from core.database import Database, utc_now
from core.logger import get_logger

logger = get_logger("maintenance")


async def backup_loop(
    db: Database,
    backup_dir: Path,
    *,
    interval_hours: int,
    keep: int,
) -> None:
    """Create a consistent backup on startup and then every N hours."""

    if interval_hours <= 0:
        logger.info("Automatic database backups are disabled (BACKUP_INTERVAL_HOURS=0).")
        return

    while True:
        try:
            path = await db.create_backup(backup_dir, keep=keep)
            created_at = utc_now()
            await db.set_app_setting("last_backup_at", created_at)
            await db.set_app_setting("last_backup_file", path.name)
            logger.info("Database backup created: %s (keeping last %s)", path.name, keep)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - backup failure must not stop the app
            logger.exception("Automatic database backup failed; will retry later.")
        await asyncio.sleep(interval_hours * 3600)
