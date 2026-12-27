"""Discord OAuth2 login, callback and logout routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from core.logger import get_logger
from dashboard.auth import (
    STATE_COOKIE_NAME,
    STATE_TTL_SECONDS,
    CsrfSession,
    OAuthError,
    OAuthService,
    SessionExpiredError,
    create_dashboard_session,
)

logger = get_logger("dashboard.auth")
router = APIRouter(prefix="/auth", tags=["authentication"])


def _oauth_failure_redirect(request: Request, code: str) -> RedirectResponse:
    response = RedirectResponse(url=f"/?auth_error={code}", status_code=303)
    response.delete_cookie(
        key=STATE_COOKIE_NAME,
        path="/auth",
        secure=request.app.state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/login")
async def login(request: Request) -> RedirectResponse:
    settings = request.app.state.settings
    oauth: OAuthService = request.app.state.oauth
    if not oauth.configured:
        logger.warning("Login attempted while Discord OAuth is not configured.")
        return RedirectResponse(url="/?auth_error=oauth_not_configured", status_code=303)

    state = oauth.make_state()
    response = RedirectResponse(url=oauth.authorization_url(state), status_code=302)
    response.set_cookie(
        key=STATE_COOKIE_NAME,
        value=state,
        max_age=STATE_TTL_SECONDS,
        path="/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    settings = request.app.state.settings
    oauth: OAuthService = request.app.state.oauth
    db = request.app.state.db

    if error:
        logger.info("Discord OAuth was declined or failed (error=%s).", "access_denied" if error == "access_denied" else "other")
        return _oauth_failure_redirect(
            request, "access_denied" if error == "access_denied" else "oauth_denied"
        )

    if not oauth.configured:
        return _oauth_failure_redirect(request, "oauth_not_configured")

    cookie_state = request.cookies.get(STATE_COOKIE_NAME)
    if not code or not state or not cookie_state or not oauth.verify_state(state, cookie_state):
        logger.warning("OAuth callback rejected because the state did not match.")
        return _oauth_failure_redirect(request, "invalid_state")

    try:
        token_data = await oauth.exchange_code(code)
        access_token = token_data["access_token"]
        user = await oauth.fetch_user(access_token)
    except (OAuthError, SessionExpiredError) as exc:
        logger.warning("Discord OAuth sign-in failed: %s", type(exc).__name__)
        return _oauth_failure_redirect(request, "oauth_failed")

    try:
        raw_token, _csrf = await create_dashboard_session(
            db, user, access_token, session_hours=settings.session_hours
        )
        await db.log_activity(
            None,
            "system",
            "dashboard_login",
            actor_id=int(user["id"]),
            actor_name=str(user["username"]),
            source="dashboard",
            details="Signed in to the dashboard.",
        )
    except Exception:  # noqa: BLE001 - do not leak internals through the redirect
        logger.exception("Could not create a dashboard session after OAuth sign-in.")
        return _oauth_failure_redirect(request, "login_failed")

    response = RedirectResponse(url="/", status_code=303)
    response.delete_cookie(
        key=STATE_COOKIE_NAME,
        path="/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        max_age=settings.session_hours * 3600,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    logger.info("Dashboard sign-in succeeded for Discord user %s.", user["id"])
    return response


@router.post("/logout")
async def logout(request: Request, session: CsrfSession) -> JSONResponse:
    settings = request.app.state.settings
    db = request.app.state.db
    token_hash = session["token_hash"]
    request.app.state.authorization.invalidate(token_hash)
    await db.delete_session(token_hash)
    try:
        await db.log_activity(
            None,
            "system",
            "dashboard_logout",
            actor_id=int(session["user_id"]),
            actor_name=str(session["username"]),
            source="dashboard",
            details="Signed out of the dashboard.",
        )
    except Exception:  # noqa: BLE001
        logger.exception("Could not write the dashboard logout activity log.")

    response = JSONResponse({"ok": True})
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response
