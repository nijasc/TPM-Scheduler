// The pages, in a real browser.
//
// tests/web/dashboard.test.js runs the dashboard's script in jsdom, which knows a page's
// elements and nothing about how they look: it cannot see a label that is cut off, a row that
// runs out of a phone's screen, or two buttons on top of each other. This does. CI opens every
// page in Chromium, at the size of a desktop and of a phone, and measures it:
//
//   - nothing sticks out of the screen, and the page does not scroll sideways;
//   - no text is cut off by the box it stands in (unless that box says "..." on purpose);
//   - no label of a chart lies outside its chart;
//   - no two buttons or fields lie on top of each other.
//
// It also prints the public report the way "Export PDF" does and looks at what comes out.
// A picture of every page is kept as a build artefact (shots/), so that a person can look too.
//
//     cd tests/browser && npm install && npx playwright install --with-deps chromium && npm test
//
// What the pages ask the server is answered from tests/web/fixtures.json, the answers of the
// real API that tests/test_dashboard_fixtures.py records. Nothing is fetched from anywhere.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const WEB = path.join(__dirname, '..', '..', 'nijasc_tpm', 'web');
const ANSWERS = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'web', 'fixtures.json'), 'utf8'));
const ORIGIN = 'http://dashboard.test';
const SHOTS = path.join(__dirname, 'shots');
const REPORT = path.join(__dirname, 'findings.txt');
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
    '.svg': 'image/svg+xml', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
// One transparent pixel: what stands in for the skins and item pictures the pages load from elsewhere.
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');

const SCREENS = {
    desktop: { viewport: { width: 1280, height: 900 } },
    phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
};

const found = [];       // every finding, as "where: what"
let browser = null;

test.before(async () => {
    fs.mkdirSync(SHOTS, { recursive: true });
    browser = await chromium.launch();
});

test.after(async () => {
    if (browser) await browser.close();
    fs.writeFileSync(REPORT, found.join('\n') + (found.length ? '\n' : ''));
});

/* A browser window whose every request is answered here: the page's own files from the
   repository, its API from the recorded answers. options.answers and options.posts replace
   single answers; options.session: false is somebody who is not signed in. */
async function open(set, screen, address, options = {}) {
    const context = await browser.newContext(Object.assign({ serviceWorkers: 'block', colorScheme: options.dark ? 'dark' : 'light' }, SCREENS[screen]));
    const answers = Object.assign({}, ANSWERS[set], options.answers || {});
    const posts = options.posts || {};
    const errors = [];
    await context.route('**/*', async (route) => {
        const request = route.request();
        const url = new URL(request.url());
        if (url.origin !== ORIGIN) {
            // skins and item pictures: a pixel, so that the layout is measured and nobody is asked
            return route.fulfill({ status: 200, contentType: 'image/png', body: PIXEL });
        }
        if (url.pathname === '/api/stream') {
            const state = answers['/api/state' + (url.searchParams.get('instance') ? '?instance=' + url.searchParams.get('instance') : '')] || answers['/api/state'];
            return route.fulfill({ status: 200, contentType: 'text/event-stream', body: 'retry: 600000\nevent: state\ndata: ' + JSON.stringify(state) + '\n\n' });
        }
        if (url.pathname.startsWith('/api/')) {
            // options.failing: a path -> [status, what the server says], for a request that is refused
            const failure = (options.failing || {})[url.pathname];
            if (failure) return route.fulfill({ status: failure[0], json: { error: failure[1] } });
            if (request.method() === 'POST') return route.fulfill({ json: posts[url.pathname] || { ok: true } });
            const instance = url.searchParams.get('instance');
            let data = answers[url.pathname + (instance ? '?instance=' + instance : '')];
            if (data === undefined) data = answers[url.pathname];
            if (data === undefined) {
                errors.push('the page asked for ' + url.pathname + url.search + ', and the recorded data has no answer to that');
                data = {};
            }
            return route.fulfill({ json: data });
        }
        const name = url.pathname === '/' ? 'index.html' : (url.pathname === '/public' ? 'public.html' : url.pathname.slice(1));
        const file = path.join(WEB, path.basename(name));
        if (!fs.existsSync(file)) return route.fulfill({ status: 404, contentType: 'text/plain', body: 'not found' });
        return route.fulfill({ status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file) });
    });
    const page = await context.newPage();
    page.on('pageerror', (error) => errors.push('the script failed: ' + ((error && error.stack) || error)));
    await page.goto(ORIGIN + address, { waitUntil: 'load' });
    await page.waitForTimeout(700);         // what the page then loads by itself
    return { page: page, context: context, errors: errors };
}

