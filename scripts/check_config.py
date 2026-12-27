"""Print a secret-free configuration checklist for troubleshooting.

Usage (from the project root, using the virtual environment):

    .venv\\Scripts\\python.exe scripts\\check_config.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import ConfigError, load_settings  # noqa: E402


def _line(label: str, value: str) -> None:
    print(f"  {label:<28} {value}")


def main() -> int:
    print("Discord Management - configuration check (no secrets are printed)")
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"\n[FAIL] Configuration error: {exc}")
        print("Fix the value in .env and run this check again.")
        return 2

    print("\nEnvironment")
    _line("App version", f"{settings.app_name} v{settings.app_version}")
    _line("Python", sys.version.split()[0])
    _line("Base directory", str(settings.base_dir))
    _line("Log level", settings.log_level)

    print("\nDiscord bot")
    _line("Bot token", "set" if settings.bot_configured else "NOT set (dashboard-only mode)")
    _line("Client ID", "set" if settings.discord_client_id else "NOT set")
    _line("OAuth configured", "yes" if settings.oauth_configured else "NO - dashboard sign-in disabled")
    if not settings.oauth_configured:
        if not settings.discord_client_id.isdigit():
            _line("  Problem", "DISCORD_CLIENT_ID must be the numeric application ID")
        if not settings.discord_client_secret:
            _line("  Problem", "DISCORD_CLIENT_SECRET is empty")
        if len(settings.dashboard_secret_key) < 32:
            _line("  Problem", "DASHBOARD_SECRET_KEY must be at least 32 characters")
    _line("OAuth redirect URI", settings.discord_redirect_uri)
    _line("Command sync", "guild " + str(settings.dev_guild_id) if settings.dev_guild_id else "global")
    _line("Automatic sync", "enabled" if settings.auto_sync_commands else "disabled")

    print("\nDashboard")
    _line("Listen address", f"{settings.dashboard_host}:{settings.dashboard_port}")
    _line("Public base URL", settings.dashboard_base_url)
    _line("Secure cookies", "yes" if settings.cookie_secure else "no (HTTP only)")
    _line("Session cookie", f"{settings.session_cookie_name} ({settings.session_hours}h)")
    _line("Invite URL", settings.public_invite_url() or "not available until DISCORD_CLIENT_ID is set")

    print("\nStorage")
    for label, path in (
        ("Database", settings.database_path),
        ("Log directory", settings.log_dir),
        ("Backup directory", settings.backup_dir),
    ):
        state = "exists" if path.exists() else "will be created"
        _line(label, f"{path} ({state})")
    _line("Backup schedule", f"every {settings.backup_interval_hours}h" if settings.backup_interval_hours > 0 else "disabled")
    _line("Backup retention", f"{settings.backup_keep} file(s)")

    print("\nDone. Secrets were not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
