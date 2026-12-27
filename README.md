# Discord Management — Bot & Web Dashboard

A modular Discord bot and web management dashboard for Windows VPS hosting.

**This repository is Phase 1.** It contains the foundation, a complete Voice Connect module, a secure FastAPI dashboard, an async SQLite layer, and tests. All other feature modules are visible in the dashboard as **Phase 2 / Soon** placeholders and are intentionally **not implemented yet**.

| Stack | |
|---|---|
| Language | Python 3.12+ (built and tested on Python 3.14.11) |
| Bot | discord.py 2.7.1 (slash commands only) + PyNaCl |
| Backend | FastAPI + uvicorn |
| Database | SQLite via aiosqlite (WAL mode, additive migrations) |
| Frontend | HTML5, CSS3, vanilla JavaScript (no Node.js, no React, no build step) |
| Hosting target | Windows VPS (Windows CMD scripts included) |

---

## 1. What is included in Phase 1

- **Core bot service** — connects to Discord with only the `guilds` and `voice_states` intents (no privileged intents, no Message Content). Keeps a guild cache in SQLite, logs joins/leaves/name changes, and syncs slash commands globally or to one test server.
- **Central module loader** — `modules/registry.py` is the single source of truth. Modules are independent cogs with a standard status entry; a failing module is isolated and reported in the dashboard instead of crashing the bot.
- **Voice Connect module** — slash commands `/join`, `/leave`, `/reconnect`, `/mute`, `/unmute`, `/deafen`, `/undeafen`, `/voice-status`; persisted per-server configuration and runtime intent; automatic recovery after drops with bounded retries; full dashboard configuration and live runtime panel.
- **Web dashboard** — 11 pages: Overview, Server Management, Voice Management, Verification, Ticket System, Moderation, Welcome System, Auto Roles, Auto Moderation, Server Logs, Bot Settings. Only Overview, Server Management, Voice Management, Server Logs and Bot Settings are functional; the rest are clearly labelled Phase 2 placeholders.
- **Security** — Discord OAuth2 (`identify` + `guilds`), server-side sessions stored as hashes, HttpOnly/SameSite cookies, per-session CSRF tokens, Origin and `Sec-Fetch-Site` checks, live Manage Server/Administrator authorization, strict CSP and security headers, secret redaction in all logs.
- **Configuration & storage** — `.env` only (never committed), SQLite with additive migrations, automatic rotating logs, automatic SQLite backups with retention.
- **Operations** — Windows CMD scripts for setup, run, auto-restart, manual backup and tests, plus a secret-free configuration check script.
- **Tests** — 79 automated tests covering configuration, database, logging, registry/loader, Voice Connect cog logic, OAuth/session/CSRF/authorization and every dashboard API endpoint.

### Phase 1 vs Phase 2

| Module | Dashboard page | Status |
|---|---|---|
| Voice Connect | Voice Management | **Available — Phase 1** |
| Verification | Verification | Planned — Phase 2 placeholder |
| Ticket System | Ticket System | Planned — Phase 2 placeholder |
| Moderation | Moderation | Planned — Phase 2 placeholder |
| Welcome System | Welcome System | Planned — Phase 2 placeholder |
| Auto Roles | Auto Roles | Planned — Phase 2 placeholder |
| Auto Moderation | Auto Moderation | Planned — Phase 2 placeholder |
| Server Logs (event log channels) | Server Logs | Planned — Phase 2 placeholder (Phase 1 page shows the audit log stored in SQLite) |

The API rejects attempts to enable a planned module with HTTP `409`. Unknown module keys return `404`.

---

## 2. Architecture

Everything runs in **one process and one asyncio event loop**:

```
main.py (orchestrator only — no feature logic)
├── core.database.Database            shared async SQLite repository + migrations
├── core.logger.configure_logging     console + rotating app.log / error.log / dashboard.log
├── core.maintenance.backup_loop      startup + periodic SQLite online backups
├── FastAPI dashboard (uvicorn)       dashboard/app.py → routes/{pages,auth,api}.py
└── core.bot.ManagementBot            discord.py client (starts only when DISCORD_TOKEN is set)
    └── core.module_loader.ModuleLoader
        └── modules/voiceconnect/voiceconnect.py (VoiceConnect cog)
```

Key points:

- **The dashboard stays online if the bot cannot start.** If `DISCORD_TOKEN` is blank, the app runs in dashboard-only/offline mode. If Discord rejects the token or the gateway drops, the error is logged and the dashboard keeps serving.
- **Module loader contract.** `modules/registry.py` defines every module (key, name, description, page, version, extension, availability). `ModuleLoader` loads only available modules, tracks errors per module, and calls optional cog hooks:
  - `on_module_toggled(guild_id, enabled)` — Voice Connect disconnects and clears persisted voice state when disabled for a server.
  - `on_config_changed(guild_id)` — Voice Connect cancels a pending reconnect when auto-reconnect is turned off.
  - `dashboard_runtime(guild_id)` — read-only runtime snapshot for the dashboard.
  Hooks are optional and exceptions inside them are caught and logged, so a module can never break the dashboard.
