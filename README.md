# Discord Management — Bot & Web Dashboard (Wispbyte Free Edition)

A modular Discord bot and web management dashboard running in a **single Python process**, optimized for **Wispbyte Free Hosting** (Linux container, 512 MB RAM, limited CPU, 1 GB storage, single allocated port).

**This repository is Phase 1.** It contains the core platform, a complete Voice Connect module, a secure FastAPI dashboard, an async SQLite layer, and automated tests. All other feature modules are visible in the dashboard as **Phase 2 / Soon** placeholders.

| Stack | |
|---|---|
| Language | Python 3.11+ |
| Bot | `discord.py[voice]` (slash commands only; includes `PyNaCl` & `davey`) |
| Backend | FastAPI + plain `uvicorn` (`loop="asyncio"`) |
| Database | SQLite via `aiosqlite` (WAL mode, additive migrations) |
| Frontend | HTML5, CSS3, vanilla JavaScript (no Node.js, no build step) |
| Hosting target | Wispbyte Free (Linux container, single process, single port) |

---

## 1. What is included in Phase 1

- **Core bot service** — minimal intents (`guilds` + `voice_states`, no privileged intents, no Message Content). Uses `max_messages=None` and `chunk_guilds_at_startup=False` to stay lean inside 512 MB RAM. Syncs slash commands globally or copies them to a dev guild when `DISCORD_GUILD_ID` is set.
- **Central module loader** — `modules/registry.py` is the single source of truth. Modules are isolated cogs with optional hooks (`on_module_toggled`, `on_config_changed`, `dashboard_runtime`).
- **Voice Connect module** — slash commands `/join`, `/leave`, `/reconnect`, `/mute`, `/unmute`, `/deafen`, `/undeafen`, `/voice-status`; persisted per-server config and runtime intent; bounded auto-reconnect; lightweight single-query health check every 60 seconds.
- **Web dashboard** — 11 pages (Overview, Server Management, Voice Management, Server Logs, Bot Settings are functional; Verification, Ticket System, Moderation, Welcome System, Auto Roles, Auto Moderation are Phase 2 placeholders). Default auto-refresh interval is 30 seconds and pauses when the tab is hidden.
- **Health endpoint** — lightweight `GET /health` returning `{"status": "ok"}` with zero database queries and `Cache-Control: no-store`.
- **Security** — Discord OAuth2 (`identify` + `guilds`), SHA-256-hashed server-side sessions, HttpOnly/SameSite cookies, per-session CSRF tokens, Origin and `Sec-Fetch-Site` checks, live Manage Server/Administrator authorization, strict CSP and security headers, secret redaction in logs.
- **Low-footprint storage & logging** — SQLite online backups (default keep `3`), rotating logs capped at `1 MB × 2 backups` per file (~9 MB max total across `app.log`, `error.log`, `dashboard.log`). Chatty `httpx`/`httpcore` INFO logs are suppressed.

---

## 2. Architecture

Everything runs in **one Python process and one asyncio event loop** sharing Wispbyte's **single allocated port**:

```
main.py (orchestrator only)
├── core.database.Database            shared async SQLite repository + additive migrations
├── core.logger.configure_logging     console + capped rotating app.log / error.log / dashboard.log
├── core.maintenance.backup_loop      startup + periodic SQLite online backups
├── FastAPI dashboard (uvicorn)       0.0.0.0:<SERVER_PORT | PORT | DASHBOARD_PORT | 8000>
│   └── routes/{pages,auth,api}.py    GET /, GET /health, /auth/*, /api/*
└── core.bot.ManagementBot            discord.py client (starts only when DISCORD_TOKEN is set)
    └── core.module_loader.ModuleLoader
        └── modules/voiceconnect/voiceconnect.py (VoiceConnect cog)
```

### Directory layout

