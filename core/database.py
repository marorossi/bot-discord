"""Async SQLite persistence layer shared by every module and the dashboard.

Design notes
------------
* Every operation opens a short-lived ``aiosqlite`` connection. SQLite in WAL
  mode handles this efficiently, and it avoids one task accidentally committing
  or rolling back another task's transaction.
* Migrations are ordered, additive and recorded in ``schema_migrations``. They
  never drop or recreate existing tables, so user data survives upgrades.
* All feature settings are scoped by ``guild_id``.
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Iterable, Sequence

import aiosqlite

from core.logger import get_logger

logger = get_logger("database")

_MODULE_DEFAULT_VOICE_CONFIG: dict[str, Any] = {
    "default_channel_id": None,
    "auto_reconnect": True,
    "reconnect_delay_seconds": 5,
    "reconnect_max_attempts": 5,
    "default_mute": False,
    "default_deafen": False,
}

_MODULE_DEFAULT_VOICE_STATE: dict[str, Any] = {
    "channel_id": None,
    "desired_connected": False,
    "self_mute": False,
    "self_deafen": False,
}


def utc_now() -> str:
    """Return the current UTC time as a sortable ISO-8601 string."""

    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def utc_after(*, seconds: int = 0, hours: int = 0, days: int = 0) -> str:
    """Return a sortable UTC timestamp offset from now."""

    delta = timedelta(seconds=seconds, hours=hours, days=days)
    return (
        (datetime.now(timezone.utc) + delta)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: list[Migration] = [
    Migration(
        version=1,
        name="initial_core_and_voice_connect",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS guilds (
                guild_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                icon_url TEXT,
                owner_id INTEGER,
                member_count INTEGER NOT NULL DEFAULT 0,
                bot_present INTEGER NOT NULL DEFAULT 1 CHECK (bot_present IN (0, 1)),
                joined_at TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS guild_modules (
                guild_id INTEGER NOT NULL,
                module_key TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                updated_at TEXT NOT NULL,
                updated_by INTEGER,
                PRIMARY KEY (guild_id, module_key),
                FOREIGN KEY (guild_id) REFERENCES guilds (guild_id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS voice_config (
                guild_id INTEGER PRIMARY KEY,
                default_channel_id INTEGER,
                auto_reconnect INTEGER NOT NULL DEFAULT 1 CHECK (auto_reconnect IN (0, 1)),
                reconnect_delay_seconds INTEGER NOT NULL DEFAULT 5
                    CHECK (reconnect_delay_seconds BETWEEN 1 AND 60),
                reconnect_max_attempts INTEGER NOT NULL DEFAULT 5
                    CHECK (reconnect_max_attempts BETWEEN 1 AND 10),
                default_mute INTEGER NOT NULL DEFAULT 0 CHECK (default_mute IN (0, 1)),
                default_deafen INTEGER NOT NULL DEFAULT 0 CHECK (default_deafen IN (0, 1)),
                updated_at TEXT NOT NULL,
                updated_by INTEGER,
                FOREIGN KEY (guild_id) REFERENCES guilds (guild_id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS voice_state (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                desired_connected INTEGER NOT NULL DEFAULT 0
                    CHECK (desired_connected IN (0, 1)),
                self_mute INTEGER NOT NULL DEFAULT 0 CHECK (self_mute IN (0, 1)),
                self_deafen INTEGER NOT NULL DEFAULT 0 CHECK (self_deafen IN (0, 1)),
                updated_at TEXT NOT NULL,
                FOREIGN KEY (guild_id) REFERENCES guilds (guild_id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS dashboard_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                global_name TEXT,
                avatar TEXT,
                access_token TEXT NOT NULL,
                csrf_token TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                category TEXT NOT NULL,
                action TEXT NOT NULL,
                actor_id INTEGER,
                actor_name TEXT,
                source TEXT NOT NULL DEFAULT 'system',
                details TEXT,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_activity_guild_id ON activity_logs (guild_id, id DESC)",
            """
            CREATE INDEX IF NOT EXISTS idx_activity_guild_category
            ON activity_logs (guild_id, category, id DESC)
            """,
            "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON dashboard_sessions (expires_at)",
            "CREATE INDEX IF NOT EXISTS idx_guilds_present ON guilds (bot_present)",
        ),
    ),
]


class Database:
    """Small async repository around SQLite."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._init_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Connection management and migrations
    # ------------------------------------------------------------------
    async def _open(self) -> aiosqlite.Connection:
        connection = await aiosqlite.connect(
            str(self.path), timeout=10.0, isolation_level=None
        )
        connection.row_factory = aiosqlite.Row
        await connection.execute("PRAGMA foreign_keys = ON")
        await connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    async def initialize(self) -> None:
        """Create the database if needed and apply pending migrations."""

        async with self._init_lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = await self._open()
            try:
                await connection.execute("PRAGMA journal_mode = WAL")
                await connection.execute("PRAGMA synchronous = NORMAL")
                await connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        applied_at TEXT NOT NULL
                    )
                    """
                )
                rows = await self._fetchall_on(
                    connection, "SELECT version FROM schema_migrations"
                )
                applied = {int(row["version"]) for row in rows}
                for migration in sorted(MIGRATIONS, key=lambda item: item.version):
                    if migration.version in applied:
                        continue
                    await self._apply_migration(connection, migration)
                    applied.add(migration.version)
                    logger.info(
                        "Applied database migration %s: %s",
                        migration.version,
                        migration.name,
                    )
                current = await self._fetchone_on(
                    connection,
                    "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations",
                )
                logger.info(
                    "Database ready at %s (schema version %s)",
                    self.path,
                    current["version"] if current else 0,
                )
            finally:
                await connection.close()

    async def _apply_migration(
        self, connection: aiosqlite.Connection, migration: Migration
    ) -> None:
        await connection.execute("BEGIN IMMEDIATE")
        try:
            existing = await self._fetchone_on(
                connection,
                "SELECT version FROM schema_migrations WHERE version = ?",
                (migration.version,),
            )
            if existing is not None:
                await connection.execute("ROLLBACK")
                return
            for statement in migration.statements:
                await connection.execute(statement)
            await connection.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (migration.version, migration.name, utc_now()),
            )
            await connection.execute("COMMIT")
        except Exception:
            await connection.execute("ROLLBACK")
            raise

    @staticmethod
    async def _fetchone_on(
        connection: aiosqlite.Connection, sql: str, params: Sequence[Any] = ()
    ) -> aiosqlite.Row | None:
        cursor = await connection.execute(sql, params)
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()

    @staticmethod
    async def _fetchall_on(
        connection: aiosqlite.Connection, sql: str, params: Sequence[Any] = ()
    ) -> list[aiosqlite.Row]:
        cursor = await connection.execute(sql, params)
        try:
            return list(await cursor.fetchall())
        finally:
            await cursor.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Yield a connection inside a ``BEGIN IMMEDIATE`` transaction."""

        connection = await self._open()
        try:
            await connection.execute("BEGIN IMMEDIATE")
            yield connection
            await connection.execute("COMMIT")
        except BaseException:
            try:
                await connection.execute("ROLLBACK")
            except Exception:  # pragma: no cover - defensive
                pass
            raise
        finally:
            await connection.close()

    async def ping(self) -> bool:
        row = await self.fetchone("SELECT 1 AS ok")
        return bool(row and row["ok"] == 1)

    # ------------------------------------------------------------------
    # Generic helpers
    # ------------------------------------------------------------------
    async def fetchone(
        self, sql: str, params: Sequence[Any] = ()
    ) -> aiosqlite.Row | None:
        connection = await self._open()
        try:
            return await self._fetchone_on(connection, sql, params)
        finally:
            await connection.close()

    async def fetchall(
        self, sql: str, params: Sequence[Any] = ()
    ) -> list[aiosqlite.Row]:
        connection = await self._open()
        try:
            return await self._fetchall_on(connection, sql, params)
        finally:
            await connection.close()

    async def execute(
        self, sql: str, params: Sequence[Any] = ()
    ) -> int:
        """Execute a single statement in autocommit mode.

        Returns ``lastrowid`` (or 0 when SQLite does not provide one).
        """

        connection = await self._open()
        try:
            cursor = await connection.execute(sql, params)
            try:
                return int(cursor.lastrowid or 0)
            finally:
                await cursor.close()
        finally:
            await connection.close()

    async def execute_rowcount(
        self, sql: str, params: Sequence[Any] = ()
    ) -> int:
        connection = await self._open()
        try:
            cursor = await connection.execute(sql, params)
            try:
                return int(cursor.rowcount or 0)
            finally:
                await cursor.close()
        finally:
            await connection.close()

    # ------------------------------------------------------------------
    # Application / dashboard settings
    # ------------------------------------------------------------------
    async def get_app_setting(self, key: str, default: str | None = None) -> str | None:
        row = await self.fetchone(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        )
        return row["value"] if row is not None else default

    async def set_app_setting(self, key: str, value: Any) -> None:
        stored = None if value is None else str(value)
        await self.execute(
            """
            INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, stored, utc_now()),
        )

    # ------------------------------------------------------------------
    # Guilds
    # ------------------------------------------------------------------
    async def upsert_guild(
        self,
        guild_id: int,
        *,
        name: str,
        icon_url: str | None,
        owner_id: int | None,
        member_count: int,
        bot_present: bool = True,
        joined_at: str | None = None,
    ) -> None:
        now = utc_now()
        await self.execute(
            """
            INSERT INTO guilds (
                guild_id, name, icon_url, owner_id, member_count,
                bot_present, joined_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, ?), ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                name = excluded.name,
                icon_url = excluded.icon_url,
                owner_id = excluded.owner_id,
                member_count = excluded.member_count,
                bot_present = excluded.bot_present,
                updated_at = excluded.updated_at
            """,
            (
                int(guild_id),
                name,
                icon_url,
                int(owner_id) if owner_id is not None else None,
                int(member_count),
                1 if bot_present else 0,
                joined_at,
                now,
                now,
            ),
        )

    async def ensure_guild(
        self,
        guild_id: int,
        *,
        name: str = "",
        icon_url: str | None = None,
        owner_id: int | None = None,
        member_count: int = 0,
    ) -> None:
        """Insert a guild row if it is missing without touching existing data."""

        await self.execute(
            """
            INSERT INTO guilds (
                guild_id, name, icon_url, owner_id, member_count,
                bot_present, joined_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(guild_id) DO NOTHING
            """,
            (
                int(guild_id),
                name,
                icon_url,
                int(owner_id) if owner_id is not None else None,
                int(member_count),
                utc_now(),
                utc_now(),
            ),
        )

    async def set_guild_presence(self, guild_id: int, bot_present: bool) -> None:
        await self.execute(
            "UPDATE guilds SET bot_present = ?, updated_at = ? WHERE guild_id = ?",
            (1 if bot_present else 0, utc_now(), int(guild_id)),
        )

    async def mark_guilds_absent(self, present_guild_ids: Iterable[int]) -> None:
        """Flag cached guilds the bot is no longer in, preserving their settings."""

        ids = [int(guild_id) for guild_id in present_guild_ids]
        now = utc_now()
        if not ids:
            await self.execute(
                "UPDATE guilds SET bot_present = 0, updated_at = ? WHERE bot_present = 1",
                (now,),
            )
            return
        placeholders = ",".join("?" for _ in ids)
        await self.execute(
            f"""
            UPDATE guilds SET bot_present = 0, updated_at = ?
            WHERE bot_present = 1 AND guild_id NOT IN ({placeholders})
            """,
            (now, *ids),
        )

    async def get_guild(self, guild_id: int) -> dict[str, Any] | None:
        row = await self.fetchone(
            "SELECT * FROM guilds WHERE guild_id = ?", (int(guild_id),)
        )
        return dict(row) if row is not None else None

    async def list_guilds(self) -> list[dict[str, Any]]:
        rows = await self.fetchall("SELECT * FROM guilds ORDER BY name COLLATE NOCASE")
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Per-guild module toggles
    # ------------------------------------------------------------------
    async def get_guild_modules(self, guild_id: int) -> dict[str, bool]:
        rows = await self.fetchall(
            "SELECT module_key, enabled FROM guild_modules WHERE guild_id = ?",
            (int(guild_id),),
        )
        return {str(row["module_key"]): bool(row["enabled"]) for row in rows}

    async def is_module_enabled(
        self, guild_id: int, module_key: str, *, default: bool = True
    ) -> bool:
        row = await self.fetchone(
            "SELECT enabled FROM guild_modules WHERE guild_id = ? AND module_key = ?",
            (int(guild_id), module_key),
        )
        if row is None:
            return default
        return bool(row["enabled"])

    async def set_module_enabled(
        self,
        guild_id: int,
        module_key: str,
        enabled: bool,
        *,
        updated_by: int | None = None,
    ) -> None:
        await self.execute(
            """
            INSERT INTO guild_modules (guild_id, module_key, enabled, updated_at, updated_by)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, module_key) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                int(guild_id),
                module_key,
                1 if enabled else 0,
                utc_now(),
                int(updated_by) if updated_by is not None else None,
            ),
        )

    # ------------------------------------------------------------------
    # Voice Connect settings and persisted runtime state
    # ------------------------------------------------------------------
    async def get_voice_config(self, guild_id: int) -> dict[str, Any]:
        row = await self.fetchone(
            "SELECT * FROM voice_config WHERE guild_id = ?", (int(guild_id),)
        )
        config = dict(_MODULE_DEFAULT_VOICE_CONFIG)
        if row is not None:
            config.update(
                {
                    "default_channel_id": (
                        int(row["default_channel_id"])
                        if row["default_channel_id"] is not None
                        else None
                    ),
                    "auto_reconnect": bool(row["auto_reconnect"]),
                    "reconnect_delay_seconds": int(row["reconnect_delay_seconds"]),
                    "reconnect_max_attempts": int(row["reconnect_max_attempts"]),
                    "default_mute": bool(row["default_mute"]),
                    "default_deafen": bool(row["default_deafen"]),
                    "updated_at": row["updated_at"],
                    "updated_by": row["updated_by"],
                }
            )
        return config

    async def save_voice_config(
        self,
        guild_id: int,
        *,
        default_channel_id: int | None,
        auto_reconnect: bool,
        reconnect_delay_seconds: int,
        reconnect_max_attempts: int,
        default_mute: bool,
        default_deafen: bool,
        updated_by: int | None = None,
    ) -> None:
        await self.execute(
            """
            INSERT INTO voice_config (
                guild_id, default_channel_id, auto_reconnect,
                reconnect_delay_seconds, reconnect_max_attempts,
                default_mute, default_deafen, updated_at, updated_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                default_channel_id = excluded.default_channel_id,
                auto_reconnect = excluded.auto_reconnect,
                reconnect_delay_seconds = excluded.reconnect_delay_seconds,
                reconnect_max_attempts = excluded.reconnect_max_attempts,
                default_mute = excluded.default_mute,
                default_deafen = excluded.default_deafen,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (
                int(guild_id),
                int(default_channel_id) if default_channel_id is not None else None,
                1 if auto_reconnect else 0,
                int(reconnect_delay_seconds),
                int(reconnect_max_attempts),
                1 if default_mute else 0,
                1 if default_deafen else 0,
                utc_now(),
                int(updated_by) if updated_by is not None else None,
            ),
        )

    async def get_voice_state(self, guild_id: int) -> dict[str, Any]:
        row = await self.fetchone(
            "SELECT * FROM voice_state WHERE guild_id = ?", (int(guild_id),)
        )
        state = dict(_MODULE_DEFAULT_VOICE_STATE)
        if row is not None:
            state.update(
                {
                    "channel_id": (
                        int(row["channel_id"]) if row["channel_id"] is not None else None
                    ),
                    "desired_connected": bool(row["desired_connected"]),
                    "self_mute": bool(row["self_mute"]),
                    "self_deafen": bool(row["self_deafen"]),
                    "updated_at": row["updated_at"],
                }
            )
        return state

    async def set_voice_state(
        self,
        guild_id: int,
        *,
        channel_id: int | None,
        desired_connected: bool,
        self_mute: bool = False,
        self_deafen: bool = False,
    ) -> None:
        await self.execute(
            """
            INSERT INTO voice_state (
                guild_id, channel_id, desired_connected, self_mute, self_deafen, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                desired_connected = excluded.desired_connected,
                self_mute = excluded.self_mute,
                self_deafen = excluded.self_deafen,
                updated_at = excluded.updated_at
            """,
            (
                int(guild_id),
                int(channel_id) if channel_id is not None else None,
                1 if desired_connected else 0,
                1 if self_mute else 0,
                1 if self_deafen else 0,
                utc_now(),
            ),
        )

    async def list_desired_voice_guilds(self) -> list[dict[str, Any]]:
        rows = await self.fetchall(
            """
            SELECT guild_id, channel_id, self_mute, self_deafen, updated_at
            FROM voice_state
            WHERE desired_connected = 1
            ORDER BY guild_id
            """
        )
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Dashboard sessions
    # ------------------------------------------------------------------
    async def create_session(
        self,
        *,
        token_hash: str,
        user_id: int,
        username: str,
        global_name: str | None,
        avatar: str | None,
        access_token: str,
        csrf_token: str,
        expires_at: str,
    ) -> None:
        now = utc_now()
        await self.execute("DELETE FROM dashboard_sessions WHERE expires_at <= ?", (now,))
        await self.execute(
            """
            INSERT INTO dashboard_sessions (
                token_hash, user_id, username, global_name, avatar,
                access_token, csrf_token, created_at, expires_at, last_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_hash,
                int(user_id),
                username,
                global_name,
                avatar,
                access_token,
                csrf_token,
                now,
                expires_at,
                now,
            ),
        )

    async def get_session(self, token_hash: str) -> dict[str, Any] | None:
        now = utc_now()
        row = await self.fetchone(
            """
            SELECT * FROM dashboard_sessions
            WHERE token_hash = ? AND expires_at > ?
            """,
            (token_hash, now),
        )
        return dict(row) if row is not None else None

    async def touch_session(self, token_hash: str) -> None:
        await self.execute(
            "UPDATE dashboard_sessions SET last_seen_at = ? WHERE token_hash = ?",
            (utc_now(), token_hash),
        )

    async def delete_session(self, token_hash: str) -> None:
        await self.execute(
            "DELETE FROM dashboard_sessions WHERE token_hash = ?", (token_hash,)
        )

    async def cleanup_expired_sessions(self) -> int:
        return await self.execute_rowcount(
            "DELETE FROM dashboard_sessions WHERE expires_at <= ?", (utc_now(),)
        )

    # ------------------------------------------------------------------
    # Activity / audit logs
    # ------------------------------------------------------------------
    async def log_activity(
        self,
        guild_id: int | None,
        category: str,
        action: str,
        *,
        actor_id: int | None = None,
        actor_name: str | None = None,
        source: str = "system",
        details: str | dict[str, Any] | None = None,
    ) -> int:
        if isinstance(details, dict):
            details_text: str | None = json.dumps(details, ensure_ascii=False)
        else:
            details_text = details
        return await self.execute(
            """
            INSERT INTO activity_logs (
                guild_id, category, action, actor_id, actor_name, source, details, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(guild_id) if guild_id is not None else None,
                category,
                action,
                int(actor_id) if actor_id is not None else None,
                actor_name,
                source,
                details_text,
                utc_now(),
            ),
        )

    async def list_activity(
        self,
        guild_id: int,
        *,
        limit: int = 30,
        before_id: int | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        clauses = ["guild_id = ?"]
        params: list[Any] = [int(guild_id)]
        if before_id is not None:
            clauses.append("id < ?")
            params.append(int(before_id))
        if category:
            clauses.append("category = ?")
            params.append(category)
        params.append(safe_limit)
        rows = await self.fetchall(
            f"""
            SELECT * FROM activity_logs
            WHERE {' AND '.join(clauses)}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        )
        return [dict(row) for row in rows]

    async def count_activity_since(self, guild_id: int, since_iso: str) -> int:
        row = await self.fetchone(
            """
            SELECT COUNT(*) AS total FROM activity_logs
            WHERE guild_id = ? AND created_at >= ?
            """,
            (int(guild_id), since_iso),
        )
        return int(row["total"]) if row is not None else 0

    # ------------------------------------------------------------------
    # Backups and diagnostics
    # ------------------------------------------------------------------
    async def create_backup(
        self, backup_dir: str | os.PathLike[str], keep: int = 14
    ) -> Path:
        """Create a consistent SQLite backup and prune old backups."""

        target_dir = Path(backup_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        final_path = target_dir / f"bot-{stamp}.db"
        temp_path = target_dir / f".bot-{stamp}.db.tmp"

        source = await aiosqlite.connect(str(self.path), timeout=10.0)
        try:
            await source.execute("PRAGMA busy_timeout = 10000")
            destination = await aiosqlite.connect(str(temp_path))
            try:
                await source.backup(destination)
            finally:
                await destination.close()
        except Exception:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        finally:
            await source.close()

        os.replace(temp_path, final_path)
        self._prune_backups(target_dir, keep)
        return final_path

    @staticmethod
    def _prune_backups(backup_dir: Path, keep: int) -> None:
        safe_keep = max(1, int(keep))
        backups = sorted(backup_dir.glob("bot-*.db"), key=lambda path: path.name)
        for old in backups[:-safe_keep]:
            try:
                old.unlink()
            except OSError as exc:  # pragma: no cover - depends on filesystem
                logger.warning("Could not remove old backup %s: %s", old.name, exc)

    async def get_database_stats(self) -> dict[str, Any]:
        version_row = await self.fetchone(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
        )
        try:
            size_bytes = self.path.stat().st_size
        except OSError:
            size_bytes = 0
        wal_path = Path(f"{self.path}-wal")
        try:
            wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
        except OSError:
            wal_bytes = 0
        return {
            "schema_version": int(version_row["version"]) if version_row else 0,
            "size_bytes": size_bytes + wal_bytes,
            "migrations_applied": len(MIGRATIONS),
        }

    async def close(self) -> None:
        """Included for symmetry; connections are opened per operation."""

        return None