- **Per-guild isolation.** Every setting table is keyed by `guild_id`; module toggles, Voice Connect configuration, voice state and activity logs are all per server.
- **IDs as strings.** Discord snowflakes are serialized as strings end-to-end in JSON; the API also accepts integer IDs.
- **Migrations are additive.** `core/database.py` holds an ordered `MIGRATIONS` list; applied versions are recorded in `schema_migrations` and applied inside `BEGIN IMMEDIATE` transactions. Existing tables are never dropped. Phase 2 modules add a new migration and a new registry entry — no rewrites.
- **No secrets in the browser or logs.** The OAuth access token and CSRF token stay server-side. Only the public invite URL (client ID + permissions) is exposed. Configured secrets are replaced with `[REDACTED]` by the logging formatter, and API access logs contain paths only (never query strings or tokens).

### Directory layout

```
bot/
├── main.py                       entry point / process orchestration
├── config.py                     .env + environment loading and validation
├── requirements.txt              runtime dependencies
├── requirements-dev.txt          + pytest
├── .env.example                  documented configuration template
├── .env                          your private configuration (git-ignored)
├── .gitignore
├── setup.bat                     create .venv, install dependencies, create .env
├── run.bat                       start the app once (uses .venv)
├── run_forever.bat               auto-restart loop (10 second delay)
├── run_tests.bat                 run the pytest suite
├── core/
│   ├── bot.py                    ManagementBot: events, status snapshot, command sync
│   ├── database.py               schema, migrations, repositories, backups
│   ├── logger.py                 rotating logs + secret redaction
│   ├── module_loader.py          central loader + optional cog hooks
│   ├── maintenance.py            automatic backup loop
│   └── permissions.py            permission bit helpers and invite permissions
├── modules/
│   ├── registry.py               single source of truth for all modules
│   └── voiceconnect/
│       ├── __init__.py
│       └── voiceconnect.py       VoiceConnect cog (commands, recovery, hooks)
├── dashboard/
│   ├── app.py                    FastAPI factory, middleware, security headers, error handlers
│   ├── auth.py                   OAuthService, sessions, CSRF, AuthorizationService
│   ├── presenters.py             API payload builders (guild, overview, voice, logs, settings)
│   ├── schemas.py                strict Pydantic request/response validation
│   ├── routes/
│   │   ├── pages.py              GET /  (HTML shell)
│   │   ├── auth.py               /auth/login, /auth/callback, /auth/logout
│   │   └── api.py                /api/* JSON endpoints
│   ├── templates/index.html      application shell
│   └── static/
│       ├── css/dashboard.css     theme, layout, shared primitives
│       ├── css/components.css    components (cards, forms, modules, voice, switches)
│       ├── css/pages.css         planned pages, logs, settings, toasts, modal, responsive
│       ├── js/api.js             fetch wrapper, CSRF header, 401 handling
│       ├── js/utils.js           icons, escaping, formatting, toasts, confirm dialog, copy
│       ├── js/views.js           pure HTML template functions for every page
│       ├── js/app.js             state, routing, API calls, forms, polling, events
│       └── images/logo.svg
├── scripts/
│   ├── backup_db.py              manual consistent backup (Python)
│   ├── backup_now.bat            wrapper for Windows
│   └── check_config.py           secret-free configuration checklist
├── tests/                        pytest suite (see section 13)
├── database/                     bot.db lives here at runtime
├── storage/backups/              automatic and manual backup files
└── logs/                         app.log, error.log, dashboard.log
```

### Dashboard API summary

