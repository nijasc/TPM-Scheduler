/* nijasc-tpm dashboard. Plain JavaScript, no framework, no build step.
   Everything that comes from the server is put into the page as text
   (textContent / createTextNode), never as HTML. */
(() => {
  'use strict';

  // ------------------------------------------------------------------ helpers

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const IGN = /^[A-Za-z0-9_]{2,16}$/;

  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    if (props) {
      for (const [key, value] of Object.entries(props)) {
        if (value === null || value === undefined) continue;
        if (value === false && key !== 'spellcheck') continue;
        if (key === 'class') el.className = value;
        else if (key === 'text') el.textContent = value;
        else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
        else if (key === 'dataset') Object.assign(el.dataset, value);
        else if (key in el && key !== 'list' && key !== 'form') { try { el[key] = value; } catch (_) { el.setAttribute(key, value); } }
        else el.setAttribute(key, value === true ? '' : value);
      }
    }
    append(el, children);
    return el;
  }

  function append(el, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  const ICONS = {
    refresh: [['path', { d: 'M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8' }], ['path', { d: 'M21 3v5h-5' }]],
    pause: [['rect', { x: 14, y: 4, width: 4, height: 16, rx: 1 }], ['rect', { x: 6, y: 4, width: 4, height: 16, rx: 1 }]],
    play: [['polygon', { points: '6 3 20 12 6 21 6 3' }]],
    terminal: [['polyline', { points: '4 17 10 11 4 5' }], ['line', { x1: 12, x2: 20, y1: 19, y2: 19 }]],
    external: [['path', { d: 'M15 3h6v6' }], ['path', { d: 'M10 14 21 3' }], ['path', { d: 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6' }]],
    logout: [['path', { d: 'M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4' }], ['polyline', { points: '16 17 21 12 16 7' }], ['line', { x1: 21, x2: 9, y1: 12, y2: 12 }]],
    sun: [['circle', { cx: 12, cy: 12, r: 4 }], ['path', { d: 'M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41' }]],
    moon: [['path', { d: 'M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z' }]],
    activity: [['path', { d: 'M22 12h-4l-3 9L9 3l-3 9H2' }]],
    sliders: [['path', { d: 'M20 7h-9M14 17H5' }], ['circle', { cx: 17, cy: 17, r: 3 }], ['circle', { cx: 7, cy: 7, r: 3 }]],
    send: [['path', { d: 'm22 2-7 20-4-9-9-4Z' }], ['path', { d: 'M22 2 11 13' }]],
    alert: [['path', { d: 'm21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3' }], ['path', { d: 'M12 9v4M12 17h.01' }]],
    check: [['path', { d: 'M20 6 9 17l-5-5' }]],
    x: [['path', { d: 'M18 6 6 18M6 6l12 12' }]],
    download: [['path', { d: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4' }], ['polyline', { points: '7 10 12 15 17 10' }], ['line', { x1: 12, x2: 12, y1: 15, y2: 3 }]],
    grid: [['rect', { width: 7, height: 9, x: 3, y: 3, rx: 1 }], ['rect', { width: 7, height: 5, x: 14, y: 3, rx: 1 }], ['rect', { width: 7, height: 9, x: 14, y: 12, rx: 1 }], ['rect', { width: 7, height: 5, x: 3, y: 16, rx: 1 }]],
    file: [['path', { d: 'M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z' }], ['path', { d: 'M14 2v4a2 2 0 0 0 2 2h4M10 9H8M16 13H8M16 17H8' }]],
    user: [['path', { d: 'M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2' }], ['circle', { cx: 12, cy: 7, r: 4 }]],
    cart: [['circle', { cx: 8, cy: 21, r: 1 }], ['circle', { cx: 19, cy: 21, r: 1 }], ['path', { d: 'M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12' }]],
    coins: [['circle', { cx: 8, cy: 8, r: 6 }], ['path', { d: 'M18.09 10.37A6 6 0 1 1 10.34 18M7 6h1v4M16.71 13.88l.7.71-2.82 2.82' }]],
    zap: [['path', { d: 'M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z' }]],
    clock: [['circle', { cx: 12, cy: 12, r: 10 }], ['polyline', { points: '12 6 12 12 16 14' }]],
    globe: [['circle', { cx: 12, cy: 12, r: 10 }], ['path', { d: 'M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20M2 12h20' }]],
    lock: [['rect', { width: 18, height: 11, x: 3, y: 11, rx: 2 }], ['path', { d: 'M7 11V7a5 5 0 0 1 10 0v4' }]],
    plus: [['path', { d: 'M5 12h14M12 5v14' }]],
    info: [['circle', { cx: 12, cy: 12, r: 10 }], ['path', { d: 'M12 16v-4M12 8h.01' }]],
    chevron: [['path', { d: 'm6 9 6 6 6-6' }]],
  };

  function icon(name) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    for (const [tag, attrs] of ICONS[name] || []) {
      const node = document.createElementNS(SVG_NS, tag);
      for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
      svg.appendChild(node);
    }
    return svg;
  }

  function button(label, opts = {}) {
    const el = h('button', {
      type: opts.type || 'button', class: 'btn ' + (opts.variant || ''), disabled: opts.disabled,
      title: opts.title, 'aria-label': opts.label, onclick: opts.onclick,
    }, opts.icon ? icon(opts.icon) : null, label);
    return el;
  }

  function badge(text, kind, dot) {
    return h('span', { class: 'badge ' + (kind || '') }, dot ? h('span', { class: 'dot' + (dot === 'pulse' ? ' pulse' : '') }) : null, text);
  }

  function card(title, description, content, opts = {}) {
    return h('section', { class: 'card' },
      title ? h('div', { class: 'card-header' },
        h('div', { class: 'titles' }, h('h3', { class: 'card-title', text: title }),
          description ? h('p', { class: 'card-description' }, description) : null),
        opts.action || null) : null,
      h('div', { class: 'card-content' }, content),
      opts.footer ? h('div', { class: 'card-footer' }, opts.footer) : null);
  }

  function alertBox(kind, title, body, actions) {
    return h('div', { class: 'alert ' + kind, role: kind === 'bad' ? 'alert' : 'status' },
      icon(kind === 'info' ? 'info' : 'alert'),
      h('div', { class: 'alert-title' }, title),
      actions ? h('div', { class: 'alert-actions' }, actions) : null,
      body ? h('div', { class: 'alert-body' }, body) : null);
  }

  const fmt = {
    int: (n) => Number(n || 0).toLocaleString('en-US'),
    coins(n) {
      n = Number(n || 0);
      const abs = Math.abs(n);
      if (abs >= 1e9) return (n / 1e9).toFixed(abs >= 1e10 ? 1 : 2) + 'B';
      if (abs >= 1e6) return (n / 1e6).toFixed(abs >= 1e7 ? 1 : 2) + 'M';
      if (abs >= 1e3) return (n / 1e3).toFixed(abs >= 1e4 ? 0 : 1) + 'K';
      return String(Math.round(n));
    },
    dur(seconds) {
      seconds = Math.max(0, Math.round(seconds));
      const d = Math.floor(seconds / 86400), hh = Math.floor(seconds % 86400 / 3600);
      const m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
      if (d) return d + 'd ' + hh + 'h';
      if (hh) return hh + 'h ' + m + 'm';
      if (m) return m + 'm ' + String(s).padStart(2, '0') + 's';
      return s + 's';
    },
    time: (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    day: (iso) => new Date(iso + 'T12:00:00').toLocaleDateString([], { weekday: 'short' }),
    date: (iso) => new Date(iso + 'T12:00:00').toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' }),
    plural: (n, word) => fmt.int(n) + ' ' + word + (Number(n) === 1 ? '' : 's'),
  };

  function words(key) {
    return key.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/^./, (c) => c.toUpperCase());
  }

  function hash(text) {
    let value = 5381;
    for (let i = 0; i < text.length; i++) value = ((value << 5) + value + text.charCodeAt(i)) | 0;
    return String(value);
  }

  /* Replace a child only when its data changed, so hovering and focus survive updates. */
  function keyed(parent, key, data, build) {
    const sig = hash(JSON.stringify(data === undefined ? null : data));
    let node = null;
    for (const child of parent.children) if (child.dataset.key === key) { node = child; break; }
    if (node && node.dataset.sig === sig) return node;
    const fresh = build();
    fresh.dataset.key = key;
    fresh.dataset.sig = sig;
    if (node) node.replaceWith(fresh); else parent.appendChild(fresh);
    return fresh;
  }

  // ---------------------------------------------------------------- state, api

  const S = {
    version: '', data: null, offset: 0, tab: 'overview', es: null, connected: false,
    lines: [], history: [], historyIndex: -1, chartAsTable: false, menu: null, forms: {},
  };
  const now = () => Date.now() / 1000 + S.offset;
  const app = document.getElementById('app');

  class ApiError extends Error {
    constructor(message, status) { super(message); this.status = status; }
  }

  async function api(path, body) {
    const options = { credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (body !== undefined) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (_) {
      throw new ApiError('The dashboard cannot be reached. Is the scheduler running?', 0);
    }
    let data = null;
    try { data = await response.json(); } catch (_) { /* not JSON */ }
    if (!response.ok) {
      if (response.status === 401 && path !== '/api/login') showLogin();
      throw new ApiError((data && data.error) || 'Request failed (' + response.status + ').', response.status);
    }
    return data || {};
  }

  function toast(message, kind) {
    const el = h('div', { class: 'toast ' + (kind || 'ok') }, icon(kind === 'bad' ? 'alert' : 'check'), h('div', { text: message }));
    document.getElementById('toasts').appendChild(el);
    setTimeout(() => el.remove(), kind === 'bad' ? 7000 : 3500);
  }

  async function run(promise, okMessage) {
    try {
      const result = await promise;
      if (okMessage) toast(okMessage);
      return result;
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) toast(error.message, 'bad');
      return null;
    }
  }

  function confirmDialog({ title, text, confirm, destructive, body }) {
    return new Promise((resolve) => {
      const close = (value) => { overlay.remove(); document.removeEventListener('keydown', onKey); resolve(value); };
      const onKey = (event) => { if (event.key === 'Escape') close(false); };
      const ok = button(confirm || 'Continue', { variant: destructive ? 'destructive' : '', onclick: () => close(true) });
      const overlay = h('div', { class: 'overlay', onclick: (event) => { if (event.target === overlay) close(false); } },
        h('div', { class: 'dialog', role: 'dialog', 'aria-modal': 'true' },
          h('h2', { text: title }), text ? h('p', { text }) : null, body || null,
          h('div', { class: 'actions' }, button('Cancel', { variant: 'outline', onclick: () => close(false) }), ok)));
      document.body.appendChild(overlay);
      document.addEventListener('keydown', onKey);
      ok.focus();
    });
  }

  // -------------------------------------------------------------------- theme

  function applyTheme(theme) {
    const dark = theme === 'dark' || (theme !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  }
  function storedTheme() { try { return localStorage.getItem('nt-theme') || 'system'; } catch (_) { return 'system'; } }
  function toggleTheme() {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem('nt-theme', next); } catch (_) { /* private mode */ }
    applyTheme(next);
    renderShell();
  }
  applyTheme(storedTheme());
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(storedTheme()));

  // -------------------------------------------------------------------- login

  function showLogin(message) {
    if (S.es) { S.es.close(); S.es = null; }
    S.data = null;
    const error = h('p', { class: 'error-text', role: 'alert', text: message || '' });
    const input = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', required: true, placeholder: 'Dashboard password', 'aria-label': 'Password' });
    const submit = button('Sign in', { type: 'submit', icon: 'lock' });
    const form = h('form', { class: 'stack', onsubmit: async (event) => {
      event.preventDefault();
      submit.disabled = true;
      error.textContent = '';
      try {
        await api('/api/login', { password: input.value });
        boot();
      } catch (failure) {
        error.textContent = failure.message;
        submit.disabled = false;
        input.select();
      }
    } }, h('div', { class: 'field' }, input), error, submit);
    app.replaceChildren(h('div', { class: 'center-page' }, h('div', { class: 'card center-card' },
      h('div', { class: 'card-header' }, h('div', { class: 'titles' },
        h('div', { class: 'brand' }, h('span', { class: 'brand-mark', text: 'nt' }), 'nijasc-tpm'),
        h('p', { class: 'card-description', text: 'Sign in to manage your TPM bot.' }))),
      h('div', { class: 'card-content' }, form,
        h('p', { class: 'help', text: 'Forgot the password? On the server run: nijasc-tpm web password' })))));
    input.focus();
  }

  // ----------------------------------------------------------- live connection

  function connect() {
    if (S.es) S.es.close();
    const es = new EventSource('/api/stream');
    S.es = es;
    es.addEventListener('backlog', (event) => { S.lines = JSON.parse(event.data); consoleReset(); });
    es.addEventListener('lines', (event) => {
      const lines = JSON.parse(event.data);
      S.lines.push(...lines);
      if (S.lines.length > 3000) S.lines.splice(0, S.lines.length - 2500);
      consoleAppend(lines);
    });
    es.addEventListener('state', (event) => applyState(JSON.parse(event.data)));
    es.onopen = () => setConnected(true);
    es.onerror = () => {
      setConnected(false);
      if (es.readyState === EventSource.CLOSED) setTimeout(boot, 3000);
    };
  }

  function setConnected(value) {
    if (S.connected === value) return;
    S.connected = value;
    const el = document.getElementById('conn');
    if (el) el.replaceWith(connectionBadge());
  }

  function connectionBadge() {
    return h('span', { id: 'conn', class: 'badge ' + (S.connected ? 'outline' : 'warn') + ' hide-sm', title: S.connected ? 'Live updates are on' : 'Trying to reconnect' },
      h('span', { class: 'dot' }), S.connected ? 'Live' : 'Reconnecting');
  }

  function applyState(data) {
    const first = !S.data;
    const wasSetup = S.data && S.data.setup_needed;
    S.data = data;
    S.version = data.version || '';
    S.offset = data.time - Date.now() / 1000;
    if (first || wasSetup !== data.setup_needed) renderShell();
    else updateView();
  }

  async function boot() {
    let session;
    try {
      session = await api('/api/session');
    } catch (_) {
      app.replaceChildren(h('div', { class: 'center-page' }, h('div', { class: 'card center-card' }, h('div', { class: 'card-content' },
        h('p', { class: 'strong', text: 'The dashboard is not answering.' }),
        h('p', { class: 'muted', text: 'Retrying in a few seconds…' })))));
      setTimeout(boot, 4000);
      return;
    }
    if (!session.authenticated) {
      showLogin(session.password_set ? '' : 'No password is set yet. On the server run: nijasc-tpm web password');
      return;
    }
    S.data = null;
    const data = await run(api('/api/state'));
    if (!data) return;
    applyState(data);
    connect();
  }

  // -------------------------------------------------------------------- shell

  const TABS = [
    ['overview', 'Overview', 'grid'], ['console', 'Console', 'terminal'], ['accounts', 'Accounts', 'user'],
    ['config', 'TPM config', 'file'], ['settings', 'Settings', 'sliders'],
  ];

  function renderShell() {
    if (!S.data) return;
    const dark = document.documentElement.dataset.theme === 'dark';
    const top = h('header', { class: 'topbar' }, h('div', { class: 'topbar-inner' },
      h('div', { class: 'brand' }, h('span', { class: 'brand-mark', text: 'nt' }), 'nijasc-tpm', h('small', { text: S.data.host || '' })),
      h('div', { class: 'spacer' }),
      connectionBadge(),
      button('', { variant: 'ghost icon-only', icon: dark ? 'sun' : 'moon', label: 'Switch theme', title: 'Switch theme', onclick: toggleTheme }),
      button('', { variant: 'ghost icon-only', icon: 'logout', label: 'Sign out', title: 'Sign out', onclick: async () => { await run(api('/api/logout', {})); showLogin(); } })));
    const main = h('main', { class: 'main', id: 'main' });
    const footer = h('div', { class: 'main muted small' }, 'nijasc-tpm ' + S.version);
    app.replaceChildren(h('div', { class: 'shell' }, top, main, footer));
    if (S.data.setup_needed) { renderSetup(main); return; }
    const fromHash = location.hash.replace('#', '');
    if (TABS.some(([id]) => id === fromHash)) S.tab = fromHash;
    const tabs = h('div', { class: 'tabs-list', role: 'tablist' }, TABS.map(([id, label, iconName]) =>
      h('button', { class: 'tab', role: 'tab', 'aria-selected': String(S.tab === id), onclick: () => { S.tab = id; history.replaceState(null, '', '#' + id); renderShell(); } }, icon(iconName), label)));
    const view = h('div', { id: 'view', class: 'stack' });
    main.append(h('div', { class: 'stack' }, tabs, view));
    S.forms = {};
    ({ overview: mountOverview, console: mountConsole, accounts: mountAccounts, config: mountConfig, settings: mountSettings })[S.tab](view);
  }

  function updateView() {
    const view = document.getElementById('view');
    if (view && S.tab === 'overview') mountOverview(view);
    const setup = document.getElementById('setup-progress');
    if (setup) renderSetupProgress(setup);
  }

  setInterval(() => {
    for (const el of document.querySelectorAll('[data-since]')) el.textContent = fmt.dur(now() - Number(el.dataset.since));
    for (const el of document.querySelectorAll('[data-until]')) {
      const left = Number(el.dataset.until) - now();
      el.textContent = left > 0 ? fmt.dur(left) : 'any moment';
    }
  }, 1000);

  document.addEventListener('click', (event) => {
    if (S.menu && !S.menu.contains(event.target) && !event.target.closest('[data-menu]')) { S.menu.remove(); S.menu = null; }
  });

  // ----------------------------------------------------------------- overview

  const STATE_BADGES = {
    'online': ['Online', 'ok', 'pulse'], 'starting': ['Starting', 'info', true], 'starting up': ['Starting', 'info', true],
    'downloading TPM': ['Downloading TPM', 'info', true], 'sign-in needed': ['Sign-in needed', 'warn', true],
    'waiting': ['Waiting to restart', 'warn', true], 'paused': ['Paused', '', true], 'needs attention': ['Needs attention', 'bad', true],
    'stopping': ['Restarting', '', true], 'stopped': ['Stopped', '', true],
  };

  function act(action, extra, message) { return run(api('/api/action', Object.assign({ action }, extra || {})), message); }

  function pauseMenu(anchor) {
    if (S.menu && S.menu.isConnected) { S.menu.remove(); S.menu = null; return; }
    const item = (label, seconds) => h('button', { type: 'button', onclick: () => { S.menu.remove(); S.menu = null; act('pause', { seconds }, 'Paused'); } }, label);
    S.menu = h('div', { class: 'menu', role: 'menu' }, h('div', { class: 'menu-label', text: 'Take the bot offline for' }),
      item('15 minutes', 900), item('1 hour', 3600), item('2 hours', 7200), item('6 hours', 21600), item('Until I resume it', 0));
    anchor.parentElement.appendChild(S.menu);
  }

  function mountOverview(view) {
    const d = S.data, st = d.status, stats = d.stats;
    if (view.dataset.kind !== 'overview') { view.replaceChildren(); view.dataset.kind = 'overview'; }

    // alerts
    keyed(view, 'alerts', [st.state, st.login, st.halted_reason, st.paused_until, st.problems, st.web && st.web.error, stats.cofl.linked, st.resume_at, d.download], () => {
      const box = h('div', { class: 'stack' });
      if (st.login) {
        box.append(alertBox('warn', 'Microsoft sign-in needed',
          h('div', null, h('div', null, 'Open ', h('a', { href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer', text: 'microsoft.com/link' }), ' and enter this code:'),
            h('div', { class: 'signin-code mono', text: st.login.code }),
            h('div', null, 'Sign in with the Microsoft account that owns the Minecraft account. The code is valid for ', h('span', { dataset: { until: st.login.expires_at }, text: fmt.dur(st.login.expires_at - now()) }), '.')),
          h('a', { class: 'btn sm', href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Open')));
      }
      if (st.state === 'needs attention') {
        box.append(alertBox('bad', 'TPM is stopped and needs you', st.halted_reason || st.detail || '', button('Try again', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Starting TPM') })));
      }
      if (st.paused) {
        box.append(alertBox('info', 'The bot is paused',
          st.paused_until ? h('span', null, 'It starts again in ', h('span', { dataset: { until: st.paused_until }, text: fmt.dur(st.paused_until - now()) }), '.') : 'It stays offline until you resume it.',
          button('Resume now', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Resuming') })));
      }
      if (st.state === 'waiting' && st.resume_at) {
        box.append(alertBox('warn', 'TPM is not running right now', h('span', null, (st.detail || 'Waiting') + '. Next start in ', h('span', { dataset: { until: st.resume_at }, text: fmt.dur(st.resume_at - now()) }), '.'),
          button('Start now', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Starting TPM') })));
      }
      if (st.state === 'downloading TPM') {
        const percent = d.download === null || d.download === undefined ? 0 : d.download;
        const bar = h('i'); bar.style.width = percent + '%';
        box.append(alertBox('info', 'Downloading TPM (' + percent + '%)', h('div', { class: 'progress' }, bar)));
      }
      if (stats.cofl.linked === false) {
        box.append(alertBox('warn', 'Coflnet account is not linked', 'TPM is using the free flip finder. Follow Coflnet\'s message in the Console tab to link the account.'));
      }
      for (const problem of st.problems || []) box.append(alertBox('warn', 'Configuration problem', problem));
      box.hidden = !box.childElementCount;
      return box;
    });

    // hero
    const names = st.logged_in.length ? st.logged_in : st.accounts;
    keyed(view, 'hero', [st.state, names, st.tpm_version, st.online_since, st.next_restart_at, st.detail, st.restart_every, st.paused], () => {
      const [label, kind, dot] = STATE_BADGES[st.state] || [st.state, '', true];
      const head = names.length === 1 && IGN.test(names[0]) ? h('img', { src: 'https://mc-heads.net/head/' + names[0] + '/96', alt: '', referrerPolicy: 'no-referrer' }) : icon('user');
      const meta = [];
      if (st.tpm_version) meta.push('TPM ' + st.tpm_version);
      if (st.state === 'online' && st.online_since) meta.push(h('span', null, 'online for ', h('span', { dataset: { since: st.online_since }, text: fmt.dur(now() - st.online_since) })));
      if (st.next_restart_at) meta.push(h('span', null, 'planned restart in ', h('span', { dataset: { until: st.next_restart_at }, text: fmt.dur(st.next_restart_at - now()) })));
      else if (st.tpm_pid && !st.restart_every) meta.push('planned restarts off');
      const metaLine = h('div', { class: 'hero-meta' });
      meta.forEach((part, index) => { if (index) metaLine.append(' · '); metaLine.append(part); });
      const pauseButton = button('Pause', { variant: 'outline', icon: 'pause' });
      pauseButton.dataset.menu = '1';
      pauseButton.append(icon('chevron'));
      pauseButton.addEventListener('click', () => pauseMenu(pauseButton));
      const actions = h('div', { class: 'hero-actions' },
        st.paused ? button('Resume', { icon: 'play', onclick: () => act('resume', null, 'Resuming') }) : pauseButton,
        button('Restart', { variant: 'outline', icon: 'refresh', onclick: async () => {
          if (await confirmDialog({ title: 'Restart TPM now?', text: 'The bot logs off and back on. This takes a few seconds.', confirm: 'Restart' })) act('restart', null, 'Restarting TPM');
        } }),
        button('Update', { variant: 'ghost', icon: 'download', title: 'Look for a new TPM version and restart into it', onclick: async () => {
          if (await confirmDialog({ title: 'Check for a TPM update?', text: 'TPM restarts so a newer version can be installed if there is one.', confirm: 'Check and restart' })) act('update', null, 'Checking for updates');
        } }));
      return h('section', { class: 'card' }, h('div', { class: 'card-content' }, h('div', { class: 'hero' },
        h('div', { class: 'avatar' }, head),
        h('div', { class: 'hero-text' }, h('div', { class: 'hero-name' }, names.length ? names.join(', ') : 'TPM', badge(label, kind, dot)), metaLine),
        actions)));
    });

    // stat tiles
    keyed(view, 'tiles', [stats.today, stats.total, stats.buy_speed, st.stats, st.started_at], () => {
      const tile = (label, iconName, value, sub) => h('div', { class: 'card stat' },
        h('div', { class: 'stat-label' }, label, icon(iconName)), h('div', { class: 'stat-value', text: value }), h('div', { class: 'stat-sub' }, sub));
      return h('div', { class: 'grid cols-4' },
        tile('Bought today', 'cart', fmt.int(stats.today.bought), fmt.coins(stats.today.spent) + ' coins spent · ' + fmt.int(stats.total.bought) + ' all time'),
        tile('Sold today', 'coins', fmt.int(stats.today.sold), fmt.coins(stats.today.earned) + ' coins earned · ' + fmt.int(stats.total.sold) + ' all time'),
        tile('Buy speed', 'zap', stats.buy_speed === null ? '–' : stats.buy_speed + ' ms', stats.buy_speed === null ? 'No purchases seen yet' : 'Average of the latest purchases'),
        tile('Reliability', 'activity', fmt.int(st.stats.crashes + st.stats.kicks),
          h('span', null, fmt.plural(st.stats.crashes, 'crash').replace('crashs', 'crashes') + ', ' + fmt.plural(st.stats.kicks, 'kick') + ', ' + fmt.plural(st.stats.planned_restarts, 'planned restart') + ' in ',
            h('span', { dataset: { since: st.started_at }, text: fmt.dur(now() - st.started_at) }))));
    });

    // chart + side column
    const columns = keyed(view, 'columns', 0, () => h('div', { class: 'grid main-side' }, h('div', { class: 'stack', dataset: { key: 'left' } }), h('div', { class: 'stack', dataset: { key: 'right' } })));
    const [left, right] = columns.children;
    keyed(left, 'chart', [stats.days, S.chartAsTable], () => chartCard(stats.days));
    keyed(left, 'recent', stats.recent, () => recentCard(stats.recent));
    keyed(left, 'peek', 0, () => card('Latest output', 'The last lines TPM printed.', h('div', { class: 'console mini', id: 'peek' }), {
      action: button('Open console', { variant: 'outline sm', icon: 'terminal', onclick: () => { S.tab = 'console'; history.replaceState(null, '', '#console'); renderShell(); } }) }));
    peekRender();
    keyed(right, 'cofl', [stats.cofl, st.state], () => coflCard(stats.cofl));
    keyed(right, 'access', [d.tunnel, st.web], () => accessCard(d.tunnel, st.web));
    keyed(right, 'links', d.links, () => linksCard(d.links));
  }

  function chartCard(days) {
    const total = days.reduce((sum, day) => sum + day.bought + day.sold, 0);
    const toggle = button(S.chartAsTable ? 'Show chart' : 'Show table', { variant: 'outline sm', onclick: () => { S.chartAsTable = !S.chartAsTable; updateView(); } });
    let body;
    if (!total) {
      body = h('div', { class: 'empty', text: 'No purchases or sales yet. They show up here as TPM flips.' });
    } else if (S.chartAsTable) {
      body = h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null, h('th', { text: 'Day' }), h('th', { class: 'num', text: 'Bought' }), h('th', { class: 'num', text: 'Spent' }), h('th', { class: 'num', text: 'Sold' }), h('th', { class: 'num', text: 'Earned' }))),
        h('tbody', null, days.slice().reverse().map((day) => h('tr', null, h('td', { text: fmt.date(day.day) }),
          h('td', { class: 'num', text: fmt.int(day.bought) }), h('td', { class: 'num', text: fmt.coins(day.spent) }),
          h('td', { class: 'num', text: fmt.int(day.sold) }), h('td', { class: 'num', text: fmt.coins(day.earned) }))))));
    } else {
      const max = Math.max(1, ...days.map((day) => Math.max(day.bought, day.sold)));
      const tip = h('div', { class: 'tooltip', hidden: true });
      const plot = h('div', { class: 'chart-plot', role: 'img', 'aria-label': 'Items bought and sold per day over the last ' + days.length + ' days' });
      days.forEach((day) => {
        const bought = h('div', { class: 'bar s1' }); bought.style.height = (day.bought / max * 100) + '%';
        const sold = h('div', { class: 'bar s2' }); sold.style.height = (day.sold / max * 100) + '%';
        const slot = h('button', { type: 'button', class: 'chart-slot', 'aria-label': fmt.date(day.day) + ': ' + day.bought + ' bought, ' + day.sold + ' sold' }, bought, sold);
        const show = () => {
          tip.replaceChildren(h('div', { class: 'tip-title', text: fmt.date(day.day) }),
            h('div', { class: 'tip-row' }, h('span', { class: 'key s1' }), h('b', { text: fmt.int(day.bought) }), 'bought · ' + fmt.coins(day.spent)),
            h('div', { class: 'tip-row' }, h('span', { class: 'key s2' }), h('b', { text: fmt.int(day.sold) }), 'sold · ' + fmt.coins(day.earned)));
          tip.hidden = false;
          const box = plot.getBoundingClientRect(), slotBox = slot.getBoundingClientRect();
          const leftPx = Math.min(Math.max(0, slotBox.left - box.left + slotBox.width / 2 - 80), Math.max(0, box.width - 170));
          tip.style.left = leftPx + 'px';
          tip.style.top = '4px';
        };
        slot.addEventListener('pointerenter', show);
        slot.addEventListener('focus', show);
        slot.addEventListener('pointerleave', () => { tip.hidden = true; });
        slot.addEventListener('blur', () => { tip.hidden = true; });
        plot.append(slot);
      });
      const axis = h('div', { class: 'chart-axis', 'aria-hidden': 'true' }, days.map((day, index) => h('span', { text: (days.length - index) % 2 ? fmt.day(day.day) : '' })));
      body = h('div', { class: 'chart' }, plot, axis, tip);
    }
    return card('Flips per day', 'Items bought and sold over the last ' + days.length + ' days.', body, {
      action: h('div', { class: 'row' }, total && !S.chartAsTable ? h('div', { class: 'legend hide-sm' }, h('span', null, h('i', { class: 's1' }), 'Bought'), h('span', null, h('i', { class: 's2' }), 'Sold')) : null, toggle) });
  }

  function recentCard(recent) {
    if (!recent.length) return card('Recent flips', null, h('div', { class: 'empty', text: 'Nothing yet.' }));
    return card('Recent flips', 'What the bot bought and sold most recently.', h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('tbody', null, recent.slice(0, 12).map((entry) => h('tr', null,
        h('td', null, badge(entry.kind === 'bought' ? 'Bought' : 'Sold', entry.kind === 'bought' ? 'info' : 'ok')),
        h('td', { class: 'truncate', text: entry.item, title: entry.item }),
        h('td', { class: 'num nowrap', text: fmt.coins(entry.price), title: fmt.int(entry.price) + ' coins' }),
        h('td', { class: 'num muted nowrap', text: fmt.time(entry.t) })))))));
  }

  function coflCard(cofl) {
    const tierKind = /premium/i.test(cofl.tier) ? 'ok' : (cofl.tier ? '' : 'outline');
    return card('Coflnet', 'The flip finder TPM gets its flips from.', h('dl', { class: 'kv' },
      h('dt', { text: 'Connection' }), h('dd', null, badge(cofl.connected ? 'Connected' : 'Not connected', cofl.connected ? 'ok' : '', true)),
      h('dt', { text: 'Plan' }), h('dd', null, badge(cofl.tier || 'Unknown yet', tierKind)),
      cofl.until ? h('dt', { text: 'Valid until' }) : null, cofl.until ? h('dd', { text: cofl.until }) : null,
      h('dt', { text: 'Account' }), h('dd', { text: cofl.linked === false ? 'Not linked' : 'Linked or not checked yet' })), {
      footer: [h('a', { class: 'btn outline sm', href: 'https://sky.coflnet.com/flipper', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Flip settings'),
        button('Manage', { variant: 'ghost sm', onclick: () => { S.tab = 'accounts'; history.replaceState(null, '', '#accounts'); renderShell(); } })] });
  }

  function accessCard(tunnel, web) {
    const rows = [];
    const stateBadge = { running: ['Connected', 'ok'], starting: ['Connecting', 'info'], error: ['Problem', 'bad'], off: ['Off', ''] }[tunnel.state] || [tunnel.state, ''];
    const modeName = { off: 'No tunnel', quick: 'Quick link', domain: 'Your domain', token: 'Cloudflare token' }[tunnel.mode] || tunnel.mode;
    rows.push(h('dt', { text: 'Cloudflare Tunnel' }), h('dd', null, badge(modeName + (tunnel.mode === 'off' ? '' : ' · ' + stateBadge[0]), tunnel.mode === 'off' ? 'outline' : stateBadge[1], tunnel.mode !== 'off')));
    if (tunnel.url && /^https:\/\//.test(tunnel.url)) rows.push(h('dt', { text: 'Public address' }), h('dd', null, h('a', { href: tunnel.url, target: '_blank', rel: 'noopener noreferrer', text: tunnel.url.replace('https://', '') })));
    rows.push(h('dt', { text: 'On the server' }), h('dd', { class: 'mono', text: 'http://' + web.bind + ':' + web.port }));
    const body = h('div', { class: 'stack' }, h('dl', { class: 'kv' }, rows),
      tunnel.error ? h('p', { class: 'error-text', text: tunnel.error }) : null,
      tunnel.mode === 'quick' ? h('p', { class: 'help', text: 'A quick link changes whenever the tunnel restarts. Use your own domain for a fixed address: nijasc-tpm web tunnel' }) : null,
      web.bind !== '127.0.0.1' ? h('p', { class: 'error-text', text: 'The dashboard is reachable from the network without encryption.' }) : null);
    return card('Dashboard access', 'How this page is reachable.', body);
  }

  function linksCard(links) {
    const list = h('div', { class: 'linklist' });
    let group = null;
    for (const link of links) {
      if (!/^https:\/\//.test(link.url)) continue;
      if (link.group !== group) { group = link.group; list.append(h('div', { class: 'group', text: group })); }
      list.append(h('a', { href: link.url, target: '_blank', rel: 'noopener noreferrer' }, h('span', { text: link.label }), icon('external')));
    }
    return card('Quick links', null, list);
  }

  // ------------------------------------------------------------------ console

  function ansiLine(text) {
    const div = document.createElement('div');
    const pattern = /\x1b\[([0-9;]*)m/g;
    const classes = new Set();
    let last = 0, match;
    const push = (chunk) => {
      if (!chunk) return;
      if (!classes.size) { div.appendChild(document.createTextNode(chunk)); return; }
      const span = document.createElement('span');
      span.className = [...classes].join(' ');
      span.textContent = chunk;
      div.appendChild(span);
    };
    const clearColour = () => { for (const name of [...classes]) if (/^a\d/.test(name)) classes.delete(name); };
    while ((match = pattern.exec(text))) {
      push(text.slice(last, match.index));
      last = pattern.lastIndex;
      for (const code of (match[1] || '0').split(';')) {
        const n = parseInt(code || '0', 10);
        if (n === 0) classes.clear();
        else if (n === 1) classes.add('a-bold');
        else if (n === 22) classes.delete('a-bold');
        else if (n === 39) clearColour();
        else if ((n >= 30 && n <= 37) || (n >= 90 && n <= 97)) { clearColour(); classes.add('a' + n); }
      }
    }
    push(text.slice(last));
    return div;
  }

  function peekRender() {
    const peek = document.getElementById('peek');
    if (!peek) return;
    peek.replaceChildren(...S.lines.slice(-40).map(ansiLine));
    if (!S.lines.length) peek.append(h('div', { class: 'sys', text: 'Nothing printed yet.' }));
    peek.scrollTop = peek.scrollHeight;
  }

  function consoleReset() {
    peekRender();
    const out = document.getElementById('console');
    if (!out) return;
    out.replaceChildren(...S.lines.map(ansiLine));
    if (!S.lines.length) out.append(h('div', { class: 'sys', text: 'Waiting for TPM to print something…' }));
    out.scrollTop = out.scrollHeight;
  }

  function consoleAppend(lines) {
    peekRender();
    const out = document.getElementById('console');
    if (!out) return;
    const stick = out.scrollHeight - out.scrollTop - out.clientHeight < 60;
    const filter = (S.forms.consoleFilter || '').toLowerCase();
    for (const line of lines) {
      const node = ansiLine(line);
      if (filter && !node.textContent.toLowerCase().includes(filter)) node.hidden = true;
      out.appendChild(node);
    }
    while (out.childElementCount > 2500) out.firstElementChild.remove();
    if (stick) out.scrollTop = out.scrollHeight;
  }

  async function sendLine(text) {
    text = text.trim();
    if (!text) return false;
    const ok = await run(api('/api/send', { text }));
    if (ok) { S.history.unshift(text); S.history = S.history.slice(0, 50); S.historyIndex = -1; }
    return Boolean(ok);
  }

  function mountConsole(view) {
    view.dataset.kind = 'console';
    const out = h('div', { class: 'console', id: 'console', tabindex: '0', 'aria-label': 'TPM output' });
    const input = h('input', { class: 'input', placeholder: 'Type a command, e.g. /stats   ·   chat hello   ·   /cofl help', autocomplete: 'off', spellcheck: false, 'aria-label': 'Command' });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowUp' && S.history.length) { S.historyIndex = Math.min(S.historyIndex + 1, S.history.length - 1); input.value = S.history[S.historyIndex]; event.preventDefault(); }
      if (event.key === 'ArrowDown') { S.historyIndex = Math.max(S.historyIndex - 1, -1); input.value = S.historyIndex < 0 ? '' : S.history[S.historyIndex]; event.preventDefault(); }
    });
    const form = h('form', { class: 'console-input', onsubmit: async (event) => { event.preventDefault(); if (await sendLine(input.value)) input.value = ''; } },
      input, button('Send', { type: 'submit', icon: 'send' }));
    const quick = (label, text, title) => button(label, { variant: 'outline sm', title, onclick: () => sendLine(text) });
    const filter = h('input', { class: 'input narrow', placeholder: 'Filter…', 'aria-label': 'Filter output', oninput: () => {
      S.forms.consoleFilter = filter.value;
      const needle = filter.value.toLowerCase();
      for (const node of out.children) node.hidden = Boolean(needle) && !node.textContent.toLowerCase().includes(needle);
    } });
    view.replaceChildren(card('TPM console', 'Live output of TPM. What you type here goes straight to TPM, as if you sat at its terminal.',
      h('div', null, out, form), {
        action: filter,
        footer: [h('span', { class: 'muted small', text: 'Quick commands:' }), quick('/stats', '/stats', 'Flip statistics'), quick('/ping', '/ping', 'Ping and delay'),
          quick('Test webhooks', '/test', 'Send TPM\'s test messages to Discord'),
          h('span', { class: 'spacer' }), h('span', { class: 'muted small', text: 'With several accounts, start with the account\'s first letters, e.g. "not /stats".' })] }));
    consoleReset();
    input.focus();
  }

  // ----------------------------------------------------------- form controls

  function switchControl(value, onchange) {
    const el = h('button', { type: 'button', class: 'switch', role: 'switch', 'aria-checked': String(Boolean(value)) });
    el.addEventListener('click', () => { const next = el.getAttribute('aria-checked') !== 'true'; el.setAttribute('aria-checked', String(next)); onchange(next); });
    return el;
  }

  function formRow(label, help, control) {
    return h('div', { class: 'form-row' }, h('div', null, h('div', { class: 'label', text: label }), help ? h('div', { class: 'help', text: help }) : null), h('div', { class: 'control' }, control));
  }

  /* A control for any JSON value: switch, number, text, or raw JSON for lists/objects. */
  function valueControl(value, onchange) {
    if (typeof value === 'boolean') return switchControl(value, onchange);
    if (typeof value === 'number') {
      const input = h('input', { class: 'input narrow', type: 'number', step: 'any', value: String(value) });
      input.addEventListener('input', () => { const n = Number(input.value); const bad = input.value === '' || Number.isNaN(n); input.setAttribute('aria-invalid', String(bad)); if (!bad) onchange(n); });
      return input;
    }
    if (typeof value === 'string') {
      const input = h('input', { class: 'input', value, spellcheck: false });
      input.addEventListener('input', () => onchange(input.value));
      return input;
    }
    const input = h('input', { class: 'input mono', value: JSON.stringify(value), spellcheck: false, title: 'A list or object, written as JSON' });
    input.addEventListener('input', () => {
      try { onchange(JSON.parse(input.value)); input.setAttribute('aria-invalid', 'false'); } catch (_) { input.setAttribute('aria-invalid', 'true'); }
    });
    return input;
  }

  // ----------------------------------------------------------------- accounts

  async function checkName(name) {
    try { return await api('/api/check-name?name=' + encodeURIComponent(name)); } catch (_) { return { found: null }; }
  }

  function accountEditor(model, onchange) {
    const chips = h('div', { class: 'chips' });
    const error = h('p', { class: 'error-text' });
    const input = h('input', { class: 'input', placeholder: 'Minecraft name', autocomplete: 'off', spellcheck: false, maxLength: 16, 'aria-label': 'Minecraft name' });
    const draw = () => {
      chips.replaceChildren(...model.igns.map((entry, index) => h('span', { class: 'chip' },
        entry.token ? 'Token login' : entry.name,
        h('button', { type: 'button', title: 'Remove', 'aria-label': 'Remove ' + (entry.name || 'token login'), onclick: () => { model.igns.splice(index, 1); draw(); onchange(); } }, icon('x')))));
      if (!model.igns.length) chips.append(h('span', { class: 'muted small', text: 'No account yet.' }));
    };
    const add = async (force) => {
      const name = input.value.trim();
      error.textContent = '';
      if (!IGN.test(name)) { error.textContent = 'A Minecraft name is 3 to 16 letters, digits or underscores.'; return; }
      if (model.igns.some((entry) => entry.name && entry.name.toLowerCase() === name.toLowerCase())) { error.textContent = 'That account is already in the list.'; return; }
      addButton.disabled = true;
      const result = force ? { found: null } : await checkName(name);
      addButton.disabled = false;
      if (result.found === false) {
        error.replaceChildren('There is no Minecraft account called "' + name + '". ', h('button', { type: 'button', class: 'btn link', text: 'Add it anyway', onclick: () => add(true) }));
        return;
      }
      model.igns.push({ name: result.name || name, token: false });
      input.value = '';
      draw();
      onchange();
    };
    const addButton = button('Add', { variant: 'secondary', icon: 'plus', onclick: () => add(false) });
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); add(false); } });
    draw();
    return h('div', { class: 'stack' }, chips, h('div', { class: 'row' }, h('div', { class: 'grow' }, input), addButton), error);
  }

  function secretField(state, label, placeholder) {
    // state.value: null = keep what is saved, '' = remove it, text = replace it.
    // Opening the editor changes nothing by itself; only typing or "Remove" does.
    const box = h('div', { class: 'row' });
    const draw = () => {
      if (state.value === '') {
        box.replaceChildren(badge('Will be removed when you save', 'warn'), button('Undo', { variant: 'ghost sm', onclick: () => { state.value = null; state.editing = false; draw(); } }));
      } else if (state.set && !state.editing) {
        box.replaceChildren(h('code', { text: state.shown || 'saved' }),
          button('Change', { variant: 'outline sm', onclick: () => { state.editing = true; draw(); } }),
          button('Remove', { variant: 'ghost sm', onclick: () => { state.value = ''; draw(); } }));
      } else {
        const input = h('input', { class: 'input', type: 'url', placeholder, value: state.value || '', spellcheck: false, 'aria-label': label });
        input.addEventListener('input', () => { state.value = input.value.trim() || null; });
        box.replaceChildren(h('div', { class: 'grow' }, input),
          state.set ? button('Cancel', { variant: 'ghost sm', onclick: () => { state.value = null; state.editing = false; draw(); } }) : null);
      }
    };
    draw();
    return box;
  }

  async function mountAccounts(view) {
    view.dataset.kind = 'accounts';
    view.replaceChildren(h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api('/api/account'));
    if (!data) return;
    const model = {
      igns: data.igns.map((entry, index) => ({ name: entry.name, token: entry.token, index })),
      discord: data.discord_id || '',
      webhook: { value: null, set: data.webhook.set, shown: data.webhook.shown },
      flips: { value: null, set: data.flips_webhook.set, shown: data.flips_webhook.shown },
      session: null,          // null = keep, '' = reset, text = replace
      sessionMode: 'keep',    // keep | edit | reset
    };
    const cofl = S.data.stats.cofl;
    const discord = h('input', { class: 'input', value: model.discord, placeholder: 'e.g. 123456789012345678', inputMode: 'numeric', 'aria-label': 'Discord user ID' });
    discord.addEventListener('input', () => { model.discord = discord.value.trim(); });

    const sessionInfo = h('div', { class: 'row' });
    const drawSession = () => {
      if (model.sessionMode === 'edit') {
        const input = h('input', { class: 'input mono', type: 'password', autocomplete: 'off', placeholder: 'Paste the session ID from your other TPM config', 'aria-label': 'Coflnet session ID' });
        input.addEventListener('input', () => { model.session = input.value.trim() || null; });
        sessionInfo.replaceChildren(h('div', { class: 'grow' }, input), button('Cancel', { variant: 'ghost sm', onclick: () => { model.session = null; model.sessionMode = 'keep'; drawSession(); } }));
      } else if (model.sessionMode === 'reset') {
        sessionInfo.replaceChildren(badge('Will be reset when you save', 'warn'), button('Undo', { variant: 'ghost sm', onclick: () => { model.session = null; model.sessionMode = 'keep'; drawSession(); } }));
      } else {
        sessionInfo.replaceChildren(badge(data.cofl.session_set ? 'A session is saved' : 'No session yet (TPM creates one)', data.cofl.session_set ? 'ok' : 'outline'),
          button('Use another session', { variant: 'outline sm', onclick: () => { model.sessionMode = 'edit'; drawSession(); } }),
          data.cofl.session_set ? button('Reset', { variant: 'ghost sm', onclick: async () => {
            if (await confirmDialog({ title: 'Reset the Coflnet session?', text: 'TPM creates a fresh session on its next start. The Coflnet account must then be linked again, and until it is, TPM uses the free flip finder.', confirm: 'Reset session', destructive: true })) { model.session = ''; model.sessionMode = 'reset'; drawSession(); }
          } }) : null);
      }
    };
    drawSession();

    const coflCommand = h('input', { class: 'input mono', placeholder: 'e.g. help', spellcheck: false, 'aria-label': 'Coflnet command' });
    const coflForm = h('form', { class: 'row', onsubmit: async (event) => { event.preventDefault(); const text = coflCommand.value.trim().replace(/^\/?cofl\s+/i, ''); if (text && await sendLine('/cofl ' + text)) { coflCommand.value = ''; toast('Sent. The answer appears in the Console tab.'); } } },
      h('code', { text: '/cofl' }), h('div', { class: 'grow' }, coflCommand), button('Send', { type: 'submit', variant: 'secondary', icon: 'send' }));

    const save = async (restart) => {
      const body = {
        igns: model.igns.map((entry) => entry.token ? { keep: entry.index } : entry.name),
        discord_id: model.discord, webhook: model.webhook.value, flips_webhook: model.flips.value,
        cofl_session: model.session, restart,
      };
      const result = await run(api('/api/account', body), restart ? 'Saved. TPM is restarting.' : 'Saved. Restart TPM to apply it.');
      if (result) mountAccounts(view);
    };

    view.replaceChildren(
      data.problems.length ? h('div', { class: 'stack' }, data.problems.map((problem) => alertBox('warn', 'Check this', problem))) : null,
      card('Minecraft accounts', 'The accounts TPM logs into. Capital letters matter. Each new account asks for a Microsoft sign-in once; the code appears on the Overview tab.',
        accountEditor(model, () => {})),
      card('Discord', 'Used by TPM for its own messages and to mention you.', h('div', null,
        formRow('Your Discord user ID', 'A 17 to 20 digit number. In TPM\'s Discord server: /get_discord_id', discord),
        formRow('TPM webhook', 'Where TPM posts purchases and sales. Shown only in part; it is never sent to this page in full.', secretField(model.webhook, 'TPM webhook', 'https://discord.com/api/webhooks/…')),
        formRow('All-flips webhook', 'Optional: TPM posts every flip it sees here. Handy for testing filters.', secretField(model.flips, 'All-flips webhook', 'https://discord.com/api/webhooks/…')))),
      card('Coflnet account', 'TPM talks to Coflnet with a session ID, which works like a password for your Coflnet account. It is never shown here.', h('div', null,
        formRow('Plan', cofl.until ? 'Valid until ' + cofl.until : 'Reported by Coflnet when TPM connects.', badge(cofl.tier || 'Unknown yet', /premium/i.test(cofl.tier) ? 'ok' : 'outline')),
        formRow('Session', 'Reuse the session of another TPM install to keep the same Coflnet account, or reset it to link again.', sessionInfo),
        formRow('Run a Coflnet command', 'Sent through TPM, like typing /cofl … in game. Filters and flip settings are easiest to change on Coflnet\'s website.', coflForm)), {
        footer: [h('a', { class: 'btn outline sm', href: 'https://sky.coflnet.com/flipper', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Flip settings on Coflnet'),
          h('a', { class: 'btn ghost sm', href: 'https://sky.coflnet.com/premium', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Premium')] }),
      h('div', { class: 'sticky-actions' }, button('Save and restart TPM', { icon: 'check', onclick: () => save(true) }), button('Save only', { variant: 'outline', onclick: () => save(false) })));
  }

  // --------------------------------------------------------------- TPM config

  const ACCOUNT_KEYS = ['igns', 'discordID', 'webhook', 'sendAllFlips', 'session'];
  const TPM_HELP = {
    useCookie: ['Use a booster cookie', 'Flip from your island with the cookie buff. Needed for relisting.'],
    autoCookie: ['Buy a cookie when less than', 'Buys a new booster cookie when less than this is left, e.g. 1h or 2d. Empty = never.'],
    visitFriend: ['Flip on a friend\'s island', 'Name of the island owner to visit. Empty = your own island.'],
    angryCoopPrevention: ['Leave co-op auctions alone', 'Do not claim auctions that belong to co-op members.'],
    relist: ['Relist automatically', 'Put bought items back on the auction house.'],
    pingOnUpdate: ['Ping on TPM updates', 'Mention you when TPM updates. Needs a webhook.'],
    delay: ['Action delay (ms)', 'Pause between actions such as opening flips.'],
    waittime: ['Bed wait time', 'Timing used for auctions that are still in their grace period.'],
    clickDelay: ['Bed click delay (ms)', 'Delay between clicks when spamming a bed auction.'],
    bedSpam: ['Bed spam', 'Click repeatedly on bed auctions instead of timing one click.'],
    blockUselessMessages: ['Hide spam messages', 'Keep noisy chat lines out of the console.'],
    roundTo: ['Round relist price to digit', '6 turns 1,234,567 into 1,200,000.'],
    percentOfTarget: ['List at % of target', 'Price ranges and the percentage of the target price to list at.'],
    listHours: ['Listing duration (hours)', 'Price ranges and how many hours to list for.'],
    webhookFormat: ['Purchase message', 'Text of TPM\'s purchase message; {0}, {1}, … are filled in by TPM.'],
    skip: ['Skip the confirm screen', 'When to skip the confirmation click. Faster, but riskier.'],
    doNotRelist: ['Do not relist', 'What should stay in the inventory instead of being listed.'],
    autoRotate: ['Flip and rest rotation', 'Per account: hours of flipping and resting, e.g. 12f:12r. Planned restarts reset these timers.'],
  };
  const GROUPS = [
    ['Flipping', ['useCookie', 'autoCookie', 'visitFriend', 'delay', 'waittime', 'clickDelay', 'bedSpam', 'angryCoopPrevention', 'blockUselessMessages', 'pingOnUpdate']],
    ['Relisting', ['relist', 'percentOfTarget', 'listHours', 'roundTo', 'webhookFormat']],
  ];

  async function mountConfig(view) {
    view.dataset.kind = 'config';
    view.replaceChildren(h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api('/api/tpm-config'));
    if (!data) return;
    const values = JSON.parse(JSON.stringify(data.values || {}));
    let raw = false;
    const textarea = h('textarea', { class: 'textarea code', spellcheck: false, 'aria-label': 'TPM config as text' });

    const save = async (restart) => {
      const text = raw ? textarea.value : JSON.stringify(values, null, 4);
      const result = await run(api('/api/tpm-config', { text, restart }), restart ? 'Saved. TPM is restarting.' : 'Saved. Restart TPM to apply it.');
      if (result) mountConfig(view);
    };

    const row = (key, target) => {
      const helpEntry = TPM_HELP[key];
      return formRow(helpEntry ? helpEntry[0] : words(key), helpEntry ? helpEntry[1] : null, valueControl(target[key], (next) => { target[key] = next; }));
    };

    const draw = () => {
      const cards = [];
      for (const problem of data.problems) cards.push(alertBox('warn', 'Check this', problem));
      if (!data.exists) cards.push(alertBox('info', 'TPM has not written its config yet', 'TPM fills in all of its settings the first time it starts. Until then only the account details exist.'));
      if (raw) {
        textarea.value = JSON.stringify(values, null, 4);
        cards.push(card('TPM config as text', 'The whole file. Hidden values stay as they are unless you replace them. TPM adds its explanatory comments back the next time it starts.', textarea));
      } else {
        const used = new Set(ACCOUNT_KEYS);
        for (const [title, keys] of GROUPS) {
          const present = keys.filter((key) => key in values && (typeof values[key] !== 'object' || Array.isArray(values[key])));
          present.forEach((key) => used.add(key));
          if (present.length) cards.push(card(title, null, h('div', null, present.map((key) => row(key, values)))));
        }
        for (const [key, value] of Object.entries(values)) {
          if (used.has(key) || value === null || typeof value !== 'object' || Array.isArray(value)) continue;
          used.add(key);
          const helpEntry = TPM_HELP[key];
          cards.push(card(helpEntry ? helpEntry[0] : words(key), helpEntry ? helpEntry[1] : null, h('div', null, Object.keys(value).map((sub) => row(sub, value)))));
        }
        const rest = Object.keys(values).filter((key) => !used.has(key));
        if (rest.length) cards.push(card('Other', 'Settings this page has no description for.', h('div', null, rest.map((key) => row(key, values)))));
        if (cards.length === data.problems.length + (data.exists ? 0 : 1)) cards.push(h('div', { class: 'empty', text: 'Nothing to configure yet.' }));
      }
      view.replaceChildren(...cards, h('div', { class: 'sticky-actions' },
        button('Save and restart TPM', { icon: 'check', onclick: () => save(true) }), button('Save only', { variant: 'outline', onclick: () => save(false) }),
        h('span', { class: 'spacer' }),
        button(raw ? 'Back to the form' : 'Edit as text', { variant: 'ghost', icon: 'file', onclick: () => {
          if (raw) { try { Object.keys(values).forEach((key) => delete values[key]); Object.assign(values, JSON.parse(textarea.value)); } catch (_) { toast('The text is not valid JSON; fix it or save it as is.', 'bad'); return; } }
          raw = !raw; draw();
        } })));
    };
    draw();
  }

  // ----------------------------------------------------------------- settings

  const SETTING_LABELS = {
    restart_every: 'Planned restart every', auto_update: 'Update TPM automatically', notifications: 'Discord alerts',
    webhook_url: 'Alert webhook', webhook_username: 'Alert sender name', webhook_avatar_url: 'Alert sender picture',
    ping_on_alert: 'Mention me when it matters', notify_scheduled_restarts: 'Announce planned restarts',
    startup_timeout: 'Give up on a login after', stall_timeout: 'Restart when silent for',
    kick_restart_delay: 'Reconnect after a kick in', other_location_delay: 'Stay offline when I log in elsewhere',
    max_backoff: 'Longest wait between retries', stop_timeout: 'Time TPM gets to stop', tpm_log_retention_days: 'Keep TPM\'s dated logs (days)',
  };

  async function mountSettings(view) {
    view.dataset.kind = 'settings';
    view.replaceChildren(h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api('/api/settings'));
    if (!data) return;
    const changes = {};
    const rows = data.fields.map((field) => {
      let control;
      if (field.kind === 'bool') {
        control = switchControl(field.value, (next) => { changes[field.key] = next; });
      } else {
        control = h('input', { class: 'input' + (field.kind === 'duration' || field.kind === 'int' ? ' narrow' : ''), value: String(field.value), spellcheck: false,
          placeholder: field.kind === 'webhook' ? 'Empty = same channel as TPM' : String(field.default || ''), 'aria-label': SETTING_LABELS[field.key] || field.key });
        control.addEventListener('input', () => { changes[field.key] = field.kind === 'int' ? Number(control.value) : control.value; });
      }
      const help = field.help + (field.kind === 'duration' ? ' Examples: 30s, 5m, 1h, off.' : '');
      return formRow(SETTING_LABELS[field.key] || words(field.key), help, control);
    });
    view.replaceChildren(
      data.problems.length ? h('div', { class: 'stack' }, data.problems.map((problem) => alertBox('warn', 'Check this', problem))) : null,
      card('Scheduler settings', 'How nijasc-tpm looks after TPM. Changes apply the next time TPM starts.', h('div', null, rows)),
      card('Only on the command line', 'For safety these cannot be changed from the browser.', h('dl', { class: 'kv' },
        h('dt', { text: 'Dashboard password' }), h('dd', null, h('code', { text: 'nijasc-tpm web password' })),
        h('dt', { text: 'Tunnel and own domain' }), h('dd', null, h('code', { text: 'nijasc-tpm web tunnel' })),
        h('dt', { text: 'Turn the dashboard off' }), h('dd', null, h('code', { text: 'nijasc-tpm web disable' })))),
      h('div', { class: 'sticky-actions' },
        button('Save and restart TPM', { icon: 'check', onclick: async () => {
          if (!Object.keys(changes).length) { toast('Nothing was changed.'); return; }
          if (await run(api('/api/settings', { changes }), 'Saved. TPM is restarting.')) { await act('restart'); mountSettings(view); }
        } }),
        button('Save only', { variant: 'outline', onclick: async () => {
          if (!Object.keys(changes).length) { toast('Nothing was changed.'); return; }
          if (await run(api('/api/settings', { changes }), 'Saved.')) mountSettings(view);
        } })));
  }

  // ------------------------------------------------------------- first set-up

  function renderSetupProgress(box) {
    if (!S.setupSent) { box.replaceChildren(); return; }
    const st = S.data.status;
    const label = STATE_BADGES[st.state] || [st.state, '', true];
    box.replaceChildren(h('div', { class: 'row' }, badge(label[0], label[1], label[2]), h('span', { class: 'muted', text: st.detail || '' })));
  }

  function renderSetup(main) {
    const model = { igns: [], discord: '', webhook: '', alerts: 'same', alertsUrl: '', every: '1h' };
    const error = h('p', { class: 'error-text', role: 'alert' });
    const field = (label, help, control) => h('div', { class: 'field' }, h('label', { class: 'label', text: label }), control, help ? h('p', { class: 'help', text: help }) : null);
    const discord = h('input', { class: 'input', placeholder: 'e.g. 123456789012345678', inputMode: 'numeric' });
    const webhook = h('input', { class: 'input', type: 'url', placeholder: 'https://discord.com/api/webhooks/…', spellcheck: false });
    const alertsUrl = h('input', { class: 'input', type: 'url', placeholder: 'https://discord.com/api/webhooks/…', spellcheck: false, hidden: true });
    const every = h('input', { class: 'input narrow', value: '1h' });
    const radio = (value, title, text) => h('label', null, h('input', { type: 'radio', name: 'alerts', value, checked: value === 'same', onchange: () => { model.alerts = value; alertsUrl.hidden = value !== 'other'; } }),
      h('div', null, h('div', { class: 'strong', text: title }), h('div', { class: 'help', text })));
    const step = (number, title, ...body) => h('div', null, h('div', { class: 'step-title' }, h('span', { class: 'step-number', text: String(number) }), title), h('div', { class: 'step-body' }, body));
    const submit = button('Save and start TPM', { icon: 'play', onclick: async () => {
      error.textContent = '';
      if (!model.igns.length) { error.textContent = 'Add at least one Minecraft account first.'; return; }
      submit.disabled = true;
      try {
        const changes = { restart_every: every.value.trim() || '1h' };
        if (model.alerts === 'none') changes.notifications = false;
        else { changes.notifications = true; changes.webhook_url = model.alerts === 'other' ? alertsUrl.value.trim() : ''; }
        await api('/api/settings', { changes });
        await api('/api/account', { igns: model.igns.map((entry) => entry.name), discord_id: discord.value.trim(), webhook: webhook.value.trim(), flips_webhook: null, cofl_session: null, start: true });
        S.setupSent = true;
        toast('Saved. TPM is starting.');
      } catch (failure) {
        error.textContent = failure.message;
        submit.disabled = false;
      }
    } });
    main.append(h('div', { class: 'card center-card wide', id: 'setup' },
      h('div', { class: 'card-header' }, h('div', { class: 'titles' }, h('h1', { class: 'page-title', text: 'Set up your bot' }),
        h('p', { class: 'card-description', text: 'Three short steps. Afterwards TPM starts and this page turns into the dashboard.' }))),
      h('div', { class: 'card-content' }, h('div', { class: 'steps' },
        step(1, 'Minecraft account', h('p', { class: 'help', text: 'The account the bot plays on. Capital letters matter.' }), accountEditor(model, () => {})),
        step(2, 'Discord (optional)',
          field('Your Discord user ID', 'Lets TPM and the alerts mention you. In TPM\'s Discord server: /get_discord_id', discord),
          field('Webhook for TPM', 'Where TPM posts what it buys and sells. In Discord: channel settings > Integrations > Webhooks.', webhook),
          h('div', { class: 'field' }, h('div', { class: 'label', text: 'Alerts about crashes, kicks, sign-in codes and restarts' }),
            h('div', { class: 'choice' }, radio('same', 'Same channel as TPM', 'Uses the webhook above.'), radio('other', 'A different webhook', 'Keeps alerts apart from flips.'), radio('none', 'No alerts', 'You can turn them on later.')),
            alertsUrl)),
        step(3, 'Planned restarts', field('Restart TPM every', 'Keeps TPM fresh. Crashes, kicks and freezes are handled separately, right away. Examples: 1h, 6h, off.', every)),
        error, h('div', { class: 'row' }, submit, h('div', { id: 'setup-progress' }))))));
    main.style.display = 'grid';
    main.style.placeItems = 'start center';
  }

  boot();
})();