```
/home/container/
├── main.py                       entry point / process orchestration
├── config.py                     env + .env loading, Wispbyte port resolution
├── requirements.txt              minimal runtime dependencies (no uvloop/watchfiles bloat)
├── requirements-dev.txt          + pytest (for local testing only)
├── .env.example                  configuration template
├── .gitignore
├── core/
│   ├── bot.py                    ManagementBot (memory-tuned, copy_global_to guild sync)
│   ├── database.py               schema, migrations, repositories, backups
│   ├── logger.py                 rotating logs (1 MB × 2) + secret redaction
│   ├── module_loader.py          central loader + optional cog hooks
│   ├── maintenance.py            automatic backup loop
│   └── permissions.py            permission bit helpers and invite permissions
├── modules/
│   ├── registry.py               single source of truth for modules
│   └── voiceconnect/
│       ├── __init__.py
│       └── voiceconnect.py       VoiceConnect cog (commands, recovery, hooks)
├── dashboard/
│   ├── app.py                    FastAPI factory, security headers, error handlers
│   ├── auth.py                   OAuthService, sessions, CSRF, AuthorizationService
│   ├── presenters.py             API payload builders
│   ├── schemas.py                strict Pydantic validation
│   ├── routes/
│   │   ├── pages.py              GET / and GET /health
│   │   ├── auth.py               /auth/login, /auth/callback, /auth/logout
│   │   └── api.py                /api/* JSON endpoints
│   ├── templates/index.html
│   └── static/{css,js,images}/
├── scripts/
│   ├── backup_db.py              manual consistent SQLite backup
│   └── check_config.py           secret-free configuration checklist
├── tests/                        pytest suite
├── database/                     persistent bot.db lives here
├── storage/backups/              automatic and manual backup files
└── logs/                         app.log, error.log, dashboard.log
```

---

## 3. Wispbyte Free Installation & Startup

1. **Create a Python server** on Wispbyte Free.
2. **Upload project files** to the container root (`/home/container/`), keeping `main.py` and `requirements.txt` in the root directory.
   - **Do NOT delete** your existing `database/bot.db` if migrating existing data — upload it to `/home/container/database/bot.db`.
   - Do **not** upload `.venv/`, `__pycache__/`, `.pytest_cache/`, or `.env` (set secrets in the Wispbyte Environment Variables panel instead, or upload a private `.env`).
3. **Check the allocated port** shown in the Wispbyte panel (Network / Console details).
4. **Configure Environment Variables** in Wispbyte's **Startup** tab (or in `.env`):

   | Variable | Required | Value |
   |---|---|---|
   | `DISCORD_TOKEN` | Yes (for bot) | Bot token from Discord Developer Portal. |
   | `DISCORD_CLIENT_ID` | Yes (for login) | Numeric Application ID. |
   | `DISCORD_CLIENT_SECRET` | Yes (for login) | OAuth2 Client Secret. |
   | `DASHBOARD_SECRET_KEY` | Yes (for login) | Random 32+ char string: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
   | `DASHBOARD_HOST` | Yes | `0.0.0.0` (default) |
   | `DASHBOARD_PORT` | No | Leave **blank** so the app automatically reads Wispbyte's `SERVER_PORT` (then `PORT`). |
   | `DASHBOARD_BASE_URL` | Yes (for login/CSRF) | Your exact public URL, e.g. `http://NODE_IP:ALLOCATED_PORT` (or `https://your-subdomain` if TLS is enabled). |
   | `DISCORD_REDIRECT_URI` | Optional | Defaults to `<DASHBOARD_BASE_URL>/auth/callback`. Must match Discord Developer Portal → OAuth2 → Redirects byte-for-byte. |
   | `DISCORD_GUILD_ID` | Optional | Test server ID for instant guild slash-command sync (leave blank for global sync). |
   | `DASHBOARD_COOKIE_SECURE` | Optional | Auto-defaults to `true` for `https://` and `false` for `http://`. |
   | `BACKUP_INTERVAL_HOURS` | Optional | `24` (default; `0` disables automatic backups). |
   | `BACKUP_KEEP` | Optional | `3` (default, tuned for 1 GB disk). |
   | `LOG_LEVEL` | Optional | `INFO` (default). |
   | `BOT_AUTO_SYNC_COMMANDS` | Optional | `true` (default). |

5. **Port resolution order** (`config.py`):
   1. Process environment: `DASHBOARD_PORT` → `SERVER_PORT` → `PORT`
   2. `.env` file: `DASHBOARD_PORT` → `SERVER_PORT` → `PORT`
   3. Fallback: `8000`