All `/api/*` endpoints except `/api/session` require a signed-in session (401 otherwise). Guild endpoints require Manage Server or Administrator on that server **and** the bot must be a member (403 / 404 otherwise).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/session` | Public bootstrap: `{authenticated, oauth_configured, app_name, app_version, invite_url}` |
| GET | `/api/me` | Signed-in user, CSRF token, app info, manageable guilds (only servers where the user can manage **and** the bot is present) |
| GET | `/api/status` | Bot status snapshot and server time |
| GET | `/api/guilds/{guild_id}/overview` | Overview page payload: guild, bot, stats, modules, voice, recent activity, warnings |
| GET | `/api/guilds/{guild_id}/modules` | All modules with per-guild enabled state |
| PATCH | `/api/guilds/{guild_id}/modules/{module_key}` | Body `{"enabled": bool}` — toggle an available module (409 for planned, 404 unknown) |
| GET | `/api/guilds/{guild_id}/voice` | Voice Connect configuration, channel list with permissions, merged runtime |
| PUT | `/api/guilds/{guild_id}/voice` | Save configuration (all six fields required and strictly validated) |
| GET | `/api/guilds/{guild_id}/voice/runtime` | Fresh runtime snapshot and module flag |
| GET | `/api/guilds/{guild_id}/logs` | Audit log page: `category`, `limit` (1–100), `before_id` |
| GET | `/api/guilds/{guild_id}/settings` | Diagnostics, registered commands, bot permissions, backup info |

`POST /auth/logout` requires the CSRF header like every other state-changing request. State-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) must send `X-CSRF-Token` and pass Origin / `Sec-Fetch-Site` checks.

---

## 3. Requirements

- Windows 10, Windows 11 or Windows Server 2019+ (CMD commands below).
- Python **3.12 or newer** installed from [python.org](https://www.python.org/downloads/) with the `py` launcher. The project was built and tested with Python 3.14.11.
- No Node.js, no external database server, no Redis. SQLite is built into Python.
- A Discord application (bot token + OAuth2 credentials) for live use.

All dependency versions are pinned by range in `requirements.txt`; the versions actually tested in this workspace are: `discord.py 2.7.1`, `PyNaCl 1.5.0`, `FastAPI 0.169.0`, `uvicorn 0.58.0`, `aiosqlite 0.22.1`, `python-dotenv 1.2.5`, `httpx 0.29.0`, `pytest 9.2.0`.

---

## 4. Quick start (Windows CMD)

Open **Command Prompt** and run:

```bat
cd /d C:\Users\Administrator\Desktop\bot
setup.bat
```

`setup.bat` creates `.venv`, upgrades pip, installs `requirements.txt`, and copies `.env.example` to `.env` if `.env` does not exist yet.

Then edit `.env`:

```bat
notepad .env
```

Fill in at least:

```ini
DISCORD_TOKEN=your-bot-token
DISCORD_CLIENT_ID=your-application-id
DISCORD_CLIENT_SECRET=your-client-secret
DASHBOARD_SECRET_KEY=<paste a random 48+ character value>
```

Generate `DASHBOARD_SECRET_KEY` with:

```bat
py -c "import secrets; print(secrets.token_urlsafe(48))"
```

Start the app:

```bat
run.bat
```

Open <http://127.0.0.1:8000> in your browser and sign in with Discord. Sign-in only works after the OAuth2 redirect URI is registered in the Discord Developer Portal (section 5).

> A `.env` file already exists in this workspace with a generated `DASHBOARD_SECRET_KEY` and blank Discord credentials. It is git-ignored and must never be shared or committed.

### Manual commands (if you prefer not to use the `.bat` files)

```bat
cd /d C:\Users\Administrator\Desktop\bot
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

Check your configuration at any time without printing secrets:

```bat
.venv\Scripts\python.exe scripts\check_config.py
```

### Offline / dashboard-only mode

If `DISCORD_TOKEN` is blank, the app still starts: the dashboard, database, backups and logs work, the login screen explains what is missing, and the header shows the bot as offline. Without a running bot there are no guilds to manage (the UI shows an empty "no servers" state), so full dashboard use requires a bot token and the bot invited to your server.

---

## 5. Discord Developer Portal setup

1. Go to <https://discord.com/developers/applications> and create an application (or open an existing one).
2. **General Information** — copy the **Application ID** into `DISCORD_CLIENT_ID`.
3. **Bot**
   - Reset Token and copy it into `DISCORD_TOKEN`. Treat it like a password; it is only read from `.env` and is redacted from logs.
   - **Privileged Gateway Intents: none required.** The bot requests only `guilds` and `voice_states`, which are not privileged. Do **not** enable Message Content Intent — Phase 1 does not need it.
4. **OAuth2**
   - Copy the **Client Secret** into `DISCORD_CLIENT_SECRET`.
   - Under **Redirects**, add exactly:

     ```
     http://127.0.0.1:8000/auth/callback
     ```

     For a public VPS with a domain use `https://your-domain.example/auth/callback` instead. It must match `DISCORD_REDIRECT_URI` (or `DASHBOARD_BASE_URL` + `/auth/callback` when the redirect URI is blank).
   - Scopes used by the dashboard: `identify` and `guilds`. No `email`, no `bot` scope for login.
5. **Invite the bot** — use the URL generated on the dashboard's "no servers" screen (`/api/session` → `invite_url`), or build it:

   ```
   https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=3230720&integration_type=0&scope=bot%20applications.commands
   ```

   `3230720` is the Phase 1 permission set: View Channels, Send Messages, Embed Links, Read Message History, Connect, Speak. The bot also needs **Manage Server**-level access for *members* using slash commands; the bot role itself does not need Administrator or Manage Server.
6. **Slash commands**
   - By default commands are synced globally on startup. Global commands can take up to about an hour to appear in Discord.
   - For instant testing, set `DISCORD_GUILD_ID=your-test-server-id` (Developer Mode → right-click server → Copy Server ID). Commands are then registered only in that server.
   - Set `BOT_AUTO_SYNC_COMMANDS=false` to skip startup sync entirely.
   - The result of the last sync is shown on **Bot Settings** and, if it failed, as a warning on **Overview**.
7. **Voice permissions** — in each voice channel the bot uses, its role needs **View Channel**, **Connect** and **Speak**. The dashboard shows a per-channel permission preview and flags a configured default channel that is missing or inaccessible.

---

## 6. Configuration reference (`.env`)

Environment variables already set in the process override values in `.env`. Invalid values stop startup with a clear message (exit code `2`).

