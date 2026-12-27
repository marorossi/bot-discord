/* View layer: pure HTML template functions. All dynamic values are escaped. */

import {
  icon,
  escapeHtml,
  escapeAttr,
  avatarHtml,
  guildAvatarHtml,
  formatNumber,
  formatDuration,
  formatLatency,
  formatBytes,
  timeAgo,
  fullDate,
  shortDate,
  actionMeta,
  sourceLabel,
  safeSourceClass,
  safeCategoryClass,
} from './utils.js';

export const VOICE_COMMANDS = [
  { code: '/join [channel]', desc: 'Connect or move to a voice channel. Defaults to the configured or your current channel.' },
  { code: '/leave', desc: 'Disconnect and stop reconnecting.' },
  { code: '/reconnect', desc: 'Reconnect to the current or default channel.' },
  { code: '/mute', desc: 'Mute the bot microphone.' },
  { code: '/unmute', desc: 'Unmute the bot microphone.' },
  { code: '/deafen', desc: 'Deafen the bot audio output.' },
  { code: '/undeafen', desc: 'Undeafen the bot audio output.' },
  { code: '/voice-status', desc: 'Show the current connection, mute/deafen and reconnect state.' },
];

export const PLANNED_PAGES = {
  verification: {
    title: 'Verification',
    moduleKey: 'verification',
    icon: 'shield-check',
    tagline: 'A welcoming gate for real members.',
    description:
      'Verification will give your community a polished entry flow: new members complete a clear verification panel before they receive access to the rest of the server. Roles, channels and messages will be configurable per server.',
    features: [
      'Branded verification panels',
      'Verified and unverified role assignment',
      'Channel, role and message configuration',
      'Every change recorded in server activity',
    ],
    chipOne: 'Role assignment',
    chipTwo: 'Join gate',
  },
  tickets: {
    title: 'Ticket System',
    moduleKey: 'tickets',
    icon: 'ticket',
    tagline: 'Support conversations that stay organized.',
    description:
      'The ticket system will turn a panel in your server into private, staff-managed support conversations. Each ticket will carry its own permissions, lifecycle and complete activity history.',
    features: [
      'Embedded ticket panel with categories',
      'Private channels or threads per ticket',
      'Staff assignment and close controls',
      'Transcript-friendly audit history',
    ],
    chipOne: 'Private support',
    chipTwo: 'Staff tools',
  },
  moderation: {
    title: 'Moderation',
    moduleKey: 'moderation',
    icon: 'gavel',
    tagline: 'Moderation that leaves a clean trail.',
    description:
      'Moderation will bring the essential staff actions into one slash-command toolkit, backed by case history, hierarchy checks and audit records so every decision is easy to review.',
    features: [
      'Warn, timeout, kick and ban commands',
      'Per-server case history',
      'Role hierarchy and permission checks',
      'Audit logging for every staff action',
    ],
    chipOne: 'Case history',
    chipTwo: 'Safe hierarchy',
  },
  welcome: {
    title: 'Welcome System',
    moduleKey: 'welcome',
    icon: 'sparkles',
    tagline: 'Make every first impression count.',
    description:
      'Welcome will greet new members with a message that sounds like your community. Design an embed, pick a channel, and optionally send a warm direct message when someone joins.',
    features: [
      'Welcome channel and embed builder',
      'Optional direct message greeting',
      'Mention and server placeholders',
      'Per-server message templates',
    ],
    chipOne: 'Embed builder',
    chipTwo: 'DM greetings',
  },
  autoroles: {
    title: 'Auto Roles',
    moduleKey: 'autorole',
    icon: 'user-plus',
    tagline: 'Give new members the right roles from day one.',
    description:
      'Auto Roles will assign roles automatically when members join or meet a condition you choose. Safe hierarchy checks will keep the bot from ever touching roles above its own.',
    features: [
      'Roles assigned on join',
      'Additional role grants',
      'Bot hierarchy validation',
      'Human and bot role filtering',
    ],
    chipOne: 'Join roles',
    chipTwo: 'Hierarchy checks',
  },
  automod: {
    title: 'Auto Moderation',
    moduleKey: 'automod',
    icon: 'shield-alert',
    tagline: 'Quiet protection against spam and unwanted content.',
    description:
      'Auto Moderation will watch for the patterns you care about and respond with the action you choose. Rules, exemptions and escalations will all be managed from this page.',
    features: [
      'Keyword, link and spam rules',
      'Escalating moderation actions',
      'Channel, role and member exemptions',
      'Rule change audit history',
    ],
    chipOne: 'Rule engine',
    chipTwo: 'Exemptions',
  },
};

const CATEGORY_FILTERS = [
  { value: '', label: 'All activity' },
  { value: 'voice', label: 'Voice' },
  { value: 'module', label: 'Modules' },
  { value: 'dashboard', label: 'Dashboard' },
  { value: 'system', label: 'System' },
  { value: 'guild', label: 'Server' },
];

/* -------------------------------------------------------------------------- */
/* Shared fragments                                                           */
/* -------------------------------------------------------------------------- */
function pageHead(title, description, right = '') {
  return `
    <div class="page-head">
      <div class="page-head-main">
        <div class="page-title-row"><h2 class="page-title">${escapeHtml(title)}</h2></div>
        <p class="page-desc">${description}</p>
      </div>
      ${right ? `<div class="page-actions">${right}</div>` : ''}
    </div>
  `;
}

function alertHtml(warning) {
  const severity = ['warning', 'error', 'info', 'success'].includes(warning.severity)
    ? warning.severity
    : 'info';
  const iconName = severity === 'error' || severity === 'warning' ? 'alert' : 'info';
  return `
    <div class="alert alert-${severity}" role="alert">
      <span class="alert-icon">${icon(iconName)}</span>
      <div><strong>${escapeHtml(warning.title || 'Notice')}</strong><p>${escapeHtml(warning.message || '')}</p></div>
      ${warning.page ? `<a class="alert-actions btn btn-secondary btn-sm" href="#/${escapeAttr(warning.page)}">Open</a>` : ''}
    </div>
  `;
}

function emptyState({ iconName = 'info', title, text = '', actionHtml = '', iconClass = '' }) {
  return `
    <div class="empty-state">
      <span class="empty-icon ${iconClass}">${icon(iconName)}</span>
      <div class="empty-title">${escapeHtml(title)}</div>
      ${text ? `<p class="empty-text">${escapeHtml(text)}</p>` : ''}
      ${actionHtml}
    </div>
  `;
}

function modulePill(module) {
  if (!module.available) return '<span class="pill pill-slate">Phase 2</span>';
  return module.enabled
    ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Enabled</span>'
    : '<span class="pill pill-slate">Disabled</span>';
}

/* -------------------------------------------------------------------------- */
/* Activity items                                                             */
/* -------------------------------------------------------------------------- */
function activityItemHtml(item) {
  const meta = actionMeta(item.category, item.action);
  const categoryClass = safeCategoryClass(item.category);
  return `
    <div class="activity-item">
      <span class="activity-icon cat-${categoryClass}">${icon(meta.icon)}</span>
      <div class="activity-body">
        <div class="activity-title">${escapeHtml(meta.title)}</div>
        ${item.details ? `<div class="activity-details">${escapeHtml(item.details)}</div>` : ''}
        <div class="activity-meta">
          <span>${item.actor_name ? `by ${escapeHtml(item.actor_name)}` : 'Automatic'}</span>
          <span class="meta-dot"></span>
          <span>${escapeHtml(sourceLabel(item.source))}</span>
          <span class="meta-dot"></span>
          <time datetime="${escapeAttr(item.created_at)}" title="${escapeAttr(fullDate(item.created_at))}">${escapeHtml(timeAgo(item.created_at))}</time>
        </div>
      </div>
    </div>
  `;
}

