"""Dashboard authentication, session management, CSRF and authorization.

Security model
--------------
* Discord OAuth2 (``identify`` + ``guilds`` scopes) is the only login method.
* The browser receives an opaque session token in an HttpOnly, SameSite=Lax
  cookie. Only its SHA-256 hash is stored in SQLite. The OAuth access token and
  CSRF token stay server-side.
* OAuth ``state`` is single-use, time-limited and bound to the browser with an
  HMAC-signed HttpOnly cookie.
* Every mutating request requires the per-session ``X-CSRF-Token`` header and
  passes Origin / Sec-Fetch-Site checks.
* Guild access is checked live against Discord's ``/users/@me/guilds`` list
  (short in-memory cache) and requires Manage Server or Administrator.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import Depends, HTTPException, Request

from config import Settings
from core.database import Database, utc_after
from core.logger import get_logger
from core.permissions import permissions_allow_management

logger = get_logger("dashboard.auth")

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
OAUTH_SCOPES = ("identify", "guilds")

STATE_COOKIE_NAME = "dm_oauth_state"
STATE_TTL_SECONDS = 600
USER_AGENT = "DiscordManagementDashboard/0.1.0"


class OAuthError(Exception):
    """A user-safe OAuth / Discord API failure."""


class SessionExpiredError(Exception):
    """Raised when Discord no longer accepts the session's OAuth token."""


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalized_origin(url: str) -> str:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    if not scheme or not host:
        raise ValueError("Invalid origin")
    return f"{scheme}://{host}" + (f":{port}" if port else "")


