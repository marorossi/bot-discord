"""Create a consistent SQLite backup from the command line.

Usage (from the project root, using the virtual environment):

    .venv\\Scripts\\python.exe scripts\\backup_db.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import ConfigError, load_settings  # noqa: E402
from core.database import Database, utc_now  # noqa: E402


async def _run() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if not settings.database_path.exists():
        print(
            f"Database not found at {settings.database_path}. Start the app once so it can be created.",
            file=sys.stderr,
        )
        return 1

    db = Database(settings.database_path)
    await db.initialize()
    path = await db.create_backup(settings.backup_dir, keep=settings.backup_keep)
    await db.set_app_setting("last_backup_at", utc_now())
    await db.set_app_setting("last_backup_file", path.name)
    size = path.stat().st_size
    print(f"Backup created: {path}")
    print(f"Size: {size} bytes | Retention: last {settings.backup_keep} backups")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