| Variable | Default | Notes |
|---|---|---|
| `DISCORD_TOKEN` | *(blank)* | Bot token. Blank = dashboard-only/offline mode. |
| `DISCORD_CLIENT_ID` | *(blank)* | Numeric Application ID. Used for OAuth and the invite URL. Non-numeric values are rejected. |
| `DISCORD_CLIENT_SECRET` | *(blank)* | OAuth2 client secret. Server-side only. |
| `DISCORD_GUILD_ID` | *(blank)* | Optional positive server ID for instant per-guild slash command sync. Blank = global sync. |
| `BOT_AUTO_SYNC_COMMANDS` | `true` | `true/false/1/0/yes/no/on/off`. |
| `DASHBOARD_BASE_URL` | `http://127.0.0.1:<PORT>` | Public URL of the dashboard, `http://` or `https://`, no trailing slash needed. Used for the Origin check, default redirect URI and Secure-cookie default. |
| `DISCORD_REDIRECT_URI` | `<DASHBOARD_BASE_URL>/auth/callback` | Must exactly match the Redirect in the Developer Portal. |
| `DASHBOARD_HOST` | `127.0.0.1` | Interface uvicorn binds to. Use `0.0.0.0` only behind a firewall/reverse proxy. |
| `DASHBOARD_PORT` | `8000` | 1–65535. |
| `DASHBOARD_SECRET_KEY` | *(blank)* | Signs OAuth state cookies. Must be **at least 32 characters** for sign-in to be enabled. Generate with `secrets.token_urlsafe(48)`. Changing it invalidates in-flight logins. |
| `DASHBOARD_COOKIE_SECURE` | auto | Defaults to `true` when `DASHBOARD_BASE_URL` starts with `https://`, otherwise `false`. Override explicitly if your TLS proxy setup requires it. |
| `DASHBOARD_SESSION_COOKIE` | `dm_session` | Session cookie name. |
| `DASHBOARD_SESSION_HOURS` | `12` | Session lifetime in hours, 1–168. |
| `DATABASE_PATH` | `database/bot.db` | Relative paths resolve against the project directory. |
| `LOG_DIR` | `logs` | Rotating log files directory. |
| `BACKUP_DIR` | `storage/backups` | Backup files directory. |
| `BACKUP_INTERVAL_HOURS` | `24` | 0–168. One backup is taken at startup, then every N hours. `0` disables automatic backups entirely. |
| `BACKUP_KEEP` | `14` | 1–60. Older backups beyond this count are pruned automatically. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |

OAuth sign-in is enabled only when **all** of these are present: numeric `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, an `http(s)` redirect URI and a `DASHBOARD_SECRET_KEY` of 32+ characters. Otherwise the login page shows "Sign-in unavailable" with a setup notice.

---

## 7. Using the dashboard

| Page | Status | What it does |
|---|---|---|
| **Overview** | Functional | Bot online status and latency, server summary, voice status, module summary, warnings (missing default voice channel, missing voice permissions, failed command sync, reconnect needing attention), recent activity, quick links. |
| **Server Management** | Functional | Server identity and stats, copy server ID, per-server module panel. Voice Connect can be enabled/disabled here; disabling asks for confirmation and disconnects the bot from voice for that server while keeping saved settings. Phase 2 modules are listed as placeholders. |
| **Voice Management** | Functional | Live runtime panel (connection state, latency, desired state, mute/deafen flags, reconnect status, auto-refresh), slash command reference, default channel selector with per-channel bot permission preview, automatic recovery settings, default mute/deafen, dirty-state tracking, Reset/Save with client and server validation, channel list. |
| **Verification, Ticket System, Moderation, Welcome System, Auto Roles, Auto Moderation** | Phase 2 placeholders | Describe the planned feature set; no controls that pretend to work. |
| **Server Logs** | Functional | Activity/audit log stored in SQLite with category filter (Voice, Modules, Dashboard, System, Server), refresh, and "Load older activity" pagination. Discord event-log channels are a Phase 2 Logs module feature. |
| **Bot Settings** | Functional | Bot account card, registered slash commands, last command sync, bot permissions in the server (Phase 1 readiness), copyable diagnostics (secret-free), browser-only preferences (auto-refresh toggle and 15/30/60 s interval stored in `localStorage`), database/backup info, security overview. |

The sidebar highlights the active page and the top bar shows the bot status pill. On narrow screens the navigation collapses behind a menu button. Session expiry (401) returns you to the login view with an explanation. URLs use hash routing (`#/voice`, `#/logs`, …) so refreshes keep you on the same page.

Voice settings apply to **future** joins, reconnects and restores; saving never moves an active connection. The reconnect delay (1–60 s) and max attempts (1–10) fields are validated in the browser and again on the server.

### Module toggle behaviour

- `PATCH /api/guilds/{id}/modules/voiceconnect` with `{"enabled": false}` persists the toggle, calls the cog's `on_module_toggled` hook (cancels pending reconnects, clears persisted voice intent and disconnects the bot), and writes a `module_disabled` audit entry. The UI asks "Disable Voice Connect?" first.
- Re-enabling restores command handling; saved settings are kept either way.
- Each toggle is scoped to one server only.