function activityListHtml(items) {
  return `<div class="activity-list">${items.map(activityItemHtml).join('')}</div>`;
}

function logItemHtml(log) {
  const meta = actionMeta(log.category, log.action);
  const categoryClass = safeCategoryClass(log.category);
  const sourceClass = safeSourceClass(log.source);
  return `
    <article class="log-item">
      <span class="log-icon cat-${categoryClass}">${icon(meta.icon)}</span>
      <div class="log-main">
        <div class="log-title-row">
          <span class="log-action">${escapeHtml(meta.title)}</span>
          <span class="pill pill-slate">${escapeHtml(meta.categoryLabel)}</span>
          <span class="source-chip source-${sourceClass}">${escapeHtml(sourceLabel(log.source))}</span>
        </div>
        ${log.details ? `<p class="log-details">${escapeHtml(log.details)}</p>` : ''}
        <div class="log-meta">
          <span>${log.actor_name ? `by ${escapeHtml(log.actor_name)}` : 'Automatic'}</span>
          <span class="meta-dot"></span>
          <time datetime="${escapeAttr(log.created_at)}" title="${escapeAttr(fullDate(log.created_at))}">${escapeHtml(timeAgo(log.created_at))}</time>
        </div>
      </div>
      <time class="log-time" datetime="${escapeAttr(log.created_at)}" title="${escapeAttr(fullDate(log.created_at))}">${escapeHtml(fullDate(log.created_at))}</time>
    </article>
  `;
}

