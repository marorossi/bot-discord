"""Dashboard OAuth, security and API tests using a real SQLite DB and fake Discord data."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from config import load_settings
from core.database import Database, utc_after
from core.permissions import ADMINISTRATOR, CONNECT, MANAGE_GUILD, PHASE1_INVITE_PERMISSIONS
from dashboard.app import create_app
from dashboard.auth import (
    STATE_COOKIE_NAME,
    AuthorizationService,
    OAuthError,
    OAuthService,
    SessionExpiredError,
    hash_session_token,
)
from tests.helpers import (
    ABSENT_GUILD_ID,
    BLOCKED_CHANNEL_ID,
    GUILD2_ID,
    GUILD_ID,
    MISSING_CHANNEL_ID,
    PROJECT_ROOT,
    UNMANAGED_GUILD_ID,
    USER_ID,
    VOICE_CHANNEL2_ID,
    VOICE_CHANNEL_ID,
    FakeBot,
    default_guilds,
    make_oauth_settings,
    make_settings,
    run,
)

CLIENT_SECRET = "client-secret-value-123456"
ACCESS_TOKEN = "oauth-access-token-secret-value"
BOT_TOKEN = "bot-token-secret-value-123456"
CSRF_ORIGIN = "http://testserver"
DEFAULT_VOICE_PAYLOAD = {
    "default_channel_id": str(VOICE_CHANNEL_ID),
    "auto_reconnect": False,
    "reconnect_delay_seconds": 12,
    "reconnect_max_attempts": 3,
    "default_mute": True,
    "default_deafen": False,
}


def build_env(tmp_path, *, oauth: bool = True, settings=None):
    settings = settings or make_oauth_settings(
        tmp_path, base_dir=PROJECT_ROOT, discord_token=BOT_TOKEN
    )
    db = Database(settings.database_path)
    run(db.initialize())
    guilds = default_guilds()
    for guild in guilds:
        run(
            db.upsert_guild(
                guild.id,
                name=guild.name,
                icon_url=None,
                owner_id=guild.owner_id,
                member_count=guild.member_count,
            )
        )
    bot = FakeBot(settings, {guild.id: guild for guild in guilds})
    bot.db = db
    oauth_service = OAuthService(settings)
    authorization = AuthorizationService(settings, oauth_service, db)
    app = create_app(settings, db, bot, oauth=oauth_service, authorization=authorization)
    client = TestClient(app)
    return SimpleNamespace(
        settings=settings,
        db=db,
        bot=bot,
        guilds=bot.guilds_map,
        oauth=oauth_service,
        authorization=authorization,
        app=app,
        client=client,
    )


@pytest.fixture
def env(tmp_path):
    environment = build_env(tmp_path)
    try:
        yield environment
    finally:
        environment.client.close()


async def _exchange_code(code):
    assert code == "oauth-code"
    return {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 604800}


async def _fetch_user(token):
    assert token == ACCESS_TOKEN
    return {
        "id": str(USER_ID),
        "username": "tester",
        "global_name": "Tester",
        "avatar": None,
        "discriminator": "0",
    }


async def _fetch_guilds_impl(token):
    assert token == ACCESS_TOKEN
    return [
        {
            "id": str(GUILD_ID),
            "name": "Alpha Server",
            "icon": None,
            "owner": False,
            "permissions": str(MANAGE_GUILD | PHASE1_INVITE_PERMISSIONS),
            "features": [],
        },
        {
            "id": str(GUILD2_ID),
            "name": "Beta Server",
            "icon": None,
            "owner": False,
            "permissions": str(ADMINISTRATOR),
            "features": [],
        },
        {
            "id": str(UNMANAGED_GUILD_ID),
            "name": "Gamma Server",
            "icon": None,
            "owner": False,
            "permissions": str(PHASE1_INVITE_PERMISSIONS),
            "features": [],
        },
        {
            "id": str(ABSENT_GUILD_ID),
            "name": "Absent Server",
            "icon": None,
            "owner": False,
            "permissions": str(ADMINISTRATOR),
            "features": [],
        },
    ]


def oauth_login(env, monkeypatch, guilds_payload=None):
    """Run the full redirect -> callback flow and return the signed-in state."""

    monkeypatch.setattr(env.oauth, "exchange_code", _exchange_code)
    monkeypatch.setattr(env.oauth, "fetch_user", _fetch_user)

    async def fetch_guilds(token):
        if guilds_payload is not None:
            return guilds_payload
        return await _fetch_guilds_impl(token)

    monkeypatch.setattr(env.oauth, "fetch_guilds", fetch_guilds)
    client = env.client

    login = client.get("/auth/login", follow_redirects=False)
    assert login.status_code == 302
    location = login.headers["location"]
    query = parse_qs(urlparse(location).query)
    state = query["state"][0]
    assert client.cookies.get(STATE_COOKIE_NAME) == state
    callback = client.get(
        "/auth/callback",
        params={"code": "oauth-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "/"
    assert client.cookies.get("dm_session")
    return SimpleNamespace(login=login, callback=callback, state=state, query=query)


def auth(env, monkeypatch):
    oauth_login(env, monkeypatch)
    response = env.client.get("/api/me")
    assert response.status_code == 200, response.text
    me = response.json()
    headers = {"Origin": CSRF_ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    return SimpleNamespace(me=me, headers=headers, csrf=me["csrf_token"])


def assert_no_secrets(text: str) -> None:
    for secret in (CLIENT_SECRET, ACCESS_TOKEN, BOT_TOKEN, "k" * 48):
        assert secret not in text


# ---------------------------------------------------------------------------
# Session, headers and login
# ---------------------------------------------------------------------------
def test_unauthenticated_requests_and_security_headers(env):
    client = env.client
    session = client.get("/api/session")
    assert session.status_code == 200
    body = session.json()
    assert body["authenticated"] is False
    assert body["oauth_configured"] is True
    assert body["app_name"] == "Discord Management"
    assert body["app_version"] == "0.1.0"
    assert "client_id=123456789012345678" in body["invite_url"]
    assert "permissions=3230720" in body["invite_url"]

    for method, path in (
        ("get", "/api/me"),
        ("get", "/api/status"),
        ("get", f"/api/guilds/{GUILD_ID}/overview"),
        ("get", f"/api/guilds/{GUILD_ID}/voice"),
        ("get", f"/api/guilds/{GUILD_ID}/logs"),
        ("get", f"/api/guilds/{GUILD_ID}/settings"),
        ("patch", f"/api/guilds/{GUILD_ID}/modules/voiceconnect"),
        ("put", f"/api/guilds/{GUILD_ID}/voice"),
        ("post", "/auth/logout"),
    ):
        response = getattr(client, method)(path)
        assert response.status_code == 401, (method, path, response.status_code)

    headers = session.headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in headers["permissions-policy"]
    assert headers["cross-origin-opener-policy"] == "same-origin"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "script-src 'self'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in headers  # HTTP local mode

    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in page.headers["content-security-policy"]

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers["cache-control"] == "no-store"
    assert health.headers["x-content-type-options"] == "nosniff"


def test_login_flow_creates_secure_server_side_session(env, monkeypatch):
    login = oauth_login(env, monkeypatch)
    assert login.query["client_id"] == ["123456789012345678"]
    assert login.query["scope"] == ["identify guilds"]
    assert login.query["response_type"] == ["code"]
    assert login.query["redirect_uri"] == ["http://testserver/auth/callback"]
    assert login.query["state"] == [login.state]
    assert CLIENT_SECRET not in login.login.headers["location"]

    raw_cookie = env.client.cookies.get("dm_session")
    assert raw_cookie and len(raw_cookie) > 30
    stored = run(env.db.get_session(hash_session_token(raw_cookie)))
    assert stored is not None
    assert stored["token_hash"] != raw_cookie  # only the hash is stored
    assert stored["access_token"] == ACCESS_TOKEN
    assert stored["user_id"] == USER_ID
    assert stored["csrf_token"] and stored["csrf_token"] != raw_cookie

    me = env.client.get("/api/me")
    assert me.status_code == 200
    payload = me.json()
    assert payload["user"]["id"] == str(USER_ID)
    assert payload["user"]["username"] == "tester"
    assert payload["user"]["global_name"] == "Tester"
    assert payload["user"]["avatar_url"].startswith("https://cdn.discordapp.com/embed/avatars/")
    assert payload["csrf_token"] == stored["csrf_token"]
    assert payload["app_name"] == "Discord Management"

    # Only servers where the user has Manage Server/Administrator and the bot is present.
    assert [guild["id"] for guild in payload["guilds"]] == [str(GUILD_ID), str(GUILD2_ID)]
    alpha, beta = payload["guilds"]
    assert alpha["name"] == "Alpha Server"
    assert alpha["access"] == {"manage_guild": True, "administrator": False}
    assert beta["access"] == {"manage_guild": True, "administrator": True}
    assert alpha["member_count"] == 42
    assert alpha["channels"] == {"total": 4, "text": 1, "voice": 3, "categories": 0}
    assert_no_secrets(me.text)

    set_cookies = "\n".join(login.callback.headers.get_list("set-cookie"))
    session_cookie = next(line for line in set_cookies.splitlines() if line.startswith("dm_session="))
    lowered = session_cookie.lower()
    assert "httponly" in lowered
    assert "samesite=lax" in lowered
    assert "path=/" in lowered
    assert "max-age=43200" in lowered
    assert "secure" not in lowered  # HTTP test base URL

    rows = run(env.db.fetchall("SELECT * FROM activity_logs WHERE action = 'dashboard_login'"))
    assert len(rows) == 1
    assert rows[0]["guild_id"] is None
    assert rows[0]["category"] == "system"
    assert rows[0]["actor_id"] == USER_ID
    assert rows[0]["source"] == "dashboard"

    status = env.client.get("/api/status")
    assert status.status_code == 200
    snapshot = status.json()
    assert snapshot["status"]["online"] is True
    assert snapshot["status"]["latency_ms"] == 42.5
    assert snapshot["server_time"].endswith("Z")


def test_login_failure_paths_never_create_sessions(env, monkeypatch):
    client = env.client
    # Provider denial.
    denied = client.get("/auth/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert denied.status_code == 303
    assert denied.headers["location"] == "/?auth_error=access_denied"

    # Missing params / state cookie.
    missing = client.get("/auth/callback", params={"code": "oauth-code", "state": "abc"}, follow_redirects=False)
    assert missing.headers["location"] == "/?auth_error=invalid_state"

    # State mismatch between query and signed cookie.
    login = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    tampered = client.get(
        "/auth/callback",
        params={"code": "oauth-code", "state": state + "tampered"},
        follow_redirects=False,
    )
    assert tampered.headers["location"] == "/?auth_error=invalid_state"

    # Exchange failure.
    async def failing_exchange(code):
        raise OAuthError("Discord rejected the sign-in. Please try again.")

    monkeypatch.setattr(env.oauth, "exchange_code", failing_exchange)
    login = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    failed = client.get(
        "/auth/callback",
        params={"code": "oauth-code", "state": state},
        follow_redirects=False,
    )
    assert failed.status_code == 303
    assert failed.headers["location"] == "/?auth_error=oauth_failed"
    assert "dm_session" not in client.cookies
    rows = run(env.db.fetchall("SELECT * FROM dashboard_sessions"))
    assert rows == []


def test_unconfigured_oauth_redirects_with_friendly_error(tmp_path):
    settings = make_settings(tmp_path, base_dir=PROJECT_ROOT)
    environment = build_env(tmp_path, oauth=False, settings=settings)
    try:
        client = environment.client
        assert client.get("/api/session").json()["oauth_configured"] is False
        login = client.get("/auth/login", follow_redirects=False)
        assert login.status_code == 303
        assert login.headers["location"] == "/?auth_error=oauth_not_configured"
        callback = client.get(
            "/auth/callback", params={"code": "x", "state": "y"}, follow_redirects=False
        )
        assert callback.headers["location"] == "/?auth_error=oauth_not_configured"
        assert client.get("/").status_code == 200
    finally:
        environment.client.close()


# ---------------------------------------------------------------------------
# CSRF, Origin and guild authorization
# ---------------------------------------------------------------------------
def test_csrf_origin_and_guild_authorization(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    path = f"/api/guilds/{GUILD_ID}/modules/voiceconnect"

    # Missing CSRF token.
    response = client.patch(path, json={"enabled": False})
    assert response.status_code == 403
    assert "CSRF token" in response.json()["detail"]

    # Wrong CSRF token.
    response = client.patch(path, json={"enabled": False}, headers={"Origin": CSRF_ORIGIN, "X-CSRF-Token": "wrong"})
    assert response.status_code == 403

    # Cross-origin request is blocked even with a valid CSRF token.
    response = client.patch(path, json={"enabled": False}, headers={"Origin": "http://evil.example", "X-CSRF-Token": session.csrf})
    assert response.status_code == 403
    assert response.json()["detail"] == "Request origin is not allowed."

    # Sec-Fetch-Site: cross-site is blocked.
    response = client.patch(path, json={"enabled": False}, headers={"Origin": CSRF_ORIGIN, "X-CSRF-Token": session.csrf, "Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403
    assert response.json()["detail"] == "Cross-site request blocked."

    assert run(env.db.is_module_enabled(GUILD_ID, "voiceconnect", default=True)) is True

    # Default ports are normalised: http://testserver:80 equals http://testserver.
    response = client.patch(path, json={"enabled": False}, headers={"Origin": "http://testserver:80", "X-CSRF-Token": session.csrf})
    assert response.status_code == 200

    # Read endpoints work without CSRF headers.
    assert client.get(f"/api/guilds/{GUILD_ID}/voice").status_code == 200

    # Guild without Manage Server permission.
    response = client.get(f"/api/guilds/{UNMANAGED_GUILD_ID}/overview")
    assert response.status_code == 403
    assert "permission" in response.json()["detail"].lower()

    # Guild the user could manage on Discord but where the bot is absent.
    response = client.get(f"/api/guilds/{ABSENT_GUILD_ID}/overview")
    assert response.status_code == 404

    # Non-managed guild mutations are also rejected.
    response = client.patch(
        f"/api/guilds/{UNMANAGED_GUILD_ID}/modules/voiceconnect",
        json={"enabled": False},
        headers=session.headers,
    )
    assert response.status_code == 403

    # Invalid guild id / module payloads are validated.
    assert client.get("/api/guilds/not-a-number/overview").status_code == 422
    assert client.get("/api/guilds/-5/overview").status_code in {403, 404, 422}


# ---------------------------------------------------------------------------
# Module toggles
# ---------------------------------------------------------------------------
def test_module_toggle_persists_notifies_and_audits(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    path = f"/api/guilds/{GUILD_ID}/modules/voiceconnect"

    response = client.patch(path, json={"enabled": False}, headers=session.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["module"]["key"] == "voiceconnect"
    assert body["module"]["enabled"] is False
    assert body["module"]["available"] is True
    assert len(body["modules"]) == 8
    modules = {item["key"]: item for item in body["modules"]}
    assert modules["voiceconnect"]["enabled"] is False
    assert all(modules[key]["enabled"] is False for key in ("verification", "tickets", "moderation", "welcome", "autorole", "automod", "logs"))
    assert run(env.db.is_module_enabled(GUILD_ID, "voiceconnect", default=True)) is False
    assert run(env.db.is_module_enabled(GUILD2_ID, "voiceconnect", default=True)) is True
    assert env.bot.module_loader.module_toggles == [("voiceconnect", GUILD_ID, False)]

    logs = run(env.db.list_activity(GUILD_ID, limit=5, category="module"))
    assert logs[0]["action"] == "module_disabled"
    assert logs[0]["actor_name"] == "Tester"
    assert logs[0]["actor_id"] == USER_ID
    assert logs[0]["source"] == "dashboard"
    assert logs[0]["details"] == "Voice Connect disabled for this server."

    # A second guild can enable/disable independently.
    response = client.patch(
        f"/api/guilds/{GUILD2_ID}/modules/voiceconnect",
        json={"enabled": False},
        headers=session.headers,
    )
    assert response.status_code == 200
    assert run(env.db.is_module_enabled(GUILD2_ID, "voiceconnect", default=True)) is False
    assert env.bot.module_loader.module_toggles[-1] == ("voiceconnect", GUILD2_ID, False)

    response = client.patch(path, json={"enabled": True}, headers=session.headers)
    assert response.status_code == 200
    assert response.json()["module"]["enabled"] is True
    assert run(env.db.is_module_enabled(GUILD_ID, "voiceconnect", default=True)) is True
    logs = run(env.db.list_activity(GUILD_ID, limit=5, category="module"))
    assert [row["action"] for row in logs[:2]] == ["module_enabled", "module_disabled"]

    # Planned modules cannot be enabled.
    for key in ("verification", "tickets", "moderation", "welcome", "autorole", "automod", "logs"):
        response = client.patch(
            f"/api/guilds/{GUILD_ID}/modules/{key}", json={"enabled": True}, headers=session.headers
        )
        assert response.status_code == 409
        assert "planned for a future phase" in response.json()["detail"].lower()
        assert run(env.db.is_module_enabled(GUILD_ID, key, default=False)) is False

    # Unknown module key.
    response = client.patch(
        f"/api/guilds/{GUILD_ID}/modules/not-a-module", json={"enabled": True}, headers=session.headers
    )
    assert response.status_code == 404

    # Payload validation.
    for payload in ({}, {"enabled": "false"}, {"enabled": 0}, {"enabled": None}, {"enabled": True, "extra": 1}):
        response = client.patch(path, json=payload, headers=session.headers)
        assert response.status_code == 422, payload


# ---------------------------------------------------------------------------
# Voice Connect endpoints
# ---------------------------------------------------------------------------
def test_voice_get_returns_defaults_and_channels(env, monkeypatch):
    auth(env, monkeypatch)
    response = env.client.get(f"/api/guilds/{GUILD_ID}/voice")
    assert response.status_code == 200
    body = response.json()
    assert body["module_enabled"] is True
    assert body["config"] == {
        "default_channel_id": None,
        "auto_reconnect": True,
        "reconnect_delay_seconds": 5,
        "reconnect_max_attempts": 5,
        "default_mute": False,
        "default_deafen": False,
        "updated_at": None,
    }
    assert body["default_channel_available"] is True
    assert [channel["name"] for channel in body["channels"]] == ["General Voice", "Quiet Room", "Locked Voice"]
    general, quiet, locked = body["channels"]
    assert general["id"] == str(VOICE_CHANNEL_ID)
    assert general["category"] == "Voice"
    assert general["member_count"] == 2
    assert general["permissions"] == {"view_channel": True, "connect": True, "speak": True, "usable": True}
    assert quiet["user_limit"] == 10
    assert locked["permissions"] == {"view_channel": True, "connect": False, "speak": True, "usable": False}

    runtime = body["runtime"]
    for key in (
        "connected", "channel_id", "channel_name", "latency_ms", "desired_connected",
        "self_mute", "self_deafen", "server_mute", "server_deafen", "reconnecting",
        "reconnect_attempt", "last_reconnect_error", "cog_loaded", "updated_at", "module_enabled",
    ):
        assert key in runtime
    assert runtime["connected"] is False
    assert runtime["channel_id"] is None
    assert runtime["desired_connected"] is False
    assert runtime["cog_loaded"] is False
    assert runtime["module_enabled"] is True


def test_voice_put_saves_configuration_audits_and_notifies(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    path = f"/api/guilds/{GUILD_ID}/voice"

    response = client.put(path, json=DEFAULT_VOICE_PAYLOAD, headers=session.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["changed"] is True
    assert body["changes"] == [
        "Default channel: None -> #General Voice",
        "Auto reconnect: Off",
        "Reconnect delay: 5s -> 12s",
        "Max attempts: 5 -> 3",
        "Default mute: On",
    ]
    assert body["config"]["default_channel_id"] == str(VOICE_CHANNEL_ID)
    assert body["config"]["auto_reconnect"] is False
    assert body["config"]["reconnect_delay_seconds"] == 12
    assert body["config"]["reconnect_max_attempts"] == 3
    assert body["config"]["default_mute"] is True
    assert body["config"]["default_deafen"] is False
    assert body["config"]["updated_at"]
    assert body["default_channel_available"] is True
    assert "changed" not in body["config"]

    stored = run(env.db.get_voice_config(GUILD_ID))
    assert stored["default_channel_id"] == VOICE_CHANNEL_ID
    assert stored["auto_reconnect"] is False
    assert stored["reconnect_delay_seconds"] == 12
    assert stored["reconnect_max_attempts"] == 3
    assert stored["default_mute"] is True
    assert stored["default_deafen"] is False
    assert stored["updated_by"] == USER_ID
    assert env.bot.module_loader.config_changes == [("voiceconnect", GUILD_ID)]

    logs = run(env.db.list_activity(GUILD_ID, limit=5, category="module"))
    assert logs[0]["action"] == "voice_settings_updated"
    assert logs[0]["source"] == "dashboard"
    details = logs[0]["details"]
    for fragment in (
        "Updated Voice Connect:",
        "Default channel: None -> #General Voice",
        "Auto reconnect: Off",
        "Reconnect delay: 5s -> 12s",
        "Max attempts: 5 -> 3",
        "Default mute: On",
    ):
        assert fragment in details
    assert "Default deafen" not in details

    # Saving identical settings reports no changes and writes no new audit row.
    before = len(run(env.db.list_activity(GUILD_ID, limit=50, category="module")))
    response = client.put(path, json=DEFAULT_VOICE_PAYLOAD, headers=session.headers)
    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert response.json()["changes"] == []
    after = len(run(env.db.list_activity(GUILD_ID, limit=50, category="module")))
    assert after == before
    assert env.bot.module_loader.config_changes == [("voiceconnect", GUILD_ID), ("voiceconnect", GUILD_ID)]

    # Clearing the default channel and using integer IDs.
    cleared = dict(DEFAULT_VOICE_PAYLOAD, default_channel_id=None)
    response = client.put(path, json=cleared, headers=session.headers)
    assert response.status_code == 200
    assert response.json()["changed"] is True
    assert response.json()["changes"] == ["Default channel: #General Voice -> None"]
    assert response.json()["config"]["default_channel_id"] is None
    assert response.json()["default_channel_available"] is True

    numeric = dict(DEFAULT_VOICE_PAYLOAD, default_channel_id=VOICE_CHANNEL2_ID)
    response = client.put(path, json=numeric, headers=session.headers)
    assert response.status_code == 200, response.text
    assert response.json()["config"]["default_channel_id"] == str(VOICE_CHANNEL2_ID)
    assert response.json()["changes"] == ["Default channel: None -> #Quiet Room"]
    assert run(env.db.get_voice_config(GUILD_ID))["default_channel_id"] == VOICE_CHANNEL2_ID

    # Guild isolation: Beta keeps the defaults.
    beta = run(env.db.get_voice_config(GUILD2_ID))
    assert beta["default_channel_id"] is None
    assert beta["auto_reconnect"] is True


def test_voice_put_rejects_invalid_configurations(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    path = f"/api/guilds/{GUILD_ID}/voice"
    base = dict(DEFAULT_VOICE_PAYLOAD)

    def put(payload):
        return client.put(path, json=payload, headers=session.headers)

    # Channel that does not exist in this guild.
    response = put(dict(base, default_channel_id=str(MISSING_CHANNEL_ID)))
    assert response.status_code == 422
    assert "no longer exists" in response.json()["detail"]

    # Channel where the bot lacks Connect.
    response = put(dict(base, default_channel_id=str(BLOCKED_CHANNEL_ID)))
    assert response.status_code == 422
    assert "Locked Voice" in response.json()["detail"]
    assert "Connect" in response.json()["detail"]

    # Channel from a different guild is treated as missing.
    response = put(dict(base, default_channel_id="200000000000000099"))
    assert response.status_code == 422

    invalid_payloads = [
        (dict(base, default_channel_id="abc"), "digits"),
        (dict(base, default_channel_id="-1"), "digits"),
        (dict(base, default_channel_id=""), "digits"),
        (dict(base, default_channel_id=True), "Discord ID"),
        (dict(base, default_channel_id=99999999999999999999), "outside"),
        (dict(base, reconnect_delay_seconds=0), "1"),
        (dict(base, reconnect_delay_seconds=61), "60"),
        (dict(base, reconnect_delay_seconds="5"), "integer"),
        (dict(base, reconnect_delay_seconds=True), "integer"),
        (dict(base, reconnect_delay_seconds=5.5), "integer"),
        (dict(base, reconnect_max_attempts=0), "1"),
        (dict(base, reconnect_max_attempts=11), "10"),
        (dict(base, reconnect_max_attempts="3"), "integer"),
        (dict(base, auto_reconnect="false"), "boolean"),
        (dict(base, default_mute=1), "boolean"),
        (dict(base, default_deafen=None), "boolean"),
        ({key: value for key, value in base.items() if key != "auto_reconnect"}, "Field required"),
        (dict(base, unexpected=True), "Extra inputs"),
    ]
    for payload, expected_fragment in invalid_payloads:
        response = put(payload)
        assert response.status_code == 422, payload
        assert expected_fragment.lower() in response.json()["detail"].lower(), (payload, response.json())

    # None of the rejected requests changed the stored configuration.
    stored = run(env.db.get_voice_config(GUILD_ID))
    assert stored["default_channel_id"] is None
    assert stored["auto_reconnect"] is True
    assert stored["reconnect_delay_seconds"] == 5
    assert run(env.db.list_activity(GUILD_ID, limit=10, category="module")) == []
    assert env.bot.module_loader.config_changes == []

    # Malformed JSON is rejected with a structured error.
    response = client.put(
        path,
        content="{not-json",
        headers={"Content-Type": "application/json", **session.headers},
    )
    assert response.status_code == 422


def test_voice_runtime_endpoint_reflects_live_module_snapshot(env, monkeypatch):
    auth(env, monkeypatch)
    client = env.client
    path = f"/api/guilds/{GUILD_ID}/voice/runtime"

    baseline = client.get(path)
    assert baseline.status_code == 200
    assert baseline.json()["module_enabled"] is True
    assert baseline.json()["runtime"]["connected"] is False

    env.bot.module_loader.runtime[("voiceconnect", GUILD_ID)] = {
        "connected": True,
        "channel_id": VOICE_CHANNEL_ID,
        "reconnecting": False,
        "latency_ms": 55.0,
        "self_mute": True,
        "self_deafen": False,
        "server_mute": False,
        "server_deafen": True,
        "cog_loaded": True,
        "reconnect_attempt": None,
        "last_reconnect_error": None,
    }
    response = client.get(path)
    assert response.status_code == 200
    body = response.json()
    assert body["module_enabled"] is True
    runtime = body["runtime"]
    assert runtime["connected"] is True
    assert runtime["channel_id"] == str(VOICE_CHANNEL_ID)
    assert runtime["channel_name"] == "General Voice"
    assert runtime["latency_ms"] == 55.0
    assert runtime["self_mute"] is True
    assert runtime["self_deafen"] is False
    assert runtime["server_mute"] is False
    assert runtime["server_deafen"] is True
    assert runtime["cog_loaded"] is True

    run(env.db.set_module_enabled(GUILD_ID, "voiceconnect", False))
    response = client.get(path)
    assert response.json()["module_enabled"] is False
    assert response.json()["runtime"]["module_enabled"] is False


# ---------------------------------------------------------------------------
# Logs, overview and settings
# ---------------------------------------------------------------------------
def test_logs_pagination_and_category_filtering(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client

    actions = []
    for index in range(5):
        actions.append(
            run(
                env.db.log_activity(
                    GUILD_ID,
                    "voice" if index % 2 == 0 else "module",
                    f"guild_event_{index}",
                    actor_id=USER_ID,
                    actor_name="Tester",
                    source="dashboard",
                    details=f"Detail {index}",
                )
            )
        )
    run(env.db.log_activity(GUILD2_ID, "voice", "other_guild_event"))
    run(env.db.log_activity(None, "system", "global_event"))

    first = client.get(f"/api/guilds/{GUILD_ID}/logs", params={"limit": 2})
    assert first.status_code == 200
    page1 = first.json()
    assert page1["categories"] == ["voice", "module", "system", "guild", "dashboard"]
    assert page1["has_more"] is True
    assert [item["action"] for item in page1["items"]] == ["guild_event_4", "guild_event_3"]
    assert page1["next_before_id"] == page1["items"][-1]["id"]
    item = page1["items"][0]
    assert item["guild_id"] == str(GUILD_ID)
    assert item["category"] == "voice"
    assert item["category_label"] == "Voice"
    assert page1["items"][1]["category_label"] == "Modules"
    assert item["actor_id"] == str(USER_ID)
    assert item["actor_name"] == "Tester"
    assert item["source"] == "dashboard"
    assert item["details"] == "Detail 4"
    assert item["created_at"].endswith("Z")

    second = client.get(
        f"/api/guilds/{GUILD_ID}/logs",
        params={"limit": 2, "before_id": page1["next_before_id"]},
    )
    page2 = second.json()
    assert [item["action"] for item in page2["items"]] == ["guild_event_2", "guild_event_1"]
    assert page2["has_more"] is True
    assert page2["next_before_id"] == page2["items"][-1]["id"]

    third = client.get(
        f"/api/guilds/{GUILD_ID}/logs",
        params={"limit": 2, "before_id": page2["next_before_id"]},
    )
    page3 = third.json()
    assert [item["action"] for item in page3["items"]] == ["guild_event_0"]
    assert page3["has_more"] is False
    assert page3["next_before_id"] is None
    assert all(item["action"] not in {"other_guild_event", "global_event"} for item in page1["items"] + page2["items"] + page3["items"])

    voice_only = client.get(f"/api/guilds/{GUILD_ID}/logs", params={"category": "voice", "limit": 10}).json()
    assert [item["action"] for item in voice_only["items"]] == ["guild_event_4", "guild_event_2", "guild_event_0"]
    assert voice_only["has_more"] is False
    assert all(item["category"] == "voice" for item in voice_only["items"])

    empty = client.get(f"/api/guilds/{GUILD_ID}/logs", params={"category": "dashboard"}).json()
    assert empty == {"items": [], "has_more": False, "next_before_id": None, "categories": page1["categories"]}

    # Validation errors.
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"category": "nope"}).status_code == 422
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"limit": 0}).status_code == 422
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"limit": 101}).status_code == 422
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"before_id": 0}).status_code == 422
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"before_id": "abc"}).status_code == 422
    assert client.get(f"/api/guilds/{GUILD_ID}/logs", params={"limit": 100}).status_code == 200


def test_overview_payload_warnings_and_stats(env, monkeypatch):
    auth(env, monkeypatch)
    client = env.client

    run(env.db.log_activity(GUILD_ID, "module", "module_enabled", actor_name="Tester", source="dashboard", details="Voice Connect enabled."))
    run(env.db.log_activity(GUILD2_ID, "module", "module_enabled", actor_name="Other", source="dashboard", details="Other guild."))

    response = client.get(f"/api/guilds/{GUILD_ID}/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["guild"]["id"] == str(GUILD_ID)
    assert body["guild"]["name"] == "Alpha Server"
    assert body["guild"]["channels"] == {"total": 4, "text": 1, "voice": 3, "categories": 0}
    assert body["guild"]["roles_count"] == 3
    assert body["bot"]["online"] is True
    assert body["bot"]["latency_ms"] == 42.5
    assert body["bot"]["user"]["username"] == "ManagerBot"
    assert body["stats"] == {
        "members": 42,
        "voice_members": 2,
        "active_modules": 1,
        "available_modules": 1,
        "planned_modules": 7,
        "activity_today": 1,
        "voice_connected": False,
        "voice_reconnecting": False,
    }
    assert len(body["modules"]) == 8
    assert [item["action"] for item in body["recent_activity"]] == ["module_enabled"]
    assert body["warnings"] == []
    assert body["voice"]["module_enabled"] is True
    assert body["voice"]["config"]["default_channel_id"] is None

    # Missing default voice channel triggers a warning with a page hint.
    run(
        env.db.save_voice_config(
            GUILD_ID,
            default_channel_id=MISSING_CHANNEL_ID,
            auto_reconnect=True,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
    )
    body = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert body["voice"]["default_channel_available"] is False
    warnings = body["warnings"]
    assert [warning["title"] for warning in warnings] == ["Default voice channel is missing"]
    assert warnings[0]["severity"] == "warning"
    assert warnings[0]["page"] == "voice"

    # Default channel without Connect permission triggers a permissions warning.
    run(
        env.db.save_voice_config(
            GUILD_ID,
            default_channel_id=BLOCKED_CHANNEL_ID,
            auto_reconnect=True,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
    )
    body = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert [warning["title"] for warning in body["warnings"]] == ["Default voice channel needs permissions"]
    assert "Connect" in body["warnings"][0]["message"]
    assert "#Locked Voice" in body["warnings"][0]["message"]

    # Valid default channel: no voice warnings, even with a reconnect error present.
    run(
        env.db.save_voice_config(
            GUILD_ID,
            default_channel_id=VOICE_CHANNEL_ID,
            auto_reconnect=True,
            reconnect_delay_seconds=5,
            reconnect_max_attempts=5,
            default_mute=False,
            default_deafen=False,
        )
    )
    env.bot.command_sync_info = {
        "ok": False, "scope": "global", "count": 0, "at": "2026-01-01T00:00:00Z",
        "message": "Command sync failed: HTTPException: 503",
    }
    body = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert [warning["title"] for warning in body["warnings"]] == ["Slash command sync failed"]
    assert body["warnings"][0]["severity"] == "error"
    assert body["warnings"][0]["page"] == "settings"

    env.bot.command_sync_info = {"ok": True, "scope": "global", "count": 8, "at": "2026-01-01T00:00:00Z", "message": "Synced 8 application command(s) (global)."}
    run(env.db.set_voice_state(GUILD_ID, channel_id=VOICE_CHANNEL_ID, desired_connected=True))
    env.bot.module_loader.runtime[("voiceconnect", GUILD_ID)] = {
        "connected": False,
        "reconnecting": True,
        "reconnect_attempt": 2,
        "last_reconnect_error": "Discord voice gateway closed.",
    }
    body = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert body["stats"]["voice_reconnecting"] is True
    assert [warning["title"] for warning in body["warnings"]] == ["Voice reconnect needs attention"]
    assert "gateway closed" in body["warnings"][0]["message"]
    assert body["voice"]["runtime"]["reconnecting"] is True

    # Disabled modules suppress voice warnings.
    run(env.db.set_module_enabled(GUILD_ID, "voiceconnect", False))
    body = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert body["warnings"] == []
    assert body["stats"]["active_modules"] == 0
    assert body["voice"]["module_enabled"] is False


def test_settings_payload_diagnostics_and_permissions(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client

    response = client.get(f"/api/guilds/{GUILD_ID}/settings")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["guild"]["name"] == "Alpha Server"
    assert body["runtime"]["online"] is True
    assert body["runtime"]["uptime_seconds"] == 3661
    assert [command["name"] for command in body["commands"]] == [
        "deafen", "join", "leave", "mute", "reconnect", "undeafen", "unmute", "voice-status",
    ]
    assert body["permissions"]["meets_phase1"] is True
    for key in ("view_channel", "send_messages", "embed_links", "read_message_history", "connect", "speak"):
        assert body["permissions"][key]["granted"] is True
        assert body["permissions"][key]["label"]
    diagnostics = body["diagnostics"]
    assert diagnostics["database_schema_version"] == 1
    assert diagnostics["database_size_bytes"] >= 0
    assert diagnostics["python_version"]
    assert diagnostics["discord_py_version"]
    assert diagnostics["command_sync"]["ok"] is True
    assert diagnostics["oauth_scopes"] == ["identify", "guilds"]
    assert diagnostics["session_hours"] == 12
    assert diagnostics["oauth_configured"] is True
    assert diagnostics["last_backup_at"] is None
    assert diagnostics["last_backup_file"] is None
    assert diagnostics["backup_interval_hours"] == 24
    assert diagnostics["backup_keep"] == 3
    assert body["planned_module_count"] == 7
    assert_no_secrets(response.text)
    assert session.csrf not in response.text

    # Global commands are shown and deduplicated even when guild-scoped lookup is empty.
    env.bot.tree = SimpleNamespace(
        get_commands=lambda guild=None: (
            [SimpleNamespace(qualified_name="join", name="join", description="Guild join")]
            if guild is not None
            else [
                SimpleNamespace(qualified_name="join", name="join", description="Global join"),
                SimpleNamespace(qualified_name="leave", name="leave", description="Global leave"),
            ]
        )
    )
    merged = client.get(f"/api/guilds/{GUILD_ID}/settings").json()
    assert merged["commands"] == [
        {"name": "join", "description": "Guild join"},
        {"name": "leave", "description": "Global leave"},
    ]

    # Beta's bot member lacks Connect, so Phase 1 permissions are not met.
    beta = client.get(f"/api/guilds/{GUILD2_ID}/settings").json()
    assert beta["permissions"]["connect"]["granted"] is False
    assert beta["permissions"]["meets_phase1"] is False

    # Bot offline is reflected in settings and overview.
    env.bot.online = False
    offline = client.get(f"/api/guilds/{GUILD_ID}/settings").json()
    assert offline["runtime"]["online"] is False
    assert offline["runtime"]["latency_ms"] is None
    overview = client.get(f"/api/guilds/{GUILD_ID}/overview").json()
    assert overview["bot"]["online"] is False
    assert overview["bot"]["latency_ms"] is None


# ---------------------------------------------------------------------------
# Session expiry, logout and secret hygiene
# ---------------------------------------------------------------------------
def test_revoked_discord_token_expires_session_and_clears_cookie(env, monkeypatch):
    oauth_login(env, monkeypatch)
    raw_cookie = env.client.cookies.get("dm_session")
    assert run(env.db.get_session(hash_session_token(raw_cookie))) is not None

    async def expired(token):
        raise SessionExpiredError()

    monkeypatch.setattr(env.oauth, "fetch_guilds", expired)
    response = env.client.get("/api/me")
    assert response.status_code == 401
    assert "expired" in response.json()["detail"].lower()
    assert run(env.db.get_session(hash_session_token(raw_cookie))) is None
    set_cookies = "\n".join(response.headers.get_list("set-cookie"))
    assert "dm_session=" in set_cookies
    assert "max-age=0" in set_cookies.lower()
    # The session is gone; later requests are rejected.
    assert env.client.get("/api/me").status_code == 401


def test_logout_requires_csrf_and_destroys_session(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    raw_cookie = client.cookies.get("dm_session")

    # Without CSRF header the logout is blocked.
    response = client.post("/auth/logout")
    assert response.status_code == 403
    assert run(env.db.get_session(hash_session_token(raw_cookie))) is not None
    assert client.get("/api/me").status_code == 200

    response = client.post("/auth/logout", headers=session.headers)
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    set_cookies = "\n".join(response.headers.get_list("set-cookie"))
    assert "dm_session=" in set_cookies
    assert "max-age=0" in set_cookies.lower()

    assert run(env.db.get_session(hash_session_token(raw_cookie))) is None
    assert client.get("/api/me").status_code == 401
    assert session.csrf not in response.text

    rows = run(env.db.fetchall("SELECT * FROM activity_logs WHERE action = 'dashboard_logout'"))
    assert len(rows) == 1
    assert rows[0]["guild_id"] is None
    assert rows[0]["actor_id"] == USER_ID
    assert rows[0]["source"] == "dashboard"


def test_oauth_access_token_and_secrets_never_reach_api_responses(env, monkeypatch):
    session = auth(env, monkeypatch)
    client = env.client
    responses = [
        client.get("/api/session"),
        client.get("/api/status"),
        client.get("/api/me"),
        client.get(f"/api/guilds/{GUILD_ID}/overview"),
        client.get(f"/api/guilds/{GUILD_ID}/modules"),
        client.get(f"/api/guilds/{GUILD_ID}/voice"),
        client.get(f"/api/guilds/{GUILD_ID}/logs"),
        client.get(f"/api/guilds/{GUILD_ID}/settings"),
        client.get("/"),
    ]
    for response in responses:
        assert response.status_code == 200
        assert ACCESS_TOKEN not in response.text
        assert CLIENT_SECRET not in response.text
        assert BOT_TOKEN not in response.text
        assert "k" * 48 not in response.text
        if response.request.url.path != "/api/me":
            assert session.csrf not in response.text
    assert_no_secrets(run(env.db.fetchall("SELECT details FROM activity_logs")) and json.dumps([dict(row) for row in run(env.db.fetchall("SELECT * FROM activity_logs"))], default=str))

    # Session cookies are opaque: the raw token is not stored in the database.
    raw_cookie = client.cookies.get("dm_session")
    dump = json.dumps([dict(row) for row in run(env.db.fetchall("SELECT * FROM dashboard_sessions"))], default=str)
    assert raw_cookie not in dump
    assert hash_session_token(raw_cookie) in dump  # only the hash is stored
    # The OAuth access token is kept server-side (needed for Discord API calls).
    assert ACCESS_TOKEN in dump
    assert CLIENT_SECRET not in dump
    assert BOT_TOKEN not in dump


def test_static_frontend_shell_and_assets_are_served(env):
    client = env.client
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    html = page.text
    for needle in (
        'id="login-view"', 'id="app-view"', 'id="bot-status-pill"', 'id="page-content"',
        'id="confirm-dialog"', 'id="toast-region"', 'id="guild-select"', 'id="login-button"',
        '/static/css/dashboard.css', '/static/css/components.css', '/static/css/pages.css',
        '/static/js/app.js',
    ):
        assert needle in html
    for route in (
        "overview", "server", "voice", "verification", "tickets", "moderation",
        "welcome", "autoroles", "automod", "logs", "settings",
    ):
        assert f'data-route="{route}"' in html

    assets = {
        "/static/css/dashboard.css": "text/css",
        "/static/css/components.css": "text/css",
        "/static/css/pages.css": "text/css",
        "/static/js/app.js": "javascript",
        "/static/js/api.js": "javascript",
        "/static/js/utils.js": "javascript",
        "/static/js/views.js": "javascript",
        "/static/images/logo.svg": "image/svg+xml",
    }
    for path, content_type in assets.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert content_type in response.headers["content-type"], path
        assert len(response.content) > 100, path
        assert_no_secrets(response.text)

    api_js = client.get("/static/js/api.js").text
    assert "X-CSRF-Token" in api_js
    assert "credentials: 'same-origin'" in api_js
    app_js = client.get("/static/js/app.js").text
    for needle in ("/api/me", "/api/status", "/auth/logout", "voice-form", "toggle-module", "refresh-voice"):
        assert needle in app_js
    views_js = client.get("/static/js/views.js").text
    for title in ("Verification", "Ticket System", "Moderation", "Welcome System", "Auto Roles", "Auto Moderation"):
        assert title in views_js

    # Unknown API routes still return JSON 404 and are never cached.
    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404