class OAuthService:
    """Small async Discord OAuth2 client."""

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def configured(self) -> bool:
        return self.settings.oauth_configured

    # ------------------------------------------------------------------
    # OAuth state
    # ------------------------------------------------------------------
    def _sign(self, payload: str) -> str:
        key = self.settings.dashboard_secret_key.encode("utf-8")
        return hmac.new(key, f"oauth_state:{payload}".encode("utf-8"), hashlib.sha256).hexdigest()

    def make_state(self) -> str:
        nonce = secrets.token_urlsafe(24)
        issued_at = str(int(time.time()))
        payload = f"{nonce}.{issued_at}"
        return f"{payload}.{self._sign(payload)}"

    def verify_state(self, state: str | None, cookie_state: str | None) -> bool:
        if not state or not cookie_state:
            return False
        if len(state) > 512 or not hmac.compare_digest(state, cookie_state):
            return False
        parts = state.split(".")
        if len(parts) != 3:
            return False
        nonce, issued_raw, signature = parts
        if not nonce or not issued_raw.isdigit():
            return False
        expected = self._sign(f"{nonce}.{issued_raw}")
        if not hmac.compare_digest(signature, expected):
            return False
        issued_at = int(issued_raw)
        now = int(time.time())
        return 0 <= now - issued_at <= STATE_TTL_SECONDS

    def authorization_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self.settings.discord_client_id,
                "redirect_uri": self.settings.discord_redirect_uri,
                "response_type": "code",
                "scope": " ".join(OAUTH_SCOPES),
                "state": state,
            }
        )
        return f"{DISCORD_AUTHORIZE_URL}?{query}"

    # ------------------------------------------------------------------
    # Discord API calls
    # ------------------------------------------------------------------
    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(12.0),
            transport=self._transport,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    async def exchange_code(self, code: str) -> dict[str, Any]:
        data = {
            "client_id": self.settings.discord_client_id,
            "client_secret": self.settings.discord_client_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.settings.discord_redirect_uri,
        }
        try:
            async with self._client() as client:
                response = await client.post(
                    DISCORD_TOKEN_URL,
                    data=data,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
        except httpx.HTTPError as exc:
            logger.warning("Discord token exchange request failed: %s", type(exc).__name__)
            raise OAuthError("Discord is unreachable right now. Please try again.") from exc

        if response.status_code != 200:
            error_code = "unknown"
            try:
                body = response.json()
                if isinstance(body, dict) and isinstance(body.get("error"), str):
                    error_code = body["error"][:64]
            except ValueError:
                pass
            logger.warning(
                "Discord token exchange failed (HTTP %s, error=%s)",
                response.status_code,
                error_code,
            )
            raise OAuthError("Discord rejected the sign-in. Please try again.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise OAuthError("Discord returned an invalid sign-in response.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("access_token"), str):
            raise OAuthError("Discord returned an incomplete sign-in response.")
        return payload

    async def _get_json(self, path: str, access_token: str) -> Any:
        try:
            async with self._client() as client:
                response = await client.get(
                    f"{DISCORD_API_BASE}{path}",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
        except httpx.HTTPError as exc:
            logger.warning("Discord API request failed for %s: %s", path, type(exc).__name__)
            raise OAuthError("Discord is unreachable right now. Please try again.") from exc

        if response.status_code == 401:
            raise SessionExpiredError()
        if response.status_code != 200:
            logger.warning(
                "Discord API request for %s failed (HTTP %s)", path, response.status_code
            )
            raise OAuthError("Discord could not complete the request. Please try again.")
        try:
            return response.json()
        except ValueError as exc:
            raise OAuthError("Discord returned an invalid response.") from exc

    async def fetch_user(self, access_token: str) -> dict[str, Any]:
        payload = await self._get_json("/users/@me", access_token)
        if not isinstance(payload, dict) or "id" not in payload or "username" not in payload:
            raise OAuthError("Discord returned an incomplete user profile.")
        try:
            int(payload["id"])
        except (TypeError, ValueError) as exc:
            raise OAuthError("Discord returned an invalid user profile.") from exc
        return payload

    async def fetch_guilds(self, access_token: str) -> list[dict[str, Any]]:
        payload = await self._get_json("/users/@me/guilds?limit=200", access_token)
        if not isinstance(payload, list):
            raise OAuthError("Discord returned an invalid server list.")
        return [entry for entry in payload if isinstance(entry, dict)]


# ----------------------------------------------------------------------
# Session helpers
# ----------------------------------------------------------------------
async def create_dashboard_session(
    db: Database,
    user: dict[str, Any],
    access_token: str,
    *,
    session_hours: int,
) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(48)
    token_hash = hash_session_token(raw_token)
    csrf_token = secrets.token_urlsafe(32)
    global_name = user.get("global_name")
    avatar = user.get("avatar")
    await db.create_session(
        token_hash=token_hash,
        user_id=int(user["id"]),
        username=str(user["username"])[:100],
        global_name=str(global_name)[:100] if global_name is not None else None,
        avatar=str(avatar)[:255] if avatar is not None else None,
        access_token=access_token,
        csrf_token=csrf_token,
        expires_at=utc_after(hours=session_hours),
    )
    return raw_token, csrf_token


async def get_optional_session(request: Request) -> dict[str, Any] | None:
    settings: Settings = request.app.state.settings
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token or len(raw_token) > 256:
        return None
    return await request.app.state.db.get_session(hash_session_token(raw_token))


async def get_current_session(request: Request) -> dict[str, Any]:
    session = await get_optional_session(request)
    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in with Discord to continue.",
        )
    await request.app.state.db.touch_session(session["token_hash"])
    return session


OptionalSession = Annotated[dict[str, Any] | None, Depends(get_optional_session)]
CurrentSession = Annotated[dict[str, Any], Depends(get_current_session)]


async def require_csrf(
    request: Request, session: CurrentSession
) -> dict[str, Any]:
    """Validate same-origin and the per-session CSRF header on mutations."""

    settings: Settings = request.app.state.settings
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site and fetch_site.lower() == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site request blocked.")

    origin = request.headers.get("origin")
    if origin:
        try:
            if _normalized_origin(origin) != _normalized_origin(settings.dashboard_base_url):
                raise HTTPException(status_code=403, detail="Request origin is not allowed.")
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Request origin is not allowed.") from exc

    header_token = request.headers.get("x-csrf-token")
    if not header_token or not hmac.compare_digest(header_token, session["csrf_token"]):
        raise HTTPException(
            status_code=403,
            detail="Invalid or missing CSRF token. Refresh the page and try again.",
        )
    return session


CsrfSession = Annotated[dict[str, Any], Depends(require_csrf)]


# ----------------------------------------------------------------------
# Guild authorization
# ----------------------------------------------------------------------
class AuthorizationService:
    """Resolve which servers a signed-in user may manage."""

    def __init__(
        self,
        settings: Settings,
        oauth: OAuthService,
        db: Database,
        *,
        cache_ttl_seconds: float = 30.0,
    ) -> None:
        self.settings = settings
        self.oauth = oauth
        self.db = db
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, tuple[float, dict[int, int]]] = {}

    def invalidate(self, token_hash: str) -> None:
        self._cache.pop(token_hash, None)

    def clear(self) -> None:
        self._cache.clear()

    async def get_manageable_guilds(self, session: dict[str, Any]) -> dict[int, int]:
        """Return ``{guild_id: permissions}`` for servers the user can manage.

        The list is fetched live from Discord and cached briefly in memory. A
        401 from Discord destroys the server-side session.
        """

        token_hash = session["token_hash"]
        now = time.monotonic()
        cached = self._cache.get(token_hash)
        if cached is not None and cached[0] > now:
            return dict(cached[1])

        try:
            guild_entries = await self.oauth.fetch_guilds(session["access_token"])
        except SessionExpiredError:
            self.invalidate(token_hash)
            try:
                await self.db.delete_session(token_hash)
            except Exception:  # noqa: BLE001
                logger.exception("Could not delete an expired dashboard session.")
            raise

        manageable: dict[int, int] = {}
        for entry in guild_entries:
            if not isinstance(entry, dict):
                continue
            try:
                guild_id = int(str(entry.get("id", "0")))
                permissions = int(str(entry.get("permissions", "0")))
            except (TypeError, ValueError):
                continue
            if guild_id > 0 and permissions_allow_management(permissions):
                manageable[guild_id] = permissions

        if len(self._cache) > 500:
            self._cache = {
                key: value for key, value in self._cache.items() if value[0] > now
            }
        self._cache[token_hash] = (now + self.cache_ttl_seconds, dict(manageable))
        return manageable


@dataclass(frozen=True)
class GuildContext:
    guild: Any
    guild_id: int
    permissions: int
    session: dict[str, Any]


async def get_guild_context(
    guild_id: int,
    request: Request,
    session: CurrentSession,
) -> GuildContext:
    """Authorize access to one server and ensure the bot is present."""

    guild = request.app.state.bot.get_guild(guild_id)
    if guild is None:
        raise HTTPException(
            status_code=404,
            detail="Server not found, or the bot is not a member of it.",
        )
    manageable = await request.app.state.authorization.get_manageable_guilds(session)
    if guild_id not in manageable:
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to manage this server.",
        )
    return GuildContext(
        guild=guild,
        guild_id=guild_id,
        permissions=manageable[guild_id],
        session=session,
    )


GuildContextDep = Annotated[GuildContext, Depends(get_guild_context)]