/* -------------------------------------------------------------------------- */
/* Overview                                                                   */
/* -------------------------------------------------------------------------- */
export function renderOverviewPage(data, ctx) {
  const guild = data.guild;
  const stats = data.stats;
  const runtime = data.voice.runtime;
  const voiceConfig = data.voice.config;
  const voiceEnabled = data.voice.module_enabled;
  const user = ctx.user || {};
  const displayName = user.global_name || user.username || 'there';
  const availableModules = data.modules.filter((module) => module.available);
  const plannedCount = data.modules.filter((module) => !module.available).length;
  const connected = Boolean(runtime.connected);
  const reconnecting = Boolean(runtime.reconnecting);
  const signalClass = connected ? 'is-live' : reconnecting ? 'is-reconnecting' : 'is-idle';
  const signalIcon = connected ? 'mic' : reconnecting ? 'refresh' : 'phone-off';
  const signalCaption = connected ? 'Voice connected' : reconnecting ? 'Reconnecting' : 'Voice idle';

  let heroText;
  if (!voiceEnabled) {
    heroText = 'Voice Connect is disabled for this server. Enable it from Server Management whenever you are ready, then set up a default voice channel here.';
  } else if (connected) {
    heroText = `Voice Connect is live${runtime.channel_name ? ` in #${escapeHtml(runtime.channel_name)}` : ''}. Monitor the connection, tune reconnect behaviour and keep everything under control from one place.`;
  } else if (reconnecting) {
    heroText = 'Voice Connect lost its voice session and is retrying automatically. You can follow each attempt in Voice Management.';
  } else {
    heroText = 'Your workspace is ready. Configure a default voice channel, tune automatic recovery and let Voice Connect handle the rest.';
  }

  const voiceLabel = connected ? 'Connected' : reconnecting ? 'Reconnecting' : runtime.desired_connected ? 'Pending' : 'Idle';
  const voiceMeta = connected
    ? `Live in ${runtime.channel_name ? `#${escapeHtml(runtime.channel_name)}` : 'voice'}`
    : reconnecting
      ? `Attempt ${Number(runtime.reconnect_attempt) || 1} of ${Number(voiceConfig.reconnect_max_attempts) || 5}`
      : runtime.desired_connected
        ? 'Waiting for Discord to restore the session'
        : voiceEnabled
          ? 'Run /join or connect from Discord'
          : 'Module is disabled for this server';

  const warnings = (data.warnings || []).map(alertHtml).join('');
  const availableMini = availableModules
    .map((module) => `
      <div class="mini-module">
        <span class="mini-module-icon">${icon(module.icon || 'layers')}</span>
        <div class="mini-module-info">
          <strong>${escapeHtml(module.name)}</strong>
          <span>${module.enabled ? 'Active on this server' : 'Available — switched off'}</span>
        </div>
        ${modulePill(module)}
      </div>
    `)
    .join('');

  const recent = data.recent_activity.length
    ? activityListHtml(data.recent_activity)
    : emptyState({
        iconName: 'activity',
        title: 'No activity yet',
        text: 'Module changes, voice commands and configuration updates will appear here as they happen.',
      });

  const runtimeFootnote = runtime.updated_at
    ? `Runtime state last changed ${escapeHtml(timeAgo(runtime.updated_at))}.`
    : 'No voice session has been recorded for this server yet.';

  return `
    <div class="page">
      ${warnings ? `<div class="alert-list">${warnings}</div>` : ''}

      <section class="card hero-card">
        <div class="hero-copy">
          <div class="hero-badge">
            ${data.bot.online
              ? `<span class="pill pill-green"><span class="status-dot is-online"></span>Bot online</span>`
              : `<span class="pill pill-red"><span class="status-dot is-offline"></span>Bot offline</span>`}
            <span class="pill pill-purple">${escapeHtml(guild.name)}</span>
          </div>
          <h2 class="hero-title">Welcome back, ${escapeHtml(displayName)}.</h2>
          <p class="hero-text">${heroText}</p>
          <div class="hero-actions">
            <a class="btn btn-primary" href="#/voice">${icon('mic')} Configure Voice</a>
            <a class="btn btn-secondary" href="#/server">${icon('layers')} Manage modules</a>
          </div>
          <div class="hero-meta">
            <span>${icon('wifi')} Latency ${data.bot.online ? escapeHtml(formatLatency(data.bot.latency_ms)) : '—'}</span>
            <span>${icon('clock')} Uptime ${escapeHtml(ctx.uptimeLabel || '—')}</span>
            <span>${icon('bot')} Version ${escapeHtml(ctx.appVersion || '0.1.0')}</span>
          </div>
        </div>
        <div class="hero-visual" aria-hidden="true">
          <div class="signal">
            <span class="signal-ring ring-1"></span>
            <span class="signal-ring ring-2"></span>
            <span class="signal-ring ring-3"></span>
            <span class="signal-core ${signalClass}">${icon(signalIcon)}</span>
            <span class="signal-dot"></span>
            <span class="signal-dot dot-two"></span>
            <span class="signal-caption">${signalCaption}</span>
          </div>
        </div>
      </section>

      <section class="stats-grid" aria-label="Server statistics">
        <article class="stat-card tone-purple">
          <div class="stat-top"><span class="stat-label">Members</span><span class="stat-icon">${icon('users')}</span></div>
          <div class="stat-value">${escapeHtml(formatNumber(stats.members))}</div>
          <div class="stat-meta">${escapeHtml(formatNumber(stats.voice_members))} currently in voice channels</div>
        </article>
        <article class="stat-card tone-blue">
          <div class="stat-top"><span class="stat-label">Active modules</span><span class="stat-icon">${icon('layers')}</span></div>
          <div class="stat-value">${escapeHtml(formatNumber(stats.active_modules))}<span class="stat-suffix">/ ${escapeHtml(formatNumber(stats.available_modules))}</span></div>
          <div class="stat-meta">${escapeHtml(formatNumber(stats.planned_modules))} more planned for Phase 2</div>
        </article>
        <article class="stat-card ${connected ? 'tone-green' : reconnecting || runtime.desired_connected ? 'tone-amber' : 'tone-slate'}">
          <div class="stat-top"><span class="stat-label">Voice connection</span><span class="stat-icon">${icon(connected ? 'mic' : reconnecting ? 'refresh' : 'phone-off')}</span></div>
          <div class="stat-value">${escapeHtml(voiceLabel)}</div>
          <div class="stat-meta">${voiceMeta}</div>
        </article>
        <article class="stat-card tone-rose">
          <div class="stat-top"><span class="stat-label">Activity today</span><span class="stat-icon">${icon('activity')}</span></div>
          <div class="stat-value">${escapeHtml(formatNumber(stats.activity_today))}</div>
          <div class="stat-meta">Audit events recorded in this server</div>
        </article>
      </section>

      <div class="overview-grid">
        <div class="stack">
          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-blue">${icon('layers')}</span>
                <div><h3 class="card-title">Module status</h3><p class="card-subtitle">Features enabled for ${escapeHtml(guild.name)}</p></div>
              </div>
              <a class="btn btn-ghost btn-sm" href="#/server">Manage ${icon('arrow-right')}</a>
            </div>
            <div class="mini-module-list">
              ${availableMini}
              ${plannedCount ? `<div class="mini-module"><span class="mini-module-icon">${icon('sparkles')}</span><div class="mini-module-info"><strong>More on the roadmap</strong><span>${plannedCount} modules are planned for future phases.</span></div><span class="pill pill-slate">Phase 2</span></div>` : ''}
            </div>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon">${icon('mic')}</span>
                <div><h3 class="card-title">Voice snapshot</h3><p class="card-subtitle">${voiceEnabled ? 'Live state handled by Voice Connect' : 'Voice Connect is currently disabled'}</p></div>
              </div>
              ${connected
                ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Live</span>'
                : reconnecting
                  ? '<span class="pill pill-amber">Recovering</span>'
                  : '<span class="pill pill-slate">Not connected</span>'}
            </div>
            <div class="overview-voice-grid">
              <div class="overview-voice-item"><span>Channel</span><strong>${runtime.channel_name ? `#${escapeHtml(runtime.channel_name)}` : '—'}</strong></div>
              <div class="overview-voice-item"><span>Desired state</span><strong>${runtime.desired_connected ? 'Connected' : 'Disconnected'}</strong></div>
              <div class="overview-voice-item"><span>Self mute / deafen</span><strong>${runtime.self_mute ? 'Muted' : 'Open'} / ${runtime.self_deafen ? 'Deafened' : 'Listening'}</strong></div>
              <div class="overview-voice-item"><span>Auto reconnect</span><strong>${voiceConfig.auto_reconnect ? `On · ${Number(voiceConfig.reconnect_delay_seconds)}s · ${Number(voiceConfig.reconnect_max_attempts)} tries` : 'Off'}</strong></div>
            </div>
            <p class="runtime-footnote">${runtimeFootnote} <a href="#/voice" class="text-link">Open Voice Management</a></p>
          </section>
        </div>

        <div class="stack">
          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-green">${icon('activity')}</span>
                <div><h3 class="card-title">Recent activity</h3><p class="card-subtitle">The latest changes in this server</p></div>
              </div>
              <a class="btn btn-ghost btn-sm" href="#/logs">View all ${icon('arrow-right')}</a>
            </div>
            ${recent}
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-amber">${icon('sparkles')}</span>
                <div><h3 class="card-title">Quick actions</h3><p class="card-subtitle">Jump straight to common tasks</p></div>
              </div>
            </div>
            <div class="quick-actions">
              <a class="quick-action" href="#/voice"><span class="quick-icon">${icon('mic')}</span><span>Configure Voice Connect</span><span class="quick-arrow">${icon('arrow-right')}</span></a>
              <a class="quick-action" href="#/server"><span class="quick-icon">${icon('layers')}</span><span>Enable or pause modules</span><span class="quick-arrow">${icon('arrow-right')}</span></a>
              <a class="quick-action" href="#/logs"><span class="quick-icon">${icon('scroll')}</span><span>Review server activity</span><span class="quick-arrow">${icon('arrow-right')}</span></a>
              <a class="quick-action" href="#/settings"><span class="quick-icon">${icon('settings')}</span><span>Inspect bot diagnostics</span><span class="quick-arrow">${icon('arrow-right')}</span></a>
            </div>
          </section>
        </div>
      </div>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Server management                                                          */
/* -------------------------------------------------------------------------- */
function moduleCardHtml(module) {
  const available = Boolean(module.available);
  const enabled = Boolean(module.enabled);
  const tags = (module.features || []).map((feature) => `<span class="tag">${escapeHtml(feature)}</span>`).join('');
  const switchMarkup = available
    ? `<button type="button" class="switch" role="switch" aria-checked="${enabled}" aria-label="${enabled ? 'Disable' : 'Enable'} ${escapeAttr(module.name)}" data-action="toggle-module" data-module="${escapeAttr(module.key)}" data-enabled="${enabled}"><span class="switch-track"><span class="switch-thumb"></span></span></button>`
    : `<button type="button" class="switch" role="switch" aria-checked="false" disabled aria-label="${escapeAttr(module.name)} is planned for a future phase"><span class="switch-track"><span class="switch-thumb"></span></span></button>`;
  const footLabel = available
    ? `<strong>${enabled ? 'Enabled for this server' : 'Disabled for this server'}</strong><span>${enabled ? 'Commands and listeners are active.' : 'Turn on to activate this module.'}</span>`
    : '<strong>Planned for Phase 2</strong><span>Architecture ready — implementation comes next.</span>';
  return `
    <article class="module-card ${available ? 'is-available' : 'is-planned'}" data-module-card="${escapeAttr(module.key)}">
      <div class="module-top">
        <div class="module-head">
          <span class="module-icon">${icon(module.icon || 'layers')}</span>
          <div>
            <h3 class="module-name">${escapeHtml(module.name)}</h3>
            <p class="module-version">${available ? `v${escapeHtml(module.version || '0.1.0')}` : 'Future phase'}</p>
          </div>
        </div>
        ${modulePill(module)}
      </div>
      <p class="module-desc">${escapeHtml(module.description || '')}</p>
      <div class="module-tags">${tags}</div>
      <div class="module-foot">
        <div class="module-foot-label">${footLabel}</div>
        ${switchMarkup}
      </div>
    </article>
  `;
}

export function renderServerPage(data) {
  const guild = data.guild;
  const modules = data.modules || [];
  const available = modules.filter((module) => module.available);
  const planned = modules.filter((module) => !module.available);
  const voiceModule = modules.find((module) => module.key === 'voiceconnect');
  const access = guild.access || {};
  const accessLabel = access.administrator ? 'Administrator' : 'Server Manager';

  const architecture = [
    { icon: 'layers', title: 'Independent modules', text: 'Each feature is a self-contained cog with its own commands, listeners and settings.' },
    { icon: 'database', title: 'Per-server storage', text: 'SQLite keeps configuration and runtime state separated by Discord server ID.' },
    { icon: 'lock', title: 'Protected changes', text: 'Every dashboard change is authorized, CSRF protected and written to the audit trail.' },
    { icon: 'refresh', title: 'Ready for Phase 2', text: 'New modules plug into the same loader, database and dashboard without rewrites.' },
  ]
    .map((item) => `<div class="architecture-item"><span class="arch-icon">${icon(item.icon)}</span><div><strong>${item.title}</strong><span>${item.text}</span></div></div>`)
    .join('');

  return `
    <div class="page">
      ${pageHead(
        'Server Management',
        `Control which modules are active on ${escapeHtml(guild.name)} and review how the modular system is wired together.`,
        `<span class="pill pill-purple">${icon('shield')} ${escapeHtml(accessLabel)}</span>`,
      )}

      <section class="card identity-card">
        <div class="identity-head">
          ${guildAvatarHtml(guild)}
          <div class="identity-info">
            <h2>${escapeHtml(guild.name)}</h2>
            <div class="identity-sub">
              <span class="pill pill-purple">${icon('bot')} Bot present</span>
              ${voiceModule && voiceModule.enabled
                ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Voice Connect enabled</span>'
                : '<span class="pill pill-slate">Voice Connect disabled</span>'}
              <button class="copy-id" type="button" data-action="copy" data-copy="${escapeAttr(guild.id)}" title="Copy server ID">${icon('copy')} ${escapeHtml(guild.id)}</button>
            </div>
          </div>
        </div>
        <div class="identity-meta">
          <div class="meta-item">
            <span class="meta-label">Owner</span>
            <span class="meta-value">${icon('crown')} ${escapeHtml(guild.owner_name || 'Unknown')}</span>
          </div>
          <div class="meta-item">
            <span class="meta-label">Members</span>
            <span class="meta-value">${icon('users')} ${escapeHtml(formatNumber(guild.member_count))}</span>
          </div>
          <div class="meta-item">
            <span class="meta-label">Channels</span>
            <span class="meta-value">${icon('hash')} ${escapeHtml(formatNumber(guild.channels ? guild.channels.total : 0))} total</span>
          </div>
          <div class="meta-item">
            <span class="meta-label">Created</span>
            <span class="meta-value" title="${escapeAttr(fullDate(guild.created_at))}">${icon('calendar')} ${escapeHtml(shortDate(guild.created_at))}</span>
          </div>
        </div>
        <p class="runtime-footnote">${guild.channels ? `${escapeHtml(formatNumber(guild.channels.text))} text channels · ${escapeHtml(formatNumber(guild.channels.voice))} voice channels · ${escapeHtml(formatNumber(guild.roles_count))} roles.` : ''}${guild.joined_at ? ` Bot joined ${escapeHtml(shortDate(guild.joined_at))}.` : ''}</p>
      </section>

      <div class="section-title-row">
        <div>
          <h3 class="section-title">Modules</h3>
          <p class="section-sub">${available.length} available now · ${planned.length} planned. Changes take effect immediately for this server.</p>
        </div>
        <span class="pill pill-blue">${icon('layers')} ${escapeHtml(String(available.filter((module) => module.enabled).length))} active / ${escapeHtml(String(available.length))} available</span>
      </div>

      <div class="module-grid">
        ${modules.map(moduleCardHtml).join('')}
      </div>

      <section class="card">
        <div class="card-header">
          <div class="card-heading">
            <span class="card-icon tone-blue">${icon('layers')}</span>
            <div><h3 class="card-title">Built to grow without rewrites</h3><p class="card-subtitle">How every current and future module fits into the system</p></div>
          </div>
        </div>
        <div class="architecture-grid">${architecture}</div>
      </section>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Voice management                                                           */
/* -------------------------------------------------------------------------- */
export function voiceModuleBannerHtml(moduleEnabled) {
  if (moduleEnabled) {
    return `
      <div class="banner banner-info">
        <span class="banner-icon">${icon('info')}</span>
        <div class="banner-text"><strong>Voice Connect is active.</strong> Slash commands are available to members with Manage Server, and every response is ephemeral.</div>
      </div>
    `;
  }
  return `
    <div class="banner">
      <span class="banner-icon">${icon('alert')}</span>
      <div class="banner-text"><strong>Voice Connect is disabled for this server.</strong> The /join and /voice-status commands will refuse to run until the module is enabled.</div>
      <a class="btn btn-secondary btn-sm" href="#/server">Open Server Management</a>
    </div>
  `;
}

export function voiceRuntimeInner(runtime, config) {
  const connected = Boolean(runtime.connected);
  const reconnecting = Boolean(runtime.reconnecting);
  const desired = Boolean(runtime.desired_connected);
  const maxAttempts = Number(config.reconnect_max_attempts) || 5;

  let orbClass = '';
  let orbIcon = 'phone-off';
  let title = 'Not connected';
  let line = 'The bot is not in a voice channel right now.';
  let statePill = '<span class="pill pill-slate">Idle</span>';

  if (connected) {
    orbClass = 'is-connected';
    orbIcon = 'mic';
    title = 'Connected to voice';
    line = runtime.channel_name ? `Live in #${escapeHtml(runtime.channel_name)}` : 'Live in a voice channel';
    statePill = '<span class="pill pill-green"><span class="status-dot is-online"></span>Live</span>';
  } else if (reconnecting) {
    orbClass = 'is-reconnecting';
    orbIcon = 'refresh';
    title = 'Reconnecting…';
    line = runtime.channel_name
      ? `Recovering #${escapeHtml(runtime.channel_name)}`
      : 'Restoring the voice connection automatically.';
    statePill = `<span class="pill pill-amber">Attempt ${escapeHtml(String(Number(runtime.reconnect_attempt) || 1))} / ${escapeHtml(String(maxAttempts))}</span>`;
  } else if (desired) {
    orbClass = 'is-reconnecting';
    orbIcon = 'wifi-off';
    title = 'Connection pending';
    line = 'The bot should be connected, but Discord does not show an active voice session yet. Recovery will start automatically.';
    statePill = '<span class="pill pill-amber">Waiting</span>';
  }

  const error = runtime.last_reconnect_error
    ? `<div class="alert alert-warning runtime-error"><span class="alert-icon">${icon('alert')}</span><div><strong>Last reconnect issue</strong><p>${escapeHtml(runtime.last_reconnect_error)}</p></div></div>`
    : '';

  return `
    <div class="runtime-head">
      <span class="runtime-orb ${orbClass}">${icon(orbIcon)}</span>
      <div>
        <h3 class="runtime-title">${title}</h3>
        <p class="runtime-channel">${line}</p>
      </div>
      <div class="runtime-state">${statePill}</div>
    </div>
    <div class="runtime-grid">
      <div class="runtime-item"><span class="runtime-label">Latency</span><span class="runtime-value">${connected ? escapeHtml(formatLatency(runtime.latency_ms)) : '—'}</span></div>
      <div class="runtime-item"><span class="runtime-label">Desired state</span><span class="runtime-value ${desired ? 'ok' : 'off'}">${desired ? 'Connected' : 'Disconnected'}</span></div>
      <div class="runtime-item"><span class="runtime-label">Self mute</span><span class="runtime-value ${runtime.self_mute ? 'warn' : ''}">${runtime.self_mute ? 'Muted' : 'Unmuted'}</span></div>
      <div class="runtime-item"><span class="runtime-label">Self deafen</span><span class="runtime-value ${runtime.self_deafen ? 'warn' : ''}">${runtime.self_deafen ? 'Deafened' : 'Listening'}</span></div>
      <div class="runtime-item"><span class="runtime-label">Server mute</span><span class="runtime-value ${runtime.server_mute ? 'warn' : 'off'}">${runtime.server_mute ? 'Muted by server' : 'No'}</span></div>
      <div class="runtime-item"><span class="runtime-label">Auto reconnect</span><span class="runtime-value ${config.auto_reconnect ? 'ok' : 'off'}">${config.auto_reconnect ? `On · ${Number(config.reconnect_delay_seconds)}s` : 'Off'}</span></div>
      ${reconnecting ? `<div class="runtime-item"><span class="runtime-label">Reconnect attempt</span><span class="runtime-value warn">${escapeHtml(String(Number(runtime.reconnect_attempt) || 1))} / ${escapeHtml(String(maxAttempts))}</span></div>` : ''}
    </div>
    ${error}
    <p class="runtime-footnote">${runtime.updated_at ? `Runtime state changed ${escapeHtml(timeAgo(runtime.updated_at))}. ` : ''}The runtime panel refreshes automatically while this page is open.</p>
  `;
}

