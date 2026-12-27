/* Dashboard application controller: session boot, hash routing, data loading,
   polling, module toggles, the Voice Connect form and audit logs. */

import { apiFetch, setCsrfToken, setUnauthorizedHandler } from './api.js';
import {
  hydrateIcons,
  escapeAttr,
  escapeHtml,
  initials,
  formatDuration,
  formatLatency,
  formatBytes,
  timeAgo,
  fullDate,
  showToast,
  confirmDialog,
  setButtonLoading,
  copyText,
} from './utils.js';
import {
  renderOverviewPage,
  renderServerPage,
  renderVoicePage,
  renderPlannedPage,
  renderLogsPage,
  logsListHtml,
  logsCountText,
  renderSettingsPage,
  renderNoGuildsPage,
  renderPageErrorPage,
  renderSkeletonPage,
  voiceRuntimeInner,
  voiceModuleBannerHtml,
  voiceChannelPreviewHtml,
} from './views.js';

/* -------------------------------------------------------------------------- */
/* Constants and state                                                        */
/* -------------------------------------------------------------------------- */
const ROUTES = {
  overview: { title: 'Overview', eyebrow: 'Workspace' },
  server: { title: 'Server Management', eyebrow: 'Workspace' },
  voice: { title: 'Voice Management', eyebrow: 'Configuration' },
  verification: { title: 'Verification', eyebrow: 'Configuration' },
  tickets: { title: 'Ticket System', eyebrow: 'Configuration' },
  moderation: { title: 'Moderation', eyebrow: 'Configuration' },
  welcome: { title: 'Welcome System', eyebrow: 'Configuration' },
  autoroles: { title: 'Auto Roles', eyebrow: 'Configuration' },
  automod: { title: 'Auto Moderation', eyebrow: 'Configuration' },
  logs: { title: 'Server Logs', eyebrow: 'Insights' },
  settings: { title: 'Bot Settings', eyebrow: 'Insights' },
};

const PLANNED_ROUTES = new Set([
  'verification',
  'tickets',
  'moderation',
  'welcome',
  'autoroles',
  'automod',
]);

const GUILD_STORAGE_KEY = 'dm.selectedGuild.v1';
const PREFS_STORAGE_KEY = 'dm.preferences.v1';
const ALLOWED_INTERVALS = [15, 30, 60];
const LOG_PAGE_SIZE = 20;
const VOICE_NOTE_DEFAULT =
  'Changes apply to future joins, reconnects and restores. Saving does not move an active connection.';
const VOICE_NOTE_DIRTY = 'You have unsaved changes. Save to apply them, or Reset to discard them.';

const AUTH_ERROR_MESSAGES = {
  access_denied: 'Discord sign-in was cancelled. Approve access when you are ready to continue.',
  oauth_denied: 'Discord did not complete the sign-in. Please try again.',
  invalid_state: 'That sign-in request expired or could not be verified. Please try again.',
  oauth_failed: 'Discord sign-in failed. Please wait a moment and try again.',
  login_failed: 'Your Discord profile was read, but the dashboard could not create a session. Check the app logs and try again.',
  oauth_not_configured: 'Discord sign-in is not configured yet. Add your Discord OAuth credentials and dashboard secret key to .env, then restart the app.',
};

const state = {
  session: null,
  user: null,
  csrf: null,
  guilds: [],
  guildId: null,
  route: 'overview',
  pageData: {},
  pageLoading: false,
  renderToken: 0,
  loadError: null,
  workspaceError: null,
  logs: createLogsState(),
  prefs: loadPrefs(),
  status: null,
  pollTimer: null,
  polling: false,
  mutating: false,
  refreshing: false,
  voiceDirty: false,
  voiceSaving: false,
  navOpen: false,
  booted: false,
};

const els = {};

/* -------------------------------------------------------------------------- */
/* Small helpers                                                              */
/* -------------------------------------------------------------------------- */
function createLogsState() {
  return {
    category: '',
    items: [],
    hasMore: false,
    nextBeforeId: null,
    loading: false,
    loadingMore: false,
    error: null,
    token: 0,
  };
}

function readStorage(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* Private mode or storage disabled: preferences simply stay in memory. */
  }
}

function loadPrefs() {
  let parsed = {};
  try {
    const raw = readStorage(PREFS_STORAGE_KEY);
    parsed = raw ? JSON.parse(raw) : {};
  } catch {
    parsed = {};
  }
  const interval = Number(parsed.refreshInterval);
  return {
    autoRefresh: parsed.autoRefresh !== false,
    refreshInterval: ALLOWED_INTERVALS.includes(interval) ? interval : 15,
  };
}

function savePrefs() {
  writeStorage(
    PREFS_STORAGE_KEY,
    JSON.stringify({ autoRefresh: state.prefs.autoRefresh, refreshInterval: state.prefs.refreshInterval }),
  );
}

function parseStrictInt(raw) {
  const text = String(raw ?? '').trim();
  if (!/^-?\d+$/.test(text)) return NaN;
  return Number.parseInt(text, 10);
}