/* Runs in the page: everything about its layout that is measurably wrong, in words. */
function measure() {
    const out = [];
    const say = (text) => { if (out.indexOf(text) === -1 && out.length < 25) out.push(text); };
    const width = document.documentElement.clientWidth;
    const name = (el) => {
        const classes = typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : '';
        const text = (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40);
        return el.tagName.toLowerCase() + classes + (text ? ' "' + text + '"' : '');
    };
    const shown = (el) => {
        const box = el.getBoundingClientRect();
        if (box.width < 1 || box.height < 1) return false;
        // what a closed <details> holds has a box and is not drawn
        if (typeof el.checkVisibility === 'function' && !el.checkVisibility()) return false;
        const style = getComputedStyle(el);
        return style.visibility !== 'hidden' && style.display !== 'none' && Number(style.opacity) > 0;
    };
    const ownText = (el) => Array.from(el.childNodes).some((node) => node.nodeType === 3 && node.textContent.trim().length > 0);
    // the nearest box that cuts off or scrolls what sticks out of it sideways
    const frame = (el) => {
        for (let parent = el.parentElement; parent && parent !== document.documentElement && parent !== document.body; parent = parent.parentElement) {
            const style = getComputedStyle(parent);
            if (style.overflowX !== 'visible') return { el: parent, scrolls: style.overflowX === 'auto' || style.overflowX === 'scroll', dots: style.textOverflow === 'ellipsis' };
        }
        return null;
    };
    const pinned = (el) => {
        for (let parent = el; parent && parent !== document.body; parent = parent.parentElement) {
            const position = getComputedStyle(parent).position;
            if (position === 'fixed' || position === 'sticky') return true;
        }
        return false;
    };
    if (document.documentElement.scrollWidth > width + 1) say('the page scrolls sideways: it is ' + document.documentElement.scrollWidth + 'px wide on a screen of ' + width + 'px');
    for (const el of document.querySelectorAll('body *')) {
        if (el.closest('svg') || !shown(el)) continue;
        const box = el.getBoundingClientRect();
        const style = getComputedStyle(el);
        const around = frame(el);
        if (!around && (box.right > width + 1 || box.left < -1)) say('out of the screen (' + Math.round(box.left) + ' to ' + Math.round(box.right) + ' of ' + width + 'px): ' + name(el));
        if (around && !around.scrolls && !around.dots && style.textOverflow !== 'ellipsis' && ownText(el)) {
            const edge = around.el.getBoundingClientRect();
            if (box.right > edge.right + 1 || box.left < edge.left - 1) say('cut off by ' + name(around.el).slice(0, 60) + ': ' + name(el));
        }
        if (ownText(el) && style.display !== 'inline' && el.scrollWidth > el.clientWidth + 1) {
            if (style.overflowX === 'hidden' || style.overflowX === 'clip') {
                if (style.textOverflow !== 'ellipsis') say('its text does not fit and is cut off: ' + name(el));
                // "…" is meant for the end of a long name. Where it hides most of a text, the text is not read at all.
                else if (el.clientWidth < el.scrollWidth * 0.5) say('more than half of its text is hidden behind "…" (' + el.clientWidth + ' of ' + el.scrollWidth + 'px): ' + name(el));
            } else if (style.overflowX === 'visible') {
                say('its text runs out of its box by ' + (el.scrollWidth - el.clientWidth) + 'px: ' + name(el));
            }
        }
        // ... the same where the box that shortens it is around it (a name in a table cell)
        if (around && around.dots && ownText(el) && !pinned(el)) {
            const edge = around.el.getBoundingClientRect();
            const seen = Math.min(box.right, edge.right) - Math.max(box.left, edge.left);
            if (box.width > 24 && seen < box.width * 0.5) say('more than half of it is hidden behind "…" (' + Math.max(0, Math.round(seen)) + ' of ' + Math.round(box.width) + 'px): ' + name(el));
        }
        // A sentence in a column so narrow that it stands one word to a line: something next to it took its room.
        if (ownText(el) && style.display !== 'inline' && !el.closest('button, a.btn, table')) {
            const words = (el.textContent || '').trim().split(/\s+/).length;
            const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.4;
            const lines = lineHeight > 0 ? Math.round(box.height / lineHeight) : 0;
            if (words >= 6 && lines >= 5 && lines >= words * 0.6) say('squeezed: ' + words + ' words stand on ' + lines + ' lines in ' + Math.round(box.width) + 'px: ' + name(el));
        }
    }
    for (const label of document.querySelectorAll('svg text')) {
        const chart = label.ownerSVGElement;
        if (!chart || !shown(chart) || !label.textContent.trim()) continue;
        const a = label.getBoundingClientRect(), b = chart.getBoundingClientRect();
        if (a.left < b.left - 1 || a.right > b.right + 1 || a.top < b.top - 1 || a.bottom > b.bottom + 1) say('a chart label lies outside its chart: "' + label.textContent.trim() + '"');
    }
    const controls = Array.from(document.querySelectorAll('button, a.btn, input, select, textarea')).filter((el) => shown(el) && !pinned(el));
    // a control on top of words that are not its own: a heading under the buttons next to it, a badge under a menu button
    const words = Array.from(document.querySelectorAll('body *')).filter((el) => !el.closest('svg') && !el.closest('button, a.btn, label, .menu, .dialog, .tooltip')
        && ownText(el) && shown(el) && !pinned(el));
    for (const control of controls) {
        if (control.closest('.menu, .dialog')) continue;        // what opens over the page is meant to cover it
        const a = control.getBoundingClientRect();
        for (const el of words) {
            if (el.contains(control)) continue;
            const b = el.getBoundingClientRect();
            const wide = Math.min(a.right, b.right) - Math.max(a.left, b.left), high = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
            if (wide > 4 && high > 4) say('a control lies on top of text: ' + name(control) + ' over ' + name(el));
        }
    }
    for (let i = 0; i < controls.length; i++) {
        const a = controls[i].getBoundingClientRect();
        for (let j = i + 1; j < controls.length; j++) {
            if (controls[i].contains(controls[j]) || controls[j].contains(controls[i])) continue;
            const b = controls[j].getBoundingClientRect();
            const wide = Math.min(a.right, b.right) - Math.max(a.left, b.left), high = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
            if (wide > 2 && high > 2) say('two controls lie on top of each other: ' + name(controls[i]) + ' and ' + name(controls[j]));
        }
    }
    return out;
}

