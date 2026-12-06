/* nijasc-tpm: the public report.

   This page needs no login, so it is given very little: /api/public answers with rounded
   numbers and nothing that says whose they are (nijasc_tpm/report.py decides what). The
   page draws that and nothing else.

   Account names are not hidden here: they are not sent. The black bar where a name would
   stand is an empty box, and the face next to it is made up. There is nothing under either,
   on the screen or in a PDF made of the page ("Export PDF" prints the page; every browser
   can print into a PDF file). */
(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  function append(el, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  /* Elements are built, never parsed: what the server sends only ever becomes text. */
  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'text') el.textContent = value;
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, value === true ? '' : value);
    }
    return append(el, children);
  }

  function svg(tag, attrs, ...children) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value !== null && value !== undefined) el.setAttribute(key, value);
    }
    return append(el, children);
  }

  const known = (value) => typeof value === 'number' && isFinite(value);

  /* Coins in short: three digits that count, whatever the size (1.20K, 87.3M, 900M, 1.20B). */
  function coins(n) {
    n = Number(n || 0);
    if (Math.abs(n) < 1000) return String(Math.round(n));
    const units = [[1e3, 'K'], [1e6, 'M'], [1e9, 'B']];
    const short = (value) => value.toFixed(Math.abs(value) >= 99.95 ? 0 : (Math.abs(value) >= 9.995 ? 1 : 2));
    let at = Math.abs(n) >= 1e9 ? 2 : (Math.abs(n) >= 1e6 ? 1 : 0);
    let text = short(n / units[at][0]);
    if (Math.abs(Number(text)) >= 1000 && at < units.length - 1) { at += 1; text = short(n / units[at][0]); }
    return text + units[at][1];
  }
  const signed = (value) => (value < 0 ? '−' : '+') + coins(Math.abs(value));
  const whole = (n) => Number(n || 0).toLocaleString('en-US');

  function duration(seconds) {
    seconds = Math.max(0, Math.round(seconds));
    const days = Math.floor(seconds / 86400), hours = Math.floor(seconds % 86400 / 3600), minutes = Math.floor(seconds % 3600 / 60);
    if (days) return days + 'd ' + hours + 'h';
    if (hours) return hours + 'h ' + minutes + 'm';
    return minutes + 'm';
  }

  const state = { span: '', data: null, failed: '' };

  // ------------------------------------------------------------------ charts

  /* A chart is drawn at the width it is shown at, so that its labels are as large on a phone
     as on a wide screen. Until the page has laid it out, where a browser cannot tell, and on
     paper (a PDF is as wide as its page, whatever screen it was made on) it is `first` wide
     and scaled. */
  function sized(draw, first) {
    let picture = draw(first);
    const holder = h('div', { class: 'chart' }, picture);
    if (typeof ResizeObserver !== 'function') return holder;
    let drawn = first;
    const swap = (width) => {
      if (Math.abs(width - drawn) < 2) return;
      drawn = width;
      const next = draw(width);
      picture.replaceWith(next);
      picture = next;
    };
    const onScreen = () => {
      const width = Math.round(holder.clientWidth);
      if (width >= 120) swap(width);
    };
    const onPaper = () => swap(first);
    const gone = () => {
      if (holder.isConnected) return false;
      watch.disconnect();
      window.removeEventListener('beforeprint', before);
      window.removeEventListener('afterprint', after);
      return true;
    };
    let printing = false;
    const watch = new ResizeObserver(() => { if (!gone() && !printing) onScreen(); });
    const before = () => { if (!gone()) { printing = true; onPaper(); } };
    const after = () => { if (!gone()) { printing = false; onScreen(); } };
    watch.observe(holder);
    window.addEventListener('beforeprint', before);
    window.addEventListener('afterprint', after);
    return holder;
  }

  /* The worth along the period: a line over its area, the first and the last point marked. */
  function lineChart(points) {
    if (points.length < 2) return h('div', { class: 'empty', text: 'The line starts once the worth was written down twice in this period.' });
    const H = 220, right = 14, top = 12, bottom = 26;
    const values = points.map((point) => point.v);
    const least = Math.min(...values), most = Math.max(...values);
    const pad = Math.max((most - least) * 0.1, most * 0.002, 1);
    const low = Math.max(0, least - pad), high = most + pad, span = Math.max(high - low, 1e-9);
    const ticks = [low, low + span / 2, high];
    const labels = ticks.map((tick) => coins(tick));
    const left = Math.max(46, 14 + 7 * Math.max(...labels.map((label) => label.length)));
    const t0 = points[0].t, t1 = Math.max(points[points.length - 1].t, t0 + 1);
    const round = (n) => Math.round(n * 10) / 10;
    const py = (v) => round(top + (1 - (v - low) / span) * (H - top - bottom));
    const long = t1 - t0 > 36 * 3600;
    const clock = (stamp) => new Date(stamp * 1000).toLocaleString([], long ? { month: 'short', day: 'numeric' } : { hour: 'numeric', minute: '2-digit' });
    const first = points[0], last = points[points.length - 1];
    return sized((W) => {
    const px = (t) => round(left + (t - t0) / (t1 - t0) * (W - left - right));
    const path = points.map((point, index) => (index ? 'L' : 'M') + px(point.t) + ' ' + py(point.v)).join('');
    const area = path + 'L' + px(t1) + ' ' + py(low) + 'L' + px(t0) + ' ' + py(low) + 'Z';
    return svg('svg', { class: 'linechart', viewBox: '0 0 ' + W + ' ' + H, role: 'img',
      'aria-label': 'The worth went from ' + coins(first.v) + ' to ' + coins(last.v) + ' coins' },
      ticks.map((tick) => svg('line', { class: 'grid-line', x1: left, x2: W - right, y1: py(tick), y2: py(tick) })),
      ticks.map((tick, index) => append(svg('text', { class: 'axis-text', x: left - 8, y: py(tick) + 4, 'text-anchor': 'end' }), [labels[index]])),
      append(svg('text', { class: 'axis-text', x: left, y: H - 6, 'text-anchor': 'start' }), [clock(t0)]),
      append(svg('text', { class: 'axis-text', x: W - right, y: H - 6, 'text-anchor': 'end' }), [clock(t1)]),
      svg('path', { class: 'series-area', d: area }), svg('path', { class: 'series-line', d: path }),
      svg('circle', { class: 'dot', cx: px(first.t), cy: py(first.v), r: 3 }), svg('circle', { class: 'dot', cx: px(last.t), cy: py(last.v), r: 3 }));
    }, 720);
  }

  /* Flips per day: two bars a day, bought and sold. */
  function barChart(days) {
    const most = Math.max(1, ...days.map((day) => Math.max(day.bought, day.sold)));
    const H = 180, left = 34, right = 8, top = 10, bottom = 24;
    const y = (count) => top + (1 - count / most) * (H - top - bottom);
    const total = days.reduce((sum, day) => sum + day.bought + day.sold, 0);
    return sized((W) => {
    const slot = (W - left - right) / days.length, bar = Math.max(2, Math.min(14, slot * 0.32));
    // a label needs some forty pixels: on a narrow chart fewer days are named
    const every = Math.max(1, Math.ceil(days.length / Math.max(2, Math.min(8, Math.floor((W - left - right) / 44)))));
    const parts = [svg('line', { class: 'grid-line', x1: left, x2: W - right, y1: y(0), y2: y(0) }),
      svg('line', { class: 'grid-line', x1: left, x2: W - right, y1: y(most), y2: y(most) }),
      append(svg('text', { class: 'axis-text', x: left - 6, y: y(most) + 4, 'text-anchor': 'end' }), [whole(most)]),
      append(svg('text', { class: 'axis-text', x: left - 6, y: y(0) + 4, 'text-anchor': 'end' }), ['0'])];
    days.forEach((day, index) => {
      const middle = left + slot * (index + 0.5);
      parts.push(svg('rect', { class: 'bar-bought', x: middle - bar - 1, width: bar, y: y(day.bought), height: Math.max(0, y(0) - y(day.bought)) }));
      parts.push(svg('rect', { class: 'bar-sold', x: middle + 1, width: bar, y: y(day.sold), height: Math.max(0, y(0) - y(day.sold)) }));
      if (index % every === 0 || index === days.length - 1) {
        const label = new Date(day.day + 'T12:00:00').toLocaleDateString([], days.length > 10 ? { month: 'short', day: 'numeric' } : { weekday: 'short' });
        parts.push(append(svg('text', { class: 'axis-text', x: middle, y: H - 6, 'text-anchor': 'middle' }), [label]));
      }
    });
    return svg('svg', { class: 'linechart', viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': whole(total) + ' flips bought and sold over ' + days.length + ' days' }, parts);
    }, 720);
  }

  // ---------------------------------------------------------------- accounts

  /* A face that is nobody's: eight by eight squares, in colours that follow from the row's
     number. Drawn here, so that nothing is fetched from anywhere and no skin is shown. */
  const FACE = ['hhhhhhhh', 'hhhhhhhh', 'hssssssh', 'ssssssss', 'swessews', 'ssssssss', 'sssmmsss', 'ssssssss'];
  function face(number) {
    const hue = (number * 67 + 190) % 360;
    const colours = { h: 'hsl(' + hue + ' 28% 30%)', s: 'hsl(' + hue + ' 22% 62%)', e: 'hsl(' + hue + ' 25% 22%)',
      w: 'hsl(' + hue + ' 15% 92%)', m: 'hsl(' + hue + ' 24% 46%)' };
    const squares = [];
    FACE.forEach((row, y) => row.split('').forEach((cell, x) => squares.push(svg('rect', { x: x, y: y, width: 1.02, height: 1.02, fill: colours[cell] }))));
    return svg('svg', { class: 'face', viewBox: '0 0 8 8', 'aria-hidden': 'true', 'shape-rendering': 'crispEdges' }, squares);
  }

  const RANK_CLASS = { 'VIP': 'vip', 'VIP+': 'vip', 'MVP': 'mvp', 'MVP+': 'mvp', 'MVP++': 'gold', 'YOUTUBE': 'red' };

  /* Profit per hour is measured over the flipping time between the first and the last worth
     that was written down. Where that is clearly less than the whole flipping time next to
     it, the page says over how much: the numbers then add up for whoever checks them. */
  function partOf(seconds, measured) {
    return measured > 0 && seconds - measured > Math.max(60, seconds * 0.05) ? measured : 0;
  }

  function accountRow(account) {
    const figure = (value, label) => h('div', { class: 'figure' }, h('div', { class: 'strong tabular', text: value }), h('div', { class: 'muted small', text: label }));
    const rank = RANK_CLASS[account.rank] ? h('span', { class: 'rank ' + RANK_CLASS[account.rank], text: '[' + account.rank + ']' }) : null;
    return h('div', { class: 'list-item account' },
      h('span', { class: 'position muted tabular', text: '#' + account.n }),
      face(account.n),
      h('span', { class: 'who' }, rank,
        // Nothing is under this bar. The name is not on the page at all.
        h('span', { class: 'redacted', role: 'img', 'aria-label': 'Name not shown' })),
      figure(known(account.worth) ? coins(account.worth) : '–', 'worth'),
      figure(known(account.profit) ? signed(account.profit) : '–', 'profit'),
      figure(known(account.per_hour) ? signed(account.per_hour) : '–',
        'per hour' + (known(account.per_hour) && partOf(account.seconds, account.measured) ? ', over ' + duration(account.measured) : '')),
      figure(duration(account.seconds), 'flipping'));
  }

  // -------------------------------------------------------------------- page

  function tile(label, value, sub) {
    return h('div', { class: 'card stat' }, h('div', { class: 'stat-label', text: label }), h('div', { class: 'stat-value', text: value }), h('div', { class: 'stat-sub', text: sub }));
  }

  function card(title, description, content) {
    return h('section', { class: 'card' }, h('div', { class: 'card-header' }, h('div', { class: 'titles' },
      h('h2', { class: 'card-title', text: title }), description ? h('p', { class: 'card-description', text: description }) : null)),
      h('div', { class: 'card-content' }, content));
  }

  function render() {
    const root = document.getElementById('report');
    const data = state.data;
    root.textContent = '';
    if (!data) {
      append(root, [h('div', { class: 'card' }, h('div', { class: 'card-content empty', text: state.failed || 'Loading…' }))]);
      return;
    }
    const totals = data.totals;
    const name = (data.spans.find((entry) => entry[0] === data.span) || ['', ''])[1];
    const made = new Date(data.at * 1000);
    document.title = 'Flipping report ' + made.toISOString().slice(0, 10);
    const several = data.accounts.length > 1;
    const header = h('header', { class: 'report-head' },
      h('div', null, h('h1', { class: 'page-title', text: 'Flipping report' }),
        h('p', { class: 'muted', text: name + ' · ' + (several ? data.accounts.length + ' accounts' : '1 account') + ' · as of '
          + made.toLocaleString([], { year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) })),
      h('div', { class: 'row no-print' },
        data.spans.map(([id, label]) => h('button', { type: 'button', class: 'btn sm ' + (id === data.span ? 'secondary' : 'ghost'), 'aria-pressed': String(id === data.span),
          onclick: () => { if (id !== state.span) load(id); } }, label)),
        h('button', { type: 'button', class: 'btn sm', onclick: () => window.print() }, 'Export PDF')));
    const tiles = h('div', { class: 'grid cols-4' },
      tile('Profit', known(totals.profit) ? signed(totals.profit) : '–',
        known(totals.start) && known(totals.worth) ? coins(totals.start) + ' → ' + coins(totals.worth) : 'worth at the end minus at the start'),
      tile('Per hour', known(totals.per_hour) ? signed(totals.per_hour) : '–',
        known(totals.per_hour) ? (partOf(totals.seconds, totals.measured) ? 'over ' + duration(totals.measured) + ' of flipping' : 'of flipping') : 'after ten minutes of flipping'),
      tile('Flipping time', duration(totals.seconds), several ? 'any account at work' : 'able to buy flips'),
      // a flip is done when it is sold: that is the number; what was bought stands below it
      tile('Flips', whole(totals.sold), 'sold \u00b7 ' + whole(totals.bought) + ' bought'));
    append(root, [header, tiles,
      card('Worth', 'Purse and auctions' + (several ? ' of all accounts together' : '') + ', from the start of the period to its end.', lineChart(data.line)),
      card('Flips per day', 'Bought and sold. Sales with a known cost earned ' + coins(totals.earned || 0) + ' coins in this period.',
        h('div', null, barChart(data.days), h('div', { class: 'legend' }, h('span', { class: 'key bought', text: 'Bought' }), h('span', { class: 'key sold', text: 'Sold' })))),
      card(several ? 'Accounts' : 'Account', several ? 'In the order of what they earned. Names and skins are not part of this page.' : 'Its name and skin are not part of this page.',
        h('div', { class: 'list' }, data.accounts.map(accountRow))),
      h('footer', { class: 'muted small report-foot', text: 'Coins and counts are rounded. No account name, item or single flip is on this page or in a PDF made of it. Made with nijasc-tpm.' })]);
  }

  async function load(span) {
    state.span = span;
    try {
      const response = await fetch('/api/public' + (span ? '?span=' + encodeURIComponent(span) : ''), { headers: { Accept: 'application/json' }, credentials: 'omit' });
      if (!response.ok) throw new Error(response.status === 404 ? 'There is no public report here.' : 'The report could not be loaded.');
      state.data = await response.json();
      state.span = state.data.span;
      state.failed = '';
    } catch (failure) {
      state.data = null;
      state.failed = failure.message || 'The report could not be loaded.';
    }
    render();
  }

  // The page follows the device's light or dark setting; on paper it is always light.
  const dark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  const theme = (printing) => { document.documentElement.dataset.theme = !printing && dark && dark.matches ? 'dark' : 'light'; };
  theme(false);
  if (dark && dark.addEventListener) dark.addEventListener('change', () => theme(false));
  window.addEventListener('beforeprint', () => theme(true));
  window.addEventListener('afterprint', () => theme(false));

  render();
  load('');
})();