function channelDisplayName(guild, channelId) {
  if (!channelId) return null;
  const suffix = String(channelId).slice(-4);
  return `Deleted channel (…${suffix})`;
}

export function voiceChannelPreviewHtml(channelId, data) {
  if (!channelId) {
    return '<div class="field-hint">With no default saved, <code>/join</code> uses the voice channel you are standing in. Pass the channel option to target a different one.</div>';
  }
  const channel = data.channels.find((item) => item.id === String(channelId));
  if (!channel) {
    return `<div class="alert alert-warning"><span class="alert-icon">${icon('alert')}</span><div><strong>This channel no longer exists</strong><p>Choose another voice channel or select “No default” and save.</p></div></div>`;
  }
  const p = channel.permissions || {};
  const check = (ok, label) => `<span class="perm-check ${ok ? 'ok' : 'bad'}">${icon(ok ? 'check' : 'x')} ${escapeHtml(label)}</span>`;
  const allOk = p.usable;
  return `
    <div class="permission-checks">
      ${check(p.view_channel, 'View Channel')}
      ${check(p.connect, 'Connect')}
      ${check(p.speak, 'Speak')}
      ${allOk ? '<span class="perm-check ok">Ready for Voice Connect</span>' : '<span class="perm-check bad">Fix permissions in Discord</span>'}
    </div>
  `;
}