function routeFromHash() {
  const raw = window.location.hash
    .replace(/^#\/?/, '')
    .split(/[/?]/)[0]
    .trim()
    .toLowerCase();
  if (!raw) return { route: 'overview', normalized: false };
  if (Object.prototype.hasOwnProperty.call(ROUTES, raw)) return { route: raw, normalized: false };
  return { route: 'overview', normalized: true };
}

function currentGuild() {
  return state.guilds.find((guild) => guild.id === state.guildId) || null;
}

function encodeId(value) {
  return encodeURIComponent(String(value));
}

/* -------------------------------------------------------------------------- */
/* Boot screen and view switching                                             */
/* -------------------------------------------------------------------------- */
function hideBootScreen() {
  const boot = document.getElementById('boot-screen');
  if (!boot) return;
  boot.classList.add('is-done');
  window.setTimeout(() => boot.remove(), 600);
}

function showLoginView({ error = '' } = {}) {
  els.appView.classList.add('hidden');
  els.loginView.classList.remove('hidden');
  configureLogin(state.session);
  setLoginError(error || '');
  window.scrollTo(0, 0);
}

function showAppView() {
  els.loginView.classList.add('hidden');
  els.appView.classList.remove('hidden');
}

function configureLogin(session) {
  const configured = Boolean(session && session.oauth_configured);
  const loginButton = els.loginButton;
  const label = loginButton.querySelector('span:nth-of-type(2)');
  if (!session) {
    els.oauthNotice.classList.add('hidden');
    loginButton.classList.add('is-disabled');
    loginButton.setAttribute('aria-disabled', 'true');
    loginButton.removeAttribute('href');
    loginButton.setAttribute('tabindex', '-1');
    if (label) label.textContent = 'Sign-in unavailable';
    return;
  }
  if (configured) {
    els.oauthNotice.classList.add('hidden');
    loginButton.classList.remove('is-disabled');
    loginButton.removeAttribute('aria-disabled');
    loginButton.removeAttribute('tabindex');
    loginButton.setAttribute('href', '/auth/login');
    if (label) label.textContent = 'Continue with Discord';
  } else {
    els.oauthNotice.classList.remove('hidden');
    loginButton.classList.add('is-disabled');
    loginButton.setAttribute('aria-disabled', 'true');
    loginButton.removeAttribute('href');
    loginButton.setAttribute('tabindex', '-1');
    if (label) label.textContent = 'Sign-in unavailable';
  }
}

function setLoginError(message) {
  if (message) {
    els.loginErrorText.textContent = message;
    els.loginError.classList.remove('hidden');
  } else {
    els.loginErrorText.textContent = '';
    els.loginError.classList.add('hidden');
  }
}

function applySessionInfo(session) {
  state.session = session;
  const version = `v${session.app_version || '0.1.0'}`;
  els.loginVersion.textContent = version;
  els.sidebarVersion.textContent = version;
  els.footerVersion.textContent = version;
  els.loginButton.dataset.version = version;
}

function consumeAuthErrorFromUrl() {
  let params;
  try {
    params = new URLSearchParams(window.location.search);
  } catch {
    return '';
  }
  const code = params.get('auth_error');
  if (!code) return '';
  params.delete('auth_error');
  const query = params.toString();
  const clean = `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash || ''}`;
  try {
    window.history.replaceState(null, '', clean);
  } catch {
    /* Non-fatal: the message is still shown once. */
  }
  return AUTH_ERROR_MESSAGES[code] || 'Discord sign-in could not be completed. Please try again.';
}

function resetAuthState() {
  state.renderToken += 1;
  state.logs.token += 1;
  stopPolling();
  setCsrfToken(null);
  state.csrf = null;
  state.user = null;
  state.guilds = [];
  state.guildId = null;
  state.pageData = {};
  state.pageLoading = false;
  state.loadError = null;
  state.workspaceError = null;
  state.logs = createLogsState();
  state.mutating = false;
  state.refreshing = false;
  state.voiceDirty = false;
  state.voiceSaving = false;
  state.status = null;
  state.polling = false;
  closeNav();
  if (state.session) state.session = { ...state.session, authenticated: false };
}

/* -------------------------------------------------------------------------- */
/* Sidebar, identity, navigation chrome                                       */
/* -------------------------------------------------------------------------- */
function setNavOpen(open) {
  state.navOpen = Boolean(open);
  els.sidebar.classList.toggle('is-open', state.navOpen);
  els.sidebarBackdrop.classList.toggle('is-visible', state.navOpen);
  document.body.classList.toggle('nav-open', state.navOpen);
  els.menuButton.setAttribute('aria-expanded', state.navOpen ? 'true' : 'false');
}

function closeNav() {
  if (state.navOpen) setNavOpen(false);
}

function updateIdentity() {
  const user = state.user;
  if (!user) {
    els.sidebarAvatar.textContent = '';
    els.sidebarUserName.textContent = '—';
    els.sidebarUserRole.textContent = 'Not signed in';
    return;
  }
  const name = user.global_name || user.username || 'Discord user';
  els.sidebarAvatar.innerHTML = user.avatar_url
    ? `<img src="${escapeAttr(user.avatar_url)}" alt="" referrerpolicy="no-referrer">`
    : escapeHtml(initials(name));
  els.sidebarUserName.textContent = name;
  const count = state.guilds.length;
  els.sidebarUserRole.textContent = count
    ? `${count} manageable server${count === 1 ? '' : 's'}`
    : 'No manageable servers';
}

function populateGuildSelect() {
  const select = els.guildSelect;
  select.innerHTML = '';
  if (!state.guilds.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'No manageable servers';
    select.appendChild(option);
    select.disabled = true;
    return;
  }
  state.guilds.forEach((guild) => {
    const option = document.createElement('option');
    option.value = guild.id;
    option.textContent = guild.name;
    select.appendChild(option);
  });
  select.disabled = false;
  select.value = state.guildId || '';
}

function syncGuildFromPayload(guild) {
  if (!guild || !guild.id) return;
  const index = state.guilds.findIndex((item) => item.id === guild.id);
  if (index < 0) return;
  const existing = state.guilds[index];
  state.guilds[index] = { ...existing, ...guild, access: existing.access };
  if (guild.name && guild.name !== existing.name) {
    const option = Array.from(els.guildSelect.options).find((item) => item.value === guild.id);
    if (option) option.textContent = guild.name;
  }
}

function updateChrome() {
  const meta = ROUTES[state.route] || ROUTES.overview;
  els.topbarEyebrow.textContent = meta.eyebrow;
  els.topbarTitle.textContent = meta.title;
  document.title = `${meta.title} · ${state.session?.app_name || 'Discord Management'}`;
  document.querySelectorAll('.nav-link').forEach((link) => {
    const active = link.dataset.route === state.route;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
}

/* -------------------------------------------------------------------------- */
/* Status pill and polling                                                    */
/* -------------------------------------------------------------------------- */
function clearStatusClasses() {
  els.statusPill.classList.remove('is-loading', 'is-online', 'is-offline');
  const latency = els.statusPill.querySelector('.status-latency');
  if (latency) latency.remove();
}

function setStatusLoading() {
  clearStatusClasses();
  els.statusPill.classList.add('is-loading');
  const text = els.statusPill.querySelector('.status-text');
  if (text) text.textContent = 'Checking status';
  els.statusPill.title = 'Checking whether the Discord bot is connected.';
}

function setStatusUnavailable(label = 'Status unavailable') {
  clearStatusClasses();
  els.statusPill.classList.add('is-offline');
  const text = els.statusPill.querySelector('.status-text');
  if (text) text.textContent = label;
  els.statusPill.title = 'The dashboard could not reach the status endpoint.';
}

function updateStatusPill() {
  const snapshot = state.status || {};
  clearStatusClasses();
  const text = els.statusPill.querySelector('.status-text');
  if (snapshot.online) {
    els.statusPill.classList.add('is-online');
    if (text) text.textContent = 'Bot online';
    const latency = document.createElement('span');
    latency.className = 'status-latency';
    latency.textContent = formatLatency(snapshot.latency_ms);
    els.statusPill.appendChild(latency);
    els.statusPill.title = 'Discord bot is connected and ready.';
  } else {
    els.statusPill.classList.add('is-offline');
    if (text) text.textContent = 'Bot offline';
    els.statusPill.title = 'The Discord bot is not connected right now. The dashboard is still available.';
  }
}

async function refreshStatus({ silent = true } = {}) {
  try {
    const res = await apiFetch('/api/status');
    state.status = res.status || null;
    updateStatusPill();
    return true;
  } catch (error) {
    if (error && error.status === 401) return false;
    setStatusUnavailable(error && error.status === 0 ? 'Dashboard unreachable' : 'Status unavailable');
    if (!silent) {
      showToast({
        type: 'error',
        title: 'Could not refresh bot status',
        message: (error && error.message) || 'Please try again.',
      });
    }
    return false;
  }
}

function stopPolling() {
  if (state.pollTimer !== null) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  if (!state.user || !state.prefs.autoRefresh) return;
  const seconds = ALLOWED_INTERVALS.includes(Number(state.prefs.refreshInterval))
    ? Number(state.prefs.refreshInterval)
    : 15;
  state.pollTimer = window.setInterval(pollTick, seconds * 1000);
}

async function pollTick() {
  if (!state.user || document.hidden || state.polling) return;
  state.polling = true;
  try {
    await refreshStatus({ silent: true });
    if (state.user) await backgroundRefresh();
  } finally {
    state.polling = false;
  }
}

/* -------------------------------------------------------------------------- */
/* Page rendering                                                             */
/* -------------------------------------------------------------------------- */
function renderPage() {
  const container = els.pageContent;
  if (!state.user && !state.workspaceError) return;

  if (state.workspaceError) {
    container.innerHTML = renderPageErrorPage({
      title: 'Could not load your workspace',
      message: state.workspaceError,
      showOverview: false,
    });
    return;
  }

  if (!state.guilds.length) {
    container.innerHTML = renderNoGuildsPage({ inviteUrl: state.session?.invite_url || null });
    return;
  }

  const route = state.route;

  if (PLANNED_ROUTES.has(route)) {
    container.innerHTML = renderPlannedPage(route);
    return;
  }

  if (state.loadError && state.loadError.route === route) {
    const error = state.loadError;
    let title = 'Could not load this page';
    if (error.status === 403) title = 'You do not have permission for this server';
    else if (error.status === 404) title = 'Server not found';
    container.innerHTML = renderPageErrorPage({
      title,
      message: error.message || 'Please try again.',
      showOverview: route !== 'overview',
    });
    return;
  }

  if (route === 'logs') {
    container.innerHTML = renderLogsPage(state.logs);
    return;
  }

  const data = state.pageData[route];
  if (!data) {
    container.innerHTML = renderSkeletonPage();
    return;
  }

  switch (route) {
    case 'overview':
      container.innerHTML = renderOverviewPage(data, {
        user: state.user,
        appVersion: state.session?.app_version || '0.1.0',
        uptimeLabel: formatDuration(state.status?.uptime_seconds ?? 0),
      });
      break;
    case 'server': {
      const guild = { ...data.guild, access: currentGuild()?.access || data.guild.access || {} };
      container.innerHTML = renderServerPage({ guild, modules: data.modules || [] });
      break;
    }
    case 'voice':
      container.innerHTML = renderVoicePage({ ...data, guild: currentGuild() });
      updateVoiceDirtyUi();
      break;
    case 'settings':
      container.innerHTML = renderSettingsPage(data, state.prefs, {
        appVersion: state.session?.app_version || '0.1.0',
      });
      break;
    default:
      container.innerHTML = renderSkeletonPage();
  }
}

/* -------------------------------------------------------------------------- */
/* Route loading                                                              */
/* -------------------------------------------------------------------------- */
async function loadRoute(route, { silent = false, logsCategory = '' } = {}) {
  const token = ++state.renderToken;
  state.route = route;
  updateChrome();
  if (!state.user) return;
  if (state.workspaceError) {
    state.pageLoading = false;
    renderPage();
    return;
  }
  if (!state.guilds.length || !state.guildId) {
    state.pageLoading = false;
    state.loadError = null;
    renderPage();
    return;
  }
  if (PLANNED_ROUTES.has(route)) {
    state.pageLoading = false;
    renderPage();
    return;
  }

  const guildId = state.guildId;

  if (route === 'logs') {
    state.loadError = null;
    state.pageLoading = true;
    const category = logsCategory || '';
    state.logs = { ...createLogsState(), category };
    if (!silent) containerSkeleton();
    await loadLogsFirstPage({ category, silent });
    if (token === state.renderToken && state.route === 'logs' && state.guildId === guildId) {
      state.pageLoading = false;
    }
    return;
  }

  if (!silent) {
    state.pageLoading = true;
    state.loadError = null;
    containerSkeleton();
  }

  try {
    let data;
    if (route === 'overview') {
      data = await apiFetch(`/api/guilds/${encodeId(guildId)}/overview`);
    } else if (route === 'server') {
      const overview = await apiFetch(`/api/guilds/${encodeId(guildId)}/overview`);
      data = { guild: overview.guild, modules: overview.modules };
    } else if (route === 'voice') {
      data = await apiFetch(`/api/guilds/${encodeId(guildId)}/voice`);
    } else if (route === 'settings') {
      data = await apiFetch(`/api/guilds/${encodeId(guildId)}/settings`);
    } else {
      state.pageLoading = false;
      return;
    }

    if (token !== state.renderToken || state.route !== route || state.guildId !== guildId) return;

    state.pageData[route] = data;
    if (route === 'voice') state.voiceDirty = false;
    if (data.guild) syncGuildFromPayload(data.guild);
    state.pageLoading = false;
    state.loadError = null;
    renderPage();
  } catch (error) {
    if (!error || error.name === 'AbortError') return;
    if (error.status === 401) {
      state.pageLoading = false;
      return;
    }
    if (token !== state.renderToken || state.route !== route || state.guildId !== guildId) return;
    state.pageLoading = false;
    if (silent) return;
    state.loadError = {
      route,
      guildId,
      message: error.message || 'Could not load this page.',
      status: error.status || 0,
    };
    renderPage();
  }
}

function containerSkeleton() {
  els.pageContent.innerHTML = renderSkeletonPage();
}

function handleRouteChange() {
  const { route, normalized } = routeFromHash();
  if (normalized && window.location.hash) {
    try {
      window.history.replaceState(null, '', `#/${route}`);
    } catch {
      window.location.hash = `#/${route}`;
    }
  }
  if (state.route !== route) closeNav();
  state.route = route;
  if (!state.user) return;
  loadRoute(route);
}

/* -------------------------------------------------------------------------- */
/* Background refresh                                                         */
/* -------------------------------------------------------------------------- */
async function backgroundRefresh() {
  if (!state.user || document.hidden || state.pageLoading || state.mutating || state.refreshing || state.voiceSaving) return;
  const route = state.route;
  const guildId = state.guildId;
  if (PLANNED_ROUTES.has(route) || !guildId) return;

  try {
    if (route === 'voice') {
      await refreshVoiceRuntime({ silent: true });
      return;
    }
    if (route === 'logs') {
      await backgroundLogsRefresh(guildId);
      return;
    }
    if (route === 'overview' || route === 'server') {
      const overview = await apiFetch(`/api/guilds/${encodeId(guildId)}/overview`);
      if (state.route !== route || state.guildId !== guildId || state.pageLoading || state.mutating) return;
      if (route === 'overview') state.pageData.overview = overview;
      else state.pageData.server = { guild: overview.guild, modules: overview.modules };
      syncGuildFromPayload(overview.guild);
      renderPage();
      return;
    }
    if (route === 'settings') {
      const settings = await apiFetch(`/api/guilds/${encodeId(guildId)}/settings`);
      if (state.route !== route || state.guildId !== guildId || state.pageLoading) return;
      state.pageData.settings = settings;
      if (!els.pageContent.contains(document.activeElement)) renderPage();
    }
  } catch (error) {
    if (error && error.status === 401) return;
    /* Silent background refresh failures are deliberately quiet; the status
       pill and manual refresh cover connectivity problems. */
  }
}

async function backgroundLogsRefresh(guildId) {
  if (state.logs.loading || state.logs.loadingMore) return;
  if (window.scrollY > 160) return;
  const category = state.logs.category;
  const token = state.logs.token;
  const query = new URLSearchParams({ limit: String(LOG_PAGE_SIZE) });
  if (category) query.set('category', category);
  const res = await apiFetch(`/api/guilds/${encodeId(guildId)}/logs?${query.toString()}`);
  if (
    state.route !== 'logs' ||
    state.guildId !== guildId ||
    state.logs.category !== category ||
    state.logs.token !== token ||
    state.logs.loading ||
    state.logs.loadingMore
  ) {
    return;
  }
  if (!state.logs.items.length) {
    state.logs.items = Array.isArray(res.items) ? res.items : [];
    state.logs.hasMore = Boolean(res.has_more);
    state.logs.nextBeforeId = res.next_before_id ?? null;
    updateLogsViews();
    return;
  }
  const known = new Set(state.logs.items.map((item) => item.id));
  const fresh = (res.items || []).filter((item) => !known.has(item.id));
  if (!fresh.length) return;
  state.logs.items = fresh.concat(state.logs.items);
  state.logs.error = null;
  updateLogsViews();
}

/* -------------------------------------------------------------------------- */
/* Server logs                                                                */
/* -------------------------------------------------------------------------- */
function updateLogsViews() {
  if (state.route !== 'logs') return;
  const container = document.getElementById('logs-container');
  const count = document.getElementById('logs-count');
  if (!container) {
    renderPage();
    return;
  }
  container.innerHTML = logsListHtml(state.logs);
  if (count) count.innerHTML = logsCountText(state.logs);
  const select = document.getElementById('logs-category');
  if (select && select.value !== state.logs.category) select.value = state.logs.category;
}

async function loadLogsFirstPage({ category = '', silent = false } = {}) {
  if (!state.guildId) return;
  const guildId = state.guildId;
  const token = ++state.logs.token;
  state.logs = {
    ...state.logs,
    category,
    loading: true,
    loadingMore: false,
    error: null,
  };
  if (!silent) state.logs.items = [];
  updateLogsViews();

  const query = new URLSearchParams({ limit: String(LOG_PAGE_SIZE) });
  if (category) query.set('category', category);

  try {
    const res = await apiFetch(`/api/guilds/${encodeId(guildId)}/logs?${query.toString()}`);
    if (token !== state.logs.token || state.guildId !== guildId) return;
    state.logs.items = Array.isArray(res.items) ? res.items : [];
    state.logs.hasMore = Boolean(res.has_more);
    state.logs.nextBeforeId = res.next_before_id ?? null;
    state.logs.loading = false;
    state.logs.error = null;
    updateLogsViews();
  } catch (error) {
    if (token !== state.logs.token || state.guildId !== guildId) return;
    if (error && error.status === 401) return;
    state.logs.loading = false;
    state.logs.loadingMore = false;
    state.logs.error = (error && error.message) || 'Could not load server activity.';
    updateLogsViews();
  }
}

async function loadMoreLogs(button) {
  if (!state.guildId || state.logs.loading || state.logs.loadingMore) return;
  if (!state.logs.hasMore || !state.logs.nextBeforeId) return;
  const guildId = state.guildId;
  const category = state.logs.category;
  const token = state.logs.token;
  state.logs.loadingMore = true;
  const existingButton = button || document.querySelector('[data-action="load-more-logs"]');
  if (existingButton) setButtonLoading(existingButton, true, 'Loading…');

  const query = new URLSearchParams({
    limit: String(LOG_PAGE_SIZE),
    before_id: String(state.logs.nextBeforeId),
  });
  if (category) query.set('category', category);

  try {
    const res = await apiFetch(`/api/guilds/${encodeId(guildId)}/logs?${query.toString()}`);
    if (token !== state.logs.token || state.guildId !== guildId) return;
    const known = new Set(state.logs.items.map((item) => item.id));
    const older = (res.items || []).filter((item) => !known.has(item.id));
    state.logs.items = state.logs.items.concat(older);
    state.logs.hasMore = Boolean(res.has_more);
    state.logs.nextBeforeId = res.next_before_id ?? null;
    state.logs.loadingMore = false;
    updateLogsViews();
  } catch (error) {
    if (token !== state.logs.token || state.guildId !== guildId) return;
    state.logs.loadingMore = false;
    if (error && error.status === 401) return;
    updateLogsViews();
    showToast({
      type: 'error',
      title: 'Could not load older activity',
      message: (error && error.message) || 'Please try again.',
    });
  }
}

/* -------------------------------------------------------------------------- */
/* Voice Connect                                                              */
/* -------------------------------------------------------------------------- */
function voiceSavedPayload() {
  const cfg = state.pageData.voice && state.pageData.voice.config;
  if (!cfg) return null;
  return {
    default_channel_id: cfg.default_channel_id ? String(cfg.default_channel_id) : null,
    auto_reconnect: Boolean(cfg.auto_reconnect),
    reconnect_delay_seconds: Number(cfg.reconnect_delay_seconds),
    reconnect_max_attempts: Number(cfg.reconnect_max_attempts),
    default_mute: Boolean(cfg.default_mute),
    default_deafen: Boolean(cfg.default_deafen),
  };
}

function readVoiceForm() {
  const channel = document.getElementById('voice-default-channel');
  const autoReconnect = document.getElementById('voice-auto-reconnect');
  const delay = document.getElementById('voice-reconnect-delay');
  const attempts = document.getElementById('voice-reconnect-attempts');
  const mute = document.getElementById('voice-default-mute');
  const deafen = document.getElementById('voice-default-deafen');
  if (!channel || !autoReconnect || !delay || !attempts || !mute || !deafen) return null;
  return {
    default_channel_id: channel.value ? String(channel.value) : null,
    auto_reconnect: Boolean(autoReconnect.checked),
    reconnect_delay_seconds: parseStrictInt(delay.value),
    reconnect_max_attempts: parseStrictInt(attempts.value),
    default_mute: Boolean(mute.checked),
    default_deafen: Boolean(deafen.checked),
  };
}

function sameVoiceConfig(a, b) {
  if (!a || !b) return false;
  return (
    a.default_channel_id === b.default_channel_id &&
    a.auto_reconnect === b.auto_reconnect &&
    a.reconnect_delay_seconds === b.reconnect_delay_seconds &&
    a.reconnect_max_attempts === b.reconnect_max_attempts &&
    a.default_mute === b.default_mute &&
    a.default_deafen === b.default_deafen
  );
}

function updateVoiceDirtyUi() {
  if (state.route !== 'voice') return;
  const dirty = Boolean(state.voiceDirty);
  const note = document.getElementById('voice-form-note');
  if (note) {
    note.textContent = dirty ? VOICE_NOTE_DIRTY : VOICE_NOTE_DEFAULT;
    note.classList.toggle('is-dirty', dirty);
  }
  const saveButton = document.getElementById('voice-save-button');
  if (saveButton && !state.voiceSaving) {
    saveButton.disabled = !dirty;
    saveButton.classList.toggle('is-disabled', !dirty);
  }
  const resetButton = document.getElementById('voice-reset-button');
  if (resetButton) {
    const disabled = state.voiceSaving || !dirty;
    resetButton.disabled = disabled;
    resetButton.classList.toggle('is-disabled', disabled);
  }
}

function recomputeVoiceDirty() {
  const form = document.getElementById('voice-form');
  if (!form) return;
  const current = readVoiceForm();
  const saved = voiceSavedPayload();
  state.voiceDirty = Boolean(current && saved && !sameVoiceConfig(current, saved));
  updateVoiceDirtyUi();
}

function showVoiceValidationError(message, fieldId) {
  showToast({ type: 'warning', title: 'Check the Voice Connect settings', message });
  if (fieldId) {
    const field = document.getElementById(fieldId);
    if (field) {
      field.focus();
      if (typeof field.select === 'function') field.select();
    }
  }
}

async function submitVoiceForm() {
  if (state.voiceSaving || !state.guildId || !state.pageData.voice) return;
  const payload = readVoiceForm();
  if (!payload) return;

  if (!Number.isInteger(payload.reconnect_delay_seconds) || payload.reconnect_delay_seconds < 1 || payload.reconnect_delay_seconds > 60) {
    showVoiceValidationError('Reconnect delay must be a whole number between 1 and 60 seconds.', 'voice-reconnect-delay');
    return;
  }
  if (!Number.isInteger(payload.reconnect_max_attempts) || payload.reconnect_max_attempts < 1 || payload.reconnect_max_attempts > 10) {
    showVoiceValidationError('Max attempts must be a whole number between 1 and 10.', 'voice-reconnect-attempts');
    return;
  }
  if (!state.voiceDirty) {
    showToast({ type: 'info', title: 'Nothing to save', message: 'Your saved Voice Connect settings already match the form.', timeout: 3200 });
    return;
  }

  const guildId = state.guildId;
  state.voiceSaving = true;
  const saveButton = document.getElementById('voice-save-button');
  const resetButton = document.getElementById('voice-reset-button');
  if (resetButton) resetButton.disabled = true;
  setButtonLoading(saveButton, true, 'Saving…');

  try {
    const response = await apiFetch(`/api/guilds/${encodeId(guildId)}/voice`, {
      method: 'PUT',
      body: payload,
    });
    state.voiceSaving = false;
    state.voiceDirty = false;
    const changes = Array.isArray(response.changes) ? response.changes : [];
    const saved = { ...response };
    delete saved.changed;
    delete saved.changes;
    if (state.guildId === guildId) {
      state.pageData.voice = saved;
      if (state.route === 'voice') renderPage();
    }
    showToast({
      type: 'success',
      title: response.changed ? 'Voice Connect settings saved' : 'No changes were saved',
      message: response.changed
        ? changes.length
          ? `Updated: ${changes.join(' · ')}`
          : 'Your Voice Connect settings are up to date.'
        : 'The saved settings already matched what you submitted.',
    });
    refreshStatus({ silent: true });
  } catch (error) {
    state.voiceSaving = false;
    setButtonLoading(saveButton, false);
    updateVoiceDirtyUi();
    if (error && error.status === 401) return;
    showToast({
      type: 'error',
      title: 'Could not save Voice Connect settings',
      message: (error && error.message) || 'Please try again.',
    });
  }
}

async function refreshVoiceRuntime({ silent = false, button = null } = {}) {
  if (!state.guildId) return false;
  const guildId = state.guildId;
  if (button) {
    button.disabled = true;
    button.classList.add('is-loading');
  }
  try {
    const res = await apiFetch(`/api/guilds/${encodeId(guildId)}/voice/runtime`);
    if (state.guildId !== guildId || state.route !== 'voice' || !state.pageData.voice) return false;
    const target = state.pageData.voice;
    target.runtime = res.runtime;
    target.module_enabled = Boolean(res.module_enabled);
    const panel = document.getElementById('voice-runtime-panel');
    if (panel) panel.innerHTML = voiceRuntimeInner(res.runtime, target.config);
    const banner = document.getElementById('voice-module-banner');
    if (banner) banner.innerHTML = voiceModuleBannerHtml(target.module_enabled);
    if (!silent) {
      const runtime = res.runtime || {};
      let message = 'The bot is not connected to voice right now.';
      if (runtime.connected) message = 'The bot is connected to voice.';
      else if (runtime.reconnecting) message = 'Voice Connect is reconnecting.';
      else if (!target.module_enabled) message = 'Voice Connect is disabled for this server.';
      showToast({ type: 'success', title: 'Voice status refreshed', message, timeout: 3200 });
    }
    return true;
  } catch (error) {
    if (error && error.status === 401) return false;
    if (!silent) {
      showToast({
        type: 'error',
        title: 'Could not refresh voice status',
        message: (error && error.message) || 'Please try again.',
      });
    }
    return false;
  } finally {
    if (button) {
      button.disabled = false;
      button.classList.remove('is-loading');
    }
  }
}

function resetVoiceForm() {
  if (state.voiceSaving) return;
  state.voiceDirty = false;
  renderPage();
  const note = document.getElementById('voice-form-note');
  if (note) note.scrollIntoView({ block: 'nearest' });
}

/* -------------------------------------------------------------------------- */
/* Module toggles                                                             */
/* -------------------------------------------------------------------------- */
function moduleNameByKey(key) {
  const serverModules = state.pageData.server?.modules;
  const overviewModules = state.pageData.overview?.modules;
  const list = serverModules || overviewModules || [];
  const found = list.find((module) => module.key === key);
  return found ? found.name : 'This module';
}

async function handleToggleModule(button) {
  if (state.mutating || !state.guildId) return;
  const moduleKey = button.dataset.module;
  if (!moduleKey) return;
  const currentlyEnabled = button.dataset.enabled === 'true';
  const targetEnabled = !currentlyEnabled;
  const guildId = state.guildId;
  const moduleName = moduleNameByKey(moduleKey);

  if (!targetEnabled && moduleKey === 'voiceconnect') {
    const confirmed = await confirmDialog({
      title: 'Disable Voice Connect?',
      message:
        'Voice Connect will stop responding to slash commands for this server and the bot will disconnect from voice. Your saved voice settings are kept and restored when you enable it again.',
      confirmText: 'Disable module',
      cancelText: 'Keep enabled',
      tone: 'danger',
    });
    if (!confirmed) return;
  }

  state.mutating = true;
  button.disabled = true;
  button.classList.add('is-loading');

  try {
    const res = await apiFetch(
      `/api/guilds/${encodeId(guildId)}/modules/${encodeURIComponent(moduleKey)}`,
      { method: 'PATCH', body: { enabled: targetEnabled } },
    );
    state.mutating = false;
    if (state.guildId !== guildId) return;

    if (state.pageData.server) state.pageData.server.modules = res.modules;
    if (state.pageData.overview) {
      state.pageData.overview.modules = res.modules;
      if (moduleKey === 'voiceconnect') {
        state.pageData.overview.voice.module_enabled = Boolean(res.module && res.module.enabled);
      }
    }

    showToast({
      type: 'success',
      title: `${moduleName} ${targetEnabled ? 'enabled' : 'disabled'}`,
      message: targetEnabled
        ? `${moduleName} is now active for this server.`
        : `${moduleName} has been switched off for this server.`,
    });

    if (state.route === 'server') {
      renderPage();
    } else if (state.route === 'overview') {
      state.pageData.overview = null;
      loadRoute('overview');
    }
    refreshStatus({ silent: true });
  } catch (error) {
    state.mutating = false;
    button.disabled = false;
    button.classList.remove('is-loading');
    if (error && error.status === 401) return;
    showToast({
      type: 'error',
      title: `Could not ${targetEnabled ? 'enable' : 'disable'} ${moduleName}`,
      message: (error && error.message) || 'Please try again.',
    });
  }
}

/* -------------------------------------------------------------------------- */
/* Preferences and diagnostics                                                */
/* -------------------------------------------------------------------------- */
function setPreference(key, value) {
  if (key === 'autoRefresh') {
    state.prefs.autoRefresh = Boolean(value);
    const select = document.getElementById('pref-refresh-interval');
    if (select) select.disabled = !state.prefs.autoRefresh;
  } else if (key === 'refreshInterval') {
    const interval = Number(value);
    state.prefs.refreshInterval = ALLOWED_INTERVALS.includes(interval) ? interval : 15;
  }
  savePrefs();
  startPolling();
}

function diagnosticsText() {
  const data = state.pageData.settings;
  const snapshot = state.status || (data && data.runtime) || {};
  const diag = (data && data.diagnostics) || {};
  const sync = diag.command_sync || snapshot.command_sync || {};
  const user = snapshot.user;
  const guild = currentGuild();
  const lines = [
    `${state.session?.app_name || 'Discord Management'} v${state.session?.app_version || '0.1.0'}`,
    `Generated: ${new Date().toISOString()}`,
    `Bot online: ${snapshot.online ? 'yes' : 'no'}`,
    `Bot user: ${user ? `${user.username} (${user.id})` : 'not connected'}`,
    `Latency: ${snapshot.latency_ms != null && snapshot.online ? formatLatency(snapshot.latency_ms) : 'n/a'}`,
    `Uptime: ${formatDuration(snapshot.uptime_seconds)}`,
    `Discord servers: ${snapshot.guild_count ?? 'n/a'}`,
    `Python: ${diag.python_version || 'unknown'}`,
    `discord.py: ${diag.discord_py_version || 'unknown'}`,
    `Database schema: v${diag.database_schema_version ?? 'unknown'}`,
    `Database size: ${formatBytes(diag.database_size_bytes)}`,
    `Last backup: ${diag.last_backup_at ? `${fullDate(diag.last_backup_at)} (${timeAgo(diag.last_backup_at)})` : 'none recorded'}`,
    `Last backup file: ${diag.last_backup_file || 'n/a'}`,
    `OAuth configured: ${diag.oauth_configured ? 'yes' : 'no'}`,
    `OAuth scopes: ${(diag.oauth_scopes || []).join(', ') || 'n/a'}`,
    `Command sync: ${sync.ok === true ? 'ok' : sync.ok === false ? 'failed' : 'not run'}${sync.message ? ` — ${sync.message}` : ''}`,
    `Registered commands: ${(data?.commands || []).map((command) => `/${command.name}`).join(', ') || 'none'}`,
    `Bot permissions ready: ${data?.permissions?.meets_phase1 ? 'yes' : 'no'}`,
    `Managed server: ${guild ? `${guild.name} (${guild.id})` : 'n/a'}`,
  ];
  return lines.join('\n');
}

async function copyDiagnostics() {
  if (!state.pageData.settings) {
    await loadRoute('settings');
  }
  if (!state.pageData.settings) return;
  await copyText(
    diagnosticsText(),
    'Diagnostics copied. Secrets are never included.',
    'Your browser blocked clipboard access. Allow clipboard permission for this site and try again.',
  );
}

/* -------------------------------------------------------------------------- */
/* Workspace entry, login and logout                                          */
/* -------------------------------------------------------------------------- */
async function enterApp() {
  state.workspaceError = null;
  state.pageData = {};
  state.loadError = null;
  state.logs = createLogsState();
  state.voiceDirty = false;
  const meToken = ++state.renderToken;

  let me;
  try {
    me = await apiFetch('/api/me');
  } catch (error) {
    if (error && error.status === 401) {
      // The session disappeared between the initial session check and /api/me.
      if (meToken === state.renderToken) {
        resetAuthState();
        showLoginView({ error: 'Your dashboard session has expired. Please sign in again.' });
      }
      return;
    }
    if (meToken !== state.renderToken) return;
    resetWorkspaceScopedState();
    state.workspaceError = (error && error.message) || 'Could not load your Discord profile. Please try again.';
    state.route = routeFromHash().route;
    showAppView();
    updateIdentity();
    populateGuildSelect();
    updateChrome();
    renderPage();
    return;
  }
  if (meToken !== state.renderToken) return;

  setCsrfToken(me.csrf_token);
  state.csrf = me.csrf_token;
  state.user = me.user;
  state.guilds = Array.isArray(me.guilds) ? me.guilds : [];
  state.workspaceError = null;
  if (me.app_name) {
    els.loginButton.setAttribute('aria-label', `Continue with Discord to ${me.app_name}`);
  }

  const saved = readStorage(GUILD_STORAGE_KEY);
  const hasSaved = state.guilds.some((guild) => guild.id === saved);
  state.guildId = hasSaved ? saved : state.guilds.length ? state.guilds[0].id : null;
  if (state.guildId) writeStorage(GUILD_STORAGE_KEY, state.guildId);

  updateIdentity();
  populateGuildSelect();
  showAppView();
  setStatusLoading();
  state.route = routeFromHash().route;
  updateChrome();
  startPolling();
  refreshStatus({ silent: true });
  await loadRoute(state.route);
}

function resetWorkspaceScopedState() {
  stopPolling();
  state.user = null;
  state.guilds = [];
  state.guildId = null;
  state.pageData = {};
  state.logs = createLogsState();
  state.status = null;
  state.pageLoading = false;
  state.voiceDirty = false;
  closeNav();
}

async function handleGuildChange() {
  const value = els.guildSelect.value;
  if (!value || value === state.guildId) return;
  state.guildId = value;
  writeStorage(GUILD_STORAGE_KEY, value);
  state.pageData = {};
  state.loadError = null;
  state.voiceDirty = false;
  state.logs = createLogsState();
  updateIdentity();
  window.scrollTo(0, 0);
  await loadRoute(state.route);
}

async function handleLogout() {
  const confirmed = await confirmDialog({
    title: 'Sign out of the dashboard?',
    message: 'You will need to sign in with Discord again to manage your servers. Your server settings are not changed.',
    confirmText: 'Sign out',
    cancelText: 'Stay signed in',
    tone: 'primary',
  });
  if (!confirmed) return;
  els.logoutButton.disabled = true;
  try {
    await apiFetch('/auth/logout', { method: 'POST', skipAuthHandler: true });
    resetAuthState();
    showLoginView();
    showToast({ type: 'success', title: 'Signed out', message: 'Your dashboard session has ended.', timeout: 3200 });
  } catch (error) {
    if (error && error.status === 401) {
      resetAuthState();
      showLoginView();
      return;
    }
    showToast({
      type: 'error',
      title: 'Could not sign out',
      message: (error && error.message) || 'Please try again.',
    });
  } finally {
    els.logoutButton.disabled = false;
  }
}

/* -------------------------------------------------------------------------- */
/* Manual refresh                                                             */
/* -------------------------------------------------------------------------- */
async function manualRefresh(button = null) {
  if (state.refreshing) return;
  if (!state.user) {
    await enterApp();
    return;
  }
  if (state.route === 'voice' && state.voiceDirty) {
    const confirmed = await confirmDialog({
      title: 'Discard unsaved changes?',
      message: 'Refreshing now reloads the saved Voice Connect settings and discards the edits in the form.',
      confirmText: 'Discard and refresh',
      cancelText: 'Keep editing',
      tone: 'danger',
    });
    if (!confirmed) return;
  }
  state.refreshing = true;
  if (button) {
    button.disabled = true;
    button.classList.add('is-refreshing');
  }
  try {
    await refreshStatus({ silent: false });
    if (state.workspaceError) {
      await enterApp();
      return;
    }
    if (state.route === 'logs') {
      const category = state.logs.category;
      state.loadError = null;
      await loadRoute('logs', { logsCategory: category });
    } else {
      await loadRoute(state.route);
    }
  } finally {
    state.refreshing = false;
    if (button) {
      button.disabled = false;
      button.classList.remove('is-refreshing');
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Event handling                                                             */
/* -------------------------------------------------------------------------- */
async function handlePageAction(actionElement) {
  const action = actionElement.dataset.action;
  switch (action) {
    case 'copy':
      await copyText(actionElement.dataset.copy || '', 'Server ID copied to the clipboard.');
      break;
    case 'toggle-module':
      await handleToggleModule(actionElement);
      break;
    case 'reset-voice':
      resetVoiceForm();
      break;
    case 'refresh-voice':
      await refreshVoiceRuntime({ silent: false, button: actionElement });
      break;
    case 'refresh-logs':
      await loadLogsFirstPage({ category: state.logs.category, silent: false });
      break;
    case 'load-more-logs':
      await loadMoreLogs(actionElement);
      break;
    case 'copy-diagnostics':
      await copyDiagnostics();
      break;
    case 'retry-page':
      if (!state.user || state.workspaceError || !state.guilds.length) {
        await enterApp();
      } else {
        await loadRoute(state.route);
      }
      break;
    default:
      break;
  }
}

function bindEvents() {
  /* Sidebar and mobile navigation */
  els.menuButton.addEventListener('click', () => setNavOpen(!state.navOpen));
  els.sidebarClose.addEventListener('click', closeNav);
  els.sidebarBackdrop.addEventListener('click', closeNav);
  document.querySelectorAll('.nav-link').forEach((link) => {
    link.addEventListener('click', () => closeNav());
  });
  window.addEventListener('resize', () => {
    if (window.innerWidth > 980) closeNav();
  });

  /* Header and sidebar actions */
  els.logoutButton.addEventListener('click', handleLogout);
  els.guildSelect.addEventListener('change', handleGuildChange);
  els.refreshButton.addEventListener('click', () => manualRefresh(els.refreshButton));
  els.loginButton.addEventListener('click', (event) => {
    if (!(state.session && state.session.oauth_configured) || els.loginButton.classList.contains('is-disabled')) {
      event.preventDefault();
      if (state.session && !state.session.oauth_configured) {
        els.oauthNotice.scrollIntoView({ block: 'nearest' });
      }
    }
  });

  /* Routing */
  window.addEventListener('hashchange', handleRouteChange);

  /* Delegated actions inside the page */
  els.pageContent.addEventListener('click', (event) => {
    const target = event.target.closest('[data-action]');
    if (!target || !els.pageContent.contains(target)) return;
    event.preventDefault();
    handlePageAction(target);
  });

  els.pageContent.addEventListener('submit', (event) => {
    if (event.target && event.target.id === 'voice-form') {
      event.preventDefault();
      submitVoiceForm();
    }
  });

  els.pageContent.addEventListener('input', (event) => {
    if (event.target.closest && event.target.closest('#voice-form')) recomputeVoiceDirty();
  });

  els.pageContent.addEventListener('change', (event) => {
    const target = event.target;
    if (!target) return;
    if (target.id === 'voice-default-channel') {
      const preview = document.getElementById('channel-permission-preview');
      const data = state.pageData.voice;
      if (preview && data) preview.innerHTML = voiceChannelPreviewHtml(target.value || null, data);
      recomputeVoiceDirty();
    } else if (target.closest && target.closest('#voice-form')) {
      recomputeVoiceDirty();
    } else if (target.id === 'logs-category') {
      loadLogsFirstPage({ category: target.value || '', silent: false });
    } else if (target.id === 'pref-auto-refresh') {
      setPreference('autoRefresh', target.checked);
    } else if (target.id === 'pref-refresh-interval') {
      setPreference('refreshInterval', target.value);
    }
  });

  /* Keyboard */
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeNav();
  });

  /* Pause polling in hidden tabs, catch up when the tab becomes visible */
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.user && state.prefs.autoRefresh) pollTick();
  });

  /* Expired or revoked sessions always return to the login screen */
  setUnauthorizedHandler(() => {
    if (!state.user) return;
    resetAuthState();
    showLoginView({ error: 'Your dashboard session has expired. Please sign in again.' });
  });
}

function cacheElements() {
  const byId = (id) => document.getElementById(id);
  Object.assign(els, {
    bootScreen: byId('boot-screen'),
    loginView: byId('login-view'),
    appView: byId('app-view'),
    loginError: byId('login-error'),
    loginErrorText: byId('login-error-text'),
    oauthNotice: byId('oauth-notice'),
    loginButton: byId('login-button'),
    loginVersion: byId('login-version'),
    sidebar: byId('sidebar'),
    sidebarBackdrop: byId('sidebar-backdrop'),
    sidebarClose: byId('sidebar-close'),
    guildSelect: byId('guild-select'),
    sidebarAvatar: byId('sidebar-avatar'),
    sidebarUserName: byId('sidebar-user-name'),
    sidebarUserRole: byId('sidebar-user-role'),
    logoutButton: byId('logout-button'),
    sidebarVersion: byId('sidebar-version'),
    menuButton: byId('menu-button'),
    topbarEyebrow: byId('topbar-eyebrow'),
    topbarTitle: byId('topbar-title'),
    statusPill: byId('bot-status-pill'),
    refreshButton: byId('refresh-button'),
    pageContent: byId('page-content'),
    footerVersion: byId('footer-version'),
  });
}

/* -------------------------------------------------------------------------- */
/* Application boot                                                           */
/* -------------------------------------------------------------------------- */
async function boot() {
  cacheElements();
  hydrateIcons(document);
  bindEvents();

  let session = null;
  let sessionError = '';
  try {
    session = await apiFetch('/api/session');
    applySessionInfo(session);
  } catch (error) {
    sessionError = (error && error.message) || 'Could not reach the dashboard server. Make sure it is running and reload this page.';
  }

  const authError = consumeAuthErrorFromUrl();

  if (session && session.authenticated) {
    await enterApp();
  } else {
    const errorMessage = sessionError || authError || '';
    showLoginView({ error: errorMessage });
  }

  state.booted = true;
  hideBootScreen();
}

boot();