---

## 8. Discord slash commands (Voice Connect)

All commands are slash commands, guild-only, ephemeral (only the caller sees the response) and restricted by default to members with **Manage Server**. Discord server admins can adjust command permissions in Server Settings → Integrations.

| Command | Description |
|---|---|
| `/join [channel]` | Connect or move Voice Connect to a voice channel. Uses the chosen channel, else the server's default channel, else the voice channel you are currently in. |
| `/leave` | Disconnect and stop reconnecting. |
| `/reconnect` | Reconnect to the current or default channel. |
| `/mute` | Mute Voice Connect's microphone (self-mute). |
| `/unmute` | Unmute Voice Connect's microphone. |
| `/deafen` | Deafen Voice Connect's audio output. |
| `/undeafen` | Undeafen Voice Connect's audio output. |
| `/voice-status` | Show connection, channel, mute/deafen and reconnect state. |

How Voice Connect behaves:

- **Channel resolution for `/join` without a channel argument:** 1) configured default channel, 2) the voice channel the invoking member is standing in, 3) otherwise a clear error explaining what to do. If the default channel was deleted, the bot reports the problem rather than silently guessing.
- **Module disabled:** commands refuse to run for that server until Voice Connect is enabled again.
- **Persisted intent:** the bot records which channel it should be in and the desired mute/deafen flags. On restart it restores connections for servers where the module is enabled, auto-reconnect is on, the server is still available and the channel or a default channel exists.
- **Automatic recovery:** after an unexpected disconnect or channel deletion the bot retries up to `reconnect_max_attempts` times, waiting `reconnect_delay_seconds` between attempts. A lightweight supervisor also checks every 20 seconds whether a server with a desired connection is missing its voice client and schedules recovery if needed. When retries are exhausted the failure is recorded in the audit log and shown in the dashboard runtime panel.
- **Mute/deafen:** discord.py 2.x does not expose `VoiceClient.mute()`/`deafen()`; Voice Connect sends `guild.change_voice_state(channel=..., self_mute=..., self_deafen=...)` and persists the desired state so it survives reconnects and restarts.
- Each command and automatic action is logged to the activity log (`voice` category) with the actor and outcome.

---

## 9. Security model

- **Secrets only in `.env`.** The bot token, client secret and dashboard secret key are read server-side. `Settings.secrets` feeds a redacting log formatter; any occurrence of a secret of 8+ characters in a log record is replaced with `[REDACTED]` in console output and in every log file.
- **OAuth2 login** with scopes `identify guilds`. The authorize redirect includes a random `state`; a signed, HttpOnly, `SameSite=Lax`, 10-minute state cookie binds it to the browser. `state` is verified with constant-time comparison and checked for expiry. Failures redirect to friendly `?auth_error=<code>` messages (the query is cleaned from the address bar by the frontend).
- **Server-side sessions.** The browser holds an opaque 48-byte URL-safe token in an HttpOnly, `SameSite=Lax` cookie (`Secure` when `cookie_secure` is on, plus HSTS). SQLite stores only the SHA-256 hash of the token, plus the OAuth access token (needed for Discord API calls), the user profile snapshot and a per-session CSRF token. Sessions expire after `DASHBOARD_SESSION_HOURS`; expired rows are cleaned at startup and when new sessions are created. Logout deletes the row, clears the cookie and invalidates the authorization cache.
- **CSRF protection.** Every state-changing request requires the `X-CSRF-Token` header matching the session's token (constant-time compare). `Origin` must match `DASHBOARD_BASE_URL` (default ports normalised) and `Sec-Fetch-Site: cross-site` is rejected. Read-only `GET` endpoints do not need a token. Cookies are `SameSite=Lax` as a second layer.
- **Guild authorization.** `/api/me` and every guild endpoint fetch the user's guild list live from Discord (`/users/@me/guilds`, 30-second in-memory cache per session). A guild is manageable only if the user has **Manage Server** (bit `0x20`) or **Administrator** (bit `0x8`) there. The API additionally requires the bot to be a member of the guild (404 otherwise, 403 without permission). If Discord answers 401 for the session's token, the server-side session is deleted and the API returns 401 with the cookie cleared.
- **Input validation.** All API payloads and query parameters use strict Pydantic schemas: unknown fields are rejected, booleans must be real JSON booleans, IDs must be numeric snowflakes in range, reconnect delay is 1–60 and max attempts is 1–10. Voice channel IDs are resolved against the actual guild and checked for `isinstance(..., discord.VoiceChannel)` and bot Connect/Speak/View permissions. Paths and IDs are validated before hitting SQL; all SQL uses bound parameters.
- **Output safety.** Frontend rendering escapes all dynamic text (`escapeHtml`) before inserting HTML; no inline scripts or inline event handlers exist; CSP is `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://cdn.discordapp.com; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`.
- **Security headers.** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy` (camera/microphone/geolocation/payment disabled), `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: no-store` on HTML/API/auth routes, HSTS when `cookie_secure` is enabled. FastAPI docs/OpenAPI routes are disabled.
- **No secrets in API responses.** Responses never contain the client secret, bot token, dashboard secret key, OAuth access token or another session's CSRF token. Diagnostics text built for copying contains only versions, status, permission flags and non-sensitive settings.
- **Error handling.** Unexpected exceptions return a generic JSON 500 with a logged traceback; validation failures return structured 422 errors; OAuth/network failures return friendly messages (and 502 where applicable). API logs record method, path, status and duration — never query strings, headers or bodies (OAuth callback codes are therefore never logged).

### Deploying behind HTTPS (recommended for a public VPS)

1. Put a reverse proxy with a TLS certificate in front of the app, for example IIS with URL Rewrite + ARR, or nginx/Caddy. Forward `https://your-domain.example` to `http://127.0.0.1:8000`.
2. In `.env` set:

   ```ini
   DASHBOARD_BASE_URL=https://your-domain.example
   DISCORD_REDIRECT_URI=https://your-domain.example/auth/callback
   DASHBOARD_HOST=127.0.0.1
   DASHBOARD_PORT=8000
   ```

   `DASHBOARD_COOKIE_SECURE` defaults to `true` for `https://` base URLs and HSTS is then sent automatically.