function voiceFormHtml(data) {
  const config = data.config;
  const selectedId = config.default_channel_id ? String(config.default_channel_id) : '';
  const defaultMissing = Boolean(selectedId) && !data.default_channel_available;

  const options = [
    `<option value="" ${!selectedId ? 'selected' : ''}>No default — use the channel I am in</option>`,
  ];
  if (defaultMissing) {
    options.push(
      `<option value="${escapeAttr(selectedId)}" selected>${escapeHtml(channelDisplayName(null, selectedId))} — needs attention</option>`,
    );
  }
  data.channels.forEach((channel) => {
    const prefix = channel.category ? `${channel.category} / ` : '';
    const members = `${channel.member_count} in channel`;
    const access = channel.permissions.usable ? '' : ' · missing permissions';
    const selected = !defaultMissing && selectedId === channel.id ? 'selected' : '';
    options.push(
      `<option value="${escapeAttr(channel.id)}" ${selected}>${escapeHtml(`${prefix}#${channel.name} · ${members}${access}`)}</option>`,
    );
  });

  return `
    <form id="voice-form" class="voice-form" autocomplete="off">
      <div class="voice-form-section">
        <div class="voice-form-section-title">${icon('hash')} Default channel</div>
        <div class="field">
          <label class="field-label" for="voice-default-channel">Voice channel to use for <code>/join</code> and restores</label>
          <div class="select-wrap">
            <select id="voice-default-channel" name="defaultChannel" class="select">
              ${options.join('')}
            </select>
            <span class="select-chevron">${icon('chevron-down')}</span>
          </div>
          <div id="channel-permission-preview">${voiceChannelPreviewHtml(selectedId, data)}</div>
          <p class="field-hint">The channel may be empty. If it is deleted later, the dashboard and bot will flag it until you choose a new one.</p>
        </div>
      </div>

      <div class="voice-form-section">
        <div class="voice-form-section-title">${icon('refresh')} Automatic recovery</div>
        <div class="toggle-list">
          <div class="toggle-row">
            <div class="toggle-copy">
              <div class="toggle-title">${icon('wifi')} Auto reconnect</div>
              <div class="toggle-desc">Restore the voice session after an unexpected disconnect, channel deletion or bot restart.</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="voice-auto-reconnect" name="autoReconnect" ${config.auto_reconnect ? 'checked' : ''} aria-label="Auto reconnect">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
        </div>
        <div class="form-grid" style="margin-top: 14px;">
          <div class="field">
            <label class="field-label" for="voice-reconnect-delay">Reconnect delay</label>
            <div class="input-wrap">
              <input class="input" type="number" id="voice-reconnect-delay" name="reconnectDelay" min="1" max="60" step="1" required inputmode="numeric" value="${escapeAttr(String(Number(config.reconnect_delay_seconds) || 5))}">
              <span class="input-suffix">seconds</span>
            </div>
            <p class="field-hint">Wait time before each reconnect attempt (1–60).</p>
          </div>
          <div class="field">
            <label class="field-label" for="voice-reconnect-attempts">Max attempts</label>
            <div class="input-wrap">
              <input class="input" type="number" id="voice-reconnect-attempts" name="reconnectMaxAttempts" min="1" max="10" step="1" required inputmode="numeric" value="${escapeAttr(String(Number(config.reconnect_max_attempts) || 5))}">
              <span class="input-suffix">tries</span>
            </div>
            <p class="field-hint">How many times to retry before stopping (1–10).</p>
          </div>
        </div>
      </div>

      <div class="voice-form-section">
        <div class="voice-form-section-title">${icon('mic')} Defaults for new connections</div>
        <div class="toggle-list">
          <div class="toggle-row">
            <div class="toggle-copy">
              <div class="toggle-title">${icon('mic-off')} Start self-muted</div>
              <div class="toggle-desc">Join voice with the microphone muted. You can still run <code>/unmute</code> at any time.</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="voice-default-mute" name="defaultMute" ${config.default_mute ? 'checked' : ''} aria-label="Start self-muted">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
          <div class="toggle-row">
            <div class="toggle-copy">
              <div class="toggle-title">${icon('headphones')} Start self-deafened</div>
              <div class="toggle-desc">Join voice with audio output disabled. You can still run <code>/undeafen</code> at any time.</div>
            </div>
            <label class="switch">
              <input type="checkbox" id="voice-default-deafen" name="defaultDeafen" ${config.default_deafen ? 'checked' : ''} aria-label="Start self-deafened">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
        </div>
      </div>

      <div class="form-actions">
        <p class="form-note" id="voice-form-note">Changes apply to future joins, reconnects and restores. Saving does not move an active connection.</p>
        <button class="btn btn-secondary" type="button" id="voice-reset-button" data-action="reset-voice">${icon('rotate-ccw')} Reset</button>
        <button class="btn btn-primary" type="submit" id="voice-save-button">${icon('save')} Save changes</button>
      </div>
    </form>
  `;
}

function voiceChannelsHtml(channels, defaultId) {
  if (!channels.length) {
    return '<div class="channel-empty">No voice channels exist in this server yet. Create one in Discord, then refresh this page.</div>';
  }
  return `
    <div class="channel-list">
      ${channels
        .map((channel) => {
          const isDefault = defaultId && channel.id === String(defaultId);
          const usable = channel.permissions.usable;
          const metaBits = [];
          if (channel.category) metaBits.push(channel.category);
          metaBits.push(`${channel.member_count} in channel`);
          if (channel.user_limit > 0) metaBits.push(`limit ${channel.user_limit}`);
          const pills = [];
          if (isDefault) pills.push('<span class="pill pill-purple">Default</span>');
          pills.push(usable ? '<span class="pill pill-green">Bot can join</span>' : '<span class="pill pill-red">Missing perms</span>');
          return `
            <div class="channel-item">
              <span class="channel-icon">${icon('volume-2')}</span>
              <div class="channel-info">
                <strong>#${escapeHtml(channel.name)}</strong>
                <span class="channel-meta">${escapeHtml(metaBits.join(' · '))}</span>
              </div>
              <div class="channel-pills">${pills.join('')}</div>
            </div>
          `;
        })
        .join('')}
    </div>
  `;
}

