"""Shared pytest configuration: isolate tests from the real ``.env``."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ENV_KEYS = (
    "DISCORD_TOKEN",
    "DISCORD_CLIENT_ID",
    "DISCORD_CLIENT_SECRET",
    "DISCORD_REDIRECT_URI",
    "DISCORD_GUILD_ID",
    "DASHBOARD_BASE_URL",
    "DASHBOARD_HOST",
    "DASHBOARD_PORT",
    "SERVER_PORT",
    "PORT",
    "DASHBOARD_SECRET_KEY",
    "DASHBOARD_COOKIE_SECURE",
    "DASHBOARD_SESSION_COOKIE",
    "DASHBOARD_SESSION_HOURS",
    "DATABASE_PATH",
    "LOG_DIR",
    "BACKUP_DIR",
    "BACKUP_INTERVAL_HOURS",
    "BACKUP_KEEP",
    "LOG_LEVEL",
    "BOT_AUTO_SYNC_COMMANDS",
)


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    yield
