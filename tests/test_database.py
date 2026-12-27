"""Async SQLite persistence tests."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from core.database import Database, MIGRATIONS, utc_after, utc_now
from tests.helpers import GUILD2_ID, GUILD_ID, VOICE_CHANNEL_ID, VOICE_CHANNEL2_ID, run


def make_db(tmp_path) -> Database:
    db = Database(tmp_path / "database" / "test.db")
    run(db.initialize())
    return db


def test_initialize_is_idempotent_and_creates_schema(tmp_path):
    db = make_db(tmp_path)
    run(db.initialize())  # second call must be a no-op
    stats = run(db.get_database_stats())
    assert stats["schema_version"] == max(m.version for m in MIGRATIONS)
    assert stats["migrations_applied"] == len(MIGRATIONS)
    assert run(db.ping()) is True

    with sqlite3.connect(db.path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        versions = connection.execute("SELECT version, name FROM schema_migrations").fetchall()
        expected_tables = {
            "schema_migrations",
            "guilds",
            "guild_modules",
            "voice_config",
            "voice_state",
            "app_settings",
            "dashboard_sessions",
            "activity_logs",
        }
        assert expected_tables.issubset(tables)
        assert len(versions) == len(MIGRATIONS)
        assert versions[0][0] == 1


def test_guild_upsert_ensure_and_presence(tmp_path):
    db = make_db(tmp_path)
    run(
        db.upsert_guild(
            GUILD_ID,
            name="Alpha",
            icon_url="https://cdn.example/icon.png",
            owner_id=123,
            member_count=10,
            joined_at="2025-01-01T00:00:00.000Z",
        )
    )
    guild = run(db.get_guild(GUILD_ID))
    assert guild["name"] == "Alpha"
    assert guild["bot_present"] == 1
    assert guild["member_count"] == 10

    # ensure_guild must not overwrite existing data.
    run(db.ensure_guild(GUILD_ID, name="Should Not Apply", member_count=999))
    guild = run(db.get_guild(GUILD_ID))
    assert guild["name"] == "Alpha"
    assert guild["member_count"] == 10

    # ensure_guild inserts a brand new row.
    run(db.ensure_guild(GUILD2_ID, name="Beta", member_count=3))
    assert run(db.get_guild(GUILD2_ID))["name"] == "Beta"

    # Upsert refreshes existing rows.
    run(
        db.upsert_guild(
            GUILD_ID,
            name="Alpha Renamed",
            icon_url=None,
            owner_id=123,
            member_count=11,
        )
    )
    guild = run(db.get_guild(GUILD_ID))
    assert guild["name"] == "Alpha Renamed"
    assert guild["member_count"] == 11
    assert guild["joined_at"] == "2025-01-01T00:00:00.000Z"  # preserved

    run(db.mark_guilds_absent([GUILD2_ID]))
    assert run(db.get_guild(GUILD_ID))["bot_present"] == 0
    assert run(db.get_guild(GUILD2_ID))["bot_present"] == 1

    run(db.set_guild_presence(GUILD_ID, True))
    assert run(db.get_guild(GUILD_ID))["bot_present"] == 1

    run(db.set_guild_presence(GUILD2_ID, False))
    assert run(db.get_guild(GUILD2_ID))["bot_present"] == 0

    # Empty present set marks everything absent.
    run(db.mark_guilds_absent([]))
    assert all(item["bot_present"] == 0 for item in run(db.list_guilds()))

    listed = run(db.list_guilds())
    assert [item["name"] for item in listed] == ["Alpha Renamed", "Beta"]


def test_module_toggles_are_per_guild_with_defaults(tmp_path):
    db = make_db(tmp_path)
    for guild_id in (GUILD_ID, GUILD2_ID):
        run(db.ensure_guild(guild_id, name=f"Guild {guild_id}"))

    assert run(db.get_guild_modules(GUILD_ID)) == {}
    assert run(db.is_module_enabled(GUILD_ID, "voiceconnect", default=True)) is True
    assert run(db.is_module_enabled(GUILD_ID, "voiceconnect", default=False)) is False

    run(db.set_module_enabled(GUILD_ID, "voiceconnect", False, updated_by=99))
    assert run(db.is_module_enabled(GUILD_ID, "voiceconnect", default=True)) is False
    assert run(db.is_module_enabled(GUILD2_ID, "voiceconnect", default=True)) is True
    assert run(db.get_guild_modules(GUILD_ID)) == {"voiceconnect": False}

    run(db.set_module_enabled(GUILD_ID, "voiceconnect", True, updated_by=100))
    assert run(db.is_module_enabled(GUILD_ID, "voiceconnect", default=False)) is True
    assert run(db.get_guild_modules(GUILD_ID)) == {"voiceconnect": True}


def test_voice_config_defaults_roundtrip_and_validation(tmp_path):
    db = make_db(tmp_path)
    run(db.ensure_guild(GUILD_ID, name="Alpha"))

    defaults = run(db.get_voice_config(GUILD_ID))
    assert defaults["default_channel_id"] is None
    assert defaults["auto_reconnect"] is True
    assert defaults["reconnect_delay_seconds"] == 5
    assert defaults["reconnect_max_attempts"] == 5
    assert defaults["default_mute"] is False
    assert defaults["default_deafen"] is False
    assert "updated_at" not in defaults

    run(
        db.save_voice_config(
            GUILD_ID,
            default_channel_id=VOICE_CHANNEL_ID,
            auto_reconnect=False,
            reconnect_delay_seconds=12,
            reconnect_max_attempts=3,
            default_mute=True,
            default_deafen=True,
            updated_by=42,
        )
    )
    saved = run(db.get_voice_config(GUILD_ID))
    assert saved["default_channel_id"] == VOICE_CHANNEL_ID
    assert saved["auto_reconnect"] is False
    assert saved["reconnect_delay_seconds"] == 12
    assert saved["reconnect_max_attempts"] == 3
    assert saved["default_mute"] is True
    assert saved["default_deafen"] is True
    assert saved["updated_by"] == 42
    assert saved["updated_at"]

    # A second guild is unaffected.
    assert run(db.get_voice_config(GUILD2_ID))["default_channel_id"] is None

    # CHECK constraints reject out-of-range values.
    import pytest

    with pytest.raises(Exception):
        run(
            db.save_voice_config(
                GUILD_ID,
                default_channel_id=None,
                auto_reconnect=True,
                reconnect_delay_seconds=0,
                reconnect_max_attempts=5,
                default_mute=False,
                default_deafen=False,
            )
        )
    with pytest.raises(Exception):
        run(
            db.save_voice_config(
                GUILD_ID,
                default_channel_id=None,
                auto_reconnect=True,
                reconnect_delay_seconds=5,
                reconnect_max_attempts=11,
                default_mute=False,
                default_deafen=False,
            )
        )


def test_voice_state_and_desired_connection_listing(tmp_path):
    db = make_db(tmp_path)
    for guild_id in (GUILD_ID, GUILD2_ID):
        run(db.ensure_guild(guild_id, name=f"Guild {guild_id}"))

    initial = run(db.get_voice_state(GUILD_ID))
    assert initial == {
        "channel_id": None,
        "desired_connected": False,
        "self_mute": False,
        "self_deafen": False,
    }
    assert run(db.list_desired_voice_guilds()) == []

    run(
        db.set_voice_state(
            GUILD_ID,
            channel_id=VOICE_CHANNEL_ID,
            desired_connected=True,
            self_mute=True,
            self_deafen=False,
        )
    )
    run(
        db.set_voice_state(
            GUILD2_ID,
            channel_id=VOICE_CHANNEL2_ID,
            desired_connected=False,
            self_mute=False,
            self_deafen=True,
        )
    )
    state = run(db.get_voice_state(GUILD_ID))
    assert state["channel_id"] == VOICE_CHANNEL_ID
    assert state["desired_connected"] is True
    assert state["self_mute"] is True
    assert state["self_deafen"] is False
    assert state["updated_at"]

    desired = run(db.list_desired_voice_guilds())
    assert [row["guild_id"] for row in desired] == [GUILD_ID]
    assert desired[0]["channel_id"] == VOICE_CHANNEL_ID

    # Upsert replaces values and can clear the connection.
    run(
        db.set_voice_state(
            GUILD_ID,
            channel_id=None,
            desired_connected=False,
            self_mute=False,
            self_deafen=False,
        )
    )
    assert run(db.list_desired_voice_guilds()) == []
    assert run(db.get_voice_state(GUILD_ID))["channel_id"] is None


def test_sessions_create_lookup_touch_expiry_and_cleanup(tmp_path):
    db = make_db(tmp_path)
    run(
        db.create_session(
            token_hash="hash-active",
            user_id=123,
            username="tester",
            global_name="Tester",
            avatar=None,
            access_token="oauth-access-token",
            csrf_token="csrf-token",
            expires_at=utc_after(hours=1),
        )
    )
    run(
        db.create_session(
            token_hash="hash-expired",
            user_id=456,
            username="expired",
            global_name=None,
            avatar="abc",
            access_token="old-token",
            csrf_token="old-csrf",
            expires_at=utc_after(hours=-1),
        )
    )
    # create_session prunes already-expired rows.
    assert run(db.get_session("hash-expired")) is None

    session = run(db.get_session("hash-active"))
    assert session is not None
    assert session["user_id"] == 123
    assert session["username"] == "tester"
    assert session["access_token"] == "oauth-access-token"
    assert session["csrf_token"] == "csrf-token"

    run(db.touch_session("hash-active"))
    assert run(db.get_session("hash-active"))["last_seen_at"] >= session["last_seen_at"]

    # Expire the session manually and confirm it is hidden and cleaned up.
    run(
        db.execute(
            "UPDATE dashboard_sessions SET expires_at = ? WHERE token_hash = ?",
            (utc_after(seconds=-5), "hash-active"),
        )
    )
    assert run(db.get_session("hash-active")) is None
    assert run(db.get_session("hash-expired")) is None
    removed = run(db.cleanup_expired_sessions())
    assert removed == 2
    assert run(db.cleanup_expired_sessions()) == 0

    run(
        db.create_session(
            token_hash="hash-delete",
            user_id=789,
            username="delete",
            global_name=None,
            avatar=None,
            access_token="token",
            csrf_token="csrf",
            expires_at=utc_after(hours=2),
        )
    )
    run(db.delete_session("hash-delete"))
    assert run(db.get_session("hash-delete")) is None


def test_activity_logging_filtering_and_pagination(tmp_path):
    db = make_db(tmp_path)
    run(db.ensure_guild(GUILD_ID, name="Alpha"))
    run(db.ensure_guild(GUILD2_ID, name="Beta"))

    def log(guild_id, category, action, details=None):
        return run(
            db.log_activity(
                guild_id,
                category,
                action,
                actor_id=42,
                actor_name="Tester",
                source="dashboard",
                details=details,
            )
        )

    ids = []
    for index in range(5):
        ids.append(log(GUILD_ID, "voice" if index % 2 == 0 else "module", f"event_{index}", f"Details {index}"))
    other_id = log(GUILD2_ID, "guild", "other_guild_event")
    global_id = log(None, "system", "dashboard_login")
    ids.append(log(GUILD_ID, "voice", "voice_joined", {"channel": "General"}))

    assert other_id > 0 and global_id > 0
    assert ids == sorted(ids)

    latest = run(db.list_activity(GUILD_ID, limit=3))
    assert [row["action"] for row in latest] == ["voice_joined", "event_4", "event_3"]
    assert latest[0]["details"] == '{"channel": "General"}'
    assert latest[0]["guild_id"] == GUILD_ID
    assert latest[0]["actor_name"] == "Tester"

    # Guild isolation: rows from GUILD2 and global rows are never returned.
    assert all(row["guild_id"] == GUILD_ID for row in latest)

    older = run(db.list_activity(GUILD_ID, limit=3, before_id=latest[-1]["id"]))
    assert [row["action"] for row in older] == ["event_2", "event_1", "event_0"]
    assert run(db.list_activity(GUILD_ID, limit=3, before_id=older[-1]["id"])) == []

    voice_rows = run(db.list_activity(GUILD_ID, limit=10, category="voice"))
    assert [row["action"] for row in voice_rows] == ["voice_joined", "event_4", "event_2", "event_0"]
    module_rows = run(db.list_activity(GUILD_ID, limit=10, category="module"))
    assert [row["action"] for row in module_rows] == ["event_3", "event_1"]
    assert run(db.list_activity(GUILD_ID, limit=10, category="nonexistent")) == []

    since = "1970-01-01T00:00:00.000Z"
    assert run(db.count_activity_since(GUILD_ID, since)) == 6
    assert run(db.count_activity_since(GUILD_ID, "2999-01-01T00:00:00.000Z")) == 0
    assert run(db.count_activity_since(GUILD2_ID, since)) == 1


def test_app_settings_upsert_and_defaults(tmp_path):
    db = make_db(tmp_path)
    assert run(db.get_app_setting("missing")) is None
    assert run(db.get_app_setting("missing", "fallback")) == "fallback"

    run(db.set_app_setting("last_backup_file", "bot-test.db"))
    run(db.set_app_setting("last_backup_file", "bot-new.db"))
    assert run(db.get_app_setting("last_backup_file")) == "bot-new.db"

    run(db.set_app_setting("nullable", None))
    assert run(db.get_app_setting("nullable", "default")) is None


def test_backup_creates_consistent_copy_and_prunes(tmp_path):
    db = make_db(tmp_path)
    run(db.ensure_guild(GUILD_ID, name="Alpha"))
    run(
        db.save_voice_config(
            GUILD_ID,
            default_channel_id=VOICE_CHANNEL_ID,
            auto_reconnect=True,
            reconnect_delay_seconds=7,
            reconnect_max_attempts=4,
            default_mute=False,
            default_deafen=False,
        )
    )
    run(db.log_activity(GUILD_ID, "system", "bot_online", details="hello"))

    backup_dir = tmp_path / "backups"
    created = []
    for _ in range(4):
        path = run(db.create_backup(backup_dir, keep=2))
        assert path.exists()
        created.append(path)

    files = sorted(backup_dir.glob("bot-*.db"))
    assert len(files) == 2
    assert set(files) == set(created[-2:])
    assert not list(backup_dir.glob("*.tmp"))

    # The backup is a standalone, readable SQLite database with the data.
    with sqlite3.connect(files[-1]) as connection:
        assert connection.execute("SELECT name FROM guilds WHERE guild_id = ?", (GUILD_ID,)).fetchone()[0] == "Alpha"
        config = connection.execute("SELECT default_channel_id, reconnect_delay_seconds FROM voice_config WHERE guild_id = ?", (GUILD_ID,)).fetchone()
        assert config == (VOICE_CHANNEL_ID, 7)
        assert connection.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0] == 1
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_utc_helpers_are_sortable_iso_strings():
    now = utc_now()
    later = utc_after(hours=1)
    earlier = utc_after(seconds=-30)
    assert now.endswith("Z")
    assert now <= later
    assert earlier <= now
    parsed = datetime.fromisoformat(now.replace("Z", "+00:00"))
    assert parsed.tzinfo == timezone.utc