/* Measure what is open, keep a picture of it, and write down what was found. */
async function look(opened, where) {
    const { page, errors } = opened;
    const problems = await page.evaluate(measure);
    // For the picture the window is made as tall as the page. Otherwise what stays at an edge of
    // the screen (the pages' bar on a phone, "Save") is drawn across the middle of a tall page
    // and hides what is under it, and nobody can look at that part.
    const size = page.viewportSize();
    const high = () => page.evaluate(() => Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0));
    const tall = await high();
    if (size && tall > size.height) {
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.setViewportSize({ width: size.width, height: Math.min(tall, 12000) });
        await page.waitForTimeout(150);
        // A page with something that is a share of the window's height (the console) grows with
        // the window. From how much it grew: the height at which window and page are equal.
        const grown = await high();
        if (grown > tall + 1) {
            const share = (grown - tall) / (tall - size.height);
            const meet = share < 0.95 ? Math.ceil((tall - share * size.height) / (1 - share)) + 2 : grown;
            await page.setViewportSize({ width: size.width, height: Math.min(Math.max(meet, grown), 12000) });
            await page.waitForTimeout(150);
        }
    }
    await page.screenshot({ path: path.join(SHOTS, where.replace(/[^a-z0-9-]+/gi, '-') + '.png'), fullPage: true });
    if (size && tall > size.height) await page.setViewportSize(size);
    for (const problem of problems) found.push(where + ': ' + problem);
    assert.deepStrictEqual(errors, [], where);
    return problems;
}

/* Every address in turn, at every size. An address may come with words the page has to say
   there: a page that is opened in some state is only measured if it really is in that state. */
async function each(set, addresses, options) {
    for (const screen of Object.keys(SCREENS)) {
        for (const [label, address, says] of addresses) {
            const opened = await open(set, screen, address, options);
            try {
                const where = set + ' ' + label + ' ' + screen;
                const shown = says ? await opened.page.evaluate(() => document.body.textContent) : '';
                for (const words of says || []) assert.ok(shown.includes(words), where + ': the page does not say "' + words + '"');
                await look(opened, where);
            } finally {
                await opened.context.close();
            }
        }
    }
}