export function renderVoicePage(data) {
  const runtime = data.runtime;
  const config = data.config;
  const commands = VOICE_COMMANDS.map(
    (command) => `<div class="command-item"><span class="command-code">${escapeHtml(command.code)}</span><span class="command-desc">${escapeHtml(command.desc)}</span></div>`,
  ).join('');

  return `
    <div class="page">
      ${pageHead(
        'Voice Management',
        'Configure where Voice Connect lives, how it recovers and how it joins. Commands stay in Discord — this page controls the behaviour behind them.',
        `<button class="btn btn-secondary btn-sm" type="button" data-action="refresh-voice">${icon('refresh')} Refresh status</button>`,
      )}

      <div id="voice-module-banner">${voiceModuleBannerHtml(data.module_enabled)}</div>

      <div class="voice-top">
        <section class="card runtime-card" id="voice-runtime-panel" aria-live="polite">
          ${voiceRuntimeInner(runtime, config)}
        </section>

        <section class="card">
          <div class="card-header">
            <div class="card-heading">
              <span class="card-icon tone-blue">${icon('terminal')}</span>
              <div><h3 class="card-title">Slash commands</h3><p class="card-subtitle">Available in Discord to members with Manage Server</p></div>
            </div>
          </div>
          <div class="command-list">${commands}</div>
          <div class="command-note">${icon('lock')} Every response is ephemeral, so connection details never clutter your channels. The bot needs View Channel, Connect and Speak in the target channel.</div>
        </section>
      </div>

      <div class="voice-config-grid">
        <section class="card">
          <div class="card-header">
            <div class="card-heading">
              <span class="card-icon">${icon('settings')}</span>
              <div><h3 class="card-title">Voice Connect configuration</h3><p class="card-subtitle">${config.updated_at ? `Last saved ${escapeHtml(timeAgo(config.updated_at))}` : 'Using default settings'} · stored per server</p></div>
            </div>
            <span class="pill ${data.module_enabled ? 'pill-green' : 'pill-slate'}">${data.module_enabled ? 'Module enabled' : 'Module disabled'}</span>
          </div>
          ${voiceFormHtml(data)}
        </section>

        <div class="stack">
          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-green">${icon('volume-2')}</span>
                <div><h3 class="card-title">Voice channels</h3><p class="card-subtitle">${escapeHtml(String(data.channels.length))} channel${data.channels.length === 1 ? '' : 's'} in ${escapeHtml(data.guild ? data.guild.name : 'this server')}</p></div>
              </div>
            </div>
            ${voiceChannelsHtml(data.channels, config.default_channel_id)}
            <p class="runtime-footnote">Member counts refresh when this page reloads. “Bot can join” is based on the bot's channel permissions right now.</p>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-amber">${icon('info')}</span>
                <div><h3 class="card-title">How /join chooses a channel</h3><p class="card-subtitle">Predictable behaviour every time</p></div>
              </div>
            </div>
            <div class="quick-actions">
              <div class="quick-action"><span class="quick-icon">1</span><span>The channel passed to <code>/join</code>, if you provide one.</span></div>
              <div class="quick-action"><span class="quick-icon">2</span><span>The default channel saved on this page.</span></div>
              <div class="quick-action"><span class="quick-icon">3</span><span>The voice channel you are currently standing in.</span></div>
            </div>
            <p class="runtime-footnote">If a saved default channel disappears, Voice Connect reports the problem instead of silently guessing. Reconnects fall back to the new default when available.</p>
          </section>
        </div>
      </div>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Planned modules                                                            */
/* -------------------------------------------------------------------------- */
export function renderPlannedPage(routeKey) {
  const meta = PLANNED_PAGES[routeKey];
  if (!meta) return '';
  const features = meta.features
    .map((feature) => `<div class="roadmap-item">${icon('sparkles')}<span>${escapeHtml(feature)}</span></div>`)
    .join('');
  const architecture = [
    { icon: 'layers', title: 'Module loader', text: 'Registered extension with isolated setup, teardown and error handling.' },
    { icon: 'database', title: 'Guild-scoped SQLite', text: 'Additive migrations keep every server config and all existing data intact.' },
    { icon: 'settings', title: 'Dashboard-ready API', text: 'Validated endpoints, permission checks and CSRF protection come standard.' },
    { icon: 'activity', title: 'Audit trail', text: 'Settings changes feed the same activity history you already see in Server Logs.' },
  ]
    .map((item) => `<div class="architecture-item"><span class="arch-icon">${icon(item.icon)}</span><div><strong>${item.title}</strong><span>${item.text}</span></div></div>`)
    .join('');

  return `
    <div class="page">
      ${pageHead(
        meta.title,
        'Planned for a future phase. The modular architecture is ready for this feature, but it is not implemented in Phase 1.',
        '<span class="pill pill-blue">Phase 2</span>',
      )}

      <section class="card planned-card">
        <div class="planned-visual" aria-hidden="true">
          <div class="planned-orb-wrap">
            <span class="planned-ring r1"></span>
            <span class="planned-ring r2"></span>
            <span class="planned-orb">${icon(meta.icon)}</span>
            <span class="planned-chip chip-one">${icon('check')} ${escapeHtml(meta.chipOne)}</span>
            <span class="planned-chip chip-two">${icon('check')} ${escapeHtml(meta.chipTwo)}</span>
          </div>
        </div>
        <div class="planned-content">
          <span class="pill pill-purple">${icon('sparkles')} Planned module</span>
          <h2>${escapeHtml(meta.tagline)}</h2>
          <p class="planned-text">${escapeHtml(meta.description)}</p>
          <div class="roadmap-grid">${features}</div>
          <div class="alert alert-info">
            <span class="alert-icon">${icon('info')}</span>
            <div><strong>Nothing is saved from this page yet.</strong><p>Phase 1 includes the core platform and Voice Connect only. This module will ship with its own slash commands, database migration and dashboard controls.</p></div>
          </div>
          <div class="hero-actions">
            <a class="btn btn-primary" href="#/voice">${icon('mic')} Explore Voice Connect</a>
            <a class="btn btn-secondary" href="#/overview">${icon('grid')} Back to Overview</a>
          </div>
        </div>
      </section>

      <section>
        <div class="phase-strip">
          <div class="phase-step is-done">
            <span class="phase-label">${icon('check')} Phase 1 · Complete</span>
            <strong>Core platform + Voice Connect</strong>
            <span class="phase-desc">Bot, database migrations, module loader, secure dashboard and the first production module.</span>
          </div>
          <div class="phase-step is-now">
            <span class="phase-label">${icon('play')} Phase 2 · Up next</span>
            <strong>${escapeHtml(meta.title)} and the module suite</strong>
            <span class="phase-desc">Each module arrives independently with its own schema migration, commands and settings page.</span>
          </div>
          <div class="phase-step">
            <span class="phase-label">${icon('sparkles')} Phase 3 · Continuous</span>
            <strong>Ongoing feature releases</strong>
            <span class="phase-desc">New capabilities plug into the same loader, API and audit trail without rewrites.</span>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div class="card-heading">
            <span class="card-icon tone-blue">${icon('layers')}</span>
            <div><h3 class="card-title">Architecture already in place</h3><p class="card-subtitle">What ${escapeHtml(meta.title)} inherits from the Phase 1 foundation</p></div>
          </div>
        </div>
        <div class="architecture-grid">${architecture}</div>
      </section>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Server logs                                                                */
/* -------------------------------------------------------------------------- */
export function logsCountText(logs) {
  const count = logs.items.length;
  return `<strong>${escapeHtml(formatNumber(count))}</strong> event${count === 1 ? '' : 's'} shown`;
}

export function logsListHtml(logs) {
  if (!logs.items.length) {
    if (logs.error && !logs.loading) {
      return `
        <div class="card">
          ${emptyState({
            iconName: 'alert',
            iconClass: 'is-error',
            title: 'Could not load server activity',
            text: logs.error,
            actionHtml: `<button class="btn btn-primary" type="button" data-action="refresh-logs">${icon('refresh')} Try again</button>`,
          })}
        </div>
      `;
    }
    return `
      <div class="card">
        ${emptyState({
          iconName: 'scroll',
          title: logs.loading ? 'Loading activity…' : 'No activity found',
          text: logs.loading
            ? 'Fetching the audit trail for this server.'
            : logs.category
              ? 'No events in this category yet. Try another filter or wait for the next change.'
              : 'When modules are toggled, settings change or voice commands run, the events will appear here.',
        })}
      </div>
    `;
  }
  const items = logs.items.map(logItemHtml).join('');
  const busy = logs.loadingMore || logs.loading;
  const more = logs.hasMore
    ? `<div class="load-more-wrap"><button class="btn btn-secondary${busy ? ' is-loading' : ''}" type="button" data-action="load-more-logs" ${busy ? 'disabled' : ''}>${busy ? '<span class="btn-spinner" aria-hidden="true"></span><span>Loading…</span>' : `${icon('chevron-down')} Load older activity`}</button></div>`
    : '';
  return `<div class="logs-list">${items}</div>${more}`;
}

export function renderLogsPage(logs) {
  const options = CATEGORY_FILTERS.map((item) => {
    const selected = logs.category === item.value ? 'selected' : '';
    return `<option value="${escapeAttr(item.value)}" ${selected}>${escapeHtml(item.label)}</option>`;
  }).join('');
  return `
    <div class="page">
      ${pageHead(
        'Server Logs',
        'A complete audit trail of dashboard changes, module toggles, voice actions and server events. Discord event log channels arrive with the Logs module in Phase 2.',
        '<span class="pill pill-purple">' + icon('scroll') + ' Audit activity</span>',
      )}

      <section class="card logs-toolbar">
        <div class="logs-filter">
          <div class="select-wrap">
            <select id="logs-category" class="select" aria-label="Filter activity by category">
              ${options}
            </select>
            <span class="select-chevron">${icon('chevron-down')}</span>
          </div>
          <button class="btn btn-secondary btn-sm" type="button" data-action="refresh-logs">${icon('refresh')} Refresh</button>
        </div>
        <span id="logs-count" class="logs-count">${logsCountText(logs)}</span>
      </section>

      <div id="logs-container">${logsListHtml(logs)}</div>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Bot settings                                                               */
/* -------------------------------------------------------------------------- */
export function renderSettingsPage(data, prefs, ctx) {
  const runtime = data.runtime || {};
  const botUser = runtime.user || null;
  const botName = botUser ? botUser.global_name || botUser.username : 'Bot account';
  const diagnostics = data.diagnostics || {};
  const sync = diagnostics.command_sync || runtime.command_sync || {};
  const permissions = data.permissions || {};
  const permissionRows = Object.entries(permissions)
    .filter(([key]) => key !== 'meets_phase1')
    .map(([, item]) => `
      <div class="perm-row ${item.granted ? 'ok' : 'bad'}">
        <span class="perm-mark">${icon(item.granted ? 'check' : 'x')}</span>
        <span>${escapeHtml(item.label || 'Permission')}</span>
      </div>
    `)
    .join('');

  const commands = (data.commands || []).length
    ? `<div class="command-grid">${data.commands
        .map((command) => `<div class="command-tile"><code>/${escapeHtml(command.name)}</code><p>${escapeHtml(command.description || 'Slash command')}</p></div>`)
        .join('')}</div>`
    : emptyState({ iconName: 'terminal', title: 'No commands registered', text: 'The bot may still be starting or command sync is disabled.' });

  const syncPill = sync.ok === true
    ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Synced</span>'
    : sync.ok === false
      ? '<span class="pill pill-red">Failed</span>'
      : '<span class="pill pill-slate">Not synced</span>';

  const backupAt = diagnostics.last_backup_at
    ? `${escapeHtml(timeAgo(diagnostics.last_backup_at))} · ${escapeHtml(fullDate(diagnostics.last_backup_at))}`
    : 'No backup recorded yet';
  const backupFile = diagnostics.last_backup_file
    ? escapeHtml(diagnostics.last_backup_file)
    : 'A backup is created on startup and on the configured schedule.';
  const backupInterval = Number(diagnostics.backup_interval_hours ?? 24);
  const backupKeep = Number(diagnostics.backup_keep ?? 14);
  const oauthConfigured = Boolean(diagnostics.oauth_configured);
  const autoRefresh = prefs.autoRefresh !== false;
  const refreshInterval = Number(prefs.refreshInterval) || 15;

  return `
    <div class="page">
      ${pageHead(
        'Bot Settings',
        'Diagnostics, registered slash commands, permissions and browser preferences for this workspace. Sensitive values are never shown here.',
        `<button class="btn btn-secondary btn-sm" type="button" data-action="copy-diagnostics">${icon('copy')} Copy diagnostics</button>`,
      )}

      <div class="settings-grid">
        <div class="stack">
          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                ${botUser ? avatarHtml(botName, botUser.avatar_url, 'lg') : `<span class="avatar avatar-lg">${icon('bot')}</span>`}
                <div class="profile-info">
                  <h3>${escapeHtml(botName)}</h3>
                  <p>${botUser ? `@${escapeHtml(botUser.username)} · Discord bot account` : 'Discord bot is not connected right now'}</p>
                </div>
              </div>
              ${runtime.online
                ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Online</span>'
                : '<span class="pill pill-red"><span class="status-dot is-offline"></span>Offline</span>'}
            </div>
            <div class="diagnostic-grid">
              <div class="diagnostic-item"><span class="diag-label">Latency</span><span class="diag-value">${runtime.online ? escapeHtml(formatLatency(runtime.latency_ms)) : '—'}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Uptime</span><span class="diag-value">${escapeHtml(formatDuration(runtime.uptime_seconds))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Discord servers</span><span class="diag-value">${escapeHtml(formatNumber(runtime.guild_count))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Bot version</span><span class="diag-value">v${escapeHtml(String(runtime.version || ctx.appVersion || '0.1.0'))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">discord.py</span><span class="diag-value mono">${escapeHtml(String(diagnostics.discord_py_version || '—'))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Python</span><span class="diag-value mono">${escapeHtml(String(diagnostics.python_version || '—'))}</span></div>
            </div>
            <p class="runtime-footnote">${runtime.ready_at ? `Online since ${escapeHtml(fullDate(runtime.ready_at))}. ` : ''}Process started ${escapeHtml(fullDate(runtime.started_at))}.</p>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-blue">${icon('terminal')}</span>
                <div><h3 class="card-title">Registered slash commands</h3><p class="card-subtitle">${escapeHtml(String((data.commands || []).length))} command${(data.commands || []).length === 1 ? '' : 's'} visible in this server</p></div>
              </div>
              ${syncPill}
            </div>
            ${commands}
            <div class="alert alert-${sync.ok === false ? 'warning' : 'info'}" style="margin-top: 14px;">
              <span class="alert-icon">${icon(sync.ok === false ? 'alert' : 'info')}</span>
              <div><strong>Command sync</strong><p>${escapeHtml(sync.message || 'Command sync information is not available.')}${sync.at ? ` Last run ${escapeHtml(fullDate(sync.at))}.` : ''}</p></div>
            </div>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon ${permissions.meets_phase1 ? 'tone-green' : 'tone-amber'}">${icon('shield-check')}</span>
                <div><h3 class="card-title">Bot permissions in this server</h3><p class="card-subtitle">What the bot's role can currently do here</p></div>
              </div>
              ${permissions.meets_phase1
                ? '<span class="pill pill-green"><span class="status-dot is-online"></span>Phase 1 ready</span>'
                : '<span class="pill pill-amber">Needs attention</span>'}
            </div>
            <div class="perm-list">${permissionRows}</div>
            <p class="runtime-footnote">Voice Connect needs View Channels, Connect and Speak in the channels it uses. Send Messages, Embed Links and Read Message History support slash-command responses. Channel overrides can change these results.</p>
          </section>
        </div>

        <div class="stack">
          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon">${icon('settings')}</span>
                <div><h3 class="card-title">Dashboard preferences</h3><p class="card-subtitle">Stored privately in this browser only</p></div>
              </div>
            </div>
            <div class="pref-row">
              <div class="pref-copy"><strong>Live updates</strong><span>Refresh bot status and live page data without reloading.</span></div>
              <label class="switch">
                <input type="checkbox" id="pref-auto-refresh" data-pref="autoRefresh" ${autoRefresh ? 'checked' : ''} aria-label="Enable live updates">
                <span class="switch-track"><span class="switch-thumb"></span></span>
              </label>
            </div>
            <div class="pref-row">
              <div class="pref-copy"><strong>Refresh interval</strong><span>How often live data is refreshed while this tab is visible.</span></div>
              <div class="select-wrap">
                <select id="pref-refresh-interval" class="select" data-pref="refreshInterval" aria-label="Refresh interval" ${autoRefresh ? '' : 'disabled'}>
                  <option value="15" ${refreshInterval === 15 ? 'selected' : ''}>15 seconds</option>
                  <option value="30" ${refreshInterval === 30 ? 'selected' : ''}>30 seconds</option>
                  <option value="60" ${refreshInterval === 60 ? 'selected' : ''}>60 seconds</option>
                </select>
                <span class="select-chevron">${icon('chevron-down')}</span>
              </div>
            </div>
            <p class="runtime-footnote">Preferences reset when browser storage is cleared. Server configuration always lives in SQLite, not in the browser.</p>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-green">${icon('database')}</span>
                <div><h3 class="card-title">Database &amp; backups</h3><p class="card-subtitle">SQLite storage health for the whole app</p></div>
              </div>
            </div>
            <div class="diagnostic-grid">
              <div class="diagnostic-item"><span class="diag-label">Schema version</span><span class="diag-value">v${escapeHtml(String(diagnostics.database_schema_version ?? 0))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Database size</span><span class="diag-value">${escapeHtml(formatBytes(diagnostics.database_size_bytes))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Last backup</span><span class="diag-value" title="${escapeAttr(backupAt)}">${escapeHtml(diagnostics.last_backup_at ? timeAgo(diagnostics.last_backup_at) : 'Not yet')}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Backup retention</span><span class="diag-value">${backupInterval > 0 ? `Every ${escapeHtml(String(backupInterval))}h · keep ${escapeHtml(String(backupKeep))}` : 'Automatic backups off'}</span></div>
            </div>
            <div class="backup-box">
              <span class="backup-icon">${icon('save')}</span>
              <div>
                <strong>Latest backup file</strong>
                <span>${backupFile}</span>
                <span>Last backup: ${backupAt}</span>
              </div>
            </div>
            <p class="runtime-footnote">Backups use SQLite's online backup API, so they are consistent even while the bot is writing. Old copies are pruned automatically.</p>
          </section>

          <section class="card">
            <div class="card-header">
              <div class="card-heading">
                <span class="card-icon tone-amber">${icon('lock')}</span>
                <div><h3 class="card-title">Security</h3><p class="card-subtitle">How this dashboard protects your server</p></div>
              </div>
            </div>
            <div class="diagnostic-grid">
              <div class="diagnostic-item"><span class="diag-label">Discord OAuth</span><span class="diag-value ${oauthConfigured ? 'ok' : 'warn'}">${oauthConfigured ? 'Configured' : 'Incomplete'}</span></div>
              <div class="diagnostic-item"><span class="diag-label">OAuth scopes</span><span class="diag-value mono">${escapeHtml((diagnostics.oauth_scopes || ['identify', 'guilds']).join(' · '))}</span></div>
              <div class="diagnostic-item"><span class="diag-label">Session length</span><span class="diag-value">${escapeHtml(String(Number(diagnostics.session_hours) || 12))} hours</span></div>
              <div class="diagnostic-item"><span class="diag-label">Bot token</span><span class="diag-value ok">Server-side only</span></div>
            </div>
            <p class="runtime-footnote">The browser only receives an opaque session cookie and a CSRF token. The OAuth access token and bot token never appear in page source, API responses or logs.</p>
          </section>
        </div>
      </div>
    </div>
  `;
}

/* -------------------------------------------------------------------------- */
/* Empty / error / loading                                                    */
/* -------------------------------------------------------------------------- */
export function renderNoGuildsPage(ctx) {
  const invite = ctx.inviteUrl
    ? `<a class="btn btn-primary" href="${escapeAttr(ctx.inviteUrl)}" target="_blank" rel="noopener noreferrer">${icon('external-link')} Add the bot to a server</a>`
    : '';
  return `
    <div class="full-empty">
      <div class="empty-state">
        <span class="empty-icon">${icon('server')}</span>
        <div class="empty-title">No manageable servers yet</div>
        <p class="empty-text">Sign-in worked, but there are no servers where you have <strong>Manage Server</strong> or <strong>Administrator</strong> and the bot is a member. Add the bot to a server or ask an admin to grant the permission, then refresh.</p>
        <div class="hero-actions">
          ${invite}
          <button class="btn btn-secondary" type="button" data-action="retry-page">${icon('refresh')} Refresh</button>
        </div>
      </div>
    </div>
  `;
}

export function renderPageErrorPage({ title = 'Could not load this page', message = '', iconName = 'alert', showOverview = true }) {
  return `
    <div class="full-empty">
      <div class="empty-state">
        <span class="empty-icon is-error">${icon(iconName)}</span>
        <div class="empty-title">${escapeHtml(title)}</div>
        <p class="empty-text">${escapeHtml(message)}</p>
        <div class="hero-actions">
          <button class="btn btn-primary" type="button" data-action="retry-page">${icon('refresh')} Try again</button>
          ${showOverview ? `<a class="btn btn-secondary" href="#/overview">${icon('grid')} Back to Overview</a>` : ''}
        </div>
      </div>
    </div>
  `;
}

export function renderSkeletonPage() {
  const cards = Array.from({ length: 4 }, () => '<div class="skeleton skeleton-card"></div>').join('');
  const lines = Array.from({ length: 4 }, (_, index) => `<div class="skeleton skeleton-line ${index % 2 === 0 ? 'w-80' : 'w-60'}"></div>`).join('');
  return `
    <div class="page" aria-busy="true">
      <div>
        <div class="skeleton skeleton-line w-40" style="height: 26px; width: 230px;"></div>
        <div class="skeleton skeleton-line w-60" style="height: 14px; margin-top: 12px; width: 420px; max-width: 100%;"></div>
      </div>
      <div class="skeleton skeleton-wide"></div>
      <div class="skeleton-grid">${cards}</div>
      <div class="grid-2">
        <div class="skeleton skeleton-wide" style="height: 260px;"></div>
        <div class="skeleton skeleton-wide" style="height: 260px;"><div class="skeleton-stack" style="padding: 22px;">${lines}</div></div>
      </div>
    </div>
  `;
}
