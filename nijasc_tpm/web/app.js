/* nijasc-tpm dashboard. Plain JavaScript, no framework, no build step.
   Everything that comes from the server is put into the page as text
   (textContent / createTextNode), never as HTML. */
(() => {
  'use strict';

  // ------------------------------------------------------------------ helpers

  const SVG_NS = 'http://www.w3.org/2000/svg';
  // Which copy of this script is running: the page names it by a fingerprint of its content
  // ("/app.js?v=..."), and the server says which one it hands out. See applyState.
  const BUILT = (() => {
    try { return new URL(document.currentScript.src).searchParams.get('v') || ''; } catch (_) { return ''; }
  })();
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

  /* Replace everything inside an element. The DOM's own replaceChildren() prints the
     word "null" for a missing child; this skips null, undefined and false instead. */
  function fill(el, ...children) {
    el.textContent = '';
    append(el, children);
    return el;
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
    box: [['path', { d: 'M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z' }], ['path', { d: 'm3.3 7 8.7 5 8.7-5M12 22V12' }]],
    wallet: [['path', { d: 'M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1' }], ['path', { d: 'M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4' }]],
    chart: [['path', { d: 'M3 3v18h18M18 17V9M13 17V5M8 17v-3' }]],
    tag: [['path', { d: 'M12.59 2.59A2 2 0 0 0 11.17 2H4a2 2 0 0 0-2 2v7.17a2 2 0 0 0 .59 1.42l8.7 8.7a2.43 2.43 0 0 0 3.42 0l6.58-6.58a2.43 2.43 0 0 0 0-3.42z' }], ['circle', { cx: 7.5, cy: 7.5, r: 0.5 }]],
    image: [['rect', { width: 18, height: 18, x: 3, y: 3, rx: 2 }], ['circle', { cx: 9, cy: 9, r: 2 }], ['path', { d: 'm21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21' }]],
    trash: [['path', { d: 'M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2' }]],
    key: [['path', { d: 'm15.5 7.5 2.3 2.3a1 1 0 0 0 1.4 0l2.1-2.1a1 1 0 0 0 0-1.4L19 4M21 2l-9.6 9.6' }], ['circle', { cx: 7.5, cy: 15.5, r: 5.5 }]],
    pin: [['path', { d: 'M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0' }], ['circle', { cx: 12, cy: 10, r: 3 }]],
    trophy: [['path', { d: 'M7 3h10v6a5 5 0 0 1-10 0z' }], ['path', { d: 'M7 5H4.5v1.5A3.5 3.5 0 0 0 8 10M17 5h2.5v1.5A3.5 3.5 0 0 1 16 10' }], ['path', { d: 'M12 14v4M8 21h8M9.5 18h5' }]],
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
        h('div', { class: 'titles' + (description ? ' described' : '') }, h('h3', { class: 'card-title', text: title }),
          description ? h('p', { class: 'card-description' }, description) : null),
        opts.action || null) : null,
      h('div', { class: 'card-content' }, content),
      opts.footer ? h('div', { class: 'card-footer' }, opts.footer) : null);
  }

  function alertBox(kind, title, body, actions) {
    return h('div', { class: 'alert ' + kind, role: kind === 'bad' ? 'alert' : 'status' },
      icon(kind === 'info' ? 'info' : kind === 'ok' ? 'check' : 'alert'),
      h('div', { class: 'alert-title' }, title),
      actions ? h('div', { class: 'alert-actions' }, actions) : null,
      body ? h('div', { class: 'alert-body' }, body) : null);
  }

  const fmt = {
    int: (n) => Number(n || 0).toLocaleString('en-US'),
    /* Coins in short: three digits that count, whatever the size (1.20K, 87.3M, 900M, 1.20B).
       The exact number is in the tooltip wherever one is shown like this. */
    coins(n) {
      n = Number(n || 0);
      if (Math.abs(n) < 1000) return String(Math.round(n));
      const units = [[1e3, 'K'], [1e6, 'M'], [1e9, 'B']];
      const short = (value) => value.toFixed(Math.abs(value) >= 99.95 ? 0 : (Math.abs(value) >= 9.995 ? 1 : 2));
      let at = Math.abs(n) >= 1e9 ? 2 : (Math.abs(n) >= 1e6 ? 1 : 0);
      let text = short(n / units[at][0]);
      // 999,600 is not "1000K": it is 1.00M
      if (Math.abs(Number(text)) >= 1000 && at < units.length - 1) { at += 1; text = short(n / units[at][0]); }
      return text + units[at][1];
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
    time: (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }),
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
    account: storedAccount(), epoch: 0,   // which account is shown ('' = all of them), and a count of how often that changed
    lines: [], history: [], historyIndex: -1, chartAsTable: false, menu: null, forms: {},
    wizard: null, wizardModel: null,   // first-time set-up: the step shown (null = not running) and what was typed
    passkey: false,                    // a passkey may sign in to this dashboard (the sign-in form then offers it)
    net: { data: null, at: 0, range: 'recent', table: false, loading: false, error: '' },
    items: { data: null, at: 0, loading: false, error: '', selected: {} },   // selected: account -> Set of inventory keys
    worth: { data: null, at: 0, loading: false, span: '2d', lines: { purse: false, auctions: false } },
    flip: { data: null, at: 0, loading: false, span: 'today' },     // flipping time and what it earned, for the period chosen
    board: { data: null, at: 0, loading: false, error: '', span: 'all', sort: 'most' },     // the leaderboard, for the period chosen
    screens: { data: null, at: 0, loading: false, shot: null, shown: 24 },   // the library of pictures, and the one that is looked at
    plans: { data: null, loading: false },      // Coflnet's plans across accounts, once they were asked for
    menus: { data: null, loading: false },      // the game's menus the bot recorded for the checks, once they were asked for
    // Selling out: what the server says, and the plan as it is being put together on the page
    // (who takes part, whose inventory is sold, the amount to stop at as it was typed).
    liq: { data: null, at: 0, loading: false, choice: {}, amount: '' },
    // other servers that report to this one, and the console of one of their accounts that is open
    nodes: { data: null, at: 0, loading: false, error: '', console: null },
  };
  const now = () => Date.now() / 1000 + S.offset;
  const app = document.getElementById('app');

  // ------------------------------------------------------------- which account
  //
  // Every account is a bot of its own. The page is about one of them at a time, chosen in
  // the top bar, or about all of them together on the pages that can show a sum.

  const ALL_PAGES = ['overview', 'items', 'stats', 'leaderboard'];
  const HEADS = 'https://mc-heads.net/head/';

  function storedAccount() { try { return localStorage.getItem('nt-account') || ''; } catch (_) { return ''; } }
  function instances() { return (S.data && S.data.instances) || []; }
  function several() { return instances().length > 1; }

  /* The one account the page is about: the chosen one, else the first. */
  function current() {
    const list = instances();
    return list.find((entry) => entry.id === S.account) || list[0] || null;
  }

  /* True while every account is shown together: none is chosen, and the page can show a sum. */
  function showingAll() {
    return several() && ALL_PAGES.indexOf(S.tab) !== -1 && !instances().some((entry) => entry.id === S.account);
  }

  /* An address of the API with the account it is about. sum: on a page that shows all accounts, ask for all. */
  function scoped(path, sum) {
    const entry = current();
    const id = sum && showingAll() ? 'all' : (entry ? entry.id : S.account);
    return id ? path + (path.indexOf('?') === -1 ? '?' : '&') + 'instance=' + encodeURIComponent(id) : path;
  }

  /* What is sent to the server, with the account it is for. */
  function forAccount(body) {
    const entry = current();
    return entry ? Object.assign({ instance: entry.id }, body) : body;
  }

  /* The account's skin, or a plain figure where there is no name to ask for one. */
  function face(entry, size) {
    if (entry && typeof entry.head === 'string' && IGN.test(entry.head)) {
      return h('img', { class: 'head ' + (size || ''), src: HEADS + entry.head + '/64', alt: '', referrerPolicy: 'no-referrer' });
    }
    return h('span', { class: 'head none ' + (size || '') }, icon('user'));
  }

  /* What was loaded belongs to the account that was shown before: it is forgotten, and whatever
     is still on its way is not taken any more (every loader looks at S.epoch). */
  function forgetAccount() {
    S.epoch += 1;
    S.items = { data: null, at: 0, loading: false, error: '', selected: {} };
    S.net.data = null; S.net.at = 0; S.net.loading = false;
    S.worth.data = null; S.worth.at = 0; S.worth.loading = false;
    S.flip.data = null; S.flip.at = 0; S.flip.loading = false;
    S.board.data = null; S.board.at = 0; S.board.loading = false; S.board.error = '';
    S.screens = { data: null, at: 0, loading: false, shot: null, shown: 24 };
    S.plans = { data: null, loading: false };
    S.menus = { data: null, loading: false };
    S.lines = [];
  }

  async function chooseAccount(id) {
    if (S.menu) { S.menu.remove(); S.menu = null; }
    // The server is asked first, and only when it has answered is the page about that account.
    // Chosen before the answer, a request that failed left the page showing one account while
    // its buttons (Save, Restart, Send) were already for the other.
    // Asked for by its id, not through scoped(): an account that was just added is not in
    // the list this page has yet.
    const asked = S.choosing = (S.choosing || 0) + 1;
    const data = await run(api('/api/state' + (id ? '?instance=' + encodeURIComponent(id) : '')));
    if (!data || asked !== S.choosing) return;          // refused, or another account was chosen meanwhile
    S.account = id;
    try { localStorage.setItem('nt-account', id); } catch (_) { /* private mode */ }
    forgetAccount();
    S.data = data;
    renderShell();
    connect();
  }

  /* The button in the top bar that says whose page this is. Only there with several accounts. */
  function accountSwitch() {
    if (!several()) return h('span', { hidden: true });
    const all = showingAll();
    const entry = current();
    const needy = instances().filter((other) => other.state === 'needs attention' || other.state === 'sign-in needed').length;
    const el = h('button', { type: 'button', class: 'btn outline sm switcher', title: 'Choose the account', 'aria-haspopup': 'menu' },
      all ? icon('grid') : face(entry, 'xs'), h('span', { class: 'truncate', text: all ? 'All accounts' : entry.label }),
      needy ? h('span', { class: 'dot needy', title: fmt.plural(needy, 'account') + (needy === 1 ? ' needs you' : ' need you') }) : null, icon('chevron'));
    el.dataset.menu = '1';
    el.addEventListener('click', () => accountMenu(el));
    return el;
  }

  function accountMenu(anchor) {
    if (S.menu && S.menu.isConnected) { S.menu.remove(); S.menu = null; return; }
    const all = showingAll();
    const entry = current();
    const choice = (id, here, content) => h('button', { type: 'button', role: 'menuitemradio', 'aria-checked': String(here), onclick: () => chooseAccount(id) },
      content, here ? icon('check') : null);
    S.menu = h('div', { class: 'menu accounts', role: 'menu' },
      ALL_PAGES.indexOf(S.tab) !== -1 ? choice('', all, [icon('grid'), h('span', { class: 'grow', text: 'All accounts' })]) : null,
      instances().map((other) => {
        const [label, kind] = STATE_BADGES[other.state] || [other.state, ''];
        return choice(other.id, !all && entry.id === other.id, [face(other, 'xs'), h('span', { class: 'grow truncate', text: other.label }), badge(label, kind)]);
      }),
      h('div', { class: 'separator' }),
      h('button', { type: 'button', role: 'menuitem', onclick: () => { S.menu.remove(); S.menu = null; openTab('accounts'); } }, icon('plus'), h('span', { class: 'grow', text: 'Add or remove accounts' })));
    anchor.parentElement.appendChild(S.menu);
  }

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
      if (response.status === 401 && path !== '/api/login' && path !== '/api/passkey/login') showLogin();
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

  /* A page whose first load failed: it says so and offers to try again. (Why it failed was shown
     as it happened; left at "Loading…", the page said for good that something was still coming.) */
  function failedLoad(view, again) {
    fill(view, h('div', { class: 'empty' }, h('p', { text: 'This page could not be loaded.' }),
      button('Try again', { variant: 'outline sm', icon: 'refresh', onclick: again })));
  }

  function confirmDialog({ title, text, confirm, destructive, body, single }) {
    return new Promise((resolve) => {
      const opener = document.activeElement;
      const close = (value) => {
        overlay.remove();
        document.removeEventListener('keydown', onKey, true);
        // back to where the keyboard was, if that is still on the page
        if (opener && opener.isConnected && typeof opener.focus === 'function') opener.focus();
        resolve(value);
      };
      const inside = () => Array.from(overlay.querySelectorAll('button, input, textarea, select, a[href]')).filter((el) => !el.disabled);
      const onKey = (event) => {
        if (event.key === 'Escape') { event.preventDefault(); close(false); return; }
        // Enter in a field of the dialog is "go on", as in any form: to the next field that is
        // still empty, and from the last one to the answer
        if (event.key === 'Enter' && event.target && event.target.tagName === 'INPUT' && overlay.contains(event.target)) {
          event.preventDefault();
          const fields = Array.from(overlay.querySelectorAll('input'));
          const next = fields.slice(fields.indexOf(event.target) + 1).find((el) => !el.value);
          if (next) next.focus(); else close(true);
          return;
        }
        if (event.key !== 'Tab') return;
        // the keyboard stays in the dialog: behind it is a page that cannot be seen
        const all = inside();
        if (!all.length) return;
        const first = all[0], last = all[all.length - 1];
        if (!overlay.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
        else if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      };
      const ok = button(confirm || 'Continue', { variant: destructive ? 'destructive' : '', onclick: () => close(true) });
      const cancel = single ? null : button('Cancel', { variant: 'outline', onclick: () => close(false) });
      const heading = h('h2', { id: 'dialog-title', text: title });
      const overlay = h('div', { class: 'overlay', onclick: (event) => { if (event.target === overlay) close(false); } },
        h('div', { class: 'dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'dialog-title' },
          heading, text ? h('p', { text }) : null, body || null,
          h('div', { class: 'actions' }, cancel, ok)));
      document.body.appendChild(overlay);
      document.addEventListener('keydown', onKey, true);
      // The cursor goes to the first field if there is one to fill in, else to "Cancel": a
      // question is asked because the answer restarts, sells or deletes something, and a second
      // Enter on the button that opened the dialog must not be the yes. Where there is nothing
      // to decide (one button), it goes to that button.
      const field = overlay.querySelector('input, textarea, select');
      (field || cancel || ok).focus();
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
    // only the button's own picture: drawing the page anew would empty every form on it
    const own = document.getElementById('theme');
    if (own) fill(own, icon(next === 'dark' ? 'sun' : 'moon'));
  }
  applyTheme(storedTheme());
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(storedTheme()));

  // ----------------------------------------------------------------- passkeys
  //
  // Signing in with a fingerprint, a face or a security key (WebAuthn). The server makes up
  // what is to be signed and checks the answer (nijasc_tpm/webauthn.py); the browser only
  // carries both between the server and the device. Bytes travel as base64url text.

  function textToBytes(text) {
    const raw = atob(String(text).replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((String(text).length + 3) % 4));
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  }

  function bytesToText(buffer) {
    const bytes = new Uint8Array(buffer);
    let raw = '';
    for (let i = 0; i < bytes.length; i++) raw += String.fromCharCode(bytes[i]);
    return btoa(raw).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  /* True where this browser can use a passkey for this page: it knows passkeys, the page came
     over https (or from this machine), and its address is a name, not a number. */
  function passkeysPossible() {
    const host = location.hostname;
    return Boolean(window.PublicKeyCredential && navigator.credentials) && window.isSecureContext !== false
      && !/^[0-9.]+$/.test(host) && host.indexOf(':') === -1 && (location.protocol === 'https:' || host === 'localhost');
  }

  /* What the device said when no passkey came of it, in words. */
  function passkeyTrouble(failure) {
    if (failure instanceof ApiError) return failure.message;
    if (failure && failure.name === 'InvalidStateError') return 'This device has a passkey for the dashboard already.';
    return 'No passkey was used: it was cancelled, or took too long.';
  }

  const passkeyIds = (list) => (list || []).map((entry) => ({ type: entry.type, id: textToBytes(entry.id) }));

  async function passkeySignIn() {
    const asked = (await api('/api/passkey/options', { for: 'login' })).publicKey;
    asked.challenge = textToBytes(asked.challenge);
    asked.allowCredentials = passkeyIds(asked.allowCredentials);
    const answer = await navigator.credentials.get({ publicKey: asked });
    await api('/api/passkey/login', { id: bytesToText(answer.rawId), client: bytesToText(answer.response.clientDataJSON),
      device: bytesToText(answer.response.authenticatorData), signature: bytesToText(answer.response.signature) });
  }

  async function passkeyAdd(name, password) {
    const asked = (await api('/api/passkey/options', { for: 'add', password: password })).publicKey;
    asked.challenge = textToBytes(asked.challenge);
    asked.user.id = textToBytes(asked.user.id);
    asked.excludeCredentials = passkeyIds(asked.excludeCredentials);
    const made = await navigator.credentials.create({ publicKey: asked });
    return api('/api/passkey/add', { name: name, client: bytesToText(made.response.clientDataJSON), attestation: bytesToText(made.response.attestationObject) });
  }

  // -------------------------------------------------------------------- login

  function showLogin(message) {
    if (S.es) { S.es.close(); S.es = null; }
    S.data = null;
    // It is there already: requests that were on their way when the session ended come back
    // one after the other, and each would put an empty form in the place of a half-typed password.
    if (app.dataset.view === 'login' && !message) return;
    app.dataset.view = 'login';
    const error = h('p', { class: 'error-text', role: 'alert', text: message || '' });
    const input = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', required: true, placeholder: 'Dashboard password', 'aria-label': 'Password' });
    const submit = button('Sign in', { type: 'submit', icon: 'lock' });
    const form = h('form', { class: 'stack', onsubmit: async (event) => {
      event.preventDefault();
      submit.disabled = true;
      error.textContent = '';
      try {
        await api('/api/login', { password: input.value });
        app.dataset.view = '';      // should the form be needed after all (a cookie that was not kept), it is drawn anew
        boot();
      } catch (failure) {
        error.textContent = failure.message;
        submit.disabled = false;
        input.select();
      }
    } }, h('div', { class: 'field' }, input), error, submit);
    // a passkey was added for the dashboard, and this browser can use one here
    if (S.passkey && passkeysPossible()) {
      const withKey = button('Sign in with a passkey', { variant: 'outline', icon: 'key', onclick: async () => {
        withKey.disabled = true;
        error.textContent = '';
        try {
          await passkeySignIn();
          app.dataset.view = '';
          boot();
        } catch (failure) {
          error.textContent = passkeyTrouble(failure);
          withKey.disabled = false;
        }
      } });
      form.append(withKey);
    }
    fill(app, h('div', { class: 'center-page' }, h('div', { class: 'card center-card' },
      h('div', { class: 'card-header' }, h('div', { class: 'titles' },
        h('div', { class: 'brand' }, h('span', { class: 'brand-mark', text: 'nt' }), 'nijasc-tpm'),
        h('p', { class: 'card-description', text: 'Sign in to manage your TPM bot.' }))),
      h('div', { class: 'card-content' }, form,
        h('p', { class: 'help' }, 'Forgot the password? On the server run: ', h('code', { class: 'nowrap', text: 'nijasc-tpm web password' }))))));
    input.focus();
  }

  // ----------------------------------------------------------- live connection

  function connect() {
    if (S.es) S.es.close();
    const es = new EventSource(scoped('/api/stream'));
    S.es = es;
    es.addEventListener('backlog', (event) => { S.lines = JSON.parse(event.data); consoleReset(); });
    es.addEventListener('lines', (event) => {
      const lines = JSON.parse(event.data);
      S.lines.push(...lines);
      if (S.lines.length > 3000) S.lines.splice(0, S.lines.length - 2500);
      consoleAppend(lines);
    });
    es.addEventListener('state', (event) => { if (S.es === es) applyState(JSON.parse(event.data)); });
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
    // On a phone there is no room for it: "Live" is not shown at all, a lost connection as its dot.
    return h('span', { id: 'conn', class: 'badge ' + (S.connected ? 'outline hide-sm' : 'warn'), title: S.connected ? 'Live updates are on' : 'Trying to reconnect',
      'aria-label': S.connected ? 'Live' : 'Reconnecting' },
      h('span', { class: 'dot' }), h('span', { class: 'hide-sm', text: S.connected ? 'Live' : 'Reconnecting' }));
  }

  function applyState(data) {
    // A different version answers: nijasc-tpm was updated. Load the new page.
    if (S.version && data.version && data.version !== S.version) { location.reload(); return; }
    // A cache between the server and this browser handed out an old copy of this script
    // (Cloudflare keeps scripts for hours): the server serves another one than is running
    // here. Load the page again, once for each such difference, so that a cache which
    // keeps answering with the old copy cannot make the page reload for ever.
    if (BUILT && data.assets && data.assets !== BUILT) {
      let before = null;
      try {
        before = sessionStorage.getItem('nt-reloaded-for');
        if (before !== data.assets) sessionStorage.setItem('nt-reloaded-for', data.assets);
      } catch (_) { before = data.assets; /* nowhere to remember it: do not risk a loop */ }
      if (before !== data.assets) { location.reload(); return; }
    }
    const first = !S.data;
    const wasSetup = S.data && S.data.setup_needed;
    // Which accounts there are, not what they are called at the moment: a name changes with
    // every sign-in of a bot that logs in with a token, and drawing the whole page anew
    // throws away whatever is being typed into a form.
    const listed = (list) => (list || []).map((entry) => entry.id).join(',');
    const sameAccounts = S.data && listed(S.data.instances) === listed(data.instances);
    S.data = data;
    S.version = data.version || '';
    S.offset = data.time - Date.now() / 1000;
    // The chosen account was removed (here or in another window): back to all of them, and
    // what was loaded about it does not stay on the page under another name.
    if (S.account && !instances().some((entry) => entry.id === S.account)) {
      S.account = '';
      try { localStorage.removeItem('nt-account'); } catch (_) { /* private mode */ }
      forgetAccount();
    }
    if (first || wasSetup !== data.setup_needed || !sameAccounts) renderShell();
    else updateView();
  }

  /* Nothing can be shown yet, and the server does not answer: say so (it is asked again). */
  function notAnswering() {
    app.dataset.view = 'wait';
    fill(app, h('div', { class: 'center-page' }, h('div', { class: 'card center-card' }, h('div', { class: 'card-content' },
      h('p', { class: 'strong', text: 'The dashboard is not answering.' }),
      h('p', { class: 'muted', text: 'Retrying in a few seconds…' })))));
  }

  async function boot() {
    let session;
    try {
      session = await api('/api/session');
    } catch (_) {
      if (!S.data) notAnswering();
      setTimeout(boot, 4000);
      return;
    }
    S.passkey = Boolean(session.passkey);
    if (!session.authenticated) {
      showLogin(session.password_set ? '' : 'No password is set yet. On the server run: nijasc-tpm web password');
      return;
    }
    let data;
    try {
      data = await api(scoped('/api/state'));
    } catch (failure) {
      // Signed out meanwhile: the sign-in form is there already. Anything else is tried again:
      // left as it was, the page stood there without news for good.
      if (failure instanceof ApiError && failure.status === 401) return;
      if (!S.data) notAnswering();
      setTimeout(boot, 4000);
      return;
    }
    applyState(data);
    connect();
  }

  // -------------------------------------------------------------------- shell

  /* Every page there is: id, name, icon. */
  const TABS = [
    ['overview', 'Overview', 'grid'], ['nodes', 'Nodes', 'globe'], ['items', 'Items', 'box'], ['liquidate', 'Liquidate', 'coins'], ['stats', 'Statistics', 'chart'], ['network', 'Network', 'activity'],
    ['leaderboard', 'Leaderboard', 'trophy'], ['console', 'Console', 'terminal'],
    ['screens', 'Screenshots', 'image'],
    ['settings', 'Settings', 'sliders'], ['accounts', 'Accounts', 'user'], ['config', 'TPM config', 'file'], ['coflnet', 'Coflnet', 'coins'],
    ['danger', 'Danger zone', 'alert'],
  ];
  /* What the row at the top shows: a page, or several pages that share one place there (the
     first one names it; the others are reached through the small row below it). */
  const NAV = [['overview', 'nodes'], ['items', 'liquidate'], ['stats', 'network'], ['leaderboard'], ['console', 'screens'], ['settings', 'accounts', 'config', 'coflnet', 'danger']];
  const SUB_NAMES = { overview: 'This server', stats: 'Flips', settings: 'General' };       // a page's name inside its group, where it differs
  // On a phone the places share the bottom edge, six in a row: a long name stands there in short.
  const SHORT_NAMES = { stats: 'Stats', leaderboard: 'Leaders' };

  function renderShell() {
    if (!S.data) return;
    app.dataset.view = 'shell';
    const dark = document.documentElement.dataset.theme === 'dark';
    const top = h('header', { class: 'topbar' }, h('div', { class: 'topbar-inner' + (several() ? ' has-switch' : '') },
      h('div', { class: 'brand' }, h('span', { class: 'brand-mark', text: 'nt' }), h('span', { class: 'brand-name', text: 'nijasc-tpm' }),
        S.version ? h('span', { class: 'brand-version', text: 'v' + S.version, title: 'nijasc-tpm ' + S.version + (S.data.status && S.data.status.tpm_version ? ', TPM ' + S.data.status.tpm_version : '') }) : null,
        h('small', { text: S.data.host || '' })),
      h('div', { class: 'spacer' }),
      h('div', { class: 'switch-wrap', id: 'switch-wrap' }),
      connectionBadge(),
      Object.assign(button('', { variant: 'ghost icon-only', icon: dark ? 'sun' : 'moon', label: 'Switch theme', title: 'Switch theme', onclick: toggleTheme }), { id: 'theme' }),
      // signed out only when the server says so: otherwise the session is still good, and the form would lie
      button('', { variant: 'ghost icon-only', icon: 'logout', label: 'Sign out', title: 'Sign out', onclick: async () => { if (await run(api('/api/logout', {}))) showLogin(); } })));
    const main = h('main', { class: 'main', id: 'main' });
    fill(app, h('div', { class: 'shell' }, top, main));
    if (S.data.setup_needed || wizardActive()) { renderSetup(main); return; }
    const fromHash = location.hash.replace('#', '');
    if (TABS.some(([id]) => id === fromHash)) S.tab = fromHash;
    renderSwitch();
    const page = (id) => TABS.find((entry) => entry[0] === id);
    const group = NAV.find((members) => members.indexOf(S.tab) !== -1) || NAV[0];
    const tabs = h('nav', { class: 'tabs-list', 'aria-label': 'Pages' }, NAV.map((members) => {
      const [id, label, iconName] = page(members[0]);
      const here = members === group;
      // the short name is drawn by the style sheet (and only on a phone): the button is still called by its whole name
      const short = SHORT_NAMES[id];
      return h('button', { type: 'button', class: 'tab', 'aria-current': here ? 'page' : null, 'aria-selected': String(here), 'aria-label': short ? label : null,
        onclick: () => openTab(id) }, icon(iconName), h('span', short ? { text: label, dataset: { short: short } } : { text: label }));
    }));
    const sub = group.length > 1 ? h('div', { class: 'subtabs', role: 'tablist', 'aria-label': page(group[0])[1] }, group.map((id) =>
      h('button', { type: 'button', class: 'subtab', role: 'tab', 'aria-selected': String(S.tab === id), onclick: () => openTab(id), text: SUB_NAMES[id] || page(id)[1] }))) : null;
    const view = h('div', { id: 'view', class: 'stack' });
    const banner = h('div', { id: 'update-banner' });
    main.append(h('div', { class: 'stack' }, banner, tabs, sub, view));
    // where the row is wider than the screen, the chosen page is scrolled into it
    const chosen = sub ? sub.querySelector('[aria-selected="true"]') : null;
    if (chosen && sub.scrollWidth > sub.clientWidth) sub.scrollLeft = Math.max(0, chosen.offsetLeft + chosen.offsetWidth - sub.clientWidth + 28);
    renderUpdateBanner(banner);
    S.forms = {};
    ({ overview: mountOverview, nodes: mountNodes, items: mountItems, stats: mountStats, leaderboard: mountBoard, network: mountNetwork, console: mountConsole, screens: mountScreens, liquidate: mountLiquidate, accounts: mountAccounts, config: mountConfig, settings: mountSettings, coflnet: mountCoflnet, danger: mountDanger })[S.tab](view);
  }

  /* The account switch follows what is chosen and how the accounts are doing. */
  function renderSwitch() {
    const wrap = document.getElementById('switch-wrap');
    if (!wrap) return;
    const entry = current();
    keyed(wrap, 'switch', [several(), showingAll(), entry && [entry.id, entry.label, entry.head], instances().map((other) => other.state)], accountSwitch);
  }

  function openTab(id) {
    S.tab = id;
    history.replaceState(null, '', '#' + id);
    renderShell();
  }

  /* Called for every state update: refresh only the parts that show live data. */
  function updateView() {
    const view = document.getElementById('view');
    if (view && S.tab === 'overview') mountOverview(view);
    if (view && S.tab === 'stats') mountStats(view);
    if (view && S.tab === 'coflnet') mountCoflnet(view);
    if (view && S.tab === 'network' && Date.now() - S.net.at > 15000) loadNetwork();
    if (view && S.tab === 'items' && Date.now() - S.items.at > 10000) loadItems();
    if (view && S.tab === 'leaderboard' && Date.now() - S.board.at > 30000) loadBoard();
    if (view && S.tab === 'screens' && Date.now() - S.screens.at > 60000) loadScreens();
    if (view && S.tab === 'nodes') { if (Date.now() - S.nodes.at > 3000) loadNodes(); else mountNodes(view); }
    // while something is being sold the numbers move: every few seconds; otherwise now and then
    if (view && S.tab === 'liquidate' && Date.now() - S.liq.at > (S.data.liquidation && S.data.liquidation.state === 'running' ? 5000 : 20000)) loadLiquidation();
    const banner = document.getElementById('update-banner');
    if (banner) renderUpdateBanner(banner);
    renderSwitch();
    const wizard = document.getElementById('wizard-live');
    if (wizard) renderWizardLive(wizard);
    const tunnel = document.getElementById('tunnel-live');
    if (tunnel) renderTunnelLive(tunnel);
    for (const box of document.querySelectorAll('[data-cofl-link]')) renderCoflLink(box);
    const about = document.getElementById('about-update');
    if (about) renderAbout(about);
  }

  setInterval(() => {
    for (const el of document.querySelectorAll('[data-since]')) el.textContent = fmt.dur(now() - Number(el.dataset.since));
    for (const el of document.querySelectorAll('[data-until]')) {
      const left = Number(el.dataset.until) - now();
      el.textContent = left > 0 ? fmt.dur(left) : (el.dataset.over || 'a moment');
    }
    // a flipping clock that is running: what it showed when it was read, plus the time since
    for (const el of document.querySelectorAll('[data-flipped]')) el.textContent = fmt.dur(Number(el.dataset.flipped) + Math.max(0, now() - Number(el.dataset.read)));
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

  /* Restart, pause, resume, update. For the account that is shown; with several accounts and
     none chosen, for the one named in extra ("instance"), else for all of them. */
  function act(action, extra, message) {
    const whose = several() && !showingAll() ? { instance: current().id } : {};
    return run(api('/api/action', Object.assign({ action }, whose, extra || {})), message);
  }

  function pauseMenu(anchor) {
    if (S.menu && S.menu.isConnected) { S.menu.remove(); S.menu = null; return; }
    const item = (label, seconds) => h('button', { type: 'button', onclick: () => { S.menu.remove(); S.menu = null; act('pause', { seconds }, 'Paused'); } }, label);
    S.menu = h('div', { class: 'menu', role: 'menu' }, h('div', { class: 'menu-label', text: 'Take the bot offline for' }),
      item('15 minutes', 900), item('1 hour', 3600), item('2 hours', 7200), item('6 hours', 21600), item('Until I resume it', 0));
    anchor.parentElement.appendChild(S.menu);
  }

  /* What one account needs from you right now, as alerts that say whose they are. */
  /* An account that is on hold while nothing sells out: what is left of a plan, or a hold that
     was typed into the console. It buys nothing until somebody says so, so say it here. */
  function holdAlert(entry) {
    if (!entry || !entry.hold || (S.data.liquidation && S.data.liquidation.state !== 'idle')) return null;
    return alertBox('info', entry.label + ' is on hold', 'It sells and collects, and buys nothing.',
      button('Buy again', { variant: 'sm', icon: 'play', onclick: () => run(api('/api/liquidation', { action: 'release', instance: entry.id }), entry.label + ' buys again in a moment.') }));
  }

  /* The accounts of an entry that have no booster cookie: something only a person can fix. */
  function cookieless(entry) {
    return ((entry && entry.cookies) || []).filter((cookie) => cookie.active === false).map((cookie) => cookie.name);
  }

  /* A booster cookie that runs out within two days, in words; '' while there is time. */
  function cookieSoon(entry) {
    const ends = ((entry && entry.cookies) || []).filter((cookie) => cookie.active && cookie.ends).map((cookie) => cookie.ends).sort()[0];
    return ends && ends - now() < 2 * 86400 ? ends : 0;
  }

  /* Where an account is in the game, as its scoreboard says: on its island, in the hub, in a
     lobby, in limbo. Outside of SkyBlock the bot cannot flip, so those two are said in the
     colour of a warning. null where nothing is known: not in the game, or between two servers. */
  const PLACE_WORDS = {
    island: 'On its own island', visit: 'On somebody else\u2019s island', hub: 'In the hub', skyblock: 'In SkyBlock',
    lobby: 'In a lobby', limbo: 'In limbo, where Hypixel puts players who are idle',
  };
  function whereabouts(entry) {
    const places = (entry && entry.locations) || [];
    if (!places.length) return null;
    const box = h('span');
    places.forEach((place, index) => {
      if (index) box.append(', ');
      const away = place.kind === 'lobby' || place.kind === 'limbo';
      // what the scoreboard itself says, where the place is called something else here ("Hub": "Village")
      const said = place.kind !== 'island' && place.area && place.area !== place.label ? ' (' + place.area + ')' : '';
      const title = (PLACE_WORDS[place.kind] || 'Where it is in the game') + said + (away ? '. TPM brings it back to SkyBlock by itself.' : '');
      box.append(h('span', { class: 'place' + (away ? ' away' : ''), title: title },
        icon('pin'), (places.length > 1 ? place.name + ': ' : '') + place.label));
    });
    return box;
  }

  function cookieAlert(entry) {
    const names = cookieless(entry);
    if (!names.length) return null;
    // TPM finds out about a new cookie when it starts: hence the button
    return alertBox('bad', 'Action required: ' + names.join(', ') + (names.length === 1 ? ' has' : ' have') + ' no booster cookie',
      'Without one the bot cannot use the auction house from its island, and it cannot buy one by itself either: the bazaar needs the cookie too. '
      + 'Buy a booster cookie in the game and eat it, then restart the bot. From then on it gets the next one before the last runs out.',
      button('Restart', { variant: 'sm', icon: 'refresh', onclick: () => run(api('/api/action', { action: 'restart', instance: entry.id }), entry.label + ' is restarting.') }));
  }

  /* A step of the upkeep that failed again and again (collecting, claiming bids, relisting,
     listing), with what the bot said. The bot clicks through the game's menus; when one of them
     is not what it expects, this is where that shows. */
  const UPKEEP_STEPS = { collect: 'Collecting sold auctions', bids: 'Claiming bids', relist: 'Relisting expired auctions', sell: 'Listing the inventory' };
  function troubleAlerts(entry) {
    return ((entry && entry.trouble) || []).map((trouble) => alertBox('warn',
      (UPKEEP_STEPS[trouble.step] || 'A step of the upkeep') + ' does not work for ' + trouble.account,
      h('span', null, 'It failed ' + trouble.times + ' times in a row, last at ' + fmt.time(trouble.at) + '. The bot said: \u201c' + trouble.text + '\u201d '
        + 'The other steps go on. Until this one works again, what it would have dealt with waits in the game.'),
      button('Open Items', { variant: 'sm', icon: 'box', onclick: () => openTab('items') })));
  }

  function accountAlerts(entry) {
    const who = entry.label;
    const mine = { instance: entry.id };
    const alerts = [];
    const cookie = cookieAlert(entry);
    if (cookie) alerts.push(cookie);
    alerts.push(...troubleAlerts(entry));
    const held = holdAlert(entry);
    if (held) alerts.push(held);
    if (entry.login) {
      alerts.push(alertBox('warn', 'Microsoft sign-in needed for ' + who,
        h('div', null, h('div', null, 'Open ', h('a', { href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer', text: 'microsoft.com/link' }), ' and enter this code:'),
          h('div', { class: 'signin-code mono', text: entry.login.code }),
          h('div', null, 'Sign in with the Microsoft account that owns ' + who + '. The code is valid for ', h('span', { dataset: { until: entry.login.expires_at }, text: fmt.dur(entry.login.expires_at - now()) }), '.')),
        h('a', { class: 'btn sm', href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Open')));
    }
    if (entry.state === 'needs attention') {
      alerts.push(alertBox('bad', who + ' is stopped and needs you', entry.halted_reason || entry.detail || '',
        button('Try again', { variant: 'sm', icon: 'play', onclick: () => act('resume', mine, 'Starting TPM for ' + who) })));
    }
    const links = coflLinks(entry.cofl);
    if (entry.cofl.linked === false || links.length) {
      alerts.push(alertBox('warn', 'Coflnet is not linked for ' + who,
        'It uses Coflnet\'s free flip finder until you sign in on Coflnet\'s page with the account that has your plan.',
        links.length ? links.map((link) => h('a', { class: 'btn sm', href: link.url, target: '_blank', rel: 'noopener noreferrer',
          // opening it tells the bot that somebody is signing in: it then asks Coflnet every few seconds whether it is done
          onclick: () => { api('/api/cofl', { action: 'opened', instance: entry.id }).catch(() => {}); } }, icon('external'), 'Sign in to Coflnet'))
          : button('Open ' + who, { variant: 'outline sm', onclick: () => chooseAccount(entry.id) })));
    }
    for (const problem of entry.problems || []) alerts.push(alertBox('warn', 'Configuration problem of ' + who, problem));
    return alerts;
  }

  /* Profit per hour is measured over the flipping time between the first and the last worth
     that was written down. Where that is clearly less than the whole flipping time shown next
     to it, the page says over how much, so that the numbers add up for whoever checks them.
     Returns that time, or 0 where there is nothing to say. */
  function partOfFlipping(flip) {
    return flip.measured > 0 && flip.seconds - flip.measured > Math.max(60, flip.seconds * 0.05) ? flip.measured : 0;
  }

  /* Every account in a row: its skin, what it is doing, what it has and what it earned today. */
  function accountsCard() {
    const figure = (value, label, title) => h('div', { class: 'account-figure', title: title },
      h('div', { class: 'strong tabular', text: value }), h('div', { class: 'muted small', text: label }));
    const rows = instances().map((entry) => {
      const [label, kind, dot] = STATE_BADGES[entry.state] || [entry.state, '', true];
      const mine = { instance: entry.id };
      const meta = h('span', { class: 'account-meta muted small' });
      const parts = [];
      const flip = entry.flip || { seconds: 0, profit: null, per_hour: null, flipping: false };
      const where = whereabouts(entry);
      if (where) parts.push(where);
      // what the account waits for, unless that is its Microsoft sign-in: the code stands in the alert above already
      if (entry.state !== 'online' && entry.detail && !entry.login) parts.push(entry.detail);
      if (flip.seconds >= 1) parts.push('flipped ' + fmt.dur(flip.seconds) + ' today');
      if (entry.next_restart_at) parts.push(h('span', null, 'restart in ', h('span', { dataset: { until: entry.next_restart_at }, text: fmt.dur(entry.next_restart_at - now()) })));
      if (cookieSoon(entry)) parts.push(h('span', null, 'cookie ends in ', h('span', { dataset: { until: cookieSoon(entry) }, text: fmt.dur(cookieSoon(entry) - now()) })));
      parts.forEach((part, index) => { if (index) meta.append(' \u00b7 '); meta.append(part); });
      return h('div', { class: 'list-item account-row' },
        h('button', { type: 'button', class: 'account-open', title: 'Show ' + entry.label + ' alone', onclick: () => chooseAccount(entry.id) },
          face(entry, 'lg'),
          h('span', { class: 'account-who' }, h('span', { class: 'account-name' }, h('span', { class: 'truncate', text: entry.label }), badge(label, kind, dot),
            cookieless(entry).length ? badge('Action required', 'bad') : null, entry.hold ? badge('On hold', 'info') : null), meta)),
        figure(entry.money ? fmt.coins(entry.money.total) : '\u2013', 'worth',
          entry.money ? fmt.int(entry.money.total) + ' coins: the purse plus everything on the auction house' : 'Shown once the account has joined SkyBlock'),
        figure(flip.profit === null ? '\u2013' : signedCoins(flip.profit), 'today',
          flip.profit === null ? 'Shown once its worth was written down twice today' : fmt.int(flip.profit) + ' coins: what it is worth more than at midnight'),
        figure(flip.per_hour === null ? '\u2013' : signedCoins(flip.per_hour), 'per hour' + (flip.per_hour !== null && partOfFlipping(flip) ? ', over ' + fmt.dur(flip.measured) : ''),
          flip.per_hour === null ? 'Shown after ten minutes of flipping today' : fmt.int(flip.per_hour) + ' coins per hour of flipping today'),
        h('div', { class: 'account-actions' },
          entry.paused
            ? button('', { variant: 'ghost icon-only sm', icon: 'play', label: 'Resume ' + entry.label, title: 'Resume', onclick: () => act('resume', mine, 'Resuming ' + entry.label) })
            : button('', { variant: 'ghost icon-only sm', icon: 'pause', label: 'Pause ' + entry.label, title: 'Take it offline until you resume it', onclick: () => act('pause', mine, entry.label + ' is paused') }),
          button('', { variant: 'ghost icon-only sm', icon: 'refresh', label: 'Restart ' + entry.label, title: 'Restart its TPM', onclick: async () => {
            if (await confirmDialog({ title: 'Restart ' + entry.label + ' now?', text: 'This account logs off and back on. The others keep flipping.', confirm: 'Restart' })) act('restart', mine, 'Restarting ' + entry.label);
          } })));
    });
    return card('Accounts', null, h('div', { class: 'list' }, rows),
      { action: button('Liquidate', { variant: 'ghost sm', icon: 'coins', title: 'Sell out: turn what the accounts hold into coins in the purse', onclick: () => openTab('liquidate') }) });
  }

  /* All accounts together: what they have, what they earned, and each one in a row. */
  function mountFleet(view) {
    const d = S.data, totals = d.totals || {}, stats = totals.stats, money = totals.money;
    if (view.dataset.kind !== 'fleet') { fill(view); view.dataset.kind = 'fleet'; }
    keyed(view, 'alerts', [d.liquidation, instances().map((entry) => [entry.id, entry.label, entry.state, entry.detail, entry.login, entry.halted_reason, entry.cofl, entry.problems, entry.hold, cookieless(entry), entry.trouble])], () => {
      const box = h('div', { class: 'stack' });
      const selling = liquidationAlert();
      if (selling) box.append(selling);
      for (const entry of instances()) box.append(...accountAlerts(entry));
      box.hidden = !box.childElementCount;
      return box;
    });
    keyed(view, 'money', money ? [money.purse, money.listed, money.listed_count, money.sold, money.expired_count, money.total, money.per_account] : null,
      () => (money ? moneyTiles(money) : h('div', { hidden: true })));
    if (money && Date.now() - S.flip.at > 30000) loadFlipping();
    keyed(view, 'flipping', money ? [S.flip.at, S.flip.span] : null, () => (money ? flippingCard() : h('div', { hidden: true })));
    keyed(view, 'today', stats ? [stats.today, stats.profit && stats.profit.today] : null, () => (stats ? todayLine(stats) : h('div', { hidden: true })));
    keyed(view, 'accounts', instances().map((entry) => [entry.id, entry.label, entry.head, entry.state, entry.detail, entry.paused, entry.next_restart_at, entry.money, entry.hold, entry.cookies, entry.locations,
      entry.flip && [Math.floor(entry.flip.seconds / 60), entry.flip.profit, entry.flip.per_hour]]), accountsCard);
    keyed(view, 'latest', stats ? stats.recent : null, () => recentCard(stats ? stats.recent : [], false));
  }

  function mountOverview(view) {
    if (showingAll()) { mountFleet(view); return; }
    const d = S.data, st = d.status, stats = d.stats;
    if (view.dataset.kind !== 'overview') { fill(view); view.dataset.kind = 'overview'; }

    // alerts
    keyed(view, 'alerts', [st.state, st.login, st.halted_reason, st.outdated, st.paused_until, st.problems, st.web && st.web.error, stats.cofl.linked, stats.cofl.logins, st.resume_at, d.download, d.liquidation,
      Boolean(current() && current().hold), cookieless(current()), current() && current().trouble], () => {
      const box = h('div', { class: 'stack' });
      const cookie = cookieAlert(current());
      if (cookie) box.append(cookie);
      box.append(...troubleAlerts(current()));
      const selling = liquidationAlert() || holdAlert(current());
      if (selling) box.append(selling);
      if (st.login) {
        box.append(alertBox('warn', 'Microsoft sign-in needed',
          h('div', null, h('div', null, 'Open ', h('a', { href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer', text: 'microsoft.com/link' }), ' and enter this code:'),
            h('div', { class: 'signin-code mono', text: st.login.code }),
            h('div', null, 'Sign in with the Microsoft account that owns the Minecraft account. The code is valid for ', h('span', { dataset: { until: st.login.expires_at }, text: fmt.dur(st.login.expires_at - now()) }), '.')),
          h('a', { class: 'btn sm', href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Open')));
      }
      if (st.state === 'needs attention' && st.outdated) {
        box.append(outdatedAlert(st));
      } else if (st.state === 'needs attention') {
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
      if (stats.cofl.linked === false || coflLinks(stats.cofl).length) {
        box.append(alertBox('warn', 'Coflnet account is not linked',
          'TPM is using Coflnet\'s free flip finder. Sign in on Coflnet\'s page with the account that has your plan; the bot is linked to it right away.',
          coflButtons(stats.cofl, true)));
      }
      for (const problem of st.problems || []) box.append(alertBox('warn', 'Configuration problem', problem));
      box.hidden = !box.childElementCount;
      return box;
    });

    // hero
    const names = st.logged_in.length ? st.logged_in : st.accounts;
    const held = Boolean(current() && current().hold);       // on hold it buys nothing (a liquidation)
    const noCookie = cookieless(current()).length > 0, cookieEnds = cookieSoon(current());
    keyed(view, 'hero', [st.state, names, st.tpm_version, st.online_since, st.next_restart_at, st.detail, st.restart_every, st.paused, held, noCookie, cookieEnds,
      current() && current().locations], () => {
      const [label, kind, dot] = STATE_BADGES[st.state] || [st.state, '', true];
      const head = names.length === 1 && IGN.test(names[0]) ? h('img', { src: 'https://mc-heads.net/head/' + names[0] + '/96', alt: '', referrerPolicy: 'no-referrer' }) : icon('user');
      const meta = [];
      const where = whereabouts(current());
      if (where) meta.push(where);
      if (st.tpm_version) meta.push('TPM ' + st.tpm_version);
      if (st.state === 'online' && st.online_since) meta.push(h('span', null, 'online for ', h('span', { dataset: { since: st.online_since }, text: fmt.dur(now() - st.online_since) })));
      if (st.next_restart_at) meta.push(h('span', null, 'planned restart in ', h('span', { dataset: { until: st.next_restart_at }, text: fmt.dur(st.next_restart_at - now()) })));
      else if (st.tpm_pid && !st.restart_every) meta.push('planned restarts off');
      if (cookieEnds) meta.push(h('span', null, 'cookie ends in ', h('span', { dataset: { until: cookieEnds }, text: fmt.dur(cookieEnds - now()) })));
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
        button('Update', { variant: 'ghost', icon: 'download', title: 'Install the newest nijasc-tpm and the newest TPM', onclick: updateEverything }),
        button('Liquidate', { variant: 'ghost', icon: 'coins', title: 'Sell out: turn what the bot holds into coins in the purse', onclick: () => openTab('liquidate') }));
      return h('section', { class: 'card' }, h('div', { class: 'card-content' }, h('div', { class: 'hero' },
        h('div', { class: 'avatar' }, head),
        h('div', { class: 'hero-text' }, h('div', { class: 'hero-name' }, names.length ? names.join(', ') : 'TPM', badge(label, kind, dot),
          noCookie ? badge('Action required', 'bad') : null, held ? badge('On hold', 'info') : null), metaLine),
        actions)));
    });

    // stat tiles
    // three numbers, and today in one line
    keyed(view, 'money', st.money ? [st.money.purse, st.money.listed, st.money.listed_count, st.money.sold, st.money.expired_count, st.money.total, st.money.per_account] : null,
      () => (st.money ? moneyTiles(st.money) : h('div', { hidden: true })));
    if (st.money && Date.now() - S.flip.at > 30000) loadFlipping();
    keyed(view, 'flipping', st.money ? [S.flip.at, S.flip.span] : null, () => (st.money ? flippingCard() : h('div', { hidden: true })));
    keyed(view, 'today', [stats.today, stats.profit && stats.profit.today], () => todayLine(stats));

    // the inventory and the latest flips; everything else has its own page
    if (Date.now() - S.items.at > 10000) loadItems();
    const columns = keyed(view, 'columns', 0, () => h('div', { class: 'grid cols-2 halves' }, h('div', { class: 'stack', dataset: { key: 'left' } }), h('div', { class: 'stack', dataset: { key: 'right' } })));
    const [left, right] = columns.children;
    const accounts = S.items.data ? S.items.data.accounts : [];
    const running = Boolean(S.items.data && S.items.data.running);
    keyed(left, 'inventory', [accounts.map((account) => [account.name, account.live, account.inventory && account.inventory.items]), running, Boolean(S.items.data)],
      () => overviewInventory(accounts, running));
    keyed(right, 'recent', stats.recent, () => recentCard(stats.recent, false));
  }

  /* The inventory of every account, right on the first page. */
  function overviewInventory(accounts, running) {
    if (!accounts.length) {
      return card('Inventory', null, h('div', { class: 'empty', text: S.items.data
        ? 'Shown once an account has joined SkyBlock, about a minute after it logged in.'
        : 'Loading\u2026' }));
    }
    return h('div', { class: 'stack' }, accounts.map((account) => inventoryCard(account, Boolean(account.live && running), accounts.length > 1)));
  }

  /* Today in one line. */
  function todayLine(stats) {
    const profit = stats.profit ? stats.profit.today : null;
    const parts = ['Today: bought ' + fmt.int(stats.today.bought) + ' for ' + fmt.coins(stats.today.spent), 'sold ' + fmt.int(stats.today.sold) + ' for ' + fmt.coins(stats.today.earned)];
    if (profit && profit.sold) parts.push('sales earned ' + signedCoins(profit.profit));
    return h('p', { class: 'muted small today' }, parts.join(' \u00b7 '), ' \u00b7 ',
      h('a', { href: '#stats', text: 'more', onclick: (event) => { event.preventDefault(); openTab('stats'); } }));
  }

  // --------------------------------------------------------------- statistics

  /* Everything that is a number over time: counts, worth, profit, and every recent flip. */
  function mountStats(view) {
    const d = S.data, all = showingAll() && d.totals;
    // With every account shown: the sums. What went wrong how often is counted per account too.
    const stats = all ? d.totals.stats : d.stats;
    const st = all ? Object.assign({}, d.status, { stats: d.totals.counts, money: d.totals.money }) : d.status;
    if (view.dataset.kind !== 'stats') { fill(view); view.dataset.kind = 'stats'; }
    keyed(view, 'tiles', [stats.today, stats.total, stats.buy_speed, st.stats, st.started_at], () => {
      const tile = statTile;
      return h('div', { class: 'grid cols-4' },
        tile('Bought today', 'cart', fmt.int(stats.today.bought), fmt.coins(stats.today.spent) + ' coins spent · ' + fmt.int(stats.total.bought) + ' all time'),
        tile('Sold today', 'coins', fmt.int(stats.today.sold), fmt.coins(stats.today.earned) + ' coins earned · ' + fmt.int(stats.total.sold) + ' all time'),
        tile('Buy speed', 'zap', stats.buy_speed === null ? '–' : stats.buy_speed + ' ms', stats.buy_speed === null ? 'No purchases seen yet' : 'Average of the latest purchases'),
        // how often the bot was thrown out of its work, and in how long; which of the two it was where it happened
        tile('Crashes & kicks', 'activity', fmt.int(st.stats.crashes + st.stats.kicks),
          h('span', null, (st.stats.crashes + st.stats.kicks ? fmt.plural(st.stats.crashes, 'crash').replace('crashs', 'crashes') + ', ' + fmt.plural(st.stats.kicks, 'kick') + ' \u00b7 ' : '')
            + fmt.plural(st.stats.planned_restarts, 'planned restart') + ' in ',
            h('span', { dataset: { since: st.started_at }, text: fmt.dur(now() - st.started_at) }))));
    });

    if (st.money && Date.now() - S.worth.at > 300000) loadWorth();
    keyed(view, 'worth', st.money ? [S.worth.at, S.worth.span, S.worth.lines] : null, () => (st.money ? worthCard() : h('div', { hidden: true })));
    keyed(view, 'profit', stats.profit, () => (stats.profit && (stats.profit.month.sold || st.money) ? profitCard(stats.profit) : h('div', { hidden: true })));
    keyed(view, 'chart', [stats.days, S.chartAsTable], () => chartCard(stats.days));
    keyed(view, 'recent', stats.recent, () => recentCard(stats.recent, true));
  }

  /* Coflnet: the connection, the plan, and the flip settings it uses. */
  function mountCoflnet(view) {
    const st = S.data.status, stats = S.data.stats;
    if (view.dataset.kind !== 'coflnet') { fill(view); view.dataset.kind = 'coflnet'; }
    const columns = keyed(view, 'columns', 0, () => h('div', { class: 'grid cols-2 halves' }, h('div', { class: 'stack', dataset: { key: 'left' } }), h('div', { class: 'stack', dataset: { key: 'right' } })));
    const [left, right] = columns.children;
    keyed(left, 'cofl', [stats.cofl, st.state], () => coflCard(stats.cofl));
    keyed(left, 'flow', st.flow || null, () => (st.flow ? flowCard(st.flow) : h('div', { hidden: true })));
    keyed(right, 'flipsettings', st.cofl_settings ? [st.cofl_settings.main, st.cofl_settings.whitelist, st.cofl_settings.blacklist, st.cofl_settings.account] : null,
      () => (st.cofl_settings ? coflSettingsCard(st.cofl_settings)
        : card('Flip settings', null, h('div', { class: 'empty', text: 'Coflnet sends them once an account is connected.' }))));
    keyed(view, 'plans', [S.plans, stats.cofl.linked, stats.cofl.connected, instances().map((entry) => [entry.id, entry.label, entry.cofl && entry.cofl.tier])], plansCard);
  }

  // ------------------------------------------------------ Coflnet's plans
  //
  // A paid plan belongs to a Coflnet account and covers one Minecraft account: the "default"
  // one. Further accounts get a plan through slots (or the older licenses), each assigned
  // to one account. Coflnet has no page to move these around; it is done with commands in
  // the game, which the bot sends from here. Buying stays on Coflnet's own page.

  function redrawPlans() {
    const view = document.getElementById('view');
    if (view && S.tab === 'coflnet') mountCoflnet(view);
  }

  function askCoflnet(body, done) {
    return run(api('/api/cofl', forAccount(Object.assign({ action: 'licenses' }, body))), done);
  }

  async function loadPlans() {
    if (S.plans.loading) return;
    const epoch = S.epoch;
    S.plans.loading = true;
    redrawPlans();
    const list = await askCoflnet({ do: 'list' });
    const slots = list ? await askCoflnet({ do: 'slots' }) : null;
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile
    S.plans.loading = false;
    if (list && slots) {
      S.plans.data = { licenses: list.licenses, standard: list.default, slots: slots.slots, said: list.said.concat(slots.said) };
    }
    redrawPlans();
  }

  /* Change something, say what Coflnet answered, and read everything again. */
  async function changePlans(question, body) {
    if (!await confirmDialog(question)) return;
    const answer = await askCoflnet(body);
    if (!answer) return;
    toast(answer.said[0] || 'Coflnet took it.');
    loadPlans();
  }

  function planDate(until) {
    const when = new Date(String(until).replace(' ', 'T') + 'Z');
    return isNaN(when) ? String(until) : when.toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' });
  }

  function plansCard() {
    const cofl = S.data.stats.cofl;
    const data = S.plans.data;
    const ready = cofl.connected && cofl.linked === true;
    const load = button(data ? 'Read again' : 'Read from Coflnet', { variant: data ? 'outline sm' : 'sm', icon: 'refresh', disabled: !ready || S.plans.loading, onclick: loadPlans });
    const about = 'A plan covers one Minecraft account. Slots give further accounts one.';
    if (!data) {
      const why = S.plans.loading ? 'Asking Coflnet\u2026'
        : (ready ? 'The bot asks Coflnet which account has which plan. The questions show up in the console.'
          : 'This needs a bot that is running and signed in to Coflnet.');
      return card('Plans', about, h('div', { class: 'empty', text: why }), { action: load });
    }
    const same = (a, b) => String(a || '').toLowerCase() === String(b || '').toLowerCase();
    const free = data.slots.filter((slot) => slot.own && slot.free);
    const here = several() ? instances() : [current()].filter(Boolean);
    const rows = here.map((entry) => {
      const name = entry.label;
      const slot = data.slots.find((candidate) => same(candidate.name, name));
      const license = data.licenses.find((candidate) => !candidate.expired && same(candidate.name, name));
      const standard = same(data.standard, name);
      const how = [];
      if (standard) how.push('Account plan');
      if (slot) how.push('Slot ' + slot.id + ' \u00b7 ' + slot.tier + ' until ' + planDate(slot.until));
      if (license) how.push('License ' + license.id + ' \u00b7 ' + license.tier + ', ' + license.left + ' left');
      const tier = entry.cofl && entry.cofl.tier;
      const actions = [];
      if (!standard) {
        actions.push(button('Use account plan', { variant: 'outline sm', label: 'Use the account plan on ' + name, onclick: () => changePlans({
          title: 'Use the account plan on ' + name + '?', confirm: 'Move it',
          text: (data.standard ? data.standard + ' loses it, unless a slot covers that account. ' : '') + 'It can be moved back at any time.' }, { do: 'default', name: name }) }));
      }
      if (slot) {
        actions.push(button('Release slot', { variant: 'ghost sm', label: 'Release the slot of ' + name, onclick: () => changePlans({
          title: 'Take slot ' + slot.id + ' away from ' + name + '?', confirm: 'Release', text: 'The slot is free for another account afterwards.' }, { do: 'release', number: slot.id }) }));
      } else if (free.length) {
        actions.push(button('Assign slot ' + free[0].id, { variant: 'outline sm', label: 'Assign slot ' + free[0].id + ' to ' + name, onclick: () => changePlans({
          title: 'Assign slot ' + free[0].id + ' to ' + name + '?', confirm: 'Assign', text: free[0].tier + ' until ' + planDate(free[0].until) + '.' }, { do: 'assign', number: free[0].id, name: name }) }));
      }
      return h('div', { class: 'list-item account-row' },
        h('div', { class: 'plan-who' }, face(entry, 'lg'),
          h('span', { class: 'account-who' }, h('span', { class: 'account-name' }, h('span', { class: 'truncate', text: name }),
            badge(tier || 'Unknown yet', /premium/i.test(tier || '') ? 'ok' : 'outline')),
            h('span', { class: 'muted small', text: how.length ? how.join(' \u00b7 ') : 'Not covered by the account plan, a slot or a license' }))),
        h('div', { class: 'account-actions' }, actions));
    });
    // what is not on one of the accounts here
    const others = [];
    for (const slot of data.slots) {
      if (slot.name && here.some((entry) => same(entry.label, slot.name))) continue;
      const what = (slot.own ? 'Slot ' + slot.id : 'A slot') + ' \u00b7 ' + slot.tier + ' until ' + planDate(slot.until);
      const whose = !slot.own ? 'managed by another Coflnet account' : (slot.free ? 'free' : 'on ' + (slot.name || 'an account that is not run here'));
      others.push(h('div', { class: 'list-item' }, h('span', { class: 'grow' }, what, h('span', { class: 'muted', text: ' \u00b7 ' + whose })),
        slot.own && !slot.free ? button('Release', { variant: 'ghost sm', label: 'Release slot ' + slot.id, onclick: () => changePlans({
          title: 'Release slot ' + slot.id + '?', confirm: 'Release', text: 'The slot is free for another account afterwards.' }, { do: 'release', number: slot.id }) }) : null));
    }
    for (const license of data.licenses) {
      if (!license.expired && here.some((entry) => same(entry.label, license.name))) continue;
      others.push(h('div', { class: 'list-item' }, h('span', { class: 'grow' + (license.expired ? ' muted' : '') },
        (license.id ? 'License ' + license.id : 'A license') + ' \u00b7 ' + license.tier + ' \u00b7 ' + license.name,
        h('span', { class: 'muted', text: ' \u00b7 ' + (license.expired ? 'expired' : license.left + ' left') }))));
    }
    const said = h('details', { class: 'said' }, h('summary', { text: 'What Coflnet answered' }),
      h('div', { class: 'mono small' }, data.said.map((line) => h('div', { text: line }))));
    const footer = [h('a', { class: 'btn outline sm', href: 'https://sky.coflnet.com/premium', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Buy or extend on Coflnet'),
      button('Update end dates', { variant: 'ghost sm', disabled: !ready, title: 'Asks Coflnet to read the end dates of all licenses again', onclick: async () => { if (await askCoflnet({ do: 'refresh' }, 'Coflnet read the end dates again.')) loadPlans(); } })];
    return card('Plans', about, h('div', { class: 'stack' },
      h('div', { class: 'list' }, rows),
      others.length ? h('div', null, h('div', { class: 'changelog-title', text: 'Not on an account here' }), h('div', { class: 'list' }, others)) : null,
      said), { action: load, footer: footer });
  }

  function chartCard(days) {
    const total = days.reduce((sum, day) => sum + day.bought + day.sold, 0);
    const toggle = button(S.chartAsTable ? 'Show chart' : 'Show table', { variant: 'outline sm', onclick: () => { S.chartAsTable = !S.chartAsTable; updateView(); } });
    let body;
    if (!total) {
      body = h('div', { class: 'empty', text: 'No purchases or sales yet. They show up here as TPM flips.' });
    } else if (S.chartAsTable) {
      body = h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null, h('th', { text: 'Day' }), h('th', { class: 'num', text: 'Bought' }), h('th', { class: 'num', text: 'Spent' }), h('th', { class: 'num', text: 'Sold' }), h('th', { class: 'num', text: 'Earned' }),
          h('th', { class: 'num', text: 'Profit', title: 'What the sales with a known cost really earned' }))),
        h('tbody', null, days.slice().reverse().map((day) => h('tr', null, h('td', { text: fmt.date(day.day) }),
          h('td', { class: 'num', text: fmt.int(day.bought) }), h('td', { class: 'num', text: fmt.coins(day.spent) }),
          h('td', { class: 'num', text: fmt.int(day.sold) }), h('td', { class: 'num', text: fmt.coins(day.earned) }),
          h('td', { class: 'num', text: day.joined ? signedCoins(day.profit) : '\u2013', title: day.joined ? fmt.int(day.profit) + ' coins from ' + fmt.plural(day.joined, 'sale') : null }))))));
    } else {
      const max = Math.max(1, ...days.map((day) => Math.max(day.bought, day.sold)));
      const tip = h('div', { class: 'tooltip', hidden: true });
      const plot = h('div', { class: 'chart-plot', role: 'img', 'aria-label': 'Items bought and sold per day over the last ' + days.length + ' days' });
      days.forEach((day) => {
        const bought = h('div', { class: 'bar s1' }); bought.style.height = (day.bought / max * 100) + '%';
        const sold = h('div', { class: 'bar s2' }); sold.style.height = (day.sold / max * 100) + '%';
        const slot = h('button', { type: 'button', class: 'chart-slot', 'aria-label': fmt.date(day.day) + ': ' + day.bought + ' bought, ' + day.sold + ' sold' }, bought, sold);
        const show = () => {
          fill(tip, h('div', { class: 'tip-title', text: fmt.date(day.day) }),
            h('div', { class: 'tip-row' }, h('span', { class: 'key s1' }), h('b', { text: fmt.int(day.bought) }), 'bought · ' + fmt.coins(day.spent)),
            h('div', { class: 'tip-row' }, h('span', { class: 'key s2' }), h('b', { text: fmt.int(day.sold) }), 'sold · ' + fmt.coins(day.earned)),
            day.joined ? h('div', { class: 'tip-row' }, h('span', { class: 'key' }), h('b', { text: signedCoins(day.profit) }), 'profit') : null);
          tip.hidden = false;
          const box = plot.parentElement.getBoundingClientRect(), slotBox = slot.getBoundingClientRect();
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
      // what the lines stand for: the most on one day at the top, half of it where that is a whole number
      const scale = h('div', { class: 'chart-scale', 'aria-hidden': 'true' }, h('span', { text: fmt.int(max) }), h('span', { text: max % 2 ? '' : fmt.int(max / 2) }), h('span', { text: '0' }));
      body = h('div', { class: 'chart bars' }, scale, plot, axis, tip);
    }
    return card('Flips per day', 'Items bought and sold over the last ' + days.length + ' days.', body, {
      action: h('div', { class: 'row' }, total && !S.chartAsTable ? h('div', { class: 'legend' }, h('span', null, h('i', { class: 's1' }), 'Bought'), h('span', null, h('i', { class: 's2' }), 'Sold')) : null, toggle) });
  }

  /* The latest flips. full: every column and more rows (the Statistics page); otherwise the
     short form for the Overview. Profit is what Coflnet estimated when the item was bought;
     for a sale whose cost is known it is what the sale really earned, in bold. */
  function recentCard(recent, full) {
    if (!recent.length) return card('Recent flips', null, h('div', { class: 'empty', text: 'Nothing yet.' }));
    const shown = recent.slice(0, full ? 25 : 7);
    const pictures = shown.some((entry) => entry.tag);
    const targets = full && shown.some((entry) => typeof entry.target === 'number');
    const gain = (entry) => {
      if (typeof entry.real === 'number') {
        return h('td', { class: 'num nowrap strong', text: signedCoins(entry.real),
          title: 'Earned ' + fmt.int(entry.real) + ' coins after fees' + (typeof entry.paid === 'number' ? ' (it cost ' + fmt.int(entry.paid) + ')' : '')
            + (typeof entry.held === 'number' ? ', sold after ' + fmt.dur(entry.held) : '') });
      }
      if (typeof entry.profit === 'number') {
        return h('td', { class: 'num nowrap muted', text: signedCoins(entry.profit), title: 'Estimated when it was bought: ' + fmt.int(entry.profit) + ' coins'
          + (typeof entry.target === 'number' ? ' (target ' + fmt.int(entry.target) + ')' : '') });
      }
      return h('td', { class: 'num muted', text: '\u2013' });
    };
    const head = h('thead', null, h('tr', null,
      h('th', { text: 'Item' }), h('th', { class: 'num', text: 'Price' }),
      targets ? h('th', { class: 'num hide-sm', text: 'Target', title: 'What Coflnet expects it to sell for' }) : null,
      h('th', { class: 'num', text: 'Profit', title: 'Estimated when bought. In bold: what a sale really earned' }),
      h('th', { class: 'num hide-sm', text: 'Time' })));
    const more = full ? null : button('All flips', { variant: 'ghost sm', onclick: () => openTab('stats') });
    return card('Recent flips', full ? 'Profit is estimated when an item is bought. In bold: what a sale really earned after fees and cost.' : null,
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, head,
        h('tbody', null, shown.map((entry) => h('tr', null,
          h('td', { class: 'truncate' }, h('span', { class: 'item-line' },
            h('span', { class: 'flip-kind ' + entry.kind, title: entry.kind === 'bought' ? 'Bought' : 'Sold', text: entry.kind === 'bought' ? 'B' : 'S' }),
            typeof entry.account === 'string' && IGN.test(entry.account)
              ? h('img', { class: 'head xs', src: HEADS + entry.account + '/64', alt: entry.account, title: entry.account, referrerPolicy: 'no-referrer' }) : null,
            pictures ? itemIcon(entry.tag) : null, itemName(entry.item, entry.tag, entry.auction))),
          h('td', { class: 'num nowrap', text: fmt.coins(entry.price), title: fmt.int(entry.price) + ' coins' }),
          targets ? h('td', { class: 'num muted nowrap hide-sm', text: typeof entry.target === 'number' ? fmt.coins(entry.target) : '',
            title: typeof entry.target === 'number' ? fmt.int(entry.target) + ' coins' : null }) : null,
          gain(entry),
          h('td', { class: 'num muted nowrap hide-sm', text: fmt.time(entry.t) })))))), { action: more });
  }

  // ---------------------------------------------------------------- profit

  const FINDER_NAMES = { SNIPER: 'Sniper', SNIPER_MEDIAN: 'Sniper (median)', FLIPPER: 'Flipper', USER: 'User', TFM: 'TFM', AI: 'AI',
    STONKS: 'Stonks', CraftCost: 'Craft cost', EXTERNAL: 'External', unknown: 'Not known' };

  /* What sales really earned. Numbers stay in the text colour: the sign says gain or loss. */
  function profitCard(profit) {
    const figure = (label, span) => h('div', null, h('div', { class: 'stat-label', text: label }),
      h('div', { class: 'stat-value compact', text: span.sold ? signedCoins(span.profit) : '\u2013', title: span.sold ? fmt.int(span.profit) + ' coins' : null }),
      h('div', { class: 'stat-sub', text: span.sold ? 'from ' + fmt.plural(span.sold, 'sale') : 'no sale with a known cost' }));
    const figures = h('div', { class: 'grid cols-3 tight' }, figure('Today', profit.today), figure('Last 7 days', profit.week), figure('Last ' + profit.days + ' days', profit.month));
    const rows = profit.finders || [];
    const table = rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', { text: 'Found by' }), h('th', { class: 'num', text: 'Sales' }), h('th', { class: 'num', text: 'Profit' }),
        h('th', { class: 'num', text: 'Per sale' }), h('th', { class: 'num', text: 'Time to sell' }))),
      h('tbody', null, rows.map((row) => h('tr', null,
        h('td', { text: FINDER_NAMES[row.finder] || row.finder }),
        h('td', { class: 'num', text: fmt.int(row.sold) }),
        h('td', { class: 'num nowrap', text: signedCoins(row.profit), title: fmt.int(row.profit) + ' coins' }),
        h('td', { class: 'num nowrap', text: row.sold ? signedCoins(row.profit / row.sold) : '\u2013' }),
        h('td', { class: 'num nowrap muted', text: row.held ? fmt.dur(row.held) : '\u2013' })))))) : null;
    return card('Profit', 'What sales really earned: the price, minus Hypixel\'s fees, minus what the item cost. Counted for items the bot bought and listed itself.',
      h('div', { class: 'stack' }, figures, table,
        rows.length ? h('p', { class: 'muted small', text: 'The table covers the last ' + profit.days + ' days. A finder that loses coins here is one to switch off on Coflnet.' }) : null));
  }

  // ----------------------------------------------------------- leaderboard
  //
  // The best of what was flipped (leaderboard.py on the server): the most profitable flips,
  // the items that were flipped most or earned most, and the accounts next to each other.
  // All of it is about sales whose real profit is known: items the bot bought and listed.

  const BOARD_SPANS = [['today', 'Today', 1], ['7d', '7 days', 7], ['30d', '30 days', 30], ['all', 'All time', 0]];

  async function loadBoard() {
    if (S.board.loading) return;
    S.board.loading = true;
    const epoch = S.epoch, span = S.board.span;
    let data = null, error = '';
    try {
      data = await api(scoped('/api/leaderboard?span=' + span, true));
    } catch (failure) {
      error = failure.message;
      // said once, where there is nothing to show instead (a page that is there keeps what it has)
      if (!S.board.data && error !== S.board.error && !(failure instanceof ApiError && failure.status === 401)) toast(error, 'bad');
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its data
    S.board.loading = false;
    if (span !== S.board.span) { loadBoard(); return; }      // another period was chosen meanwhile
    if (data) S.board.data = data;
    S.board.error = error;
    S.board.at = Date.now();
    const view = document.getElementById('view');
    if (view && S.tab === 'leaderboard') renderBoard(view);
  }

  function mountBoard(view) {
    view.dataset.kind = 'leaderboard';
    renderBoard(view);
    loadBoard();
  }

  function redrawBoard() {
    const view = document.getElementById('view');
    if (view && S.tab === 'leaderboard') renderBoard(view);
  }

  /* Whose flips these are, and the period: today, a week, a month, or all there ever were. */
  function boardHead(data) {
    const pick = BOARD_SPANS.map(([id, label]) => h('button', { type: 'button', class: 'btn sm ' + (id === S.board.span ? 'secondary' : 'ghost'),
      'aria-pressed': String(id === S.board.span),
      onclick: () => { if (id !== S.board.span) { S.board.span = id; S.board.data = null; S.board.error = ''; redrawBoard(); loadBoard(); } } }, label));
    const parts = [];
    const whose = several() ? (showingAll() ? 'All accounts' : (current() ? current().label : '')) : '';
    if (whose) parts.push(whose);
    // counting began later than the period reaches back: say since when
    const days = (BOARD_SPANS.find((entry) => entry[0] === S.board.span) || BOARD_SPANS[0])[2];
    const from = new Date();
    from.setHours(0, 0, 0, 0);
    from.setDate(from.getDate() - Math.max(0, days - 1));
    if (data && data.since && (!days || data.since * 1000 > from.getTime())) {
      parts.push((parts.length ? 'counted since ' : 'Counted since ') + new Date(data.since * 1000).toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' }));
    }
    // the four periods stay together: where they do not fit next to the words, all of them go to the next line
    return h('div', { class: 'row' }, h('span', { class: 'muted small', text: parts.join(' · ') }), h('div', { class: 'spacer' }),
      h('div', { class: 'row' }, pick));
  }

  function boardTiles(data) {
    const share = Math.round(data.won / data.sold * 100);
    const quick = data.quick;
    const last = S.board.span === 'today'
      ? statTile('Return', 'chart', data.paid > 0 ? (data.profit / data.paid * 100).toFixed(1) + '%' : '–',
        data.paid > 0 ? 'on the ' + fmt.coins(data.paid) + ' coins the items cost' : 'profit by what the items cost',
        data.paid > 0 ? fmt.int(data.profit) + ' coins of profit on ' + fmt.int(data.paid) + ' coins of cost' : null)
      : statTile('Best day', 'trophy', data.best_day ? signedCoins(data.best_day.profit) : '–',
        data.best_day ? fmt.date(data.best_day.day) + ' · ' + fmt.plural(data.best_day.sold, 'sale') : 'no day ended with a profit',
        data.best_day ? fmt.int(data.best_day.profit) + ' coins' : null);
    return h('div', { class: 'grid cols-4' },
      statTile('Profit', 'coins', signedCoins(data.profit), 'from ' + fmt.plural(data.sold, 'sale') + ' · ' + signedCoins(data.profit / data.sold) + ' each',
        fmt.int(data.profit) + ' coins after fees and what the items cost'),
      statTile('With a profit', 'check', share + '%', fmt.int(data.won) + ' of ' + fmt.plural(data.sold, 'sale') + ' earned more than the item cost'),
      statTile('Time to sell', 'clock', data.held === null ? '–' : fmt.dur(data.held),
        quick ? 'quickest: ' + fmt.dur(quick.held) + ', ' + quick.item : 'from buying an item to its sale',
        'From buying an item to its sale, on average'),
      last);
  }

  /* When a flip was sold: the time for one of today, the day for an older one. */
  function boardWhen(stamp) {
    const date = new Date(stamp * 1000);
    return date.toDateString() === new Date().toDateString() ? fmt.time(stamp) : date.toLocaleDateString([], { month: 'short', day: 'numeric' });
  }

  function rankCell(place) {
    return h('td', { class: 'rank-cell' }, h('span', { class: 'rank' + (place === 1 ? ' first' : ''), text: String(place) }));
  }

  function boardTable(columns, rows) {
    return h('div', { class: 'table-wrap' }, h('table', { class: 'table board' },
      h('thead', null, h('tr', null, h('th', { class: 'rank-cell', text: '#' }), columns)), h('tbody', null, rows)));
  }

  function boardFlips(data) {
    const flips = data.flips;
    if (!flips.length) return card('Most profitable flips', null, h('div', { class: 'empty', text: 'No sale earned more than the item cost in this period.' }));
    const rows = flips.map((flip, index) => h('tr', null,
      rankCell(index + 1),
      h('td', { class: 'truncate' }, h('span', { class: 'item-line' },
        typeof flip.account === 'string' && IGN.test(flip.account)
          ? h('img', { class: 'head xs', src: HEADS + flip.account + '/64', alt: flip.account, title: flip.account, referrerPolicy: 'no-referrer' }) : null,
        itemIcon(flip.tag), itemName(flip.item, flip.tag, flip.auction))),
      h('td', { class: 'num nowrap muted hide-sm', text: typeof flip.paid === 'number' ? fmt.coins(flip.paid) : '–', title: typeof flip.paid === 'number' ? fmt.int(flip.paid) + ' coins' : null }),
      h('td', { class: 'num nowrap muted hide-sm', text: fmt.coins(flip.price), title: fmt.int(flip.price) + ' coins' }),
      h('td', { class: 'num nowrap strong', text: signedCoins(flip.real),
        title: fmt.int(flip.real) + ' coins after fees and cost' + (flip.finder ? ', found by ' + (FINDER_NAMES[flip.finder] || flip.finder) : '') }),
      h('td', { class: 'num nowrap muted hide-sm', text: typeof flip.held === 'number' ? fmt.dur(flip.held) : '–' }),
      h('td', { class: 'num nowrap muted hide-sm', text: boardWhen(flip.t), title: new Date(flip.t * 1000).toLocaleString() })));
    return card('Most profitable flips', 'What a single sale earned after fees and what the item cost.', boardTable([
      h('th', { text: 'Item' }), h('th', { class: 'num hide-sm', text: 'Cost' }), h('th', { class: 'num hide-sm', text: 'Sold for' }),
      h('th', { class: 'num', text: 'Profit' }), h('th', { class: 'num hide-sm', text: 'Time to sell' }), h('th', { class: 'num hide-sm', text: 'When' })], rows));
  }

  function boardItems(data) {
    // next to the accounts the card is half as wide: the name of an item gets the room of the last column
    const wide = !several();
    const earning = S.board.sort === 'earning';
    const list = earning ? data.earning : data.most;
    const pick = (value, label) => h('button', { type: 'button', class: 'btn sm ' + (S.board.sort === value ? 'secondary' : 'ghost'), 'aria-pressed': String(S.board.sort === value),
      onclick: () => { if (S.board.sort !== value) { S.board.sort = value; redrawBoard(); } } }, label);
    const rows = list.map((item, index) => h('tr', null,
      rankCell(index + 1),
      h('td', { class: 'truncate' }, h('span', { class: 'item-line' }, itemIcon(item.tag), itemName(item.name, item.tag))),
      h('td', { class: 'num', text: fmt.int(item.sold) }),
      h('td', { class: 'num nowrap strong', text: signedCoins(item.profit),
        title: fmt.int(item.profit) + ' coins from ' + fmt.plural(item.sold, 'sale') + ' (' + signedCoins(item.profit / item.sold) + ' each), the best one ' + signedCoins(item.best)
          + (item.held === null ? '' : ', sold after ' + fmt.dur(item.held) + ' on average') }),
      h('td', { class: 'num nowrap muted hide-sm', text: signedCoins(item.profit / item.sold) }),
      wide ? h('td', { class: 'num nowrap muted hide-sm', text: item.held === null ? '–' : fmt.dur(item.held) }) : null));
    // where more items were sold than a ranking keeps, their number is only known as "more than"
    return card('Items', (data.kinds_more ? 'More than ' : '') + fmt.plural(data.kinds, 'different item') + ' sold in this period.',
      list.length ? boardTable([h('th', { text: 'Item' }), h('th', { class: 'num', text: 'Sales' }), h('th', { class: 'num', text: 'Profit' }),
        h('th', { class: 'num hide-sm', text: 'Per sale' }), wide ? h('th', { class: 'num hide-sm', text: 'Time to sell' }) : null], rows)
        : h('div', { class: 'empty', text: 'No item earned more than it cost in this period.' }),
      { action: h('div', { class: 'row' }, pick('most', 'Most flipped'), pick('earning', 'Most profit')) });
  }

  /* Every account next to the others, whichever of them the page is about. */
  function boardAccounts(data) {
    const rows = data.accounts.map((row, index) => h('tr', null,
      rankCell(index + 1),
      h('td', { class: 'truncate' }, h('span', { class: 'item-line' }, face(row, 'xs'), h('span', { class: 'truncate', text: row.label, title: row.label }))),
      h('td', { class: 'num', text: fmt.int(row.sold) }),
      h('td', { class: 'num nowrap strong', text: row.sold ? signedCoins(row.profit) : '–',
        title: row.sold ? fmt.int(row.profit) + ' coins from ' + fmt.plural(row.sold, 'sale') + ' (' + signedCoins(row.profit / row.sold) + ' each)'
          + (row.best === null ? '' : ', the best flip ' + signedCoins(row.best)) : null }),
      h('td', { class: 'num nowrap muted hide-sm', text: row.sold ? signedCoins(row.profit / row.sold) : '–' }),
      h('td', { class: 'num nowrap muted hide-sm', text: row.sold ? Math.round(row.won / row.sold * 100) + '%' : '–',
        title: row.sold ? fmt.int(row.won) + ' of ' + fmt.plural(row.sold, 'sale') + ' earned more than the item cost' : null })));
    return card('Accounts', 'Every account over the same period, the one that earned most first.',
      boardTable([h('th', { text: 'Account' }), h('th', { class: 'num', text: 'Sales' }), h('th', { class: 'num', text: 'Profit' }),
        h('th', { class: 'num hide-sm', text: 'Per sale' }), h('th', { class: 'num hide-sm', text: 'With a profit' })], rows));
  }

  function renderBoard(view) {
    const data = S.board.data;
    if (!data) {
      view.dataset.board = '';
      // the first answer did not come: say so, with a way to ask again
      if (S.board.error) failedLoad(view, () => { S.board.error = ''; redrawBoard(); loadBoard(); });
      else fill(view, boardHead(null), h('div', { class: 'empty', text: 'Loading…' }));
      return;
    }
    if (view.dataset.board !== 'shown') { fill(view); view.dataset.board = 'shown'; }
    const whose = [several(), showingAll(), current() && current().id];
    keyed(view, 'head', [S.board.span, data.since, whose], () => boardHead(data));
    keyed(view, 'tiles', [data.span, data.sold, data.won, data.profit, data.paid, data.held, data.quick, data.best_day, data.since], () => (data.sold ? boardTiles(data)
      : card('Nothing to rank yet', null, h('p', { class: 'muted', text: data.since
        ? 'No item the bot bought was sold in this period.'
        : 'The leaderboard fills with every item the bot buys and then sells. The first such sale starts it.' }))));
    keyed(view, 'flips', data.sold ? data.flips : null, () => (data.sold ? boardFlips(data) : h('div', { hidden: true })));
    keyed(view, 'lists', data.sold ? [S.board.sort, data.most, data.earning, data.kinds, data.kinds_more, several() && data.accounts] : null, () => {
      if (!data.sold) return h('div', { hidden: true });
      return several() ? h('div', { class: 'grid cols-2 board-lists' }, boardItems(data), boardAccounts(data)) : boardItems(data);
    });
  }

  // -------------------------------------------- items, purse and total worth

  const COFL_ICON = 'https://sky.coflnet.com/static/icon/';
  const ITEM_TAG = /^[A-Z0-9_:-]{1,60}$/;
  const AUCTION_ID = /^[0-9a-f]{32}$/;
  const AUCTION_BADGES = { active: ['Running', 'info'], sold: ['Sold', 'ok'], ended: ['Ended', 'ok'], expired: ['Expired', 'warn'] };
  const AUCTION_ORDER = { expired: 0, sold: 1, ended: 1, active: 2 };

  function signedCoins(value) {
    return (value < 0 ? '\u2212' : '+') + fmt.coins(Math.abs(value));
  }

  function statTile(label, iconName, value, sub, title) {
    return h('div', { class: 'card stat' },
      h('div', { class: 'stat-label' }, label, icon(iconName)), h('div', { class: 'stat-value', text: value, title: title }), h('div', { class: 'stat-sub' }, sub));
  }

  /* The picture of an item, by its tag. Coflnet serves them (the same renders SkyCrypt
     shows). A tag without a picture leaves a plain square. */
  function itemIcon(tag, extraClass) {
    const box = h('span', { class: 'item-icon' + (extraClass ? ' ' + extraClass : ''), 'aria-hidden': 'true' });
    if (typeof tag === 'string' && ITEM_TAG.test(tag)) {
      const img = h('img', { alt: '', loading: 'lazy', decoding: 'async', referrerPolicy: 'no-referrer' });
      img.addEventListener('error', () => { img.remove(); box.classList.add('missing'); });
      img.src = COFL_ICON + encodeURIComponent(tag);
      box.append(img);
    } else {
      box.classList.add('missing');
    }
    return box;
  }

  /* Where Coflnet shows the auction, or else the item. Built from checked parts only. */
  function coflPage(tag, auction) {
    if (typeof auction === 'string' && AUCTION_ID.test(auction)) return 'https://sky.coflnet.com/auction/' + auction;
    if (typeof tag === 'string' && ITEM_TAG.test(tag)) return 'https://sky.coflnet.com/item/' + encodeURIComponent(tag);
    return null;
  }

  function itemName(name, tag, auction) {
    const page = coflPage(tag, auction);
    if (!page) return h('span', { class: 'truncate', text: name, title: name });
    return h('a', { class: 'truncate', href: page, target: '_blank', rel: 'noopener noreferrer', text: name, title: name + ' (opens Coflnet)' });
  }

  function coinsOrDash(value) {
    return value === null || value === undefined ? '\u2013' : fmt.coins(value);
  }

  /* Purse, auctions and their sum. The inventory has its own card and is not part of the sum. */
  function moneyTiles(money) {
    const accounts = money.per_account || [];
    // several accounts: whose purse holds what; one: how much of the worth is not in a flip
    const share = money.purse !== null && money.total > 0 ? Math.round(money.purse / money.total * 100) : null;
    const purseSub = accounts.length > 1 ? accounts.map((entry) => entry.name + ' ' + coinsOrDash(entry.purse)).join(' \u00b7 ')
      : (share === null ? (money.purse === null ? '' : 'not in a flip') : share + '% of the total, not in a flip');
    const listed = [fmt.plural(money.listed_count, 'auction')];
    if (money.sold_count) listed.push(fmt.coins(money.sold) + ' to collect');
    if (money.expired_count) listed.push(money.expired_count + ' expired');
    // coins that are bid are out of the purse and not lost: they stand with what is on the auction house
    const bid = money.bid_coins || 0;
    if (bid) listed.push(fmt.coins(bid) + ' bid');
    // ... and so is what the bot bought and has not listed yet: it counts at what it cost
    const stock = money.stock || 0;
    if (stock) listed.push(fmt.coins(stock) + ' bought, not listed yet');
    const there = money.listed + money.sold + money.expired + bid + stock;
    const plain = !bid && !stock;
    // A number that is not of this moment says so. A bot that is away keeps what it had when it
    // left; one that just came back has not looked at its auctions yet, and the sum is short of them.
    const whose = (list) => (accounts.length > 1 ? list.map((entry) => entry.name).join(', ') + ' ' : '');
    const away = accounts.filter((entry) => entry.live === false && entry.at);
    const unread = accounts.filter((entry) => entry.live !== false && entry.auctions_known === false);
    const oldest = away.length ? Math.min(...away.map((entry) => entry.at)) : 0;
    let totalSub = plain ? 'purse + auctions' : 'purse + everything in flips';
    if (away.length) totalSub = whose(away) + 'as of ' + (now() - oldest > 43200 ? shotTime(oldest) : fmt.time(oldest)) + ', not online';
    else if (unread.length) totalSub = whose(unread) + 'auctions not read yet';
    return h('div', { class: 'grid cols-3 tight money' },
      statTile('Purse', 'wallet', coinsOrDash(money.purse), purseSub, money.purse === null ? null : fmt.int(money.purse) + ' coins'),
      statTile(plain ? 'On auction' : 'In flips', 'tag', fmt.coins(there), listed.join(' \u00b7 '),
        fmt.int(there) + ' coins' + (plain ? ' asked' : ': asked for the auctions, bid on others, and paid for what is not listed yet')),
      statTile('Total', 'coins', fmt.coins(money.total), totalSub, fmt.int(money.total) + ' coins, if everything on the auction house sells as priced'));
  }

  async function loadItems() {
    if (S.items.loading) return;
    S.items.loading = true;
    const epoch = S.epoch;
    let data = null, error = '';
    try {
      data = await api(scoped('/api/items', true));
    } catch (failure) {
      error = failure.message;
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its data
    if (data) S.items.data = data;
    S.items.error = error;
    S.items.at = Date.now();
    S.items.loading = false;
    const view = document.getElementById('view');
    if (view && S.tab === 'items') renderItems(view);
    if (view && S.tab === 'overview') mountOverview(view);
  }

  function mountItems(view) {
    view.dataset.kind = 'items';
    view.dataset.accounts = '';
    fill(view, h('div', { class: 'empty', text: 'Loading\u2026' }));
    if (S.items.data) renderItems(view);
    loadItems();
  }

  async function itemsAction(account, action, items) {
    try {
      const result = await api('/api/items', { action: action, account: account.name, instance: account.instance, items: items });
      toast((result.message || 'Asked the bot') + '. The result shows up here in a moment.');
    } catch (failure) {
      if (!(failure instanceof ApiError && failure.status === 401)) toast(failure.message, 'bad');
    }
    setTimeout(loadItems, 3000);
    setTimeout(loadItems, 10000);
    setTimeout(loadItems, 25000);
  }

  function renderItems(view) {
    const data = S.items.data;
    if (!data) {
      fill(view, h('div', { class: 'empty', text: S.items.error || 'Loading\u2026' }));
      view.dataset.accounts = '';
      return;
    }
    const names = data.accounts.map((account) => account.name).join(',');
    if (view.dataset.accounts !== 'ok:' + names) { fill(view); view.dataset.accounts = 'ok:' + names; }
    if (!data.accounts.length) {
      keyed(view, 'none', 0, () => card('Nothing here yet', null, h('div', { class: 'stack' },
        h('p', { class: 'muted', text: 'TPM writes down its purse, inventory and auctions once an account has joined SkyBlock. That takes about a minute after it logged in.' }),
        h('p', { class: 'muted', text: 'It needs a TPM newer than 2.3.0. If yours is older, press Update on the Overview.' }))));
      return;
    }
    keyed(view, 'money', data.totals, () => moneyTiles(Object.assign({ per_account: data.accounts.map((account) => ({ name: account.name, purse: account.purse, live: account.live,
      at: account.live ? null : account.at, auctions_known: account.totals.auctions_known })) }, data.totals)));
    // every account at once: one switch for all of them (also for those that have nothing to show yet)
    keyed(view, 'regular', showingAll() ? instances().map((entry) => entry.regular_sell) : null, () => {
      if (!showingAll()) return h('div', { hidden: true });
      const everyone = instances();
      const some = everyone.filter((entry) => entry.regular_sell).length;
      const all = some === everyone.length;
      const master = switchControl(all, (next) => setRegularSell('all', next, ''));
      master.setAttribute('aria-label', 'Sell the inventory of every account regularly');
      return h('div', { class: 'row' }, h('label', { class: 'liq-toggle' }, master, h('span', null, h('span', { class: 'strong', text: 'Sell regularly, all accounts' }),
        h('span', { class: 'muted small', text: ' \u00b7 ' + (all ? 'on for every account' : (some ? 'on for ' + some + ' of ' + everyone.length : 'every quarter of an hour, what can be sold is listed')) }))));
    });
    const silent = showingAll() ? instances().filter((entry) => !data.accounts.some((account) => account.instance === entry.id)).map((entry) => entry.label) : [];
    for (const account of data.accounts) {
      const node = keyed(view, 'account-' + account.name, [account.live, data.running, account.purse, account.slots, account.note, account.cuts, account.regular_sell,
        account.inventory && account.inventory.items, account.auctions && account.auctions.items, account.running], () => accountSection(account, accountRuns(account, data)));
      const asOf = node.querySelector('[data-asof]');
      if (asOf) asOf.dataset.since = account.at;
    }
    keyed(view, 'silent', silent, () => (silent.length
      ? h('p', { class: 'muted small', text: 'Nothing read yet from ' + silent.join(', ') + ': its inventory and auctions show here once it is in SkyBlock.' })
      : h('div', { hidden: true })));
  }

  /* Draw one account again although its data did not change (what is chosen did). */
  function redrawAccount(name) {
    const view = document.getElementById('view');
    if (!view) return;
    for (const node of view.querySelectorAll('[data-key]')) {
      if (node.dataset.key === 'account-' + name || node.dataset.key === 'inventory') node.dataset.sig = '';
    }
    if (S.tab === 'items') renderItems(view);
    else if (S.tab === 'overview') mountOverview(view);
  }

  /* Is the TPM of this account running? Each account says so itself once there are several. */
  function accountRuns(account, data) {
    return typeof account.running === 'boolean' ? account.running : Boolean(data && data.running);
  }

  function accountSection(account, running) {
    const can = Boolean(account.live && running);
    const head = h('div', { class: 'row' },
      IGN.test(account.name) ? h('img', { class: 'head', src: 'https://mc-heads.net/head/' + account.name + '/48', alt: '', referrerPolicy: 'no-referrer' }) : null,
      h('h2', { class: 'section-title', text: account.name }),
      badge(account.live ? 'Online' : 'Not online', account.live ? 'ok' : '', true),
      // with several accounts the tile above has the sum: here is this account's share of it
      h('span', { class: 'muted small' }, 'as of ', h('span', { dataset: { since: account.at, asof: '1' }, text: fmt.dur(now() - account.at) }), ' ago',
        several() && account.purse !== null ? ' \u00b7 purse ' + fmt.coins(account.purse) : ''));
    const note = account.note && now() - account.note.at < 1800
      ? alertBox(account.note.ok ? 'info' : 'warn', account.note.ok ? 'The bot answered' : 'The bot could not do it', h('span', null, account.note.text, ' (', fmt.time(account.note.at), ')'))
      : null;
    return h('div', { class: 'stack' }, head, note,
      h('div', { class: 'grid cols-2 items-grid' }, inventoryCard(account, can), auctionsCard(account, can)));
  }

  function describeItem(item) {
    const parts = [item.name + (item.count > 1 ? ' \u00d7' + item.count : '')];
    parts.push(item.value ? 'about ' + fmt.int(item.value) + ' coins' : (item.tag ? 'no price yet' : 'no price'));
    if (item.keep) parts.push('not sold: ' + item.keep);
    return parts.join(' \u00b7 ');
  }

  /* The inventory the way the game lays it out: three rows, then the hotbar. Items that can
     be sold are buttons; pressing one chooses it. */
  function inventoryCard(account, can, named) {
    const inventory = account.inventory;
    const heading = named ? 'Inventory of ' + account.name : 'Inventory';
    if (!inventory) return card(heading, null, h('div', { class: 'empty', text: 'Not seen yet.' }));
    const bySlot = {};
    for (const item of inventory.items) bySlot[item.slot] = item;
    const sellable = inventory.items.filter((item) => !item.keep && item.key);
    const selected = S.items.selected[account.name] || (S.items.selected[account.name] = new Set());
    for (const key of Array.from(selected)) if (!sellable.some((item) => item.key === key)) selected.delete(key);
    // What an item is appears below the grid once one is pointed at or pressed; until then the line is not there.
    const detail = h('div', { class: 'inv-detail muted small', role: 'status', hidden: true });
    const sellChosen = button('', { variant: 'sm', icon: 'tag', onclick: () => sellItems(account, sellable.filter((item) => selected.has(item.key))) });
    const label = h('span');
    sellChosen.append(label);
    const sync = () => {
      label.textContent = 'Sell ' + selected.size + ' chosen';
      sellChosen.disabled = !can;
      sellChosen.hidden = !selected.size;       // the button is only there when there is something to sell with it
    };
    sync();
    const cell = (slot) => {
      const item = bySlot[slot];
      if (!item) return h('div', { class: 'inv-cell empty' });
      const free = !item.keep && Boolean(item.key);
      const el = h('button', { type: 'button', class: 'inv-cell' + (item.color ? ' rarity-' + item.color : '') + (free ? '' : ' kept') + (free && selected.has(item.key) ? ' chosen' : ''),
        'aria-label': describeItem(item), 'aria-pressed': free ? String(selected.has(item.key)) : null, title: describeItem(item) },
        itemIcon(item.icon || item.tag, 'fill'), item.count > 1 ? h('span', { class: 'count', text: item.count }) : null);
      const show = () => { detail.textContent = describeItem(item); detail.hidden = false; };
      el.addEventListener('mouseenter', show);
      el.addEventListener('focus', show);
      el.addEventListener('click', () => {
        show();
        if (!free) return;
        if (selected.has(item.key)) selected.delete(item.key); else selected.add(item.key);
        el.classList.toggle('chosen', selected.has(item.key));
        el.setAttribute('aria-pressed', String(selected.has(item.key)));
        sync();
      });
      return el;
    };
    const cells = [];
    for (let slot = 9; slot <= 35; slot++) cells.push(cell(slot));
    cells.push(h('div', { class: 'inv-gap' }));
    for (let slot = 36; slot <= 44; slot++) cells.push(cell(slot));
    const worth = account.totals.inventory;
    const about = worth ? h('span', { class: 'muted small nowrap', text: 'about ' + fmt.coins(worth), title: fmt.int(worth) + ' coins at Coflnet\'s prices, for the items that can be sold' }) : null;
    // "Sell regularly": every quarter of an hour the bot lists what can be sold here, by itself
    const regular = switchControl(account.regular_sell, (next) => setRegularSell(account.instance, next, account.name));
    regular.setAttribute('aria-label', 'Sell the inventory of ' + account.name + ' regularly');
    const footer = [sellable.length ? sellChosen : null,
      sellable.length ? button('Sell all ' + sellable.length, { variant: 'outline sm', disabled: !can, onclick: () => sellItems(account, sellable) }) : null,
      h('span', { class: 'spacer' }),
      h('label', { class: 'liq-toggle small', title: 'Every quarter of an hour, everything here that can be sold is listed at Coflnet\'s price. What the bot itself bought is listed either way.' },
        regular, h('span', { text: 'Sell regularly' }))];
    const note = account.live ? null : h('p', { class: 'muted small', text: 'Not online: this is what it had when it was last seen.' });
    return card(heading, null, h('div', { class: 'stack' }, h('div', { class: 'inv', role: 'group', 'aria-label': 'Inventory of ' + account.name }, cells), detail, note),
      { footer: footer, action: about });
  }

  /* "Sell regularly" for one account (its instance) or, with 'all', for every account. */
  async function setRegularSell(instance, on, name) {
    const done = on ? 'The inventory' + (name ? ' of ' + name : ' of every account') + ' is sold every quarter of an hour.'
      : 'The inventory' + (name ? ' of ' + name : '') + ' is no longer sold by itself.';
    const changed = await run(api('/api/items', { action: 'regular', instance: instance, on: on }), done);
    // the page knows at once, without waiting for the next news from the server
    if (changed) for (const entry of instances()) if (instance === 'all' || entry.id === instance) entry.regular_sell = on;
    loadItems();
    return Boolean(changed);
  }

  async function sellItems(account, items) {
    if (!items.length) return;
    const total = items.reduce((sum, item) => sum + (item.value || 0), 0);
    const body = h('div', { class: 'stack' },
      h('ul', { class: 'plain-list' }, items.slice(0, 40).map((item) => h('li', null, item.name, ' \u2013 ', item.value ? fmt.coins(item.value) + ' coins' : 'priced when it is listed'))),
      h('p', { class: 'small', text: 'Each item is listed as a buy-it-now auction at the price Coflnet gives for it at that moment, one after the other while the bot is idle. '
        + 'Hypixel takes its listing fee for every auction. An item without a price, or worth less than 500 coins, is left alone.' }));
    const sure = await confirmDialog({ title: 'Sell ' + fmt.plural(items.length, 'item') + (total ? ' for about ' + fmt.coins(total) + ' coins?' : '?'), body: body, confirm: 'Sell', destructive: true });
    if (!sure) return;
    (S.items.selected[account.name] || new Set()).clear();
    redrawAccount(account.name);
    await itemsAction(account, 'sell', items.map((item) => item.key));
  }

  async function relistExpired(account) {
    const count = account.totals.expired_count;
    const sure = await confirmDialog({ title: count ? 'List ' + fmt.plural(count, 'expired auction') + ' again?' : 'Look for expired auctions and list them again?',
      text: 'The bot collects each expired auction and lists the item again, one after the other while it is idle. The new price follows "relistMode" in the TPM config (as delivered: 97% of the old price).',
      confirm: 'Relist' });
    if (sure) await itemsAction(account, 'relist');
  }

  /* One auction, cheaper: ask first, with the new price and what it means. */
  async function cutPrice(account, entry) {
    if (!entry.cut) {
      await confirmDialog({ title: 'The price of ' + entry.name + ' stays as it is', confirm: 'Close', single: true,
        text: (entry.hold ? entry.hold.charAt(0).toUpperCase() + entry.hold.slice(1) + '.' : 'There is no lower price for it right now.')
          + ' To cut regardless, set "allowLoss" under "priceCuts" in the TPM config.' });
      return;
    }
    const lines = ['The bot takes the auction back and lists the item again for ' + fmt.int(entry.cut) + ' coins instead of ' + fmt.int(entry.price) + '.',
      'Hypixel takes its listing fee once more.'];
    if (typeof entry.paid === 'number') lines.push('It cost ' + fmt.int(entry.paid) + ' coins.');
    else lines.push('What it cost is not known, so nothing checks whether this price still earns coins.');
    const sure = await confirmDialog({ title: 'Cut the price of ' + entry.name + ' to ' + fmt.coins(entry.cut) + '?', text: lines.join(' '), confirm: 'Cut price' });
    if (sure) await itemsAction(account, 'cut', entry.key);
  }

  function auctionsCard(account, can) {
    const auctions = account.auctions;
    const totals = account.totals;
    const action = h('div', { class: 'row' },
      button('Refresh', { variant: 'outline sm', icon: 'refresh', disabled: !can, title: 'The bot opens its auctions and writes down what is there', onclick: () => itemsAction(account, 'refresh') }),
      // only there while coins are waiting: normally the bot collects a sale as it happens
      totals.sold_count ? button('Collect sold (' + totals.sold_count + ')', { variant: 'outline sm', icon: 'coins', disabled: !can,
        title: 'Claim the coins of the auctions that sold: ' + fmt.int(totals.sold) + ' coins', onclick: () => itemsAction(account, 'collect') }) : null,
      button('Relist expired' + (totals.expired_count ? ' (' + totals.expired_count + ')' : ''), { variant: 'sm', icon: 'tag', disabled: !can || Boolean(auctions && !totals.expired_count), onclick: () => relistExpired(account) }));
    const parts = [];
    if (account.slots) parts.push(account.slots.used + ' of ' + account.slots.max + ' auction slots in use');
    if (auctions && auctions.at) parts.push('looked at ' + fmt.time(auctions.at));
    if (account.slots && !account.slots.relist) parts.push('relisting is off');
    if (account.cuts) {
      parts.push(account.cuts.afterHours > 0
        ? 'prices are cut by ' + account.cuts.percent + '% after ' + account.cuts.afterHours + ' h without a buyer, ' + account.cuts.maxCuts + ' times at most'
        : 'prices are only cut when you press Cut');
    }
    let content;
    if (!auctions) {
      content = h('div', { class: 'empty', text: 'The bot has not looked at its auctions yet. It does so after joining, every half hour, and when you press Refresh.' });
    } else if (!auctions.items.length) {
      content = h('div', { class: 'empty', text: 'No auctions.' });
    } else {
      const rows = auctions.items.slice().sort((a, b) => (AUCTION_ORDER[a.status] - AUCTION_ORDER[b.status]) || ((a.ends || 0) - (b.ends || 0)));
      // five columns do not fit a phone: there each auction is two lines (see .table.stack-sm)
      content = h('div', { class: 'table-wrap' }, h('table', { class: 'table stack-sm' },
        h('thead', null, h('tr', null, h('th', { text: 'Item' }), h('th', { text: 'State' }), h('th', { class: 'num', text: 'Price' }),
          h('th', { class: 'num', text: 'Cost', title: 'What the bot paid for it, where it bought and listed the item itself' }),
          h('th', { 'aria-label': 'When it ends, or who bought it' }), h('th', { 'aria-label': 'Cut the price' }))),
        h('tbody', null, rows.map((entry) => {
          const [label, kind] = AUCTION_BADGES[entry.status] || AUCTION_BADGES.active;
          const ends = entry.status === 'active' && entry.ends
            ? h('span', null, 'ends in ', h('span', { dataset: { until: entry.ends }, text: entry.ends > now() ? fmt.dur(entry.ends - now()) : 'a moment' }))
            : (entry.buyer ? 'to ' + entry.buyer : '');
          return h('tr', null,
            h('td', { class: 'truncate' }, h('span', { class: 'item-line' }, itemIcon(entry.icon || entry.tag), itemName(entry.name + (entry.count > 1 ? ' \u00d7' + entry.count : ''), entry.tag, null))),
            h('td', null, badge(label, kind)),
            h('td', { class: 'num nowrap', dataset: { label: 'Price' }, text: coinsOrDash(entry.price), title: entry.price === null ? null : fmt.int(entry.price) + ' coins' + (entry.bin ? '' : ' (bids)')
              + (entry.cuts ? ', cut ' + fmt.plural(entry.cuts, 'time') : '') }),
            // a cost that is not known says nothing in two lines: only the wide table has its dash
            h('td', { class: 'num muted nowrap' + (entry.paid === null ? ' hide-sm' : ''), dataset: { label: 'Cost' }, text: coinsOrDash(entry.paid),
              title: entry.paid === null ? 'Not known: the bot did not buy and list this item itself' : fmt.int(entry.paid) + ' coins' }),
            h('td', { class: 'num muted nowrap' }, ends),
            h('td', { class: 'num' }, entry.key ? button('Cut', { variant: 'ghost sm', disabled: !can, title: 'Take it back and list it cheaper', onclick: () => cutPrice(account, entry) }) : null));
        }))));
    }
    return card('Auction house', parts.join(' \u00b7 ') || null, content, { action: action });
  }

  // ---------------------------------------------- Coflnet's flip settings

  const COFL_LABELS = {
    publishedAs: 'Config', loadedVersion: 'Config version', basedConfig: 'Based on', minProfit: 'Minimum profit', minProfitPercent: 'Minimum profit %',
    minVolume: 'Minimum sales a day', maxCost: 'Maximum cost', finders: 'Finders', lbin: 'Profit from lowest BIN', onlyBin: 'Buy-it-now only',
    fastMode: 'Fast mode', whitelistAftermain: 'Whitelist needs the main filters', blockHighCompetition: 'Skip contested flips', blockExport: 'Export blocked',
  };
  const COFL_ORDER = ['publishedAs', 'loadedVersion', 'basedConfig', 'minProfit', 'minProfitPercent', 'minVolume', 'maxCost', 'finders', 'lbin', 'onlyBin', 'fastMode'];
  const COFL_COINS = ['minProfit', 'maxCost'];

  function settingValue(key, value) {
    if (typeof value === 'boolean') return value ? 'Yes' : 'No';
    if (typeof value === 'number') {
      if (COFL_COINS.indexOf(key) !== -1) return fmt.coins(value);
      return Number.isInteger(value) ? fmt.int(value) : String(Math.round(value * 100) / 100);
    }
    return String(value);
  }

  function settingRows(object, order, limit) {
    const keys = Object.keys(object || {});
    const first = (order || []).filter((key) => keys.indexOf(key) !== -1);
    const sorted = first.concat(keys.filter((key) => first.indexOf(key) === -1).sort());
    return sorted.slice(0, limit || 200).filter((key) => object[key] !== '').map((key) => [h('dt', { text: COFL_LABELS[key] || words(key) }), h('dd', { text: settingValue(key, object[key]) })]);
  }

  function coflSettingsCard(settings) {
    const footer = [button('Show everything', { variant: 'outline sm', onclick: showCoflSettings }),
      h('a', { class: 'btn ghost sm', href: 'https://sky.coflnet.com/flipper', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Change')];
    return card('Flip settings', 'What Coflnet uses for ' + settings.account + ' right now.', h('dl', { class: 'kv' },
      settingRows(settings.main, COFL_ORDER, 11),
      h('dt', { text: 'Whitelist' }), h('dd', { text: fmt.plural(settings.whitelist, 'entry').replace('entrys', 'entries') }),
      h('dt', { text: 'Blacklist' }), h('dd', { text: fmt.plural(settings.blacklist, 'entry').replace('entrys', 'entries') })), { footer });
  }

  function settingSection(title, object, order) {
    if (!object || !Object.keys(object).length) return null;
    return h('div', null, h('div', { class: 'changelog-title', text: title }), h('dl', { class: 'kv' }, settingRows(object, order)));
  }

  function settingList(title, list) {
    if (!list || !list.count) return null;
    const line = (entry) => {
      const filters = Object.keys(entry.filter || {}).map((key) => key + ' ' + entry.filter[key]).join(', ');
      return (entry.name || entry.tag || 'Any item') + (filters ? ' (' + filters + ')' : '');
    };
    return h('div', null, h('div', { class: 'changelog-title', text: title + ' (' + fmt.int(list.count) + ')' }),
      h('ul', { class: 'plain-list' }, list.items.map((entry) => h('li', { text: line(entry) })),
        list.count > list.items.length ? h('li', { text: 'and ' + fmt.int(list.count - list.items.length) + ' more' }) : null));
  }

  async function showCoflSettings() {
    const data = await run(api(scoped('/api/items')));
    if (!data) return;
    const account = data.accounts.find((entry) => entry.cofl);
    if (!account) { toast('Coflnet has not sent its settings yet.', 'bad'); return; }
    const cofl = account.cofl;
    await confirmDialog({ title: 'Coflnet flip settings of ' + account.name, confirm: 'Close', single: true,
      body: h('div', { class: 'changelog' },
        settingSection('Main', cofl.main, COFL_ORDER), settingSection('Filters', cofl.filters), settingSection('Mod', cofl.mod), settingSection('Shown in a flip', cofl.visibility),
        settingList('Whitelist', cofl.whitelist), settingList('Blacklist', cofl.blacklist),
        h('p', { class: 'small', text: 'These are changed on Coflnet (sky.coflnet.com/flipper) or with /cofl set in the console.' })) });
  }

  // ------------------------------------------------------------------ Coflnet

  const COFL_LOGIN = 'https://sky.coflnet.com/authmod?';

  /* Sign-in links Coflnet handed out. Only its own page is ever turned into a link. */
  function coflLinks(cofl) {
    return (cofl.logins || []).filter((entry) => entry && typeof entry.url === 'string' && entry.url.indexOf(COFL_LOGIN) === 0);
  }

  function requestCoflLink() {
    return run(api('/api/cofl', forAccount({ action: 'login' })), 'Asked Coflnet for a sign-in link. It shows up here in a moment.');
  }

  function coflButtons(cofl, small) {
    const links = coflLinks(cofl);
    const size = small ? ' sm' : '';
    // Opening the link says that somebody is signing in right now: the bot then asks Coflnet
    // every few seconds whether it is done, and verifies the account by itself afterwards.
    const opened = () => { api('/api/cofl', forAccount({ action: 'opened' })).catch(() => {}); };
    const buttons = links.map((entry) => h('a', { class: 'btn' + size, href: entry.url, target: '_blank', rel: 'noopener noreferrer', onclick: opened },
      icon('external'), links.length > 1 && entry.ign ? 'Sign in for ' + entry.ign : 'Sign in to Coflnet'));
    buttons.push(button(links.length ? 'New link' : 'Get a sign-in link', { variant: (links.length ? 'ghost' : 'outline') + size, onclick: requestCoflLink }));
    return buttons;
  }

  function coflAccountText(cofl) {
    if (cofl.linked === true) return 'Linked';
    if (cofl.linked === false || coflLinks(cofl).length) return 'Not linked';
    return 'Not checked yet';
  }

  function coflVerifyNote(cofl) {
    if (!cofl.verify) return null;
    return h('p', { class: 'help', text: 'Coflnet wants proof that ' + (cofl.verify.ign || 'the account') + ' is yours: a bid of ' + cofl.verify.amount
      + ' coins on any auction. TPM does that by itself once it is in SkyBlock.' });
  }

  /* A small live block: is Coflnet linked, and the buttons to link it. */
  function renderCoflLink(box) {
    const cofl = S.data.stats.cofl;
    keyed(box, 'cofl-link', [cofl.linked, cofl.logins, cofl.verify, cofl.tier], () => {
      if (cofl.linked === true) {
        return h('div', { class: 'stack' }, h('div', { class: 'row' }, badge('Linked', 'ok', true)), coflVerifyNote(cofl));
      }
      return h('div', { class: 'stack' }, h('div', { class: 'row' }, coflButtons(cofl, true)), coflVerifyNote(cofl));
    });
  }

  function coflCard(cofl) {
    const tierKind = /premium/i.test(cofl.tier) ? 'ok' : (cofl.tier ? '' : 'outline');
    const linked = coflAccountText(cofl);
    const footer = [h('a', { class: 'btn outline sm', href: 'https://sky.coflnet.com/flipper', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Flip settings'),
      button('Manage', { variant: 'ghost sm', onclick: () => openTab('accounts') })];
    return card('Coflnet', 'The flip finder TPM gets its flips from.', h('div', { class: 'stack' }, h('dl', { class: 'kv' },
      h('dt', { text: 'Connection' }), h('dd', null, badge(cofl.connected ? 'Connected' : 'Not connected', cofl.connected ? 'ok' : '', true)),
      h('dt', { text: 'Plan' }), h('dd', null, badge(cofl.tier || 'Unknown yet', tierKind)),
      cofl.until ? h('dt', { text: 'Valid until' }) : null, cofl.until ? h('dd', { text: cofl.until }) : null,
      h('dt', { text: 'Account' }), h('dd', null, badge(linked, linked === 'Linked' ? 'ok' : linked === 'Not linked' ? 'warn' : 'outline'))),
      coflVerifyNote(cofl)), { footer });
  }

  /* What became of the flips of the last hour: how many Coflnet sent, how many the account's
     own settings blocked, how many were bought, and why the others were not. A bot that is
     online and buys nothing explains itself here. */
  function flowNote(flow) {
    if (flow.minutes < 15 || flow.bought) return '';
    if (!flow.offered) {
      return flow.blocked ? 'Coflnet found flips, and your settings blocked every one of them.'
        : 'Coflnet sent no flips. That is usual for a while at a time, and all the time without a paid plan.';
    }
    if (flow.lost * 2 >= flow.offered) return 'Others were faster. The Network page shows what holds the bot back.';
    if ((flow.busy + flow.away) * 2 >= flow.offered) return 'Most flips came while the bot was doing something else.';
    if (flow.poor) return 'The purse was too small for what came.';
    return '';
  }

  function flowCard(flow) {
    const title = flow.minutes >= 60 ? 'Flips in the last hour' : 'Flips in the last ' + fmt.plural(flow.minutes, 'minute');
    if (!flow.minutes) return card('Flips in the last hour', null, h('div', { class: 'empty', text: 'Counted from now on: what Coflnet sends, what your settings block and what is bought.' }));
    const row = (label, value, title) => [h('dt', { text: label, title: title }), h('dd', { class: 'tabular', text: fmt.int(value) })];
    const rows = [
      row('Sent by Coflnet', flow.offered, 'Flips that passed your settings and reached the bot'),
      row('Blocked by your settings', flow.blocked, 'What Coflnet itself counts: flips it found that your filters, blacklist or minimum profit kept back'),
      row('Bought', flow.bought),
      row('Somebody else was faster', flow.lost, 'The auction was gone when the bot opened it'),
    ];
    if (flow.busy) rows.push(row('Came while the bot was busy', flow.busy, 'It was listing, collecting or in a menu. Such a flip is tried afterwards, and is mostly gone by then.'));
    if (flow.away) rows.push(row('Came while it was on its way', flow.away, 'Not on its island yet, or still getting ready after a start'));
    if (flow.poor) rows.push(row('Not enough coins', flow.poor, 'The purse was too small for the price'));
    const note = flowNote(flow);
    return card(title, null, h('div', { class: 'stack' }, h('dl', { class: 'kv' }, rows), note ? h('p', { class: 'muted small', text: note }) : null));
  }

  function tunnelRows(tunnel) {
    const rows = [];
    const stateBadge = { running: ['Connected', 'ok'], starting: ['Connecting', 'info'], error: ['Problem', 'bad'], off: ['Off', ''] }[tunnel.state] || [tunnel.state, ''];
    const modeName = { off: 'No tunnel', quick: 'Quick link', domain: 'Your domain', token: 'Cloudflare token' }[tunnel.mode] || tunnel.mode;
    rows.push(h('dt', { text: 'Cloudflare Tunnel' }), h('dd', null, badge(modeName + (tunnel.mode === 'off' ? '' : ' · ' + stateBadge[0]), tunnel.mode === 'off' ? 'outline' : stateBadge[1], tunnel.mode !== 'off')));
    if (tunnel.url && /^https:\/\//.test(tunnel.url)) rows.push(h('dt', { text: 'Public address' }), h('dd', null, h('a', { href: tunnel.url, target: '_blank', rel: 'noopener noreferrer', text: tunnel.url.replace('https://', '') })));
    return rows;
  }

  function outdatedAlert(st) {
    const info = st.outdated;
    const body = h('div', { class: 'stack' }, h('div', { text: st.halted_reason || '' }),
      info.checked_at ? h('div', null, 'Last looked for a new TPM ', h('span', { dataset: { since: info.checked_at }, text: fmt.dur(now() - info.checked_at) }), ' ago.') : null);
    return alertBox('bad', 'TPM is too old for Hypixel', body, [
      st.custom_command ? null : button('Look for a TPM update', { variant: 'outline sm', icon: 'download', onclick: () => act('update', null, 'Looking for a newer TPM') }),
      button('Try again', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Starting TPM') })]);
  }

  // ------------------------------------------------- updates of nijasc-tpm

  function seenUpdate() { try { return localStorage.getItem('nt-seen-update') || ''; } catch (_) { return ''; } }

  function changelogBody(releases) {
    if (!releases || !releases.length) return h('p', { class: 'muted', text: 'There are no release notes to show.' });
    return h('div', { class: 'changelog' }, releases.map((release) => h('div', { class: 'changelog-release' },
      h('div', { class: 'row' }, h('span', { class: 'strong', text: 'Version ' + release.version }), release.date ? h('span', { class: 'muted small', text: release.date }) : null),
      release.sections.length
        ? release.sections.map((section) => h('div', null, h('div', { class: 'changelog-title', text: section.title }), h('ul', null, section.items.map(changelogItem))))
        : h('p', { class: 'muted small', text: 'No notes.' }))));
  }

  /* "dashboard: worth over time" reads better with the part it is about set apart. */
  function changelogItem(item) {
    const match = /^([a-z][a-z0-9-]{1,20}): (.+)$/.exec(item);
    if (!match) return h('li', { text: item });
    return h('li', null, h('span', { class: 'scope', text: match[1] === 'tpm' ? 'TPM' : words(match[1]) }), match[2]);
  }

  function releasesLink(page) {
    if (!/^https:\/\/github\.com\//.test(page || '')) return null;
    return h('a', { class: 'btn link', href: page, target: '_blank', rel: 'noopener noreferrer' }, 'All releases on GitHub');
  }

  async function showChangelog(which) {
    const data = await run(api('/api/update'));
    if (!data) return;
    // What is asked for, or the next best thing: there is always something to read.
    let title = 'Release notes of nijasc-tpm ' + (data.status.current || '');
    let notes = data.history || [];
    if (which === 'pending' && data.pending.length) {
      title = 'New in nijasc-tpm ' + (data.status.latest || '');
      notes = data.pending;
    } else if (data.recent && data.recent.length) {
      title = 'What changed in this update';
      notes = data.recent;
    }
    const problem = !notes.length && data.status.check_error
      ? h('p', { class: 'error-text', text: 'The notes could not be loaded from GitHub: ' + data.status.check_error }) : null;
    await confirmDialog({ title: title, confirm: 'Close', single: true,
      body: h('div', { class: 'stack' }, problem || changelogBody(notes), releasesLink(data.page)) });
  }

  async function installUpdate() {
    const data = await run(api('/api/update'));
    if (!data) return;
    const ok = await confirmDialog({ title: 'Update nijasc-tpm to ' + data.status.latest + '?',
      text: 'The scheduler and TPM restart, so the bot is offline for about a minute. This page reconnects by itself.',
      confirm: 'Update now', body: changelogBody(data.pending) });
    if (ok) await run(api('/api/update', { action: 'install' }), 'The update has started.');
  }

  function updateHowTo(up) {
    if (up.mode === 'checkout') return 'This copy runs from a source folder. Update it there, for example with git pull.';
    return h('div', { class: 'stack' }, 'This dashboard may not replace the program on this machine. Run this on the server; it updates nijasc-tpm and TPM and keeps your settings:',
      commandBox(up.command || 'sudo nijasc-tpm self-update'));
  }

  /* A command for the server, with a button that copies it. */
  function commandBox(command) {
    const copy = button('Copy', { variant: 'outline sm', onclick: async () => {
      try { await navigator.clipboard.writeText(command); toast('Copied.'); } catch (_) { toast('Could not copy. Select the command and copy it by hand.', 'bad'); }
    } });
    return h('div', { class: 'command' }, h('code', { class: 'mono', text: command }), copy);
  }

  /* What update.sh does, from here: the newest nijasc-tpm if there is one, and the newest TPM. */
  async function updateEverything() {
    const sure = await confirmDialog({ title: 'Update everything?', confirm: 'Update',
      text: 'Looks for a newer nijasc-tpm and a newer TPM and installs what it finds. The bot is offline for about a minute. Settings, accounts, the login and statistics stay as they are.' });
    if (!sure) return;
    const data = await run(api('/api/update', { action: 'everything' }));
    if (!data) return;
    const result = data.result || {};
    const status = data.status || {};
    if (result.scheduler === 'updating') {
      toast('Updating nijasc-tpm to ' + result.latest + '. The newest TPM follows when it restarts. This page reconnects by itself.');
      return;
    }
    const tpm = result.tpm === 'custom' ? 'TPM is started by your own command and was left alone.' : 'Looking for a newer TPM and restarting it.';
    if (result.scheduler === 'manual') {
      await confirmDialog({ title: 'nijasc-tpm ' + result.latest + ' has to be installed on the server', confirm: 'Close', single: true,
        body: h('div', { class: 'stack' },
          h('p', { text: 'This dashboard may not replace the program on this machine. Run this on the server; it updates nijasc-tpm and TPM and keeps your settings:' }),
          commandBox(status.command || 'sudo nijasc-tpm self-update'), h('p', { class: 'small', text: tpm })) });
      return;
    }
    toast((result.check_error ? 'Could not look for a new nijasc-tpm (' + result.check_error + '). ' : 'nijasc-tpm ' + status.current + ' is the newest version. ') + tpm);
  }

  function renderUpdateBanner(box) {
    const up = S.data.status.update || {};
    const oneClick = up.mode === 'direct' || up.mode === 'helper';
    const shown = keyed(box, 'update', [up, seenUpdate()], () => {
      const wrap = h('div', { class: 'stack' });
      if (up.state === 'running' || up.state === 'restarting') {
        wrap.append(alertBox('info', 'Updating nijasc-tpm to ' + up.latest + '…', 'The scheduler and TPM restart when the new version is in place. This page reconnects by itself.'));
      } else if (up.available) {
        const failed = up.state === 'failed';
        const body = h('div', { class: 'stack' },
          h('div', null, 'You have ' + up.current + '. ', oneClick ? 'Updating takes about a minute.' : updateHowTo(up)),
          failed ? h('div', { class: 'error-text', text: 'The last attempt did not work: ' + (up.error || 'unknown problem') }) : null);
        wrap.append(alertBox(failed ? 'bad' : 'info', 'nijasc-tpm ' + up.latest + ' is available', body, [
          button('What\'s new', { variant: 'outline sm', onclick: () => showChangelog('pending') }),
          oneClick ? button(failed ? 'Try again' : 'Update now', { variant: 'sm', icon: 'download', onclick: installUpdate }) : null]));
      } else if (up.updated && up.updated.to !== seenUpdate()) {
        wrap.append(alertBox('ok', 'nijasc-tpm was updated to ' + up.updated.to, 'It was ' + up.updated.from + ' before.', [
          button('What changed', { variant: 'outline sm', onclick: () => showChangelog('recent') }),
          button('Dismiss', { variant: 'ghost sm', onclick: () => { try { localStorage.setItem('nt-seen-update', up.updated.to); } catch (_) { /* private mode */ } renderUpdateBanner(box); } })]));
      }
      wrap.hidden = !wrap.childElementCount;
      return wrap;
    });
    box.hidden = shown.hidden;
  }

  function renderAbout(box) {
    const up = S.data.status.update || {};
    keyed(box, 'about', up, () => {
      const state = up.available ? badge(up.latest + ' is available', 'info') : (up.checked_at ? badge('Up to date', 'ok') : badge('Not checked yet', 'outline'));
      return h('dl', { class: 'kv' },
        h('dt', { text: 'Installed version' }), h('dd', { class: 'mono', text: up.current || S.version }),
        h('dt', { text: 'Newest version' }), h('dd', null, state),
        up.checked_at ? h('dt', { text: 'Last checked' }) : null,
        up.checked_at ? h('dd', null, h('span', { dataset: { since: up.checked_at }, text: fmt.dur(now() - up.checked_at) }), ' ago') : null,
        up.check_error ? h('dt', { text: 'Problem' }) : null, up.check_error ? h('dd', { class: 'error-text', text: up.check_error }) : null);
    });
  }

  // ------------------------------------------------------------------ network
  //
  // The speed of everything between a flip and a purchase: the connection to
  // Hypixel, Hypixel's server, this machine and Coflnet. One measure per chart.

  const NET_STATUS = { good: ['Good', 'ok'], fair: ['Fair', 'warn'], slow: ['Slow', 'bad'], unknown: ['No data', 'outline'] };
  const NET_AREAS = [
    ['connection', 'Connection', 'globe', 'From this machine to Hypixel and back.'],
    ['server', 'Hypixel\'s server', 'activity', 'Ticks per second. 20 is full speed.'],
    ['client', 'This machine', 'zap', 'How promptly TPM gets to run.'],
    ['coflnet', 'Coflnet', 'coins', 'How quickly flips reach the bot.'],
  ];
  const NET_CHARTS = [
    { key: 'hypixel', title: 'Ping to Hypixel', unit: 'ms', digits: 0, help: 'A Minecraft server-list ping from this machine.' },
    { key: 'tps', title: 'Server speed', unit: 'TPS', digits: 1, floor: 15, ceiling: 20, help: 'Ticks per second of the server the bot is on. 20 is full speed.' },
    { key: 'cofl', title: 'Connection to Coflnet', unit: 'ms', digits: 0, help: 'Time to open a secure connection to Coflnet.' },
    { key: 'lag', title: 'TPM timer lag', unit: 'ms', digits: 0, help: 'How late TPM\'s own timers fire. High when the machine is too busy.' },
    { key: 'cpu', title: 'TPM CPU use', unit: '%', digits: 0, help: 'Share of one CPU core that TPM uses.' },
    { key: 'mem', title: 'TPM memory', unit: 'MB', digits: 0, help: 'Memory TPM holds. A line that only climbs is a leak: TPM is restarted when it passes the limit in the settings.' },
    { key: 'load', title: 'Machine load', unit: 'per core', digits: 2, help: 'What this machine has to do, per CPU core. Above 1 there is more work than it can do at once.' },
    { key: 'buy', title: 'Buy speed', unit: 'ms', digits: 0, help: 'From opening an auction to the purchase, as TPM reports it.' },
  ];

  function netValue(value, spec) {
    if (value === null || value === undefined) return '–';
    return Number(value).toFixed(spec.digits) + (spec.unit === '%' ? '' : ' ') + spec.unit;
  }

  function netClock(stamp, long) {
    const options = { hour: 'numeric', minute: '2-digit' };
    if (long) options.weekday = 'short';
    return new Date(stamp * 1000).toLocaleString([], options);
  }

  function svgEl(tag, attrs, ...children) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value !== null && value !== undefined) el.setAttribute(key, String(value));
    }
    for (const child of children.flat(2)) if (child) el.appendChild(child);
    return el;
  }

  /* The next "round" number at or above a value: 1, 2 or 5 times a power of ten. */
  function niceCeiling(value) {
    if (!(value > 0)) return 1;
    const power = Math.pow(10, Math.floor(Math.log10(value)));
    for (const step of [1, 2, 5]) if (value <= step * power) return step * power;
    return 10 * power;
  }

  async function loadNetwork() {
    if (S.net.loading) return;
    S.net.loading = true;
    const epoch = S.epoch;
    let data = null, error = '';
    try {
      data = await api(scoped('/api/network'));
    } catch (failure) {
      error = failure.message;
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its data
    if (data) S.net.data = data;
    S.net.error = error;
    S.net.at = Date.now();
    S.net.loading = false;
    const view = document.getElementById('view');
    if (view && S.tab === 'network') renderNetwork(view);
  }

  function mountNetwork(view) {
    view.dataset.kind = 'network';
    fill(view, h('div', { class: 'empty', text: 'Loading…' }));
    if (S.net.data) renderNetwork(view);
    loadNetwork();
  }

  function renderNetwork(view) {
    const data = S.net.data;
    if (!data) {
      fill(view, h('div', { class: 'empty', text: S.net.error || 'Loading…' }));
      view.dataset.ready = '';
      return;
    }
    if (view.dataset.ready !== '1') { fill(view); view.dataset.ready = '1'; }
    keyed(view, 'verdict', [data.verdict, data.enabled, data.errors], () => verdictBlock(data));
    keyed(view, 'controls', [S.net.range, S.net.table], () => networkControls());
    keyed(view, 'charts', [S.net.range, S.net.table, data.recent.length, data.day.length, data.now && data.now.t], () => networkCharts(data));
  }

  function verdictBlock(data) {
    const verdict = data.verdict;
    const tiles = NET_AREAS.map(([key, title, iconName, what]) => {
      const area = verdict.areas[key] || { status: 'unknown', value: '', text: '' };
      const status = NET_STATUS[area.status] || NET_STATUS.unknown;
      const worst = verdict.bottleneck === key;
      return h('div', { class: 'card stat' + (worst ? ' bottleneck' : '') },
        h('div', { class: 'stat-label' }, title, icon(iconName)),
        h('div', { class: 'stat-value', text: area.value || '–' }),
        h('div', { class: 'row' }, badge(status[0], status[1], true), worst ? badge('Bottleneck', 'outline') : null),
        h('div', { class: 'stat-sub', text: area.text || what }));
    });
    const notes = [];
    if (!data.enabled) {
      notes.push(alertBox('info', 'The checks of Hypixel and Coflnet are switched off',
        'Only what TPM reports and the load of this machine are shown. Switch them on under Settings ("Measure the connection").'));
    }
    if (data.errors.hypixel) notes.push(h('p', { class: 'help', text: 'The last check of Hypixel did not get through: ' + data.errors.hypixel }));
    if (data.errors.cofl) notes.push(h('p', { class: 'help', text: 'The last check of Coflnet did not get through: ' + data.errors.cofl }));
    return h('div', { class: 'stack' },
      card('What holds the bot back', 'Judged from the last ten minutes. The limits behind "good", "fair" and "slow" are rules of thumb.',
        h('div', { class: 'stack' }, h('p', { class: 'strong', text: verdict.summary }), notes)),
      h('div', { class: 'grid cols-4' }, tiles));
  }

  function networkControls() {
    const redraw = () => { const view = document.getElementById('view'); if (view) renderNetwork(view); };
    const pick = (value, label) => h('button', { type: 'button', class: 'btn sm ' + (S.net.range === value ? 'secondary' : 'ghost'), 'aria-pressed': String(S.net.range === value),
      onclick: () => { S.net.range = value; redraw(); } }, label);
    return h('div', { class: 'row' }, h('span', { class: 'muted small', text: 'Show' }), pick('recent', 'Last 2 hours'), pick('day', 'Last 24 hours'),
      h('div', { class: 'spacer' }),
      button(S.net.table ? 'Show charts' : 'Show table', { variant: 'outline sm', onclick: () => { S.net.table = !S.net.table; redraw(); } }));
  }

  function networkCharts(data) {
    const day = S.net.range === 'day';
    const samples = day ? data.day : data.recent;
    if (!samples.length) {
      return h('div', { class: 'empty', text: day ? 'The longer view fills up as the scheduler runs: one point every five minutes.' : 'No measurements yet. The first one arrives within a minute.' });
    }
    if (S.net.table) return networkTable(samples, day);
    // The axis is the period that is chosen, not the stretch between the first and the last
    // measurement: a new install shows where its first values lie in it, a gap shows as a gap.
    // The latest value is not repeated in the header: the tiles above have it.
    const to = Math.max(data.now && data.now.t ? data.now.t : 0, samples[samples.length - 1].t);
    const from = to - (day ? 86400 : 7200);
    return h('div', { class: 'grid cols-2' }, NET_CHARTS.map((spec) => lineChartCard(Object.assign({ from: from, to: to, now: false }, spec), samples, day)));
  }

  function networkTable(samples, day) {
    const rows = samples.slice().reverse().slice(0, 150);
    return card('Measurements', (day ? 'Five-minute averages' : 'One row per sample') + ', newest first.', h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', { text: 'Time' }), NET_CHARTS.map((spec) => h('th', { class: 'num', text: spec.title })))),
      h('tbody', null, rows.map((sample) => h('tr', null, h('td', { class: 'nowrap', text: netClock(sample.t, day) }),
        NET_CHARTS.map((spec) => h('td', { class: 'num', text: netValue(sample[spec.key], spec) }))))))));
  }

  /* One measure over time: a line with a light wash underneath, and a readout that follows the pointer. */
  function lineChartCard(spec, samples, day) {
    const known = samples.filter((sample) => sample[spec.key] !== null && sample[spec.key] !== undefined);
    const latest = known.length ? known[known.length - 1][spec.key] : null;
    // A chart may bring its own way to write values, axis labels and times (spec.format, .tick, .clock).
    const show = (value) => (value === null || value === undefined ? '\u2013' : (spec.format ? spec.format(value) : netValue(value, spec)));
    const clock = spec.clock || ((stamp) => netClock(stamp, day));
    // spec.above: something that stands over the chart (figures). spec.now === false: the
    // header does not repeat the latest value. spec.ends: the first and the last point are marked.
    const head = spec.now === false ? null : h('div', { class: 'stat-now', text: show(latest) });
    const action = spec.controls ? h('div', { class: 'row' }, spec.controls, head) : head;
    if (!known.length) {
      return card(spec.title, spec.help, h('div', { class: 'stack' }, spec.above || null,
        h('div', { class: 'empty', text: spec.empty || 'Nothing measured for this yet.' })), { action: action });
    }
    const H = 190, right = 12, top = 12, bottom = 26;
    // spec.from, spec.to: the period the axis stands for; without them, from the first sample to the last
    const t0 = spec.from === undefined ? samples[0].t : Math.min(spec.from, samples[0].t);
    const t1 = Math.max(spec.to === undefined ? samples[samples.length - 1].t : Math.max(spec.to, samples[samples.length - 1].t), t0 + 1);
    const values = known.map((sample) => Number(sample[spec.key]));
    // Further lines (spec.extra: [{ key, cls }]) share the axis, so it has to hold their values too.
    const extra = spec.extra || [];
    for (const series of extra) {
      for (const sample of samples) {
        if (sample[series.key] !== null && sample[series.key] !== undefined) values.push(Number(sample[series.key]));
      }
    }
    const least = Math.min(...values), most = Math.max(...values);
    // floor 'auto': the axis follows the data instead of starting at zero, so that a change of
    // one percent in a large number can be seen at all.
    const pad = Math.max((most - least) * 0.1, most * 0.002, 1);
    const low = spec.floor === 'auto' ? Math.max(0, least - pad) : (spec.floor === undefined ? 0 : Math.min(spec.floor, Math.floor(least)));
    const high = spec.floor === 'auto' ? most + pad : (spec.ceiling === undefined ? niceCeiling(most) : spec.ceiling);
    const span = Math.max(high - low, 1e-9);
    const round = (n) => Math.round(n * 10) / 10;
    // The axis is as wide as its longest label ("351.0M" needs more room than "20"), so that none is cut off.
    const ticks = [low, low + span / 2, high];
    const tickTexts = ticks.map((tick) => (spec.tick ? spec.tick(tick) : Number(tick).toFixed(span < 10 ? 1 : 0)));
    const left = Math.max(46, 14 + 7 * Math.max(...tickTexts.map((text) => String(text).length)));
    const py = (v) => round(top + (1 - (Math.min(Math.max(v, low), high) - low) / span) * (H - top - bottom));
    const base = py(low);
    const tip = h('div', { class: 'tooltip', hidden: true });

    /* The picture, W wide. It is drawn at the width it is shown at (see below), so that its
       labels and lines are as large on a phone as on a wide screen. */
    const draw = (W) => {
    const px = (t) => round(left + (t - t0) / (t1 - t0) * (W - left - right));
    let line = '', area = '', open = false, firstX = 0, lastX = 0;
    const closeArea = () => { if (open) { area += 'L' + lastX + ' ' + base + 'L' + firstX + ' ' + base + 'Z'; open = false; } };
    for (const sample of samples) {
      const value = sample[spec.key];
      if (value === null || value === undefined) { closeArea(); continue; }
      const x = px(sample.t), y = py(Number(value));
      line += (open ? 'L' : 'M') + x + ' ' + y;
      area += (open ? 'L' : 'M') + x + ' ' + y;
      if (!open) { firstX = x; open = true; }
      lastX = x;
    }
    closeArea();

    const extraLines = extra.map((series) => {
      let path = '', joined = false;
      for (const sample of samples) {
        const value = sample[series.key];
        if (value === null || value === undefined) { joined = false; continue; }
        path += (joined ? 'L' : 'M') + px(sample.t) + ' ' + py(Number(value));
        joined = true;
      }
      return svgEl('path', { class: 'series-line ' + series.cls, d: path });
    });

    const grid = ticks.map((tick) => svgEl('line', { class: 'grid-line', x1: left, x2: W - right, y1: py(tick), y2: py(tick) }));
    const labels = ticks.map((tick, index) => {
      const text = svgEl('text', { class: 'axis-text', x: left - 8, y: py(tick) + 4, 'text-anchor': 'end' });
      text.textContent = tickTexts[index];
      return text;
    });
    const startLabel = svgEl('text', { class: 'axis-text', x: left, y: H - 6, 'text-anchor': 'start' });
    startLabel.textContent = clock(t0);
    const endLabel = svgEl('text', { class: 'axis-text', x: W - right, y: H - 6, 'text-anchor': 'end' });
    endLabel.textContent = clock(t1);
    // A lone point has no line to show it: mark sparse data with dots.
    const marked = known.length <= 3 ? known : (spec.ends ? [known[0], known[known.length - 1]] : []);
    const dots = marked.map((sample) => svgEl('circle', { class: 'dot', cx: px(sample.t), cy: py(Number(sample[spec.key])), r: 3 }));

    const hair = svgEl('line', { class: 'hair', y1: top, y2: base, x1: 0, x2: 0, visibility: 'hidden' });
    const marker = svgEl('circle', { class: 'dot', r: 4, cx: 0, cy: 0, visibility: 'hidden' });
    const hit = svgEl('rect', { class: 'hit', x: left, y: top, width: W - left - right, height: base - top });
    const svg = svgEl('svg', { class: 'linechart', viewBox: '0 0 ' + W + ' ' + H, role: 'img',
      'aria-label': spec.title + (spec.range || (day ? ' over the last 24 hours' : ' over the last 2 hours')) + ', latest ' + show(latest) },
      grid, labels, startLabel, endLabel, spec.area === false ? null : svgEl('path', { class: 'series-area', d: area }), extraLines, svgEl('path', { class: 'series-line', d: line }), dots, hair, marker, hit);

    const hide = () => { tip.hidden = true; hair.setAttribute('visibility', 'hidden'); marker.setAttribute('visibility', 'hidden'); };
    hit.addEventListener('pointerleave', hide);
    hit.addEventListener('pointermove', (event) => {
      const box = svg.getBoundingClientRect();
      if (!box.width) return;
      const at = (event.clientX - box.left) / box.width * W;
      let nearest = known[0], distance = Infinity;
      for (const sample of known) {
        const d = Math.abs(px(sample.t) - at);
        if (d < distance) { distance = d; nearest = sample; }
      }
      const x = px(nearest.t), y = py(Number(nearest[spec.key]));
      hair.setAttribute('x1', x); hair.setAttribute('x2', x); hair.setAttribute('visibility', 'visible');
      marker.setAttribute('cx', x); marker.setAttribute('cy', y); marker.setAttribute('visibility', 'visible');
      fill(tip, h('div', { class: 'tip-title', text: clock(nearest.t) }), h('div', { class: 'tip-row' }, h('span', { class: 'key s1' }), h('b', { text: show(nearest[spec.key]) })),
        spec.detail ? spec.detail(nearest) : null);
      tip.hidden = false;
      tip.style.left = Math.min(Math.max(0, x / W * box.width - 60), Math.max(0, box.width - 130)) + 'px';
      tip.style.top = '4px';
    });
    return svg;
    };

    // Until the page has laid the card out its width is not known: 600 wide and scaled, as it
    // stays where a browser cannot tell. Then it is drawn again at the width it really has.
    let picture = draw(600);
    const holder = h('div', { class: 'chart' }, picture, tip);
    if (typeof ResizeObserver === 'function') {
      let drawn = 600;
      const watch = new ResizeObserver(() => {
        if (!holder.isConnected) { watch.disconnect(); return; }
        const width = Math.round(holder.clientWidth);
        if (width < 120 || Math.abs(width - drawn) < 2) return;
        drawn = width;
        tip.hidden = true;
        const next = draw(width);
        picture.replaceWith(next);
        picture = next;
      });
      watch.observe(holder);
    }
    const wrap = h('div', { class: 'stack' }, spec.above || null, holder, spec.below || null);
    return card(spec.title, spec.help, wrap, { action: action });
  }

  // ------------------------------------------ flipping time and what it earned
  //
  // How long the bot really flipped in a period (its clock runs only while it is on its
  // island and connected to Coflnet), what it was worth at the start and at the end, and
  // what that makes per hour of flipping. One card, on the first page.

  const FLIP_SPANS = [['today', 'Today'], ['7d', '7 days'], ['30d', '30 days']];

  async function loadFlipping() {
    if (S.flip.loading) return;
    S.flip.loading = true;
    const epoch = S.epoch, span = S.flip.span;
    let data = null;
    try {
      data = await api(scoped('/api/flipping?span=' + span, true));
    } catch (failure) {
      /* the card keeps what it had; the next try is half a minute away */
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its data
    S.flip.loading = false;
    if (span !== S.flip.span) { loadFlipping(); return; }      // another period was chosen meanwhile
    if (data) S.flip.data = data;
    S.flip.at = Date.now();
    const view = document.getElementById('view');
    if (view && S.tab === 'overview') mountOverview(view);
  }

  function flippingCard() {
    const data = S.flip.data;
    const controls = h('div', { class: 'row' }, FLIP_SPANS.map(([id, label]) =>
      h('button', { type: 'button', class: 'btn sm ' + (id === S.flip.span ? 'secondary' : 'ghost'), 'aria-pressed': String(id === S.flip.span),
        onclick: () => { if (id !== S.flip.span) { S.flip.span = id; S.flip.data = null; S.flip.at = Date.now(); updateView(); loadFlipping(); } } }, label)));
    if (!data) return card('Flipping', null, h('div', { class: 'empty', text: 'Loading\u2026' }), { action: controls });
    const figure = (label, value, sub, title) => h('div', null, h('div', { class: 'stat-label', text: label }),
      h('div', { class: 'stat-value compact', title: title || null }, value), h('div', { class: 'stat-sub', text: sub }));
    // the time ticks on while the clock runs
    const time = h('span', { text: fmt.dur(data.seconds + (data.flipping ? Math.max(0, now() - data.now) : 0)) });
    if (data.flipping) { time.dataset.flipped = data.seconds; time.dataset.read = data.now; }
    const known = data.profit !== null && data.profit !== undefined;
    const rated = data.per_hour !== null && data.per_hour !== undefined;
    const figures = h('div', { class: 'grid cols-3 tight flip-figures' },
      figure('Flipping time', time, data.flipping ? 'flipping right now' : 'not flipping right now',
        'On its island and connected to Coflnet. The lobby, the way there, restarts and pauses do not count.'),
      figure('Profit', known ? signedCoins(data.profit) : '\u2013',
        known ? fmt.coins(data.start.total) + ' \u2192 ' + fmt.coins(data.end.total) : 'worth at the end minus at the start',
        known ? fmt.int(data.profit) + ' coins: worth ' + fmt.int(data.end.total) + ' now, ' + fmt.int(data.start.total) + ' at the start' : null),
      // The rate is profit by the flipping time between the first and the last worth that was
      // written down. Where that is clearly less than the whole flipping time next to it, say so:
      // the three numbers then add up for whoever checks them.
      figure('Per hour', rated ? signedCoins(data.per_hour) : '\u2013',
        rated ? (partOfFlipping(data) ? 'over ' + fmt.dur(data.measured) + ' of flipping' : 'of flipping')
          : (known ? 'after ten minutes of flipping' : 'needs the worth at two moments'),
        rated ? fmt.int(data.per_hour) + ' coins per hour of flipping' : null));
    const long = data.span !== 'today';
    return lineChartCard({
      title: 'Flipping', key: 'total', floor: 'auto', now: false, ends: true, controls: controls, above: figures,
      empty: 'The line starts once the worth has been written down: a few minutes after the account reached SkyBlock.',
      range: ' ' + (FLIP_SPANS.find((entry) => entry[0] === data.span) || FLIP_SPANS[0])[1].toLowerCase(),
      format: (value) => fmt.coins(value) + ' coins',
      tick: (value) => fmt.coins(value),
      clock: (stamp) => new Date(stamp * 1000).toLocaleString([], long ? { month: 'short', day: 'numeric' } : { hour: 'numeric', minute: '2-digit' }),
    }, data.points, long);
  }

  // ------------------------------------------------------ worth over time

  const WORTH_SPANS = [['2d', '2 days', 2 * 86400], ['30d', '30 days', 30 * 86400], ['90d', '90 days', 90 * 86400]];

  async function loadWorth() {
    if (S.worth.loading) return;
    S.worth.loading = true;
    const epoch = S.epoch;
    let data = null;
    try {
      data = await api(scoped('/api/worth', true));
    } catch (failure) {
      /* the card keeps what it had; the next try is a few minutes away */
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its data
    if (data) S.worth.data = data;
    S.worth.at = Date.now();
    S.worth.loading = false;
    const view = document.getElementById('view');
    if (view && S.tab === 'stats') mountStats(view);
  }

  /* Total worth as a line. The axis does not start at zero: what matters is whether the
     line rises, and against hundreds of millions a day's change would be flat. */
  const WORTH_LINES = [['purse', 'Purse', 's2'], ['auctions', 'Auction items', 's3']];

  function worthCard() {
    const span = WORTH_SPANS.find((entry) => entry[0] === S.worth.span) || WORTH_SPANS[0];
    const controls = h('div', { class: 'row hide-sm' }, WORTH_SPANS.map(([id, label]) =>
      h('button', { type: 'button', class: 'btn sm ' + (id === span[0] ? 'secondary' : 'ghost'), 'aria-pressed': String(id === span[0]),
        onclick: () => { S.worth.span = id; updateView(); } }, label)));
    const all = S.worth.data ? S.worth.data.samples : [];
    const samples = all.filter((sample) => sample.t >= now() - span[2]);
    const long = span[2] > 2 * 86400;
    const shown = WORTH_LINES.filter(([key]) => S.worth.lines[key]);
    // The legend is the switch: the total is always drawn, the two parts it is made of on request.
    const legend = h('div', { class: 'legend toggles' },
      h('span', { class: 'legend-item' }, h('i', { class: 'line s1' }), 'Total'),
      WORTH_LINES.map(([key, label, cls]) => h('button', { type: 'button', class: 'legend-item toggle', 'aria-pressed': String(Boolean(S.worth.lines[key])),
        title: (S.worth.lines[key] ? 'Hide' : 'Show') + ' the line for ' + label.toLowerCase(),
        onclick: () => { S.worth.lines[key] = !S.worth.lines[key]; updateView(); } }, h('i', { class: 'line ' + cls }), label)));
    return lineChartCard({
      title: 'Worth over time', key: 'total', floor: 'auto', area: false, controls: controls, below: legend,
      extra: shown.map(([key, label, cls]) => ({ key: key, cls: cls })),
      help: 'The purse plus everything on the auction house at its asking price, written down every ten minutes while the bot is online.',
      empty: 'Nothing written down yet. The first point appears a few minutes after an account is online, the line with the second.',
      range: ' over the last ' + span[1],
      format: (value) => fmt.coins(value) + ' coins',
      tick: (value) => fmt.coins(value),
      clock: (stamp) => new Date(stamp * 1000).toLocaleString([], long ? { month: 'short', day: 'numeric' } : { weekday: 'short', hour: 'numeric', minute: '2-digit' }),
      // both parts are in the tooltip whether their line is drawn or not; a drawn one gets its colour
      detail: (sample) => WORTH_LINES.map(([key, label, cls]) => h('div', { class: 'tip-row' },
        h('span', { class: 'key' + (S.worth.lines[key] ? ' ' + cls : '') }), h('b', { text: fmt.coins(sample[key]) }), label.toLowerCase())),
    }, samples, long);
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
    fill(peek, ...S.lines.slice(-40).map(ansiLine));
    if (!S.lines.length) peek.append(h('div', { class: 'sys', text: 'Nothing printed yet.' }));
    peek.scrollTop = peek.scrollHeight;
  }

  function consoleReset() {
    peekRender();
    const out = document.getElementById('console');
    if (!out) return;
    // drawn anew (the connection came back): the filter that is typed in still holds
    const needle = (S.forms.consoleFilter || '').toLowerCase();
    fill(out, ...S.lines.map((line) => {
      const node = ansiLine(line);
      if (needle && !node.textContent.toLowerCase().includes(needle)) node.hidden = true;
      return node;
    }));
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
    const ok = await run(api('/api/send', forAccount({ text })));
    if (ok) { S.history.unshift(text); S.history = S.history.slice(0, 50); S.historyIndex = -1; }
    return Boolean(ok);
  }

  function mountConsole(view) {
    view.dataset.kind = 'console';
    const out = h('div', { class: 'console', id: 'console', tabindex: '0', 'aria-label': 'TPM output' });
    const input = h('input', { class: 'input', placeholder: 'Type a command', autocomplete: 'off', spellcheck: false, 'aria-label': 'Command' });
    input.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowUp' && S.history.length) { S.historyIndex = Math.min(S.historyIndex + 1, S.history.length - 1); input.value = S.history[S.historyIndex]; event.preventDefault(); }
      if (event.key === 'ArrowDown') { S.historyIndex = Math.max(S.historyIndex - 1, -1); input.value = S.historyIndex < 0 ? '' : S.history[S.historyIndex]; event.preventDefault(); }
    });
    // Taken out of the field at once: what is typed while the answer is on its way stays, and a
    // second Enter does not send the same line again. A line that was refused is put back.
    const form = h('form', { class: 'console-input', onsubmit: async (event) => {
      event.preventDefault();
      const line = input.value;
      input.value = '';
      if (!(await sendLine(line)) && !input.value) input.value = line;
    } }, input, button('Send', { type: 'submit', icon: 'send' }));
    const quick = (label, text, title) => button(label, { variant: 'outline sm', title, onclick: () => sendLine(text) });
    const filter = h('input', { class: 'input narrow', placeholder: 'Filter…', 'aria-label': 'Filter output', oninput: () => {
      S.forms.consoleFilter = filter.value;
      const needle = filter.value.toLowerCase();
      for (const node of out.children) node.hidden = Boolean(needle) && !node.textContent.toLowerCase().includes(needle);
    } });
    const whose = several() ? ' of ' + current().label : '';
    fill(view, card('TPM console' + whose, 'Live output of TPM. What you type here goes straight to TPM, as if you sat at its terminal.',
      h('div', null, out, form), {
        action: filter,
        footer: [h('span', { class: 'muted small', text: 'Quick commands:' }), quick('/stats', '/stats', 'Flip statistics'), quick('/ping', '/ping', 'Ping and delay'),
          quick('Test webhooks', '/test', 'Send TPM\'s test messages to Discord')] }));
    consoleReset();
    if (!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches)) input.focus({ preventScroll: true });
  }

  // --------------------------------------------------------------- liquidate
  //
  // Selling out: turning what the accounts hold into coins in the purse. The page first
  // shows what that would raise and lets the plan be put together (who takes part, whose
  // inventory is sold as well, an amount to stop at). Once started it shows how far it is.
  // The server does the work (nijasc_tpm/liquidate.py); this page only asks and shows.

  /* "500m", "1.5b", "250k" or plain digits as coins; null for anything else. Empty: no amount. */
  function parseCoins(text) {
    const match = /^([0-9]+(?:[.,][0-9]+)*)([kmb]?)$/i.exec(String(text).trim().replace(/[\s_']/g, ''));
    if (!match) return null;
    const groups = match[1].split(/[.,]/);
    const factor = { '': 1, k: 1e3, m: 1e6, b: 1e9 }[match[2].toLowerCase()];
    // "250,000,000": dots or commas between groups of three digits
    const grouped = groups.length > 1 && groups[0].length <= 3 && groups.slice(1).every((group) => group.length === 3);
    let value = NaN;
    if (groups.length === 1) value = Number(groups[0]) * factor;
    else if (factor === 1) { if (grouped) value = Number(groups.join('')); }             // "1.5" coins is nothing anybody means
    else if (groups.length === 2 && groups[1].length !== 3) value = Number(groups[0] + '.' + groups[1]) * factor;   // "1.5b", "1,25m"
    else if (groups.length > 2 && grouped) value = Number(groups.join('')) * factor;     // "1,250,000k"
    // What is left is "1,500k": a thousand and a half, or one and a half? An amount of coins is not guessed.
    return isFinite(value) && value >= 1 && value <= 1e13 ? Math.round(value) : null;
  }

  /* On the Overview: one line while accounts are selling out or are held after it. */
  function liquidationAlert() {
    const state = S.data.liquidation ? S.data.liquidation.state : 'idle';
    if (state === 'idle') return null;
    const open = button('Open', { variant: 'sm', icon: 'coins', onclick: () => openTab('liquidate') });
    if (state === 'running') return alertBox('info', 'Selling out', 'The accounts that take part buy nothing and sell what they hold.', open);
    return alertBox('ok', S.data.liquidation.reason === 'target' ? 'Sold out: the amount is reached' : 'Sold out: everything is sold',
      'The accounts are on hold and buy nothing until you press Flip again.', open);
  }

  async function loadLiquidation() {
    if (S.liq.loading) return;
    S.liq.loading = true;
    let data = null;
    try {
      data = await api('/api/liquidation');
    } catch (failure) {
      /* the page keeps what it had */
    }
    S.liq.loading = false;
    S.liq.at = Date.now();
    if (data) S.liq.data = data;
    const view = document.getElementById('view');
    // Not while an amount is being typed: drawing the page again would take the field away.
    const typing = view && document.activeElement && document.activeElement.tagName === 'INPUT' && view.contains(document.activeElement);
    if (view && S.tab === 'liquidate' && !typing) renderLiquidation(view);
  }

  function mountLiquidate(view) {
    view.dataset.kind = 'liquidate';
    if (S.liq.data) renderLiquidation(view); else fill(view, h('div', { class: 'empty', text: 'Loading\u2026' }));
    loadLiquidation();
  }

  /* What the page has for one account: whether it takes part and whether its inventory is
     sold. While a plan runs that is the plan; before, what was chosen here (everything, at first). */
  function liqChoice(row) {
    const running = S.liq.data && S.liq.data.state !== 'idle';
    if (running) return { part: row.part, inventory: row.inventory };
    return S.liq.choice[row.id] || (S.liq.choice[row.id] = { part: row.known, inventory: true });
  }

  /* What selling out would raise with the choices as they stand. */
  function liqSums(data) {
    const sums = { purse: 0, known: false, coming: 0, auctions: 0, items: 0, bids: 0, accounts: 0 };
    for (const row of data.accounts) {
      const choice = liqChoice(row);
      if (!choice.part) continue;
      sums.accounts += 1;
      if (row.purse !== null) { sums.purse += row.purse; sums.known = true; }
      const inventory = choice.inventory ? row.inventory_value : 0;
      sums.coming += row.auctions + row.bids + inventory;
      sums.auctions += row.auctions_count;
      sums.bids += row.bids_count;
      if (choice.inventory) sums.items += row.inventory_count + row.unpriced;
    }
    sums.end = sums.purse + sums.coming;
    // what is still to be sold or claimed, in words: "3 auctions · 1 item · 2 bids"
    const parts = [];
    if (sums.auctions) parts.push(fmt.plural(sums.auctions, 'auction'));
    if (sums.items) parts.push(fmt.plural(sums.items, 'item'));
    if (sums.bids) parts.push(fmt.plural(sums.bids, 'bid'));
    sums.what = parts.length ? parts.join(' \u00b7 ') : 'nothing left to sell';
    return sums;
  }

  /* An account's inventory, small, to look at: what would be sold stands out, what stays is faint. */
  function liqInventory(row, sold) {
    const items = row.items.filter((item) => item.slot >= 9 && item.slot <= 44);
    if (!items.length) return null;
    return h('div', { class: 'liq-inv' + (sold ? '' : ' off'), role: 'group', 'aria-label': 'Inventory of ' + row.label },
      items.map((item) => h('div', { class: 'inv-cell' + (item.color ? ' rarity-' + item.color : '') + (item.keep ? ' kept' : ''), title: describeItem(item), 'aria-label': describeItem(item) },
        itemIcon(item.icon || item.tag, 'fill'), item.count > 1 ? h('span', { class: 'count', text: item.count }) : null)));
  }

  function liqAccountRow(row, data) {
    const running = data.state !== 'idle';
    const choice = liqChoice(row);
    const parts = [];
    if (row.purse !== null) parts.push('Purse ' + fmt.coins(row.purse));
    parts.push(row.auctions_known ? fmt.plural(row.auctions_count, 'auction') + (row.auctions ? ' ' + fmt.coins(row.auctions) : '') : 'auctions not read yet');
    if (row.bids_count) parts.push(fmt.plural(row.bids_count, 'bid') + ' ' + fmt.coins(row.bids));
    else if (row.known && !row.bids_known) parts.push('bids not read yet');
    const badges = [];
    if (!row.known) badges.push(badge('No data yet', 'outline'));
    else if (!row.online) badges.push(badge('Offline', 'warn', true));
    if (row.hold) badges.push(badge('On hold', 'info', true));
    const again = (changes) => {
      // while it runs a change goes to the server at once; before, it only changes the plan on the page
      if (!running) { Object.assign(choice, changes); renderLiquidation(document.getElementById('view')); return; }
      const accounts = {};
      for (const other of data.accounts) {
        const now = other.id === row.id ? Object.assign({ part: other.part, inventory: other.inventory }, changes) : other;
        if (now.part) accounts[other.id] = { inventory: now.inventory };
      }
      if (!Object.keys(accounts).length) { toast('At least one account has to take part. To stop, press Flip again.', 'bad'); renderLiquidation(document.getElementById('view')); return; }
      liqSend({ action: 'start', accounts: accounts, target: data.target });
    };
    const part = switchControl(choice.part, (next) => again({ part: next }));
    part.setAttribute('aria-label', row.label + ' takes part');
    part.disabled = !row.known;
    // an account that takes no part sells nothing: its switch is off, whatever was chosen before
    const inventory = switchControl(Boolean(choice.part && choice.inventory), (next) => again({ inventory: next }));
    inventory.setAttribute('aria-label', 'Sell the inventory of ' + row.label);
    inventory.disabled = !choice.part;
    const kept = row.items.filter((item) => item.slot >= 9 && item.slot <= 44 && item.keep).length;
    const worth = row.inventory_count || row.unpriced
      ? fmt.plural(row.inventory_count + row.unpriced, 'item') + (row.inventory_value ? ', about ' + fmt.coins(row.inventory_value) : '') + (row.unpriced ? ' (' + row.unpriced + ' still being priced)' : '')
        + (kept ? ' \u00b7 ' + kept + ' kept (pale)' : '')
      : 'nothing that can be sold';
    return h('div', { class: 'list-item liq-account' + (choice.part ? '' : ' out') },
      h('div', { class: 'liq-who' }, part, face(row, 'lg'),
        h('span', { class: 'account-who' }, h('span', { class: 'account-name' }, h('span', { class: 'truncate', text: row.label }), badges),
          h('span', { class: 'muted small', text: parts.join(' \u00b7 ') }))),
      h('div', { class: 'liq-sell' },
        h('label', { class: 'liq-toggle' }, inventory, h('span', null, h('span', { class: 'strong', text: 'Sell inventory' }), h('span', { class: 'muted small', text: ' \u00b7 ' + worth }))),
        liqInventory(row, choice.part && choice.inventory)),
      // while it runs every row has this place, so that the rows line up
      running ? h('div', { class: 'account-figure', title: choice.part ? 'Things still to be sold or claimed' : null },
        choice.part ? h('div', { class: 'strong tabular', text: row.left ? fmt.int(row.left) : '\u2713' }) : null,
        choice.part ? h('div', { class: 'muted small', text: row.left ? 'left to sell' : 'sold out' }) : null) : null);
  }

  async function liqSend(body, done) {
    const data = await run(api('/api/liquidation', body), done);
    if (data) { S.liq.data = data; S.liq.at = Date.now(); }
    renderLiquidation(document.getElementById('view'));
    return data;
  }

  async function liqStart(data, sums, target) {
    const accounts = {};
    const names = [];
    for (const row of data.accounts) {
      const choice = liqChoice(row);
      if (!choice.part) continue;
      accounts[row.id] = { inventory: choice.inventory };
      names.push(row.label + (choice.inventory ? '' : ' (without its inventory)'));
    }
    const body = h('div', { class: 'stack' },
      h('p', { text: names.join(', ') + (names.length === 1 ? ' stops' : ' stop') + ' buying at once. Sold auctions are collected, expired ones listed again, bids claimed when they end'
        + (Object.values(accounts).some((part) => part.inventory) ? ', and what lies in the inventory is listed at Coflnet\'s prices.' : '.') }),
      h('p', { text: target ? 'It ends when the purses hold ' + fmt.int(target) + ' coins, or when everything is sold.' : 'It ends when everything is sold: about ' + fmt.coins(sums.end) + ' coins in the purse.' }),
      h('p', { class: 'small', text: 'Hypixel takes its fee for every auction that is listed. Afterwards the accounts stay on hold until you press Flip again.' }));
    if (!await confirmDialog({ title: 'Sell out ' + fmt.plural(names.length, 'account') + '?', body: body, confirm: 'Start', destructive: true })) return;
    await liqSend({ action: 'start', accounts: accounts, target: target }, 'Selling out. The bots stop buying now.');
  }

  async function liqEnd(data) {
    const running = data.state === 'running';
    const sure = await confirmDialog({ title: 'Flip again?', confirm: 'Flip again',
      text: (running ? 'Selling out stops here. ' : '') + 'The accounts buy flips again with what is in their purses. What is listed stays listed.' });
    if (!sure) return;
    S.liq.choice = {};
    await liqSend({ action: 'end' }, 'The accounts buy again.');
  }

  function renderLiquidation(view) {
    if (!view || S.tab !== 'liquidate') return;
    const data = S.liq.data;
    if (!data) { fill(view, h('div', { class: 'empty', text: 'Loading\u2026' })); return; }
    const running = data.state !== 'idle';
    const sums = liqSums(data);
    const typed = S.liq.amount.trim();
    const target = running ? data.target : (typed ? parseCoins(typed) : null);
    const goal = target || sums.end;
    const tile = (label, value, sub, title) => h('div', { class: 'card stat' }, h('div', { class: 'stat-label', text: label }),
      h('div', { class: 'stat-value', text: value, title: title || null }), h('div', { class: 'stat-sub', text: sub }));
    const raised = running && data.purse_at_start !== null && sums.known ? sums.purse - data.purse_at_start : null;
    // on a phone these stand one under the other with the number at the right, as on the Overview
    const tiles = h('div', { class: 'grid cols-3 tight money' },
      tile(sums.accounts === 1 ? 'In the purse' : 'In the purses', sums.known ? fmt.coins(sums.purse) : '\u2013',
        raised !== null ? signedCoins(raised) + ' since the start' : 'coins that are there already', sums.known ? fmt.int(sums.purse) + ' coins' : null),
      tile('Still to come', fmt.coins(sums.coming), sums.what, fmt.int(sums.coming) + ' coins: auctions at what they ask, bids and inventory at Coflnet\'s prices'),
      tile(target ? 'Stops at' : 'End value', fmt.coins(goal), target ? (target > sums.end ? 'more than everything would raise' : 'of ' + fmt.coins(sums.end) + ' if all of it sold') : 'if everything sells as priced',
        fmt.int(goal) + ' coins'));
    const share = goal > 0 && sums.known ? Math.max(0, Math.min(100, Math.round(sums.purse / goal * 100))) : 0;
    const bar = h('i');
    bar.style.width = share + '%';
    const progress = running ? h('div', { class: 'liq-progress' }, h('div', { class: 'progress', role: 'progressbar', 'aria-valuenow': share, 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-label': 'Raised so far' }, bar),
      h('span', { class: 'muted small tabular', text: share + '% raised' })) : null;

    const accounts = card(data.accounts.length === 1 ? 'Account' : 'Accounts',
      running ? 'What is left for each. The inventory switch can still be changed.' : 'Who sells out, and whether what lies in the inventory goes as well.',
      h('div', { class: 'list' }, data.accounts.map((row) => liqAccountRow(row, data))));

    if (!running) {
      const amount = h('input', { class: 'input narrow', value: S.liq.amount, placeholder: 'everything', inputmode: 'decimal', spellcheck: false, 'aria-label': 'Stop when the purses hold this many coins' });
      const says = h('span', { class: 'muted small' });
      const start = button('Start selling out', { icon: 'coins', onclick: () => liqStart(data, liqSums(data), parseCoins(S.liq.amount.trim()) || null) });
      const check = () => {
        const text = S.liq.amount.trim();
        const value = text ? parseCoins(text) : null;
        const now = liqSums(data);
        says.textContent = !text ? 'Until everything is sold.' : (value === null ? 'Write it like 500m, 1.5b or 250000000.'
          : (now.known && value <= now.purse ? 'The purses hold that already.' : 'Stops when the purses hold ' + fmt.int(value) + ' coins.'));
        start.disabled = !now.accounts || (Boolean(text) && value === null) || (value !== null && now.known && value <= now.purse);
      };
      amount.addEventListener('input', () => { S.liq.amount = amount.value; check(); });
      // The tiles follow once the amount is typed. Only the tiles: "change" comes when the cursor
      // leaves the field, which is the moment a button is pressed, and a page drawn anew between
      // the press and the release never gets that click.
      amount.addEventListener('change', () => {
        const draft = h('div');
        renderLiquidation(draft);
        const fresh = draft.querySelector('.money'), old = view.querySelector('.money');
        if (fresh && old) old.replaceWith(fresh);
      });
      check();
      fill(view, tiles, accounts,
        card('Stop at', 'How many coins the purses should hold together, like 500m or 1.5b. Selling out stops there.',
          h('div', { class: 'row' }, amount, says)),
        h('div', { class: 'sticky-actions' }, start, h('span', { class: 'muted small', text: 'The bots stop buying, sell what they hold, and stay on hold until you press Flip again.' })));
      return;
    }
    const done = data.state === 'done';
    const head = done
      ? alertBox('ok', data.reason === 'target' ? 'The amount is reached' : 'Everything is sold', 'The accounts are on hold: they buy nothing until you press Flip again.',
        button('Flip again', { variant: 'sm', icon: 'play', onclick: () => liqEnd(data) }))
      : alertBox('info', 'Selling out', data.target ? 'Until the purses hold ' + fmt.int(data.target) + ' coins, or everything is sold.' : 'Until everything is sold.',
        button('Flip again', { variant: 'outline sm', icon: 'play', title: 'Stop selling out: the accounts buy again', onclick: () => liqEnd(data) }));
    const events = data.events.length ? card('What was done', null, h('div', { class: 'list' }, data.events.slice(0, 8).map((event) => h('div', { class: 'list-item' },
      h('span', { class: 'muted small tabular nowrap', text: fmt.time(event.t) }), h('span', { class: 'grow' }, event.account ? h('span', { class: 'strong', text: event.account + ' ' }) : null, event.text))))) : null;
    fill(view, head, tiles, progress, accounts, events);
  }

  // ------------------------------------------------------------- danger zone
  //
  // Forgetting what was collected. One kind of data takes a click and a "yes"; everything at
  // once takes the password again. The bot keeps running through all of it, and settings,
  // accounts and sign-ins are never touched from here.

  const RESETS = [
    ['stats', 'Statistics', 'Flips bought and sold, profit, the finders, the list of recent flips and the leaderboard. Counting starts again from now.'],
    ['worth', 'Worth and flipping time', 'The line of the worth, the flipping time and profit per hour. The next reading of purse and auction house is the new starting point.'],
    ['network', 'Network measurements', 'Ping, delay and load on the Network tab.'],
    ['screens', 'Screenshots', 'Every picture in the library.'],
  ];

  /* What the page has loaded of the data that is gone must not be shown again from memory.
     (The counts of the first page arrive with the live updates.) */
  function forgetLoaded() {
    S.board.data = null; S.board.at = 0;
    S.worth.data = null; S.worth.at = 0;
    S.flip.data = null; S.flip.at = 0;
    S.net.data = null; S.net.at = 0;
    S.screens = { data: null, at: 0, loading: false, shot: null, shown: 24 };
  }

  async function resetData(what, title, whose) {
    if (!await confirmDialog({ title: 'Reset ' + title.toLowerCase() + whose + '?', text: 'This cannot be undone.', confirm: 'Reset', destructive: true })) return;
    if (await run(api('/api/reset', forAccount({ what })), title + whose + ' reset.')) forgetLoaded();
  }

  async function resetEverything() {
    const password = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', placeholder: 'Dashboard password', 'aria-label': 'Dashboard password' });
    const sure = await confirmDialog({ title: 'Reset all data?', confirm: 'Reset everything', destructive: true,
      text: 'Statistics, worth, flipping time, network measurements and screenshots of ' + (several() ? 'every account' : 'the bot') + ' are deleted. This cannot be undone. Type the dashboard password to go on.',
      body: password });
    if (!sure) return;
    if (!password.value) { toast('Nothing was reset: the password is needed for this.', 'bad'); return; }
    if (await run(api('/api/reset', { what: 'all', password: password.value }), 'All data reset.')) forgetLoaded();
  }

  function mountDanger(view) {
    view.dataset.kind = 'danger';
    const entry = current();
    const whose = several() && entry ? ' of ' + entry.label : '';
    fill(view,
      card('Reset data' + whose, 'The bot keeps running. Settings, accounts and sign-ins stay as they are.',
        h('div', null, RESETS.map(([what, title, help]) => formRow(title, help,
          button('Reset', { variant: 'outline sm', label: 'Reset ' + title.toLowerCase(), onclick: () => resetData(what, title, whose) }))))),
      h('section', { class: 'card danger' },
        h('div', { class: 'card-header' }, h('div', { class: 'titles' }, h('h3', { class: 'card-title', text: 'Reset everything' }),
          h('p', { class: 'card-description', text: 'All of the above' + (several() ? ', for every account' : '') + '. Asks for the dashboard password.' })),
          button('Reset all data', { variant: 'destructive sm', icon: 'trash', onclick: resetEverything }))));
  }

  // -------------------------------------------------------------- screenshots
  //
  // TPM has no graphics, so these are not photographs: they are what the bot had on its
  // screen, as data (scoreboard, chat, the open menu, the hotbar), drawn here the way the
  // game lays it out. One is kept every quarter of an hour, and one whenever it is asked for.

  /* A line of the game's text with its colour codes (§a, §l, ...) as coloured pieces. */
  function mcText(legacy) {
    const line = h('span', { class: 'mc-line' });
    const parts = String(legacy === null || legacy === undefined ? '' : legacy).split('\u00a7');
    let colour = '', bold = false;
    const put = (piece) => {
      if (!piece) return;
      if (!colour && !bold) { line.append(piece); return; }
      line.append(h('span', { class: (colour ? 'mc-' + colour : '') + (bold ? ' mc-bold' : ''), text: piece }));
    };
    put(parts[0]);
    for (const part of parts.slice(1)) {
      const code = part.charAt(0).toLowerCase();
      if (/^[0-9a-f]$/.test(code)) { colour = code; bold = false; } else if (code === 'l') bold = true; else if (code === 'r') { colour = ''; bold = false; }
      put(part.slice(1));
    }
    return line;
  }

  function screenSlot(item, held) {
    const label = item ? item.name + (item.count > 1 ? ' \u00d7' + item.count : '') : null;
    return h('div', { class: 'mc-slot' + (held ? ' held' : '') + (item && item.color ? ' rarity-' + item.color : ''), title: label, 'aria-label': label },
      item ? itemIcon(item.icon || item.tag || String(item.kind || '').toUpperCase(), 'fill') : null,
      item && item.count > 1 ? h('span', { class: 'count', text: item.count }) : null);
  }

  /* The bot's screen: the scoreboard on the right, the chat at the lower left, the open
     menu in the middle, health, food and the hotbar at the bottom. */
  function screenView(shot) {
    const board = shot.scoreboard ? h('div', { class: 'mc-board' }, h('div', { class: 'mc-board-title' }, mcText(shot.scoreboard.title)),
      shot.scoreboard.lines.map((line) => h('div', null, line ? mcText(line) : '\u00a0'))) : null;
    let menu = null;
    if (shot.window) {
      const bySlot = {};
      for (const item of shot.window.items) bySlot[item.slot] = item;
      const cells = [];
      for (let slot = 0; slot < shot.window.size; slot++) cells.push(screenSlot(bySlot[slot], false));
      menu = h('div', { class: 'mc-window' }, h('div', { class: 'mc-window-title', text: shot.window.title || 'Menu' }), h('div', { class: 'mc-grid' }, cells));
    }
    const carried = {};
    for (const item of shot.inventory || []) carried[item.slot] = item;
    const hotbar = [];
    for (let index = 0; index < 9; index++) hotbar.push(screenSlot(carried[36 + index], shot.held === index));
    const vitals = [];
    if (shot.health !== null && shot.health !== undefined) vitals.push(h('span', { class: 'mc-c', text: '\u2764 ' + shot.health }));
    if (shot.food !== null && shot.food !== undefined) vitals.push(h('span', { class: 'mc-6', text: '\ud83c\udf56 ' + shot.food }));
    return h('div', { class: 'mc-screen', role: 'img', 'aria-label': 'What ' + (shot.name || 'the bot') + ' had on its screen at ' + fmt.time(shot.at) },
      h('div', { class: 'mc-main' }, menu || h('div', { class: 'mc-nothing', text: shot.state ? 'The bot is ' + shot.state : 'No menu open' })),
      board,
      h('div', { class: 'mc-chat' }, (shot.chat || []).map((line) => h('div', null, mcText(line)))),
      h('div', { class: 'mc-hud' }, shot.bar ? h('div', { class: 'mc-bar' }, mcText(shot.bar)) : null,
        h('div', { class: 'mc-vitals' }, vitals), h('div', { class: 'mc-hotbar' }, hotbar)));
  }

  async function loadScreens() {
    if (S.screens.loading) return;
    S.screens.loading = true;
    const epoch = S.epoch;
    let data = null;
    try {
      data = await api(scoped('/api/screens'));
    } catch (failure) {
      /* the page keeps what it had */
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its pictures
    S.screens.loading = false;
    S.screens.at = Date.now();
    if (data) {
      // The picture that is looked at stays, unless it was the newest one: then the new newest is shown.
      const followed = !S.screens.shot || !S.screens.data || !S.screens.data.shots.length || S.screens.shot.id === S.screens.data.shots[0].id;
      S.screens.data = data;
      if (followed || !data.shots.some((entry) => entry.id === S.screens.shot.id)) S.screens.shot = data.newest;
    }
    const view = document.getElementById('view');
    if (view && S.tab === 'screens') renderScreens(view);
  }

  function mountScreens(view) {
    view.dataset.kind = 'screens';
    S.menus = { data: null, loading: false };       // asked again whenever the page is opened: the bot may have recorded since
    fill(view, h('div', { class: 'empty', text: 'Loading\u2026' }));
    if (S.screens.data) renderScreens(view);
    loadScreens();
  }

  function redrawScreens() {
    const view = document.getElementById('view');
    if (view && S.tab === 'screens') renderScreens(view);
  }

  async function takeShot() {
    const epoch = S.epoch;
    const result = await run(api('/api/screens', forAccount({ action: 'take' })), 'Took a picture of the screen.');
    if (!result || epoch !== S.epoch) return;       // another account is shown by now: not its picture
    S.screens.data = result;
    S.screens.shot = result.shot || result.newest;
    S.screens.at = Date.now();
    redrawScreens();
  }

  async function showShot(id) {
    const epoch = S.epoch;
    S.screens.wanted = id;
    const shot = await run(api(scoped('/api/screen?id=' + encodeURIComponent(id))));
    // not the answer for another account, and not an earlier one that arrives after a later one
    if (!shot || epoch !== S.epoch || S.screens.wanted !== id) return;
    S.screens.shot = shot;
    redrawScreens();
  }

  async function deleteShot(shot) {
    if (!await confirmDialog({ title: 'Delete this picture?', text: 'The picture of ' + shotTime(shot.at) + ' is removed from the library.', confirm: 'Delete', destructive: true })) return;
    const epoch = S.epoch;
    const result = await run(api('/api/screens', forAccount({ action: 'delete', id: shot.id })));
    if (!result || epoch !== S.epoch) return;
    S.screens.data = result;
    S.screens.shot = result.newest;
    redrawScreens();
  }

  function shotTime(stamp) {
    return new Date(stamp * 1000).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' });
  }

  function renderScreens(view) {
    const data = S.screens.data;
    if (!data) { fill(view, h('div', { class: 'empty', text: 'Loading\u2026' })); return; }
    const shot = S.screens.shot;
    const take = button('Take screenshot', { icon: 'image', disabled: !data.online, title: data.online ? 'Keep a picture of what the bot sees right now' : 'The bot is not online right now', onclick: takeShot });
    const rhythm = data.every ? 'An automatic one every ' + fmt.dur(data.every) + ' while the bot is online.' : 'Automatic screenshots are off.';
    const head = h('div', { class: 'row' }, take, h('span', { class: 'muted small', text: rhythm }));
    if (!shot) {
      fill(view, head, card('Nothing here yet', null, h('div', { class: 'stack' },
        h('p', { class: 'muted', text: 'TPM has no graphics. What it has on its screen (scoreboard, chat, the open menu, the hotbar) is drawn here instead, as the game lays it out.' }),
        h('p', { class: 'muted', text: 'The first picture appears once the account is in SkyBlock. It needs the TPM that comes with this version: press Update on the Overview if nothing shows up.' }))),
        menusCard());
      return;
    }
    const index = data.shots.findIndex((entry) => entry.id === shot.id);
    const newer = index > 0 ? data.shots[index - 1] : null;
    const older = index !== -1 && index < data.shots.length - 1 ? data.shots[index + 1] : null;
    const towards = (turn, label, title, other) => {
      const made = button('', { variant: 'ghost icon-only sm', icon: 'chevron', label: label, title: title, disabled: !other, onclick: () => showShot(other.id) });
      made.classList.add(turn);
      return made;
    };
    const caption = h('div', { class: 'row' },
      h('span', { class: 'strong', text: shotTime(shot.at) }), badge(shot.auto ? 'Automatic' : 'Asked for', 'outline'),
      h('span', { class: 'spacer' }),
      h('span', { class: 'row tools' }, towards('turn-left', 'The newer picture', 'Newer', newer), towards('turn-right', 'The older picture', 'Older', older),
        button('', { variant: 'ghost icon-only sm', icon: 'trash', label: 'Delete this picture', title: 'Delete', onclick: () => deleteShot(shot) })));
    // the library: every picture by its time, newest first, day by day
    const shown = data.shots.slice(0, S.screens.shown);
    const days = [];
    for (const entry of shown) {
      const day = new Date(entry.at * 1000).toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' });
      if (!days.length || days[days.length - 1][0] !== day) days.push([day, []]);
      days[days.length - 1][1].push(entry);
    }
    const library = h('div', { class: 'stack' }, days.map(([day, entries]) => h('div', null, h('div', { class: 'changelog-title', text: day }),
      h('div', { class: 'shots' }, entries.map((entry) => h('button', { type: 'button', class: 'shot' + (entry.id === shot.id ? ' here' : ''), 'aria-pressed': String(entry.id === shot.id),
        title: entry.auto ? 'Automatic' : 'Asked for', onclick: () => showShot(entry.id) },
        new Date(entry.at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }), entry.auto ? null : h('span', { class: 'dot' })))))),
      data.shots.length > shown.length ? button('Show older', { variant: 'outline sm', onclick: () => { S.screens.shown += 48; redrawScreens(); } }) : null);
    fill(view, head,
      h('section', { class: 'card' }, h('div', { class: 'card-content stack' }, caption, screenView(shot))),
      card('Library', fmt.plural(data.shots.length, 'picture') + ', newest first. A dot marks one that was asked for.', library),
      menusCard());
  }

  // The game's menus, recorded for the checks. Everything the bot clicks through was written
  // from memory of what the menus look like; a recording is a menu as the game really sent it.
  // One switch has the bot write down every menu it opens (it stops by itself after half an
  // hour), and one button hands the recordings out, with other players' names taken out.

  async function loadMenus() {
    if (S.menus.loading) return;
    S.menus.loading = true;
    const epoch = S.epoch;
    let data = null;
    try {
      data = await api(scoped('/api/menus'));
    } catch (failure) {
      /* the card says that it could not be read */
    }
    if (epoch !== S.epoch) return;          // another account was chosen meanwhile: not its menus
    S.menus = { data: data || { failed: true }, loading: false };
    redrawMenus();
  }

  function redrawMenus() {
    const here = document.getElementById('menus');
    if (here) here.replaceWith(menusCard());
  }

  function menusCard() {
    const data = S.menus.data;
    const about = 'The bot clicks through the game\u2019s menus from memory of what they look like. A recording is a menu as the game really sent it: the checks before every release read them.';
    const made = (body, footer) => Object.assign(card('Menus, for the checks', about, body, footer ? { footer: footer } : {}), { id: 'menus' });
    if (!data) {
      loadMenus();
      return made(h('div', { class: 'empty', text: 'Loading\u2026' }));
    }
    if (data.failed) {
      return made(h('div', { class: 'empty' }, h('p', { text: 'The recordings could not be read.' }),
        button('Try again', { variant: 'outline sm', icon: 'refresh', onclick: () => { S.menus = { data: null, loading: false }; redrawMenus(); } })));
    }
    const record = switchControl(data.recording, async (next) => {
      const answer = await run(api('/api/menus', forAccount({ action: 'record', on: next })),
        next ? 'The bot writes down every menu it opens, for half an hour.' : 'The bot no longer writes menus down.');
      if (!answer) return false;
      S.menus = { data: answer, loading: false };
      redrawMenus();
      return true;
    });
    record.setAttribute('aria-label', 'Record the menus the bot opens');
    record.disabled = !data.online && !data.recording;
    const missing = data.wanted.filter((entry) => !entry.seen).map((entry) => entry.title);
    const status = !data.files ? 'Nothing recorded yet.'
      : fmt.plural(data.files, 'recording') + ' of ' + fmt.plural(data.menus.length, 'menu') + '. '
        + (missing.length ? 'Still missing: ' + missing.join(', ') + '.' : 'Every menu the bot clicks through is there.');
    const rows = h('div', null,
      formRow('Record the menus the bot opens', data.recording ? 'On for another ' + fmt.dur(data.seconds_left) + ', then it stops by itself. Let the bot list, sell, collect and relist once meanwhile.'
        : (data.online ? 'For half an hour: while it lists, sells, collects and relists, each menu it opens is written down.' : 'The bot is not online right now.'), record),
      h('p', { class: 'muted small', text: status }));
    const footer = [
      data.files ? h('a', { class: 'btn outline sm', href: scoped('/api/menus.zip'), download: 'tpm-menus.zip' }, icon('download'), 'Download')
        : button('Download', { variant: 'outline sm', icon: 'download', disabled: true }),
      button('Look again', { variant: 'ghost sm', icon: 'refresh', onclick: () => { S.menus = { data: null, loading: false }; redrawMenus(); } }),
      h('span', { class: 'muted small', text: 'Unpack it into tpm/test/menus/ of the repository.' })];
    return made(rows, footer);
  }

  // ----------------------------------------------------------- form controls

  function switchControl(value, onchange) {
    const el = h('button', { type: 'button', class: 'switch', role: 'switch', 'aria-checked': String(Boolean(value)) });
    el.addEventListener('click', async () => {
      const next = el.getAttribute('aria-checked') !== 'true';
      el.setAttribute('aria-checked', String(next));
      // a change the server refused (onchange then says false) is taken back
      if ((await onchange(next)) === false) el.setAttribute('aria-checked', String(!next));
    });
    return el;
  }

  function field(label, help, control) {
    return h('div', { class: 'field' }, h('label', { class: 'label', text: label }), control, help ? h('p', { class: 'help', text: help }) : null);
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

  /* The Minecraft account(s) a bot logs into. single: one per bot, so the field to add
     another is only there while there is none (a second account is added as a bot of its own). */
  function accountEditor(model, onchange, single) {
    const chips = h('div', { class: 'chips' });
    const error = h('p', { class: 'error-text' });
    const input = h('input', { class: 'input', placeholder: 'Minecraft name', autocomplete: 'off', spellcheck: false, maxLength: 16, 'aria-label': 'Minecraft name' });
    const draw = () => {
      fill(chips, ...model.igns.map((entry, index) => h('span', { class: 'chip' },
        entry.token ? 'Token login' : entry.name,
        h('button', { type: 'button', title: 'Remove', 'aria-label': 'Remove ' + (entry.name || 'token login'), onclick: () => { model.igns.splice(index, 1); draw(); onchange(); } }, icon('x')))));
      if (!model.igns.length) chips.append(h('span', { class: 'muted small', text: 'No account yet.' }));
      adder.hidden = Boolean(single) && model.igns.length > 0;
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
        fill(error, 'There is no Minecraft account called "' + name + '". ', h('button', { type: 'button', class: 'btn link', text: 'Add it anyway', onclick: () => add(true) }));
        return;
      }
      model.igns.push({ name: result.name || name, token: false });
      input.value = '';
      draw();
      onchange();
    };
    const addButton = button('Add', { variant: 'secondary', icon: 'plus', onclick: () => add(false) });
    const adder = h('div', { class: 'row' }, h('div', { class: 'grow' }, input), addButton);
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); add(false); } });
    draw();
    return h('div', { class: 'stack' }, chips, adder, error);
  }

  /* Every account, with a way to add one and to remove one. */
  function accountsManager() {
    const here = current();
    const error = h('p', { class: 'error-text', role: 'alert' });
    const name = h('input', { class: 'input', placeholder: 'Minecraft name', autocomplete: 'off', spellcheck: false, maxLength: 16, 'aria-label': 'Minecraft name of the new account' });
    // A new account starts with the TPM settings of an existing one (as itself, with its own Coflnet link), or with TPM's own.
    const like = h('select', { class: 'select narrow', 'aria-label': 'Which settings the new account starts with' },
      instances().map((entry) => h('option', { value: entry.id, text: 'Settings like ' + entry.label, selected: Boolean(here && entry.id === here.id) })),
      h('option', { value: '', text: 'TPM\'s own settings' }));
    const add = button('Add account', { variant: 'secondary', icon: 'plus', onclick: async () => {
      const wanted = name.value.trim();
      error.textContent = '';
      if (!IGN.test(wanted)) { error.textContent = 'A Minecraft name is 3 to 16 letters, digits or underscores.'; return; }
      add.disabled = true;
      const found = await checkName(wanted);
      if (found.found === false) { add.disabled = false; error.textContent = 'There is no Minecraft account called "' + wanted + '".'; return; }
      try {
        const result = await api('/api/accounts', { action: 'add', name: found.name || wanted, like: like.value || null });
        toast((found.name || wanted) + ' was added. Its Microsoft sign-in code appears on the Overview in a moment.');
        await chooseAccount(result.instance);
      } catch (failure) {
        error.textContent = failure.message;
        add.disabled = false;
      }
    } });
    name.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); add.click(); } });
    const rows = instances().map((entry) => {
      const [label, kind, dot] = STATE_BADGES[entry.state] || [entry.state, '', true];
      const shown = Boolean(here && here.id === entry.id);
      return h('div', { class: 'list-item wraps' }, face(entry, ''),
        h('div', { class: 'grow' }, h('div', { class: 'strong truncate', text: entry.label }),
          several() && shown ? h('div', { class: 'muted small', text: 'Its settings are below.' }) : null),
        badge(label, kind, dot),
        several() && !shown ? button('Settings', { variant: 'outline sm', onclick: () => chooseAccount(entry.id) }) : null,
        button('Remove', { variant: 'ghost sm', onclick: () => removeAccount(entry) }));
    });
    return card('Accounts', 'Every account is a bot of its own, with its own TPM, settings, Coflnet link and statistics. What happens to one does not touch the others.',
      h('div', { class: 'stack' }, h('div', { class: 'list' }, rows), h('div', { class: 'row' }, h('div', { class: 'grow' }, name), like, add), error));
  }

  async function removeAccount(entry) {
    const sure = await confirmDialog({ title: 'Remove ' + entry.label + '?', destructive: true, confirm: 'Remove',
      text: 'Its bot is stopped and everything that belongs to it is deleted from the server: its settings, its saved Microsoft login, '
        + 'its statistics and what its items cost. The other accounts are not touched. This cannot be undone.' });
    if (!sure) return;
    const result = await run(api('/api/accounts', { action: 'remove', instance: entry.id }), entry.label + ' was removed.');
    if (result) await chooseAccount(S.account === entry.id ? '' : S.account);
  }

  function secretField(state, label, placeholder) {
    // state.value: null = keep what is saved, '' = remove it, text = replace it.
    // Opening the editor changes nothing by itself; only typing or "Remove" does.
    const box = h('div', { class: 'row' });
    const draw = () => {
      if (state.value === '') {
        fill(box, badge('Will be removed when you save', 'warn'), button('Undo', { variant: 'ghost sm', onclick: () => { state.value = null; state.editing = false; draw(); } }));
      } else if (state.set && !state.editing) {
        fill(box, h('code', { class: 'truncate', text: state.shown || 'saved' }),
          button('Change', { variant: 'outline sm', onclick: () => { state.editing = true; draw(); } }),
          button('Remove', { variant: 'ghost sm', onclick: () => { state.value = ''; draw(); } }));
      } else {
        const input = h('input', { class: 'input', type: 'url', placeholder, value: state.value || '', spellcheck: false, 'aria-label': label });
        input.addEventListener('input', () => { state.value = input.value.trim() || null; });
        fill(box, h('div', { class: 'grow' }, input),
          state.set ? button('Cancel', { variant: 'ghost sm', onclick: () => { state.value = null; state.editing = false; draw(); } }) : null);
      }
    };
    draw();
    return box;
  }

  async function mountAccounts(view) {
    view.dataset.kind = 'accounts';
    fill(view, h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api(scoped('/api/account')));
    if (!data) { failedLoad(view, () => mountAccounts(view)); return; }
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
        fill(sessionInfo, h('div', { class: 'grow' }, input), button('Cancel', { variant: 'ghost sm', onclick: () => { model.session = null; model.sessionMode = 'keep'; drawSession(); } }));
      } else if (model.sessionMode === 'reset') {
        fill(sessionInfo, badge('Will be reset when you save', 'warn'), button('Undo', { variant: 'ghost sm', onclick: () => { model.session = null; model.sessionMode = 'keep'; drawSession(); } }));
      } else {
        fill(sessionInfo, badge(data.cofl.session_set ? 'A session is saved' : 'No session yet (TPM creates one)', data.cofl.session_set ? 'ok' : 'outline'),
          button('Use another session', { variant: 'outline sm', onclick: () => { model.sessionMode = 'edit'; drawSession(); } }),
          data.cofl.session_set ? button('Reset', { variant: 'ghost sm', onclick: async () => {
            if (await confirmDialog({ title: 'Reset the Coflnet session?', text: 'TPM creates a fresh session on its next start. The Coflnet account must then be linked again, and until it is, TPM uses the free flip finder.', confirm: 'Reset session', destructive: true })) { model.session = ''; model.sessionMode = 'reset'; drawSession(); }
          } }) : null);
      }
    };
    drawSession();

    const coflLinkBox = h('div', { dataset: { coflLink: '1' } });
    renderCoflLink(coflLinkBox);
    const coflCommand = h('input', { class: 'input mono', placeholder: 'e.g. help', spellcheck: false, 'aria-label': 'Coflnet command' });
    const coflForm = h('form', { class: 'row', onsubmit: async (event) => { event.preventDefault(); const text = coflCommand.value.trim().replace(/^\/?cofl\s+/i, ''); if (text && await sendLine('/cofl ' + text)) { coflCommand.value = ''; toast('Sent. The answer appears in the Console tab.'); } } },
      h('code', { text: '/cofl' }), h('div', { class: 'grow' }, coflCommand), button('Send', { type: 'submit', variant: 'secondary', icon: 'send' }));

    const save = async (restart) => {
      const body = {
        igns: model.igns.map((entry) => entry.token ? { keep: entry.index } : entry.name),
        discord_id: model.discord, webhook: model.webhook.value, flips_webhook: model.flips.value,
        cofl_session: model.session, restart,
      };
      const result = await run(api('/api/account', forAccount(body)), restart ? 'Saved. TPM is restarting.' : 'Saved. Restart TPM to apply it.');
      if (result) mountAccounts(view);
    };

    fill(view,
      accountsManager(),
      several() ? h('h2', { class: 'section-title', text: 'Settings of ' + current().label }) : null,
      data.problems.length ? h('div', { class: 'stack' }, data.problems.map((problem) => alertBox('warn', 'Check this', problem))) : null,
      card('Minecraft account', 'The account this bot logs into. Capital letters matter. To change it, remove the name and add the new one; it then asks for a Microsoft sign-in once.',
        accountEditor(model, () => {}, true)),
      card('Discord', 'Used by TPM for its own messages and to mention you.', h('div', null,
        formRow('Your Discord user ID', 'A 17 to 20 digit number. In TPM\'s Discord server: /get_discord_id', discord),
        formRow('TPM webhook', 'Where TPM posts purchases and sales. Shown only in part; it is never sent to this page in full.', secretField(model.webhook, 'TPM webhook', 'https://discord.com/api/webhooks/…')),
        formRow('All-flips webhook', 'Optional: TPM posts every flip it sees here. Handy for testing filters.', secretField(model.flips, 'All-flips webhook', 'https://discord.com/api/webhooks/…')))),
      card('Coflnet account', 'TPM talks to Coflnet with a session ID, which works like a password for your Coflnet account. It is never shown here.', h('div', null,
        formRow('Plan', cofl.until ? 'Valid until ' + cofl.until : 'Reported by Coflnet when TPM connects.', badge(cofl.tier || 'Unknown yet', /premium/i.test(cofl.tier) ? 'ok' : 'outline')),
        formRow('Link the bot to your Coflnet account', 'Opens Coflnet\'s own sign-in page. Sign in there with the account that has your plan; nothing is typed in here.', coflLinkBox),
        formRow('Session', 'Reuse the session of another TPM install to keep the same Coflnet account, or reset it to link again.', sessionInfo),
        formRow('Run a Coflnet command', 'Sent through TPM, like typing /cofl … in game. Filters and flip settings are easiest to change on Coflnet\'s website.', coflForm)), {
        footer: [h('a', { class: 'btn outline sm', href: 'https://sky.coflnet.com/flipper', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Flip settings on Coflnet'),
          h('a', { class: 'btn ghost sm', href: 'https://sky.coflnet.com/premium', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Premium')] }),
      h('div', { class: 'sticky-actions' }, button('Save and restart TPM', { icon: 'check', onclick: () => save(true) }), button('Save only', { variant: 'outline', onclick: () => save(false) })));
  }

  // -------------------------------------------------------------------- nodes
  //
  // Other servers that report to this one (nodes.py on the server). Each runs its own bots;
  // this page shows them and passes on what is pressed. A press reaches a node within a
  // moment; whether it worked comes back with the node's next report.

  async function loadNodes() {
    if (S.nodes.loading) return;
    S.nodes.loading = true;
    try {
      S.nodes.data = await api('/api/nodes');
      S.nodes.error = '';
    } catch (error) {
      S.nodes.error = error.message;
    } finally {
      S.nodes.loading = false;
      S.nodes.at = Date.now();
    }
    const view = document.getElementById('view');
    if (view && S.tab === 'nodes') mountNodes(view);
    if (S.nodes.console) loadNodeConsole();
  }

  async function loadNodeConsole() {
    const open = S.nodes.console;
    if (!open) return;
    let data = null;
    try { data = await api('/api/nodes/console?node=' + encodeURIComponent(open.node) + '&instance=' + encodeURIComponent(open.instance)); } catch (_) { /* shown as it was */ }
    if (!data || S.nodes.console !== open) return;
    const box = document.getElementById('node-console');
    if (!box) return;
    const stuck = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    fill(box, data.lines.length ? data.lines.map((line) => h('div', { text: line })) : h('div', { class: 'sys', text: 'Nothing printed yet.' }));
    if (stuck) box.scrollTop = box.scrollHeight;
  }

  /* Ask a node to do something (see COMMANDS in nodes.py). */
  function nodeCommand(node, command, message) {
    return run(api('/api/nodes', { action: 'command', node: node.id, command }), message || 'Sent to ' + node.name + '.').then((done) => {
      if (done) setTimeout(loadNodes, 1500);
      return done;
    });
  }

  async function inviteNode() {
    const name = h('input', { class: 'input', placeholder: 'e.g. chicago-1 (optional)', maxLength: 32, spellcheck: false, 'aria-label': 'Name of the new node' });
    if (!(await confirmDialog({ title: 'Add a node', confirm: 'Make a join code',
      text: 'Another server becomes a node of this one: it runs bots of its own, and you see and steer them here. A fresh Linux VPS is all it needs.',
      body: formRow('Name', 'How it is called here. Empty: its host name.', name) }))) return;
    const made = await run(api('/api/nodes', { action: 'invite', name: name.value.trim() }));
    if (!made) return;
    loadNodes();
    await confirmDialog({ title: 'Run this on the new server', confirm: 'Done', single: true,
      body: h('div', { class: 'stack' },
        h('p', { text: 'As root, or with sudo. It installs nijasc-tpm, joins this server and starts. Nothing else is asked.' }),
        commandBox(made.command),
        h('p', { class: 'muted small' }, 'The code works once, until ', h('span', { text: new Date(made.expires * 1000).toLocaleTimeString() }),
          '. The node reports to ', h('span', { class: 'mono', text: made.url }), '. Add its Minecraft account on this page once it shows up.'),
        h('p', { class: 'muted small' }, 'Already has nijasc-tpm? Run there: ', h('code', { class: 'mono', text: 'sudo nijasc-tpm node join ' + made.code }))) });
  }

  async function addNodeAccount(node) {
    const name = h('input', { class: 'input', placeholder: 'Minecraft name', maxLength: 16, spellcheck: false, 'aria-label': 'Minecraft name' });
    if (!(await confirmDialog({ title: 'Add an account on ' + node.name, confirm: 'Add',
      text: 'Its TPM starts on that server and asks for a Microsoft sign-in once: the code appears here.',
      body: formRow('Minecraft name', 'Capital letters matter.', name) }))) return;
    const wanted = name.value.trim();
    if (!IGN.test(wanted)) { toast('That is not a Minecraft name.', 'bad'); return; }
    nodeCommand(node, { action: 'account-add', name: wanted }, 'Adding ' + wanted + ' on ' + node.name + '.');
  }

  function nodeRow(node, entry, live) {
    const [label, kind, dot] = live ? (STATE_BADGES[entry.state] || [entry.state, '', true]) : ['Not reporting', 'outline', false];
    const mine = { instance: entry.id };
    const figure = (value, text, title) => h('div', { class: 'account-figure', title: title },
      h('div', { class: 'strong tabular', text: value }), h('div', { class: 'muted small', text: text }));
    const meta = h('span', { class: 'account-meta muted small' });
    const parts = [];
    const where = live ? whereabouts(entry) : null;
    if (where) parts.push(where);
    if (entry.state !== 'online' && entry.detail && !entry.login) parts.push(entry.detail);
    if (entry.tpm_version) parts.push('TPM ' + entry.tpm_version);
    if (live && entry.state === 'online' && entry.online_since) parts.push(h('span', null, 'online for ', h('span', { dataset: { since: entry.online_since }, text: fmt.dur(now() - entry.online_since) })));
    parts.forEach((part, index) => { if (index) meta.append(' · '); meta.append(part); });
    const notes = [];
    if (live && entry.login && entry.login.code) {
      notes.push(alertBox('warn', 'Microsoft sign-in needed for ' + entry.label,
        h('div', null, h('div', null, 'Open ', h('a', { href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer', text: 'microsoft.com/link' }), ' and enter:'),
          h('div', { class: 'signin-code mono', text: entry.login.code }))));
    }
    if (live && entry.cofl && entry.cofl.linked === false) {
      const link = typeof entry.cofl.link === 'string' && entry.cofl.link.indexOf('https://sky.coflnet.com/') === 0 ? entry.cofl.link : '';
      notes.push(alertBox('warn', 'Coflnet is not linked for ' + entry.label, 'It uses Coflnet\'s free flip finder until you sign in on Coflnet\'s page.',
        link ? h('a', { class: 'btn sm', href: link, target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Sign in to Coflnet') : null));
    }
    if (live && entry.halted_reason) notes.push(alertBox('bad', entry.label + ' is stopped and needs you', entry.halted_reason));
    const open = S.nodes.console && S.nodes.console.node === node.id && S.nodes.console.instance === entry.id;
    const actions = live ? h('div', { class: 'account-actions' },
      entry.paused
        ? button('', { variant: 'ghost icon-only sm', icon: 'play', label: 'Resume ' + entry.label, title: 'Resume', onclick: () => nodeCommand(node, Object.assign({ action: 'resume' }, mine), 'Resuming ' + entry.label) })
        : button('', { variant: 'ghost icon-only sm', icon: 'pause', label: 'Pause ' + entry.label, title: 'Take it offline until you resume it', onclick: () => nodeCommand(node, Object.assign({ action: 'pause' }, mine), entry.label + ' is pausing') }),
      button('', { variant: 'ghost icon-only sm', icon: 'refresh', label: 'Restart ' + entry.label, title: 'Restart its TPM', onclick: async () => {
        if (await confirmDialog({ title: 'Restart ' + entry.label + ' now?', text: 'This account logs off and back on.', confirm: 'Restart' })) nodeCommand(node, Object.assign({ action: 'restart' }, mine), 'Restarting ' + entry.label);
      } }),
      button('', { variant: (open ? 'secondary' : 'ghost') + ' icon-only sm', icon: 'terminal', label: 'Console of ' + entry.label, title: 'Its console', onclick: () => {
        S.nodes.console = open ? null : { node: node.id, instance: entry.id };
        const view = document.getElementById('view');
        if (view) mountNodes(view);
        if (S.nodes.console) loadNodeConsole();
      } }),
      button('', { variant: 'ghost icon-only sm', icon: 'trash', label: 'Remove ' + entry.label, title: 'Remove this account from the node', onclick: async () => {
        if (await confirmDialog({ title: 'Remove ' + entry.label + ' from ' + node.name + '?', destructive: true, confirm: 'Remove',
          text: 'Its TPM is stopped and everything of it on that server is deleted: settings, saved login, statistics.' })) {
          nodeCommand(node, Object.assign({ action: 'account-remove' }, mine), 'Removing ' + entry.label);
        }
      } })) : null;
    const row = h('div', { class: 'list-item account-row' },
      h('div', { class: 'account-open' }, face(entry, 'lg'),
        h('span', { class: 'account-who' }, h('span', { class: 'account-name' }, h('span', { class: 'truncate', text: entry.label }), badge(label, kind, dot)), meta)),
      figure(entry.money && entry.money.total !== null ? fmt.coins(entry.money.total) : '–', 'worth',
        entry.money && entry.money.total !== null ? fmt.int(entry.money.total) + ' coins: the purse plus everything on the auction house' : 'Shown once the account has joined SkyBlock'),
      figure(signedCoins(entry.profit.today), 'sales today', fmt.int(entry.profit.today) + ' coins earned by sales today'),
      figure(signedCoins(entry.profit.week), '7 days', fmt.int(entry.profit.week) + ' coins earned by sales in the last 7 days'),
      actions);
    return notes.length ? h('div', { class: 'stack' }, [row].concat(notes)) : row;
  }

  /* The console of one account of a node: what it printed lately, and a line to type into it. */
  function nodeConsoleCard(data) {
    const open = S.nodes.console;
    const node = open && (data.nodes || []).find((entry) => entry.id === open.node);
    const entry = node && node.instances.find((row) => row.id === open.instance);
    if (!node || !entry) return h('div', { hidden: true });
    const input = h('input', { class: 'input', placeholder: 'Type a command for ' + entry.label, autocomplete: 'off', spellcheck: false, maxLength: 256, 'aria-label': 'Command' });
    const form = h('form', { class: 'console-input', onsubmit: async (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      input.value = '';
      if (!(await nodeCommand(node, { action: 'send', instance: entry.id, text }, 'Sent.')) && !input.value) input.value = text;
    } }, input, button('Send', { type: 'submit', icon: 'send' }));
    return card('Console of ' + entry.label + ' on ' + node.name, 'What its TPM printed lately; it follows every few seconds. What you type goes to that TPM.',
      h('div', null, h('div', { class: 'console mini', id: 'node-console', tabindex: '0', 'aria-label': 'Console of ' + entry.label }, h('div', { class: 'sys', text: 'Loading…' })), form),
      { action: button('', { variant: 'ghost icon-only sm', icon: 'x', label: 'Close the console', title: 'Close', onclick: () => {
        S.nodes.console = null;
        const view = document.getElementById('view');
        if (view) mountNodes(view);
      } }) });
  }

  function nodeCard(node, ours) {
    const live = node.online;
    const entries = live ? node.instances : node.stale;
    const head = [badge(live ? 'Online' : 'Not reporting', live ? 'ok' : 'warn', live ? 'pulse' : true)];
    if (node.version && node.version !== ours) head.push(badge('nijasc-tpm ' + node.version, 'outline'));
    const meta = [node.host || '?'];
    if (!live && node.seen) meta.push(h('span', null, 'last report ', h('span', { dataset: { since: node.seen }, text: fmt.dur(now() - node.seen) }), ' ago'));
    const line = h('p', { class: 'muted small' });
    meta.forEach((part, index) => { if (index) line.append(' · '); line.append(part); });
    const results = (node.results || []).slice(0, 4).map((result) => h('div', { class: 'muted small' },
      badge(result.ok ? 'done' : 'failed', result.ok ? 'ok' : 'bad'), ' ', result.action + (result.name ? ' ' + result.name : ''),
      result.error ? ': ' + result.error : ''));
    const waiting = (node.pending || []).length ? h('p', { class: 'muted small', text: fmt.plural(node.pending.length, 'command') + ' on the way' }) : null;
    const body = h('div', { class: 'stack' }, line,
      entries.length ? h('div', { class: 'list' }, entries.map((entry) => nodeRow(node, entry, live)))
        : h('div', { class: 'empty', text: live ? 'No account on this node yet. Add one: it starts there right away.' : 'Nothing is known of its accounts since this server started.' }),
      waiting, results.length ? h('div', { class: 'stack' }, results) : null);
    const remove = button('', { variant: 'ghost icon-only sm', icon: 'trash', label: 'Remove the node ' + node.name, title: 'Remove this node', onclick: async () => {
      if (await confirmDialog({ title: 'Remove the node ' + node.name + '?', destructive: true, confirm: 'Remove node',
        text: 'It can no longer report here, and nothing pressed here reaches it. Its bots keep running on that server. To add it again, make a new join code.' })) {
        if (await run(api('/api/nodes', { action: 'remove', node: node.id }), 'Removed ' + node.name + '.')) loadNodes();
      }
    } });
    const actions = h('div', { class: 'row' },
      live ? button('Add account', { variant: 'outline sm', icon: 'plus', onclick: () => addNodeAccount(node) }) : null,
      live && node.version && node.version !== ours ? button('Update', { variant: 'ghost sm', icon: 'download', title: 'Install the newest nijasc-tpm on that server', onclick: async () => {
        if (await confirmDialog({ title: 'Update nijasc-tpm on ' + node.name + '?', text: 'Its scheduler and bots restart; they are offline for about a minute.', confirm: 'Update' })) {
          nodeCommand(node, { action: 'self-update' }, 'Updating ' + node.name + '.');
        }
      } }) : null,
      remove);
    return h('section', { class: 'card' },
      h('div', { class: 'card-header' }, h('div', { class: 'titles' }, h('h3', { class: 'card-title' }, node.name, ' ', head)), actions),
      h('div', { class: 'card-content' }, body));
  }

  function mountNodes(view) {
    if (view.dataset.kind !== 'nodes') { fill(view); view.dataset.kind = 'nodes'; }
    const own = (S.data.status && S.data.status.node) || { role: 'standalone' };
    if (own.role === 'node') {
      keyed(view, 'self', [own], () => card('This server is a node', 'It reports to another server, its main, which shows its accounts and can steer them.',
        h('div', { class: 'stack' },
          formRow('Main', 'Where its accounts are shown.', h('span', { class: 'mono', text: own.main })),
          formRow('Name there', null, h('span', { text: own.name || '?' })),
          formRow('State', own.error || null, badge({ connected: 'Reporting', connecting: 'Connecting', error: 'Cannot reach the main', refused: 'The main no longer knows it' }[own.state] || own.state,
            own.state === 'connected' ? 'ok' : own.state === 'refused' ? 'bad' : 'warn', own.state === 'connected' ? 'pulse' : true)))));
      return;
    }
    const data = S.nodes.data;
    if (!data) {
      if (!S.nodes.loading) loadNodes();
      keyed(view, 'loading', [S.nodes.error], () => (S.nodes.error ? h('div', { class: 'empty' }, h('p', { text: S.nodes.error }), button('Try again', { variant: 'outline sm', icon: 'refresh', onclick: loadNodes }))
        : h('div', { class: 'empty', text: 'Loading…' })));
      return;
    }
    const nodes = data.nodes || [];
    const online = nodes.filter((node) => node.online);
    const rows = online.flatMap((node) => node.instances);
    keyed(view, 'head', [data.url, data.url_problem, data.invites, nodes.length, online.length, rows.map((row) => [row.state, row.money && row.money.total, row.profit.today])], () => {
      const add = button('Add a node', { icon: 'plus', disabled: !data.url, title: data.url ? 'Make a join code for another server' : data.url_problem, onclick: inviteNode });
      const intro = card('Nodes', 'Other servers that report to this one, for example one VPS per account. Each runs its own bots; here you see them and steer them. A node needs no domain and no open port: it calls this server.',
        h('div', { class: 'stack' },
          data.url ? formRow('Nodes reach this server at', null, h('span', { class: 'mono', text: data.url })) : alertBox('warn', 'Nodes cannot reach this server yet', data.url_problem),
          data.invites.length ? h('div', { class: 'row' }, h('span', { class: 'muted small', text: fmt.plural(data.invites.length, 'join code') + ' waiting to be used' }),
            button('Throw away', { variant: 'ghost sm', onclick: async () => { if (await run(api('/api/nodes', { action: 'cancel-invites' }), 'The join codes no longer work.')) loadNodes(); } })) : null),
        { action: add });
      if (!nodes.length) return intro;
      const worth = rows.reduce((sum, row) => sum + (row.money && row.money.total ? row.money.total : 0), 0);
      const today = rows.reduce((sum, row) => sum + (row.profit.today || 0), 0);
      return h('div', { class: 'stack' }, intro, h('div', { class: 'grid cols-3' },
        statTile('Nodes online', 'globe', online.length + ' of ' + nodes.length, fmt.plural(rows.length, 'account') + ' on them'),
        statTile('Worth on nodes', 'wallet', fmt.coins(worth), 'Purses plus auctions of their accounts', fmt.int(worth) + ' coins'),
        statTile('Sales today on nodes', 'coins', signedCoins(today), 'What sales of their accounts earned today', fmt.int(today) + ' coins')));
    });
    const openConsole = S.nodes.console && online.some((node) => node.id === S.nodes.console.node && node.instances.some((row) => row.id === S.nodes.console.instance));
    keyed(view, 'console', openConsole ? [S.nodes.console] : null, () => nodeConsoleCard(data));
    // what changes all the time (when a node last called) is not part of what redraws the list
    keyed(view, 'nodes', [nodes.map((node) => [node.id, node.name, node.host, node.version, node.online, node.online ? node.instances : node.stale, node.online ? 0 : Math.floor((node.seen || 0) / 60),
      (node.pending || []).length, node.results]), S.nodes.console, data.version], () => h('div', { class: 'stack' }, nodes.map((node) => nodeCard(node, data.version))));
    if (openConsole && !document.querySelector('#node-console div:not(.sys)')) loadNodeConsole();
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
    backend: ['Remote backend', 'Leave empty. A TPM backend (ws:// or wss:// address) is sent your webhook and can control the bot.'],
    autoVerify: ['Verify with Coflnet by itself', 'Place the one small bid Coflnet asks for to verify a new account.'],
    priceCuts: ['Price cuts', 'Auctions that do not sell are taken back and listed cheaper. afterHours 0 = only when you press Cut on the Items tab.'],
    sellInventoryKeep: ['Never sell these tags', 'Item tags that "Sell" on the dashboard leaves alone, e.g. HYPERION.'],
    panelRefreshMinutes: ['Look at own auctions every (minutes)', 'Keeps the Items tab up to date. Takes two seconds each time. 0 = only on Refresh.'],
    recordMenus: ['Record menus', 'Write down every menu the bot opens, for TPM\'s own tests. Leave off.'],
    afterHours: ['Cut after (hours)', 'How long an auction waits for a buyer before its price is cut. 0 = never by itself.'],
    percent: ['Cut by (%)', 'How much cheaper each cut makes it.'],
    maxCuts: ['Cuts per item at most', 'After this many cuts the price stays.'],
    allowLoss: ['Allow a loss', 'Off: never cut to a price that loses coins after Hypixel\'s fees, and leave items of unknown cost alone.'],
  };
  const GROUPS = [
    ['Flipping', ['useCookie', 'autoCookie', 'visitFriend', 'delay', 'waittime', 'clickDelay', 'bedSpam', 'angryCoopPrevention', 'blockUselessMessages', 'pingOnUpdate', 'autoVerify']],
    ['Relisting', ['relist', 'percentOfTarget', 'listHours', 'roundTo', 'sellInventoryKeep', 'webhookFormat']],
    ['Dashboard', ['panelRefreshMinutes', 'recordMenus']],
  ];

  async function mountConfig(view) {
    view.dataset.kind = 'config';
    fill(view, h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api(scoped('/api/tpm-config')));
    if (!data) { failedLoad(view, () => mountConfig(view)); return; }
    const values = JSON.parse(JSON.stringify(data.values || {}));
    let raw = false;
    const textarea = h('textarea', { class: 'textarea code', spellcheck: false, 'aria-label': 'TPM config as text' });

    const save = async (restart) => {
      const text = raw ? textarea.value : JSON.stringify(values, null, 4);
      const result = await run(api('/api/tpm-config', forAccount({ text, restart })), restart ? 'Saved. TPM is restarting.' : 'Saved. Restart TPM to apply it.');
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
        // "backend" is not offered: the server refuses to change it (it hands the bot to another server)
        const used = new Set(ACCOUNT_KEYS.concat(['backend']));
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
      fill(view, ...cards, h('div', { class: 'sticky-actions' },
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
    startup_timeout: 'Give up on a login after', stall_timeout: 'Restart when silent for', idle_timeout: 'Restart when not flipping for',
    memory_limit: 'Restart when TPM holds more than (MB)',
    kick_restart_delay: 'Reconnect after a kick in', other_location_delay: 'Stay offline when I log in elsewhere',
    max_backoff: 'Longest wait between retries', stop_timeout: 'Time TPM gets to stop', tpm_log_retention_days: 'Keep TPM\'s dated logs (days)',
    check_for_updates: 'Look for nijasc-tpm updates', network_checks: 'Measure the connection',
    upkeep: 'Collect, claim and relist by itself',
    screenshot_every: 'Take a screenshot every',
  };

  // ------------------------------------------------------------------- tunnel

  const TUNNEL_MODES = [
    ['quick', 'Quick link', 'A random https://….trycloudflare.com address. Works right away, but changes whenever the tunnel restarts.'],
    ['domain', 'My own domain', 'A fixed address such as tpm.example.com, on a domain that is in your Cloudflare account.'],
    ['token', 'Cloudflare tunnel token', 'For a tunnel you created yourself in the Cloudflare dashboard.'],
    ['off', 'No tunnel', 'Only reachable on the server itself, or through an SSH tunnel.'],
  ];
  const CLOUDFLARE_LOGIN = 'https://dash.cloudflare.com/argotunnel?';

  function tunnelCancel(view) {
    return async () => { if (await run(api('/api/tunnel', { cancel: true }))) mountSettings(view); };
  }

  /* The live part of the tunnel card: its state, and the progress of setting up a domain. */
  function renderTunnelLive(box) {
    const tunnel = S.data.tunnel;
    const view = document.getElementById('view');
    keyed(box, 'tunnel-live', tunnel, () => {
      const wrap = h('div', { class: 'stack' }, h('dl', { class: 'kv' }, tunnelRows(tunnel)),
        tunnel.error ? h('p', { class: 'error-text', text: tunnel.error }) : null);
      const setup = tunnel.setup;
      if (!setup) return wrap;
      if (!setup.finished) {
        const steps = { download: 'Getting cloudflared…', login: 'Waiting for you to authorise the domain…', create: 'Creating the tunnel…', dns: 'Creating the DNS record for ' + setup.hostname + '…' };
        const link = typeof setup.login_url === 'string' && setup.login_url.indexOf(CLOUDFLARE_LOGIN) === 0 ? setup.login_url : '';
        const body = h('div', { class: 'stack' }, h('div', { text: steps[setup.step] || 'Working…' }),
          setup.step === 'login' ? h('div', { text: link
            ? 'Open the link, log in to Cloudflare and choose the domain that ' + setup.hostname + ' belongs to. Everything else happens by itself.'
            : 'Asking Cloudflare for the link…' }) : null);
        wrap.append(alertBox('info', 'Setting up ' + setup.hostname, body, [
          link ? h('a', { class: 'btn sm', href: link, target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Open Cloudflare') : null,
          button('Cancel', { variant: 'ghost sm', onclick: tunnelCancel(view) })]));
      } else if (setup.ok) {
        wrap.append(alertBox('ok', 'The dashboard is now reachable at ' + setup.hostname, 'It can take a minute until the new address answers.',
          button('OK', { variant: 'outline sm', onclick: tunnelCancel(view) })));
      } else {
        wrap.append(alertBox('bad', 'Setting up ' + setup.hostname + ' did not work', setup.error || 'Unknown problem.',
          button('Dismiss', { variant: 'outline sm', onclick: tunnelCancel(view) })));
      }
      return wrap;
    });
  }

  function tunnelCard(info, view) {
    const model = { mode: info.mode, hostname: info.hostname || '', token: '', overwrite: false };
    const error = h('p', { class: 'error-text', role: 'alert' });
    const host = h('input', { class: 'input', placeholder: 'tpm.example.com', value: model.hostname, spellcheck: false, autocomplete: 'off', 'aria-label': 'Address of the dashboard' });
    host.addEventListener('input', () => { model.hostname = host.value.trim(); });
    const token = h('input', { class: 'input mono', type: 'password', autocomplete: 'off', spellcheck: false, 'aria-label': 'Tunnel token',
      placeholder: info.token_set ? 'A token is saved. Leave this empty to keep it.' : 'Paste the tunnel token' });
    token.addEventListener('input', () => { model.token = token.value.trim(); });
    const overwrite = h('input', { type: 'checkbox' });
    overwrite.addEventListener('change', () => { model.overwrite = overwrite.checked; });
    const extra = h('div', { class: 'stack' });
    const drawExtra = () => {
      if (model.mode === 'domain') {
        fill(extra,
          field('Address for the dashboard', 'A name under a domain that is on your Cloudflare account. The DNS record is created for you.', host),
          h('label', { class: 'check' }, overwrite, h('span', { text: 'Replace the DNS record if this name already has one' })),
          h('p', { class: 'help', text: 'After you press Apply, a Cloudflare link appears above. Open it, log in and pick the domain; the tunnel is then created for you.' }));
      } else if (model.mode === 'token') {
        fill(extra,
          h('p', { class: 'help', text: 'In the Cloudflare dashboard (Zero Trust > Networks > Tunnels) create a tunnel and give it a public hostname that points to the service http://127.0.0.1:' + info.port + '. Then paste its token, or the whole install command, here.' }),
          field('Tunnel token', 'Kept on the server and never shown again.', token),
          field('Public hostname you gave it', 'Optional. Only used to show you the right link.', host));
      } else {
        fill(extra);
      }
    };
    const choices = h('div', { class: 'choice' }, TUNNEL_MODES.map(([value, title, text]) => h('label', null,
      h('input', { type: 'radio', name: 'tunnel-mode', value, checked: value === model.mode, onchange: () => { model.mode = value; drawExtra(); } }),
      h('div', null, h('div', { class: 'strong', text: title }), h('div', { class: 'help', text })))));
    drawExtra();
    const apply = button('Apply', { icon: 'check', onclick: async () => {
      error.textContent = '';
      const changed = model.mode !== info.mode || model.hostname !== (info.hostname || '') || Boolean(model.token);
      const throughTunnel = location.protocol === 'https:' || (S.data.tunnel.url || '').indexOf(location.origin) === 0;
      if (changed && throughTunnel) {
        const ok = await confirmDialog({ title: 'Change how this page is reached?', destructive: model.mode === 'off', confirm: 'Change it',
          text: 'You are looking at the dashboard through its current public address. ' + (model.mode === 'off'
            ? 'Without a tunnel it can only be opened on the server itself, so this page stops working.'
            : 'That address stops working when the tunnel changes. The new one is posted to your Discord alerts and shown by "nijasc-tpm web" on the server.') });
        if (!ok) return;
      }
      const body = { mode: model.mode };
      if (model.mode === 'domain' || model.mode === 'token') body.hostname = model.hostname;
      if (model.mode === 'domain') body.overwrite_dns = model.overwrite;
      if (model.mode === 'token' && model.token) body.token = model.token;
      apply.disabled = true;
      try {
        await api('/api/tunnel', body);
        toast(model.mode === 'domain' && !info.domain_ready ? 'Started. Follow the Cloudflare link above.' : 'Saved. The tunnel is changing now.');
        mountSettings(view);
      } catch (failure) {
        error.textContent = failure.message;
        apply.disabled = false;
      }
    } });
    const live = h('div', { id: 'tunnel-live' });
    renderTunnelLive(live);
    return card('Reaching the dashboard', 'The dashboard only listens on the server itself. A Cloudflare Tunnel makes it reachable from outside over HTTPS without opening a port.',
      h('div', { class: 'stack' }, live, choices, extra, error), { footer: apply });
  }

  /* The report anybody may open (/public): on or off, and its address. */
  function publicReportCard(field, view) {
    const link = location.origin + '/public';
    const on = field.value === true;
    const toggle = switchControl(on, async (next) => {
      await run(api('/api/settings', { changes: { public_report: next } }), next ? 'The public report is on.' : 'The public report is off.');
      mountSettings(view);
    });
    toggle.setAttribute('aria-label', 'Share a public report');
    return card('Public report', 'A page that needs no login: what the bots earned, as numbers and charts. Account names, skins, items and single flips are not on it, and coins are rounded.',
      h('div', { class: 'stack' },
        formRow('Share the report', 'Anybody who can reach this dashboard\'s address can open it. It has a button that makes a PDF of it.', toggle),
        on ? h('div', { class: 'row' }, h('code', { class: 'grow truncate whole-sm', text: link }),
          button('Copy link', { variant: 'outline sm', onclick: async () => {
            try { await navigator.clipboard.writeText(link); toast('Copied.'); } catch (_) { toast('Could not copy. Select the address and copy it by hand.', 'bad'); }
          } }),
          h('a', { class: 'btn sm', href: '/public', target: '_blank', rel: 'noopener' }, icon('external'), 'Open')) : null));
  }

  /* The passkeys that may sign in: each with where it works and when it was last used, a
     button to remove it, and one to add the device in front of the page. */
  function passkeysCard(data) {
    const possible = passkeysPossible();
    // the card alone is drawn anew with what the server then has: the settings next to it may be half filled in
    const again = (fresh) => {
      S.passkey = fresh.passkeys.length > 0;
      const here = document.getElementById('passkeys');
      if (here) here.replaceWith(passkeysCard(fresh));
    };
    const when = (stamp) => (stamp ? new Date(stamp * 1000).toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' }) : '');
    const rows = data.passkeys.map((entry) => h('div', { class: 'list-item' },
      icon('key'),
      h('div', { class: 'grow' }, h('div', { class: 'strong truncate', text: entry.name }),
        h('div', { class: 'muted small' }, (entry.added ? 'added ' + when(entry.added) : 'added') + (entry.used ? ' \u00b7 last used ' + when(entry.used) : ' \u00b7 not used yet')
          + (entry.origin !== location.origin ? ' \u00b7 works at ' + entry.origin.replace(/^https?:\/\//, '') : ''))),
      button('Remove', { variant: 'ghost sm', label: 'Remove the passkey ' + entry.name, onclick: async () => {
        if (!await confirmDialog({ title: 'Remove the passkey \u201c' + entry.name + '\u201d?', text: 'It can no longer sign in to the dashboard. The password still can.', confirm: 'Remove', destructive: true })) return;
        const left = await run(api('/api/passkey/remove', { id: entry.id }), 'The passkey was removed.');
        if (left && left.passkeys) again(left);
      } })));
    const add = button('Add a passkey', { variant: 'sm', icon: 'plus', disabled: !possible || data.passkeys.length >= data.limit, onclick: async () => {
      const name = h('input', { class: 'input', maxLength: 40, placeholder: 'A name for it, such as "My phone"', 'aria-label': 'Name of the passkey' });
      const password = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', placeholder: 'Dashboard password', 'aria-label': 'Dashboard password' });
      if (!await confirmDialog({ title: 'Add a passkey', text: 'Your browser then asks for the fingerprint, face, PIN or security key of this device. The password is asked for once more, so that nobody else at an open dashboard can add theirs.',
        confirm: 'Continue', body: h('div', { class: 'stack' }, name, password) })) return;
      if (!password.value) { toast('Type the dashboard password.', 'bad'); return; }
      add.disabled = true;
      try {
        const made = await passkeyAdd(name.value, password.value);
        toast('The passkey was added. It can sign in from now on.');
        if (made && made.passkeys) again(made); else add.disabled = false;
      } catch (failure) {
        toast(passkeyTrouble(failure), 'bad');
        add.disabled = false;
      }
    } });
    const why = possible ? '' : 'Passkeys need https and an address that is a name: open the dashboard through the tunnel, or as http://localhost on the server itself.';
    return Object.assign(card('Passkeys', 'Sign in with a fingerprint, a face or a security key instead of typing the password.',
      h('div', { class: 'stack' },
        rows.length ? h('div', { class: 'list' }, rows) : h('div', { class: 'empty', text: 'No passkey yet. The password is the only way in.' }),
        why ? h('p', { class: 'muted small', text: why }) : null),
      { action: add }), { id: 'passkeys' });
  }

  async function mountSettings(view) {
    view.dataset.kind = 'settings';
    fill(view, h('div', { class: 'empty', text: 'Loading…' }));
    const data = await run(api('/api/settings'));
    const tunnelInfo = data && await run(api('/api/tunnel'));
    const keys = tunnelInfo && await run(api('/api/passkeys'));
    if (S.tab !== 'settings') return;
    if (!keys) { failedLoad(view, () => mountSettings(view)); return; }
    S.passkey = keys.passkeys.length > 0;       // what the sign-in form offers the next time it shows
    const about = h('div', { id: 'about-update' });
    renderAbout(about);
    const changes = {};
    // The public report has a card of its own: it is switched at once, and comes with its link.
    const shared = data.fields.find((field) => field.key === 'public_report');
    const rows = data.fields.filter((field) => field !== shared).map((field) => {
      let control;
      if (field.kind === 'bool') {
        control = switchControl(field.value, (next) => { changes[field.key] = next; });
      } else {
        control = h('input', { class: 'input' + (field.kind === 'duration' || field.kind === 'int' ? ' narrow' : ''), value: String(field.value), spellcheck: false,
          placeholder: field.kind === 'webhook' ? 'Empty = same channel as TPM' : (String(field.default || '') || (field.key === 'webhook_avatar_url' ? 'Empty = Discord\'s own picture' : '')),
          'aria-label': SETTING_LABELS[field.key] || field.key });
        control.addEventListener('input', () => { changes[field.key] = field.kind === 'int' ? Number(control.value) : control.value; });
      }
      return formRow(SETTING_LABELS[field.key] || words(field.key), field.help, control);
    });
    fill(view,
      data.problems.length ? h('div', { class: 'stack' }, data.problems.map((problem) => alertBox('warn', 'Check this', problem))) : null,
      card('Scheduler settings', 'How nijasc-tpm looks after TPM. Changes apply the next time TPM starts. Times are written like 30s, 5m or 1h; "off" switches one off.',
        h('div', null, rows)),
      h('div', { class: 'sticky-actions' },
        button('Save and restart TPM', { icon: 'check', onclick: async () => {
          if (!Object.keys(changes).length) { toast('Nothing was changed.'); return; }
          // These settings are for every account: all of them restart.
          if (await run(api('/api/settings', { changes }), 'Saved. TPM is restarting.')) { await run(api('/api/action', { action: 'restart' })); mountSettings(view); }
        } }),
        button('Save only', { variant: 'outline', onclick: async () => {
          if (!Object.keys(changes).length) { toast('Nothing was changed.'); return; }
          if (await run(api('/api/settings', { changes }), 'Saved.')) mountSettings(view);
        } })),
      tunnelCard(tunnelInfo, view),
      passkeysCard(keys),
      shared ? publicReportCard(shared, view) : null,
      card('About nijasc-tpm', 'This program. New versions are offered at the top of the page.', about, {
        // the button stands out only while there is something to update to
        footer: [button('Update everything', { variant: (S.data.status.update || {}).available ? 'sm' : 'outline sm', icon: 'download', onclick: updateEverything }),
          button('Look for updates now', { variant: 'outline sm', icon: 'refresh', onclick: async () => {
          const result = await run(api('/api/update', { action: 'check' }));
          if (result) toast(result.status.available ? 'nijasc-tpm ' + result.status.latest + ' is available.' : 'You have the newest version.');
        } }), button('Release notes', { variant: 'ghost sm', onclick: () => showChangelog((S.data.status.update || {}).available ? 'pending' : 'recent') }),
          installButton()] }),
      linksCard(S.data.links),
      card('Only on the command line', 'For safety these cannot be changed from the browser.', h('dl', { class: 'kv commands' },
        h('dt', { text: 'Dashboard password' }), h('dd', null, h('code', { text: 'nijasc-tpm web password' })),
        h('dt', { text: 'Port and listen address' }), h('dd', null, h('code', { text: 'nijasc-tpm web enable --port 8717' })),
        h('dt', { text: 'Turn the dashboard off' }), h('dd', null, h('code', { text: 'nijasc-tpm web disable' })),
        h('dt', { text: 'TPM\'s start command' }), h('dd', null, h('code', { text: 'nijasc-tpm config set command …' })))));
  }

  // ------------------------------------------------------------- first set-up
  //
  // A wizard for a fresh install: account, Discord, schedule, then the bot is
  // started and the page follows the Microsoft sign-in and the Coflnet link.
  // Steps 0-2 collect input; from step 3 on the bot exists and the page shows
  // live state, so that part survives a reload (the step is kept per tab).

  const WIZARD_STEPS = ['Account', 'Discord', 'Schedule', 'Start', 'Coflnet', 'Done'];
  const WIZARD_START = 3;

  function storedWizard() {
    try {
      const step = Number(sessionStorage.getItem('nt-wizard'));
      return Number.isInteger(step) && step >= WIZARD_START && step < WIZARD_STEPS.length ? step : null;
    } catch (_) { return null; }
  }

  function saveWizard() {
    try {
      if (S.wizard !== null && S.wizard >= WIZARD_START) sessionStorage.setItem('nt-wizard', String(S.wizard));
      else sessionStorage.removeItem('nt-wizard');
    } catch (_) { /* private mode */ }
  }

  function wizardActive() {
    if (S.wizard === null) S.wizard = storedWizard();
    return S.wizard !== null && S.wizard >= WIZARD_START;
  }

  function wizardGo(step) {
    S.wizard = step;
    saveWizard();
    // A state update may have swapped the wizard for the dashboard in the meantime.
    if (document.getElementById('wizard-body')) drawWizard(); else renderShell();
  }

  function wizardFinish() {
    S.wizard = null;
    S.wizardModel = null;
    saveWizard();
    S.tab = 'overview';
    history.replaceState(null, '', '#overview');
    renderShell();
  }

  function wizardNav(back, next) {
    return h('div', { class: 'wizard-nav' }, back || h('span'), h('div', { class: 'row' }, next));
  }

  function wizardHeading(title, text) {
    return h('div', null, h('h2', { class: 'wizard-title', text: title }), text ? h('p', { class: 'help', text }) : null);
  }

  function wizardAccount(body) {
    const model = S.wizardModel;
    const error = h('p', { class: 'error-text', role: 'alert' });
    body.append(
      wizardHeading('Which Minecraft account should the bot play on?', 'Type the name exactly as it is in game and press Add. You sign in with Microsoft in a later step; no password is typed in here. More accounts can be added afterwards, each as a bot of its own.'),
      accountEditor(model, () => { error.textContent = ''; }, true), error,
      wizardNav(null, button('Next', { onclick: () => {
        if (!model.igns.length) { error.textContent = 'Add the Minecraft account first.'; return; }
        wizardGo(1);
      } })));
  }

  function wizardDiscord(body) {
    const model = S.wizardModel;
    const discord = h('input', { class: 'input', placeholder: 'e.g. 123456789012345678', inputMode: 'numeric', value: model.discord });
    discord.addEventListener('input', () => { model.discord = discord.value.trim(); });
    const webhook = h('input', { class: 'input', type: 'url', placeholder: 'https://discord.com/api/webhooks/…', spellcheck: false, value: model.webhook });
    webhook.addEventListener('input', () => { model.webhook = webhook.value.trim(); });
    const alertsUrl = h('input', { class: 'input', type: 'url', placeholder: 'https://discord.com/api/webhooks/…', spellcheck: false, value: model.alertsUrl, hidden: model.alerts !== 'other' });
    alertsUrl.addEventListener('input', () => { model.alertsUrl = alertsUrl.value.trim(); });
    const radio = (value, title, text) => h('label', null,
      h('input', { type: 'radio', name: 'alerts', value, checked: value === model.alerts, onchange: () => { model.alerts = value; alertsUrl.hidden = value !== 'other'; } }),
      h('div', null, h('div', { class: 'strong', text: title }), h('div', { class: 'help', text })));
    body.append(
      wizardHeading('Discord (optional)', 'TPM posts what it buys and sells to Discord, and nijasc-tpm tells you about crashes, kicks and sign-in codes. Everything here can be left empty and added later.'),
      field('Your Discord user ID', 'Lets TPM and the alerts mention you. In TPM\'s Discord server: /get_discord_id', discord),
      field('Webhook for TPM', 'In Discord: channel settings > Integrations > Webhooks > New webhook > Copy URL.', webhook),
      h('div', { class: 'field' }, h('div', { class: 'label', text: 'Alerts about crashes, kicks, sign-in codes and restarts' }),
        h('div', { class: 'choice' }, radio('same', 'Same channel as TPM', 'Uses the webhook above.'), radio('other', 'A different webhook', 'Keeps alerts apart from flips.'), radio('none', 'No alerts', 'You can turn them on later.')),
        alertsUrl),
      wizardNav(button('Back', { variant: 'ghost', onclick: () => wizardGo(0) }), button('Next', { onclick: () => wizardGo(2) })));
  }

  function wizardSchedule(body) {
    const model = S.wizardModel;
    const error = h('p', { class: 'error-text', role: 'alert' });
    const every = h('input', { class: 'input narrow', value: model.every });
    every.addEventListener('input', () => { model.every = every.value.trim(); });
    const start = button('Save and start the bot', { icon: 'play', onclick: async () => {
      error.textContent = '';
      start.disabled = true;
      try {
        const changes = { restart_every: model.every || '6h' };
        if (model.alerts === 'none') changes.notifications = false;
        else { changes.notifications = true; changes.webhook_url = model.alerts === 'other' ? model.alertsUrl : ''; }
        await api('/api/settings', { changes });
        await api('/api/account', { igns: model.igns.map((entry) => entry.name), discord_id: model.discord, webhook: model.webhook, flips_webhook: null, cofl_session: null, start: true });
        wizardGo(WIZARD_START);
      } catch (failure) {
        error.textContent = failure.message;
        start.disabled = false;
      }
    } });
    body.append(
      wizardHeading('Planned restarts', 'Restarting TPM now and then keeps it fresh. Crashes, kicks, freezes and a bot that cannot flip are handled separately, the moment they happen.'),
      field('Restart TPM every', 'Examples: 6h, 12h, off.', every),
      h('p', { class: 'help', text: 'Next, TPM is downloaded and started for ' + model.igns.map((entry) => entry.name).join(', ') + '.' }),
      error,
      wizardNav(button('Back', { variant: 'ghost', onclick: () => wizardGo(1) }), start));
  }

  function signInBox(login) {
    return alertBox('warn', 'Sign in with Microsoft',
      h('div', null, h('div', null, 'Open ', h('a', { href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer', text: 'microsoft.com/link' }), ' and enter this code:'),
        h('div', { class: 'signin-code mono', text: login.code }),
        h('div', null, 'Use the Microsoft account that owns the Minecraft account. The code is valid for ', h('span', { dataset: { until: login.expires_at }, text: fmt.dur(login.expires_at - now()) }), '.')),
      h('a', { class: 'btn sm', href: 'https://www.microsoft.com/link', target: '_blank', rel: 'noopener noreferrer' }, icon('external'), 'Open'));
  }

  function wizardStart(body) {
    const live = h('div', { id: 'wizard-live' });
    body.append(
      wizardHeading('Starting the bot', 'TPM is downloaded, started and logs in to Hypixel. The first time, Microsoft asks you to sign in.'),
      live,
      card('Latest output', null, h('div', { class: 'console mini', id: 'peek' })));
    renderWizardLive(live);
    peekRender();
  }

  function wizardCoflnet(body) {
    const live = h('div', { id: 'wizard-live' });
    body.append(
      wizardHeading('Link Coflnet', 'TPM gets its flips from Coflnet. Linked to your Coflnet account, the bot uses your plan and your flip settings; without it, the free flip finder.'),
      live);
    renderWizardLive(live);
  }

  function wizardDone(body) {
    const cofl = S.data.stats.cofl;
    const st = S.data.status;
    body.append(
      wizardHeading('All set', 'The bot keeps running on the server. This page is where you watch and control it.'),
      h('dl', { class: 'kv' },
        h('dt', { text: 'Bot' }), h('dd', { text: (STATE_BADGES[st.state] || [st.state])[0] }),
        h('dt', { text: 'Coflnet' }), h('dd', { text: coflAccountText(cofl) + (cofl.tier ? ' · ' + cofl.tier : '') })),
      h('ul', { class: 'plain-list' },
        h('li', { text: 'Overview: what the bot is doing, its flips, and buttons to pause or restart it.' }),
        h('li', { text: 'Console: everything TPM prints, and a box to type commands.' }),
        h('li', { text: 'Settings: more accounts (each a bot of its own), Coflnet, and how TPM flips.' }),
        h('li', { text: 'Settings: restarts, alerts and how this page is reached from outside.' })),
      wizardNav(button('Back', { variant: 'ghost', onclick: () => wizardGo(4) }), button('Open the dashboard', { icon: 'check', onclick: wizardFinish })));
  }

  /* The parts of steps "Start" and "Coflnet" that follow the bot's state. */
  function renderWizardLive(box) {
    const d = S.data, st = d.status, cofl = d.stats.cofl;
    const online = st.state === 'online';
    if (S.wizard === WIZARD_START) {
      keyed(box, 'live', [st.state, st.detail, st.login, st.halted_reason, st.outdated, st.logged_in, st.paused, d.download], () => {
        const wrap = h('div', { class: 'stack' });
        const label = STATE_BADGES[st.state] || [st.state, '', true];
        wrap.append(h('div', { class: 'row' }, badge(label[0], label[1], label[2]), h('span', { class: 'muted', text: online ? st.logged_in.join(', ') : (st.detail || '') })));
        if (st.login) {
          wrap.append(signInBox(st.login));
        } else if (st.state === 'downloading TPM') {
          const bar = h('i');
          bar.style.width = (d.download || 0) + '%';
          wrap.append(h('div', { class: 'progress' }, bar));
        } else if (st.state === 'needs attention' && st.outdated) {
          wrap.append(outdatedAlert(st));
        } else if (st.state === 'needs attention') {
          wrap.append(alertBox('bad', 'TPM stopped and needs you', st.halted_reason || '', button('Try again', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Starting TPM') })));
        } else if (st.paused) {
          wrap.append(alertBox('info', 'The bot is paused', 'It stays offline until you resume it.', button('Resume', { variant: 'sm', icon: 'play', onclick: () => act('resume', null, 'Resuming') })));
        } else if (online) {
          wrap.append(alertBox('ok', st.logged_in.join(', ') + ' is online', 'The bot is logged in to Hypixel.'));
        } else {
          wrap.append(h('p', { class: 'help', text: 'This usually takes less than a minute.' }));
        }
        wrap.append(wizardNav(button('Skip the rest', { variant: 'ghost', onclick: wizardFinish }),
          button('Next', { variant: online ? '' : 'outline', onclick: () => wizardGo(4) })));
        return wrap;
      });
    } else if (S.wizard === 4) {
      keyed(box, 'live', [cofl, st.state, st.outdated, Boolean(st.tpm_pid)], () => {
        const wrap = h('div', { class: 'stack' });
        const links = coflLinks(cofl);
        if (cofl.linked === true) {
          wrap.append(alertBox('ok', 'Coflnet is linked', cofl.tier ? 'Plan: ' + cofl.tier + (cofl.until ? ', valid until ' + cofl.until : '') : 'The bot uses your Coflnet account.'));
        } else if (links.length) {
          wrap.append(alertBox('warn', 'Sign in on Coflnet',
            'The button opens Coflnet\'s own page. Sign in there (Google works) with the account that has your plan. This page notices when it is done.',
            coflButtons(cofl, true)));
        } else if (!st.tpm_pid) {
          wrap.append(alertBox('info', 'TPM is not running right now', 'Coflnet hands out the sign-in link through TPM. You can also do this later on the Overview and Accounts tabs.'));
        } else {
          wrap.append(alertBox('info', cofl.connected ? 'Waiting for Coflnet' : 'Connecting to Coflnet…',
            'Coflnet sends a sign-in link when the bot is not linked yet. If nothing shows up, ask for one.',
            button('Get a sign-in link', { variant: 'outline sm', onclick: requestCoflLink })));
        }
        const note = coflVerifyNote(cofl);
        if (note) wrap.append(note);
        wrap.append(wizardNav(button('Back', { variant: 'ghost', onclick: () => wizardGo(WIZARD_START) }),
          button(cofl.linked === true ? 'Next' : 'Skip for now', { variant: cofl.linked === true ? '' : 'outline', onclick: () => wizardGo(5) })));
        return wrap;
      });
    }
  }

  function drawWizard() {
    const steps = document.getElementById('wizard-steps');
    const body = document.getElementById('wizard-body');
    if (!steps || !body) return;
    fill(steps, ...WIZARD_STEPS.map((label, index) => h('li', { class: index < S.wizard ? 'done' : (index === S.wizard ? 'current' : ''), 'aria-current': index === S.wizard ? 'step' : null },
      h('span', { class: 'step-number' }, index < S.wizard ? icon('check') : String(index + 1)), h('span', { class: 'step-label', text: label }))));
    fill(body);
    [wizardAccount, wizardDiscord, wizardSchedule, wizardStart, wizardCoflnet, wizardDone][S.wizard](body);
  }

  function renderSetup(main) {
    // Before an account exists only the input steps make sense.
    if (S.wizard === null || (S.data.setup_needed && S.wizard >= WIZARD_START)) S.wizard = 0;
    if (!S.wizardModel) S.wizardModel = { igns: [], discord: '', webhook: '', alerts: 'same', alertsUrl: '', every: '6h' };
    saveWizard();
    main.append(h('div', { class: 'card center-card wide', id: 'setup' },
      h('div', { class: 'card-header' }, h('div', { class: 'titles' }, h('h1', { class: 'page-title', text: 'Set up your bot' }),
        h('p', { class: 'card-description', text: 'A few short steps: your account, Discord, then the bot starts and you link Coflnet.' }))),
      h('div', { class: 'card-content' }, h('div', { class: 'stack' }, h('ol', { class: 'stepper', id: 'wizard-steps' }), h('div', { class: 'stack', id: 'wizard-body' })))));
    main.style.display = 'grid';
    main.style.placeItems = 'start center';
    drawWizard();
  }

  // ------------------------------------------------------------ as an app

  /* The page can be put on a phone's home screen or installed on a computer. The service
     worker (sw.js) keeps a copy of the page itself so that it opens at once; it never
     stores anything the dashboard shows. */
  let installPrompt = null;       // handed out by browsers that offer to install the page

  /* "Install as app": only there while the browser offers it. On an iPhone the way is
     Share, then "Add to Home Screen"; there is nothing a page can do about that. */
  function installButton() {
    const el = button('Install as app', { variant: 'ghost sm', icon: 'download', onclick: installApp });
    el.dataset.install = '1';
    el.hidden = !installPrompt;
    return el;
  }

  function showInstallButtons() {
    for (const el of document.querySelectorAll('[data-install]')) el.hidden = !installPrompt;
  }

  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    installPrompt = event;
    showInstallButtons();
  });
  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    showInstallButtons();
  });

  async function installApp() {
    if (!installPrompt) return;
    const prompt = installPrompt;
    installPrompt = null;
    showInstallButtons();
    try {
      prompt.prompt();
      await prompt.userChoice;
    } catch (_) { /* dismissed: nothing to do */ }
  }

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => { /* the page works without it */ });
    });
  }

  boot();
})();