3. Register the same redirect URI in the Discord Developer Portal.
4. Make sure the proxy forwards the original `Host` and `Origin` headers unchanged. The Origin check compares against `DASHBOARD_BASE_URL`; do not expose port 8000 directly to the internet.
5. Uvicorn runs with `proxy_headers=False`, `server_header=False`, `access_log=False` and its own logging is routed through the central rotating logger.

---

## 10. Running on a Windows VPS

### Foreground and simple auto-restart

```bat
cd /d C:\Users\Administrator\Desktop\bot
run.bat
```

For an automatic restart loop (restarts 10 seconds after any exit; press `Ctrl+C` then `Y` to stop the loop):

```bat
run_forever.bat
```

### Run as a Windows service with NSSM (recommended for production)

1. Download NSSM from <https://nssm.cc/download> and put `nssm.exe` somewhere on `PATH`.
2. Install the service (run CMD as Administrator):

   ```bat
   nssm install DiscordManagement "C:\Users\Administrator\Desktop\bot\.venv\Scripts\python.exe" "C:\Users\Administrator\Desktop\bot\main.py"
   nssm set DiscordManagement AppDirectory "C:\Users\Administrator\Desktop\bot"
   nssm set DiscordManagement AppStdout "C:\Users\Administrator\Desktop\bot\logs\service-out.log"
   nssm set DiscordManagement AppStderr "C:\Users\Administrator\Desktop\bot\logs\service-err.log"
   nssm set DiscordManagement AppRotateFiles 1
   nssm set DiscordManagement AppRotateBytes 5242880
   nssm set DiscordManagement Start SERVICE_AUTO_START
   nssm start DiscordManagement
   ```

   `AppDirectory` must be the project folder so `.env`, `database\`, `logs\` and `storage\` resolve correctly. Use the account that owns the project folder (or grant it modify rights on `database\`, `logs\` and `storage\`). Manage logs with `nssm restart DiscordManagement`, `nssm stop DiscordManagement`, or `services.msc`.

### Alternative: Task Scheduler

Create a basic task triggered **At startup** (or "When the computer starts") with action **Start a program**:

- Program/script: `C:\Users\Administrator\Desktop\bot\.venv\Scripts\python.exe`
- Add arguments: `main.py`
- Start in: `C:\Users\Administrator\Desktop\bot`

Tick "Run whether user is logged on or not" and "Restart the task if it fails". The `run_forever.bat` loop is the simplest option when you just want a console window kept alive.

### Operational notes

- Windows Firewall: only open the dashboard port if you are **not** using a local reverse proxy; with HTTPS, keep `DASHBOARD_HOST=127.0.0.1` and expose only 443 through the proxy.
- The SQLite database uses WAL mode; stop the app (or use the provided backup tooling) before copying `database\bot.db` by hand. Backups created by the app/script are consistent while running.
- Log files rotate at 5 MB with 10 backups per file.
- To update dependencies later: `run.bat` after `.venv\Scripts\python.exe -m pip install -r requirements.txt`.

---

## 11. Logs

| File | Contents |
|---|---|
| `logs\app.log` | Everything at `LOG_LEVEL` and above (console output mirrors this). |
| `logs\error.log` | `ERROR` and `CRITICAL` records only. |
| `logs\dashboard.log` | Dashboard/auth/API requests at `INFO` and above (also copied to `app.log`). |

Secrets are redacted in both console and file output. API request logs include only method, path, status code and duration.

---

## 12. Backups and restore

### Automatic backups

- On startup (unless `BACKUP_INTERVAL_HOURS=0`) and then every `BACKUP_INTERVAL_HOURS` hours, the app creates a consistent SQLite backup using SQLite's online backup API.
- Files are written to `storage\backups\` as `bot-YYYYMMDD-HHMMSS-ffffff.db` (UTC timestamp) via a temporary file and atomic rename.
- Only the newest `BACKUP_KEEP` files are kept. The latest backup name and time are shown on **Bot Settings** and stored in `app_settings`.
- A backup failure is logged and never stops the bot or dashboard; the loop retries at the next interval.

### Manual backup

```bat
scripts\backup_now.bat
```

or

```bat
.venv\Scripts\python.exe scripts\backup_db.py
```

The database must exist (start the app once). The script respects `BACKUP_DIR` and `BACKUP_KEEP`.

### Restore

1. Stop the app (close the console window, stop the NSSM service, or `Ctrl+C`).
2. In CMD:

   ```bat
   cd /d C:\Users\Administrator\Desktop\bot
   copy /Y database\bot.db storage\backups\bot-before-restore.db
   del /Q database\bot.db-wal database\bot.db-shm
   copy /Y storage\backups\bot-YYYYMMDD-HHMMSS-ffffff.db database\bot.db
   ```

3. Start the app again (`run.bat`). Pending migrations, if any, are applied automatically.

Backups contain session rows and guild settings: keep them as private as the `.env` file.

---

## 13. Database and migrations

- Location: `DATABASE_PATH` (default `database\bot.db`), WAL mode, `PRAGMA foreign_keys = ON`, `busy_timeout = 10000`.
- Tables created by migration 1 (`initial_core_and_voice_connect`):
  `schema_migrations`, `guilds`, `guild_modules`, `voice_config`, `voice_state`, `app_settings`, `dashboard_sessions`, `activity_logs`.
- Each operation opens a short-lived connection; `Database.transaction()` provides an explicit `BEGIN IMMEDIATE` transaction when several statements must be atomic.
- `activity_logs.guild_id` is intentionally not a foreign key, so audit history survives if a guild row is removed. `guild_modules`, `voice_config` and `voice_state` cascade with `guilds`. Bot removal only flags `guilds.bot_present = 0`; settings are preserved for a future re-invite.
- To add a Phase 2 module: append a `Migration(version=2, ...)` with **new** tables or `ALTER TABLE ... ADD COLUMN` statements, register the module in `modules/registry.py` with its extension path, and add the cog with the optional hooks. Migration 1 is never edited after release, and existing data is untouched.

Guild rows are written by the running bot (`on_ready`, `on_guild_join`, `on_guild_update`). In dashboard-only mode no guilds exist in the bot cache, so the dashboard has nothing to manage.

---

## 14. Tests

Run the suite from the project root:

```bat
run_tests.bat
```

or directly:

```bat
.venv\Scripts\python.exe -m pytest -q
```

Last run in this workspace: **79 passed** (Python 3.14.11, Windows), including one harmless Starlette deprecation warning about `httpx` in `TestClient`.

| File | Coverage |
|---|---|
| `tests/test_config.py` | Defaults, `.env` parsing, process env precedence, HTTPS → Secure cookies, redirect derivation, OAuth-configured rules, invite URL, secret list, invalid-value errors. |
| `tests/test_database.py` | Idempotent migrations and schema shape, guild upsert/ensure/presence, module toggles, voice config roundtrip + CHECK constraints, voice state, sessions (create/prune/expire/delete), activity logging/filtering/pagination/isolation, app settings, consistent backups + pruning. |
| `tests/test_core_units.py` | Logging files and redaction (in a subprocess), permission helpers, registry contents, module loader load/unload/reload/error isolation/hooks, OAuth state signing/expiry, authorization URL, session hashing, origin normalisation. |
| `tests/test_voiceconnect.py` | Slash command names/guild-only/Manage Server defaults, embed helpers, channel resolution, module toggle hook (disconnect + clear state), config-change hook, runtime snapshot (connected/disconnected/unknown guild), restore rules, reconnect success/failure loops, permission checks in connect, unload task cleanup. |
| `tests/test_dashboard_api.py` | Real FastAPI app + real SQLite + fake Discord bot/guilds/channels and a real `OAuthService` with mocked Discord HTTP calls: security headers, login redirect/state/callback/session cookie, `/api/me` filtering, session expiry, CSRF/Origin/Sec-Fetch-Site enforcement, 403/404 guild authorization, module toggles (available/planned/unknown/invalid payloads), voice GET/PUT validation and audit, runtime endpoint, logs pagination/filter, overview warnings/stats, settings diagnostics, logout, secret hygiene, static assets. |

The tests use temporary databases under pytest's `tmp_path` (never the real `database\bot.db`) and isolate themselves from the real `.env`. Async code is exercised through `asyncio.run` from synchronous tests; no extra pytest plugins are required.

### What has and has not been verified

**Verified in this workspace**

- The full pytest suite (79 tests) passes.
- `compileall` and module imports succeed.
- Offline smoke run (`DISCORD_TOKEN` blank, OAuth not configured) with the real server on `http://127.0.0.1:8000`: `/` and static assets served, `/api/session` returns 200, startup logs written, a startup backup file created.
- The frontend JavaScript was exercised in a real Chromium browser against a temporary local harness that runs the real FastAPI app with fake Discord guild data and a fake OAuth exchange (same login → state cookie → callback → session → `/api/me` flow). Verified there: all 11 pages render with no console errors or CSP violations; voice save (PUT + toast + dirty tracking), client-side validation, Reset, discard-on-refresh confirm, module disable confirm → PATCH → banner → re-enable, logs category filter and "Load older activity" pagination, guild switching, settings preferences persistence, clipboard diagnostics fallback, sign-out confirm → logout → login view, and all six `auth_error` messages. This testing led to one improvement: clipboard copying now falls back to `document.execCommand('copy')` when the async Clipboard API is blocked.