/* The recorded state of a set with something changed, under every address the page gets it
   from: the state itself, and the one of each account, which is what the live connection of a
   page with several accounts sends (and what the page then shows). */
function states(set, change) {
    const out = {};
    for (const key of Object.keys(ANSWERS[set])) {
        if (key !== '/api/state' && !key.startsWith('/api/state?')) continue;
        out[key] = JSON.parse(JSON.stringify(ANSWERS[set][key]));
        change(out[key]);
    }
    return out;
}

const TABS = ['overview', 'nodes', 'items', 'liquidate', 'stats', 'network', 'leaderboard', 'console', 'screens', 'settings', 'accounts', 'config', 'coflnet', 'danger'];

test('every page of the dashboard, with one account', async () => {
    const script = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
    const named = Array.from(script.slice(script.indexOf('const TABS = ['), script.indexOf('const NAV = [')).matchAll(/\['(\w+)', '[^']+', '\w+'\]/g)).map((match) => match[1]);
    assert.deepStrictEqual(named.slice().sort(), TABS.slice().sort(), 'this check does not open every page the dashboard has');
    await each('one', TABS.map((tab) => [tab, '/#' + tab]));
});

test('every page of the dashboard, with two accounts', async () => {
    await each('two', TABS.map((tab) => [tab, '/#' + tab]));
});

test('a leaderboard with ten flips, long names and two accounts', async () => {
    // The recorded data has one sale. A ranking is measured where it is full: ten flips with
    // names as long as the game makes them, large and small sums, and both accounts.
    const names = ['Withered Hyperion \u272a\u272a\u272a\u272a\u272a', 'Heroic Terminator \u272a\u272a\u272a\u272a\u272a', '[Lvl 100] Golden Dragon', 'Ancient Necron\'s Chestplate \u272a\u272a\u272a\u272a\u272a',
        'Juju Shortbow', 'Fabled Giant\'s Sword', 'Wise Storm\'s Leggings \u272a\u272a\u272a\u272a\u272a', 'Enchanted Book (Ultimate Wise V)', 'Necromancer Lord Chestplate', 'Sharp Livid Dagger'];
    const tags = ['HYPERION', 'TERMINATOR', 'PET_GOLDEN_DRAGON', 'POWER_WITHER_CHESTPLATE', 'JUJU_SHORTBOW', 'GIANTS_SWORD', 'WISE_WITHER_LEGGINGS', 'ENCHANTED_BOOK', 'NECROMANCER_LORD_CHESTPLATE', 'LIVID_DAGGER'];
    const flips = names.map((name, index) => ({ t: 1796500000 - index * 40000, item: name, tag: tags[index], auction: 'a'.repeat(32), paid: Math.round(1234567890 / (index + 1)),
        price: Math.round(1634567890 / (index + 1)), real: Math.round(383654321 / (index + 1)), held: 45 + index * index * 3000, finder: 'SNIPER', who: index % 3 ? 'Notch' : 'Steve',
        account: index % 3 ? 'Notch' : 'Steve' }));
    const items = names.map((name, index) => ({ key: tags[index], tag: tags[index], name: name, sold: 120 - index * 11, profit: Math.round(912345678 / (index + 1)), held: 700 + index * 5000,
        best: Math.round(383654321 / (index + 1)) }));
    const full = { span: 'all', since: 1790000000, sold: 1284, won: 1011, profit: 9876543210, paid: 81234567890, earned: 92345678901, held: 9300, flips: flips, quick: flips[0],
        best_day: { day: '2026-11-28', profit: 1234567890, sold: 96 }, most: items, earning: items.slice().reverse(), kinds: 214,
        accounts: [{ id: 'main', label: 'Notch', head: 'Notch', sold: 901, won: 733, profit: 7654321098, paid: 60000000000, held: 8800, best: 383654321 },
            { id: 'steve', label: 'Steve', head: 'Steve', sold: 383, won: 278, profit: 2222222112, paid: 21234567890, held: 10400, best: 191827160 }] };
    const answers = { '/api/leaderboard': full, '/api/leaderboard?instance=all': full, '/api/leaderboard?instance=main': full };
    await each('two', [['leaderboard full', '/#leaderboard', ['Most profitable flips', 'Golden Dragon', 'Every account over the same period']]], { answers: answers });
    await each('one', [['leaderboard full', '/#leaderboard', ['Most profitable flips', 'Golden Dragon']]], { answers: answers });
    // ... and where nothing was ever sold
    const none = Object.assign({}, full, { since: null, sold: 0, won: 0, profit: 0, paid: 0, earned: 0, held: null, flips: [], quick: null, best_day: null, most: [], earning: [], kinds: 0 });
    await each('one', [['leaderboard empty', '/#leaderboard', ['Nothing to rank yet']]], { answers: { '/api/leaderboard': none } });
});

test('in the dark', async () => {
    await each('one', [['overview dark', '/#overview'], ['screens dark', '/#screens'], ['liquidate dark', '/#liquidate']], { dark: true });
});

test('a fresh install, and nobody signed in', async () => {
    await each('fresh', [['set-up', '/']]);
    await each('one', [['sign-in', '/']], { answers: { '/api/session': { authenticated: false, password_set: true, version: '' } } });
});

test('selling out while it runs, and Coflnet\'s plans once they were read', async () => {
    const running = JSON.parse(JSON.stringify(ANSWERS.two['/api/liquidation']));
    Object.assign(running, { state: 'running', target: 500000000, purse_at_start: running.accounts[0].purse, started: 1800000000,
        events: [{ t: 1800000300, account: 'Notch', text: 'listing its inventory' }, { t: 1800000200, account: 'Notch', text: 'collecting sold auctions' },
            { t: 1800000100, account: 'Notch', text: 'stopped buying' }, { t: 1800000000, account: '', text: 'Started: until the purses hold 500,000,000 coins' }] });
    Object.assign(running.accounts[0], { part: true, hold: true });
    const selling = states('two', (state) => {
        state.liquidation = { state: 'running', reason: '' };
        state.instances[0].hold = true;
    });
    await each('two', [['liquidate running', '/#liquidate', ['listing its inventory']], ['overview selling out', '/#overview', ['Selling out']]],
        { answers: Object.assign({ '/api/liquidation': running }, selling) });

    const plans = { ok: true, default: 'Steve', uncovered: null,
        licenses: [{ id: 1, name: 'Alex', tier: 'Premium', left: '3 days', expired: false }, { id: null, name: 'Herobrine', tier: 'Premium', left: '', expired: true }],
        slots: [{ id: 12, tier: 'Premium Plus', until: '2027-03-04 09:51:00', own: true, assigned: 'a'.repeat(32), free: false, name: 'Notch' },
            { id: 13, tier: 'Premium', until: '2026-12-24 10:00:00', own: true, assigned: null, free: true, name: null },
            { id: null, tier: 'Premium', until: '2026-12-20 08:00:00', own: false, assigned: null, free: false, name: null }],
        said: ['Your default account is Steve', 'Your tier slots:', '12: PREMIUM_PLUS until 2027-03-04 09:51:00Z, assigned to ' + 'a'.repeat(32)] };
    for (const screen of Object.keys(SCREENS)) {
        const opened = await open('two', screen, '/#coflnet', { posts: { '/api/cofl': plans } });
        try {
            await opened.page.getByRole('button', { name: 'Read from Coflnet' }).click();
            await opened.page.waitForTimeout(500);
            assert.ok(await opened.page.getByText('Account plan').count(), 'the plans were not drawn');
            await look(opened, 'two plans read ' + screen);
        } finally {
            await opened.context.close();
        }
    }
});

test('a question before something happens, and the list of accounts', async () => {
    for (const screen of Object.keys(SCREENS)) {
        let opened = await open('one', screen, '/#overview');
        try {
            await opened.page.getByRole('button', { name: 'Restart', exact: true }).click();
            await opened.page.waitForTimeout(200);
            assert.ok(await opened.page.locator('.dialog').count(), 'the question did not open');
            await look(opened, 'one question ' + screen);
        } finally {
            await opened.context.close();
        }
        opened = await open('two', screen, '/#overview');
        try {
            await opened.page.locator('.switcher').click();
            await opened.page.waitForTimeout(200);
            assert.ok(await opened.page.locator('.menu.accounts').count(), 'the list of accounts did not open');
            await look(opened, 'two list of accounts ' + screen);
        } finally {
            await opened.context.close();
        }
    }
});

test('where an account is, what became of the flips, and the passkeys that may sign in', async () => {
    // an account that is not in SkyBlock is said in the colour of a warning, in the list and under a single name
    const place = (kind, label) => (state) => { state.instances[0].locations = [{ name: 'Notch', kind: kind, label: label, area: '' }]; };
    await each('two', [['in limbo', '/#overview', ['Limbo']]], { answers: states('two', place('limbo', 'Limbo')) });
    await each('one', [['in a lobby', '/#overview', ['Lobby']]], { answers: states('one', place('lobby', 'Lobby')) });
    // an hour of flips of which none was bought: every row, and the sentence that says why
    const flow = { offered: 40, blocked: 1350, bought: 0, lost: 30, busy: 4, away: 2, poor: 1, minutes: 60 };
    await each('one', [['flips of the hour', '/#coflnet', ['Flips in the last hour', 'Blocked by your settings', 'Somebody else was faster', 'Others were faster']]],
        { answers: states('one', (state) => { state.status.flow = flow; }) });
    // two passkeys, one of them made at another address
    const keys = { limit: 10, passkeys: [
        { id: 'a2V5LW9uZQ', name: 'My phone', origin: ORIGIN, added: 1796000000, used: 1796500000 },
        { id: 'a2V5LXR3bw', name: 'A security key with a rather long name', origin: 'https://tpm.example.com', added: 1796100000, used: null }] };
    await each('one', [['passkeys', '/#settings', ['My phone', 'last used', 'works at tpm.example.com']]], { answers: { '/api/passkeys': keys } });
});

test('what a page looks like after something was pressed or went wrong', async () => {
    // a page that could not be loaded says so and offers to try again
    await each('one', [['accounts not loaded', '/#accounts', ['This page could not be loaded.']]], { failing: { '/api/account': [502, 'Bad gateway'] } });
    for (const screen of Object.keys(SCREENS)) {
        // the question that needs the password
        let opened = await open('one', screen, '/#danger');
        try {
            await opened.page.getByRole('button', { name: 'Reset all data', exact: true }).click();
            await opened.page.waitForTimeout(200);
            assert.ok(await opened.page.locator('.dialog input[type="password"]').count(), 'the question does not ask for the password');
            await look(opened, 'one password question ' + screen);
        } finally {
            await opened.context.close();
        }
        // selling out with an amount typed in, and the question before it starts
        opened = await open('one', screen, '/#liquidate');
        try {
            await opened.page.getByLabel('Stop when the purses hold this many coins').fill('500m');
            await opened.page.waitForTimeout(200);
            assert.ok(await opened.page.getByText('Stops when the purses hold 500,000,000 coins.').count(), 'the amount was not understood');
            await look(opened, 'one liquidate amount ' + screen);
            // the button is pressed with the cursor still in the field: the press has to find it
            await opened.page.getByRole('button', { name: 'Start selling out', exact: true }).click();
            await opened.page.waitForTimeout(200);
            assert.ok(await opened.page.locator('.dialog').count(), 'the question before selling out did not open');
            await look(opened, 'one liquidate question ' + screen);
        } finally {
            await opened.context.close();
        }
    }
});

test('an account without a booster cookie, and one whose cookie ends soon', async () => {
    const soon = Math.round(Date.now() / 1000) + 30 * 3600;
    const withCookies = (set, cookies) => states(set, (state) => {
        state.instances.forEach((entry, index) => { entry.cookies = cookies[index] ? [Object.assign({ name: entry.label }, cookies[index])] : []; });
    });
    await each('one', [['no cookie', '/#overview', ['Action required', 'no booster cookie']]], { answers: withCookies('one', [{ active: false, ends: null }]) });
    await each('one', [['cookie ends', '/#overview', ['cookie ends in']]], { answers: withCookies('one', [{ active: true, ends: soon }]) });
    await each('two', [['no cookie', '/#overview', ['Action required', 'no booster cookie']]],
        { answers: withCookies('two', [{ active: false, ends: null }]) });
});

test('a step of the upkeep that keeps failing', async () => {
    const trouble = [{ account: 'Notch', step: 'bids', times: 3, text: 'Could not look at the bids: "Some Menu" opened instead of the list of bids. Menu: 54 slots, 13: Golden Horse Armor "View Bids"', at: 1800000000 }];
    for (const set of ['one', 'two']) {
        await each(set, [['upkeep trouble', '/#overview', ['Claiming bids does not work for Notch', 'It failed 3 times in a row']]],
            { answers: states(set, (state) => { state.instances[0].trouble = trouble; }) });
    }
});

test('the public report in the dark, for one account, and before there is anything to show', async () => {
    const told = ANSWERS.two['/api/public'];
    // as a visitor sees it whose device is set to dark
    await each('two', [['report dark', '/public', ['Flipping report', 'Export PDF']]], { answers: { '/api/public': told }, dark: true });
    // one account: no "all accounts together", one row
    const one = JSON.parse(JSON.stringify(told));
    one.accounts = one.accounts.slice(0, 1);
    await each('two', [['report one account', '/public', ['1 account', 'Account']]], { answers: { '/api/public': one } });
    // a new install: nothing was earned or written down yet
    const empty = JSON.parse(JSON.stringify(told));
    Object.assign(empty.totals, { profit: null, per_hour: null, seconds: 0, measured: 0, worth: null, start: null, bought: 0, sold: 0, earned: 0 });
    empty.line = [];
    empty.days = empty.days.map((day) => Object.assign({}, day, { bought: 0, sold: 0, earned: 0 }));
    empty.accounts = empty.accounts.map((account) => Object.assign({}, account, { worth: null, profit: null, per_hour: null, seconds: 0, measured: 0, bought: 0, sold: 0 }));
    await each('two', [['report empty', '/public', ['Flipping report', 'The line starts once the worth was written down twice']]], { answers: { '/api/public': empty } });
});

test('the public report, on the screen and as the PDF "Export PDF" makes', async () => {
    const told = ANSWERS.two['/api/public'];
    assert.ok(told && told.accounts.length === 2, 'the recorded data has no report');
    for (const screen of Object.keys(SCREENS)) {
        const opened = await open('two', screen, '/public', { answers: { '/api/public': told } });
        try {
            await look(opened, 'report ' + screen);
            const page = opened.page;
            // the bar where a name would be: a box with nothing in it, drawn in black
            const bars = await page.locator('.redacted').evaluateAll((list) => list.map((bar) => {
                const style = getComputedStyle(bar), box = bar.getBoundingClientRect();
                return { children: bar.childNodes.length, text: bar.textContent, colour: style.borderTopColor, thick: style.borderTopWidth, wide: Math.round(box.width), high: Math.round(box.height) };
            }));
            assert.strictEqual(bars.length, 2);
            for (const bar of bars) assert.deepStrictEqual(bar, { children: 0, text: '', colour: 'rgb(0, 0, 0)', thick: '16px', wide: 112, high: 16 });
            assert.ok(!(await page.content()).match(/Notch|Steve|tpm-server/), 'the report names an account');
            if (screen !== 'desktop') continue;
            // as it is printed: the buttons are gone, it is light, the bars are still there
            await page.emulateMedia({ media: 'print' });
            await page.waitForTimeout(100);
            const printed = await page.evaluate(() => ({
                buttons: Array.from(document.querySelectorAll('button')).filter((button) => button.getBoundingClientRect().width > 0).length,
                bars: Array.from(document.querySelectorAll('.redacted')).map((bar) => getComputedStyle(bar).borderTopColor + ' ' + getComputedStyle(bar).borderTopWidth + ' ' + Math.round(bar.getBoundingClientRect().width)),
                background: getComputedStyle(document.body).backgroundColor,
            }));
            assert.deepStrictEqual(printed, { buttons: 0, bars: ['rgb(0, 0, 0) 16px 112', 'rgb(0, 0, 0) 16px 112'], background: 'rgb(255, 255, 255)' });
            for (const problem of await page.evaluate(measure)) found.push('report printed: ' + problem);
            await page.screenshot({ path: path.join(SHOTS, 'report-printed.png'), fullPage: true });
            // and the file itself, the way a browser's "Save as PDF" writes it (backgrounds off, as browsers have it)
            const pdf = await page.pdf({ path: path.join(SHOTS, 'report.pdf'), format: 'A4', printBackground: false });
            assert.strictEqual(pdf.subarray(0, 5).toString('latin1'), '%PDF-');
            const pages = (pdf.toString('latin1').match(/\/Type\s*\/Page\b/g) || []).length;
            assert.ok(pages >= 1, 'the PDF has no page');
            if (pages > 2) found.push('report printed: two accounts take ' + pages + ' pages of paper');
            assert.ok(pdf.length > 8000, 'the PDF is next to empty: ' + pdf.length + ' bytes');
            for (const name of ['Notch', 'Steve']) assert.strictEqual(pdf.includes(Buffer.from(name)), false, 'the PDF holds the name ' + name);
        } finally {
            await opened.context.close();
        }
    }
});