6. **Dependencies**: Wispbyte's default Python startup script automatically installs `requirements.txt`. If you use a custom command, install with:
   ```bash
   pip install --no-cache-dir -r requirements.txt
   ```
7. **Startup command** (Startup tab):
   ```bash
   python3 main.py
   ```
8. **Verify**:
   - Check console logs for `Dashboard listening on http://0.0.0.0:<port>` and `Connected to Discord as ...`.
   - Open `http://NODE_IP:ALLOCATED_PORT/health` → `{"status":"ok"}`.
   - Open `http://NODE_IP:ALLOCATED_PORT/` and sign in with Discord.

### Discord Developer Portal Setup
1. **General Information** → copy Application ID into `DISCORD_CLIENT_ID`.
2. **Bot** → copy token into `DISCORD_TOKEN`. No privileged intents are required (only `guilds` and `voice_states`).
3. **OAuth2 → Redirects** → add your exact callback URL: `http://NODE_IP:ALLOCATED_PORT/auth/callback` (or `https://...` if behind HTTPS).
4. **Invite bot** using the link shown in the dashboard (`permissions=3230720`, scopes `bot` + `applications.commands`).

---

## 4. Resource Tuning for Wispbyte Free

- **512 MB RAM:** Single process, `uvicorn` without `uvloop`/`httptools`/`watchfiles`/`websockets`/`PyYAML`, `max_messages=None`, `chunk_guilds_at_startup=False`, bounded auth cache (500 entries, 30s TTL).
- **Limited CPU (~15% sustained):**
  - Voice Connect health check runs every **60 s** using a single `list_desired_voice_guilds()` query (returns immediately when no guild wants to be in voice).
  - Dashboard polling defaults to **30 s** and pauses automatically when the browser tab is hidden.
  - Chatty `httpx` / `httpcore` / `discord` / `uvicorn.access` INFO logs are suppressed.
- **1 GB storage:**
  - Rotating log files capped at **1 MB × 2 backups** per log file (~9 MB max total).
  - SQLite backups default to keeping the last **3** files (`BACKUP_KEEP=3`).

---

## 5. Database, Backups & Maintenance

- SQLite database lives at `DATABASE_PATH` (default `database/bot.db`), persistent inside `/home/container/database/`.
- WAL mode, `PRAGMA foreign_keys = ON`, `busy_timeout = 10000`, additive migrations recorded in `schema_migrations`. Existing data is never dropped or reset.
- Run a secret-free config check:
  ```bash
  python3 scripts/check_config.py
  ```
- Create a consistent manual backup while running:
  ```bash
  python3 scripts/backup_db.py
  ```
- Restore a backup (stop the server in the Wispbyte panel first):
  ```bash
  cp database/bot.db storage/backups/bot-before-restore.db
  rm -f database/bot.db-wal database/bot.db-shm
  cp storage/backups/bot-YYYYMMDD-HHMMSS-ffffff.db database/bot.db
  ```

---

## 6. Testing

Run locally (with `requirements-dev.txt` installed):

```bash
python3 -m pytest -q
```

---

## 7. Known Wispbyte Free Limitations

- **Plain HTTP without custom TLS proxy:** Wispbyte Free gives a single raw TCP/HTTP allocated port (`http://NODE_IP:PORT`). HTTPS (and therefore `Secure` cookies + HSTS) is only active if you front your server with an HTTPS domain/reverse proxy. Never ignore OAuth redirect URI mismatches — `DASHBOARD_BASE_URL` and `DISCORD_REDIRECT_URI` must match the exact URL in your browser and the Discord Developer Portal.
- **No root/sudo or system `ffmpeg`:** Voice Connect only joins, moves, mutes, deafens, and reconnects (no audio streaming or transcoding), so `ffmpeg` is not required. Outbound UDP voice behavior depends on Wispbyte's free-tier container networking.
- **14-day panel login rule:** Wispbyte Free requires logging into the client panel at least once every 14 days to keep the server active.
- **Single port:** Both the dashboard and all API/auth routes share the single allocated port. Do not add a second HTTP service on another port inside the same container.
- **CPU throttling:** Heavy sustained load beyond ~15% CPU can cause Wispbyte to pause/stop the container; keep `BACKUP_INTERVAL_HOURS` reasonable (or `0` for manual backups) and avoid adding busy polling loops in future modules.