**Not verified here (requires your real credentials/hardware)**

- Live Discord login through discord.com (no real client ID/secret available).
- Live bot gateway connection, slash command registration/visibility in Discord, and real voice audio connections/reconnects (no bot token or Discord voice server here; Voice Connect logic is covered with mocks only).
- Visual pixel review/screenshots at mobile and desktop widths (the browser pane could not capture screenshots in this environment); responsive CSS was reviewed by code only.
- Real HTTPS reverse-proxy setup and NSSM service installation (documented, not executed here).

---

## 15. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Login button says "Sign-in unavailable" and the page shows "Discord sign-in is not configured yet" | `DISCORD_CLIENT_ID` (digits only), `DISCORD_CLIENT_SECRET` or a 32+ character `DASHBOARD_SECRET_KEY` is missing in `.env`. Run `scripts\check_config.py` (it never prints secrets), then restart. |
| `invalid_state` or "That sign-in request expired" | You waited more than 10 minutes on the Discord consent screen, restarted/changed `DASHBOARD_SECRET_KEY`, or cookies are blocked. Start the sign-in again from the login page. |
| `oauth_failed` on callback | Redirect URI mismatch between `.env` (`DISCORD_REDIRECT_URI`) and the Developer Portal, wrong client secret, or Discord unreachable. Check `logs\dashboard.log` and `logs\error.log`. |
| Discord sign-in loops or returns `access_denied` | You cancelled the consent screen, or the app's redirect URI does not match byte-for-byte (scheme, host, port, `/auth/callback`). |
| Signed in, but the dashboard says you have no servers | The bot is not a member of your server yet (use the invite link), the bot is offline (dashboard-only mode), or you lack **Manage Server**/**Administrator** on that server. |
| `Invalid or missing CSRF token` | The page was open across a restart/logout, or the session cookie was cleared. Refresh the page and try again. In production ensure `DASHBOARD_BASE_URL` exactly matches the address in your browser (scheme, host, port) so the Origin check passes. |
| Port 8000 already in use | Stop the other process (`netstat -ano | findstr :8000`, then `taskkill /PID <pid> /F`) or change `DASHBOARD_PORT` and update `DASHBOARD_BASE_URL`, `DISCORD_REDIRECT_URI` and the Developer Portal redirect. |
| Bot shows offline in the dashboard | `DISCORD_TOKEN` is blank or rejected. `logs\app.log` / `logs\error.log` state the reason (`LoginFailure` = bad token; `PrivilegedIntentsRequired` = an unneeded privileged intent was enabled in code). The dashboard stays available either way. |
| Slash commands do not appear in Discord | Global sync can take up to an hour. Set `DISCORD_GUILD_ID` for instant test-server sync and restart. Ensure the app was invited with the `applications.commands` scope (use the invite URL from the dashboard). Check command sync status on **Bot Settings** and warnings on **Overview**. |
| `/join` or voice setup reports missing permissions | The bot's role needs View Channel, Connect and Speak in the voice channel (and category). Check the channel list preview on **Voice Management**. |
| Voice keeps failing to reconnect | Open **Voice Management**: the runtime panel shows the attempt count and last reconnect error. Confirm the default channel still exists and the bot can connect; increase max attempts/delay if the network is unstable. |
| "Default voice channel is missing" warning on Overview | The saved default channel was deleted or is not visible to the bot. Choose a new default channel on **Voice Management** or clear it. |
| `DASHBOARD_PORT must be ...` / config errors at startup | `config.py` validates `.env` strictly. The message names the variable; fix it and run `scripts\check_config.py` again. |
| Automatic backup missing | `BACKUP_INTERVAL_HOURS=0` disables automatic backups. Otherwise check `logs\error.log` and folder permissions on `storage\backups\`. |

---

## 16. Roadmap (Phase 2+)

Planned modules, already listed in `modules/registry.py` so the loader and dashboard treat them consistently when implemented:

- **Verification** — verification panels, gate new members behind role assignment.
- **Ticket System** — private support channels/threads, staff controls, transcripts.
- **Moderation** — slash-command moderation with case history and audit trail.
- **Welcome System** — configurable welcome embeds and direct messages.
- **Auto Roles** — join roles and role-based grants with hierarchy checks.
- **Auto Moderation** — keyword/spam rules, escalation actions, exemptions.
- **Server Logs** — curated Discord event logs delivered to dedicated channels (event log channels, filters).

Each will be added as an independent cog with its own additive migration and registry entry, using the same hooks (`on_module_toggled`, `on_config_changed`, `dashboard_runtime`) and per-guild settings pattern as Voice Connect.
