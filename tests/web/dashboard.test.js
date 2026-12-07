// The dashboard's script, run for real.
//
// nijasc-tpm has no JavaScript runtime, so for a long time nothing ever executed
// nijasc_tpm/web/app.js before it reached a browser. This does, in CI: the page and its script
// are loaded into jsdom (a stand-in for a browser), every page is opened and its buttons
// pressed, and any error the script throws fails the build.
//
//     cd tests/web && npm install && npm test
//
// What the page asks the server is answered from fixtures.json. That file is not written by
// hand: tests/test_dashboard_fixtures.py takes it from the real API, and fails when the API
// no longer answers in that shape.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM, VirtualConsole } = require('jsdom');

const WEB = path.join(__dirname, '..', '..', 'nijasc_tpm', 'web');
const SCRIPT = fs.readFileSync(path.join(WEB, 'app.js'), 'utf8');
// The script is run by hand below (jsdom does not fetch it), so its tag is taken out.
const PAGE = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8').replace('<script src="/app.js"></script>', '');
const ANSWERS = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures.json'), 'utf8'));
// The public report is a page of its own, with a script of its own.
const PUBLIC_SCRIPT = fs.readFileSync(path.join(WEB, 'public.js'), 'utf8');
const PUBLIC_PAGE = fs.readFileSync(path.join(WEB, 'public.html'), 'utf8').replace('<script src="/public.js"></script>', '');
const ORIGIN = 'https://tpm.example';

// A promise of the page that failed with nobody waiting for it ends up here; every check looks.
const astray = [];
process.on('unhandledRejection', (reason) => { astray.push(reason); });

const pause = (ms = 25) => new Promise((resolve) => setTimeout(resolve, ms));

class Dashboard {
    constructor(set, options = {}) {
        this.answers = Object.assign({}, ANSWERS[set], options.answers || {});
        this.posts = options.posts || {};
        // a path, or "POST /path" for one method only -> [status, what the server says]: a request that is refused
        this.failing = options.failing || {};
        this.slow = options.slow || {};             // a path -> how many milliseconds its answer takes
        this.problems = [];
        this.requests = [];
        this.streams = [];
        const virtualConsole = new VirtualConsole();
        virtualConsole.on('jsdomError', (error) => {
            const kind = error && error.type;
            // "not-implemented": something jsdom lacks and a browser has. An exception of the
            // script is reported through the window's error event below.
            if (kind === 'not-implemented' || kind === 'unhandled-exception') return;
            this.problems.push(error);
        });
        this.dom = new JSDOM(PAGE, { url: ORIGIN + '/' + (options.hash || ''), runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: virtualConsole });
        const window = this.window = this.dom.window;
        this.document = window.document;
        window.addEventListener('error', (event) => { this.problems.push(event.error || new Error(String(event.message))); });

        // What a browser has and jsdom does not.
        window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
        const dashboard = this;
        window.EventSource = class {
            constructor(address) {
                this.url = String(address);
                this.readyState = 0;
                this.handlers = {};
                dashboard.streams.push(this);
                window.setTimeout(() => {
                    if (this.readyState === 2) return;
                    this.readyState = 1;
                    if (this.onopen) this.onopen();
                }, 0);
            }
            addEventListener(name, handler) { this.handlers[name] = handler; }
            close() { this.readyState = 2; }
        };
        window.EventSource.CONNECTING = 0;
        window.EventSource.OPEN = 1;
        window.EventSource.CLOSED = 2;
        window.fetch = (address, init) => this.answer(address, init || {});
        if (options.before) options.before(window);     // what a test needs in the browser before the script runs

        window.eval(SCRIPT);
    }

    /* The server's side: an answer from the recorded data, and a note of what was asked. */
    async answer(address, init) {
        const url = new URL(String(address), ORIGIN);
        const method = init.method || 'GET';
        const body = init.body ? JSON.parse(init.body) : undefined;
        const instance = url.searchParams.get('instance') || '';
        this.requests.push({ method: method, path: url.pathname, instance: instance || (body && body.instance) || '', span: url.searchParams.get('span') || '', body: body });
        let data;
        if (this.slow[url.pathname]) await pause(this.slow[url.pathname]);
        const failure = this.failing[method + ' ' + url.pathname] || this.failing[url.pathname];
        if (failure) return { ok: false, status: failure[0], json: async () => ({ error: failure[1] }) };
        if (method === 'POST') {
            data = this.posts[url.pathname] || { ok: true };
        } else {
            data = this.answers[url.pathname + (instance ? '?instance=' + instance : '')];
            if (data === undefined) data = this.answers[url.pathname];
            if (data === undefined && url.pathname === '/api/check-name') data = { found: true, name: url.searchParams.get('name') };
            if (data === undefined) {
                this.problems.push(new Error('the page asked for ' + url.pathname + url.search + ', and the recorded data has no answer to that'));
                data = {};
            }
        }
        const copy = JSON.parse(JSON.stringify(data));
        return { ok: true, status: 200, json: async () => copy };
    }

    text() { return this.document.body.textContent; }

    says(words, where) {
        assert.ok(this.text().includes(words), (where || 'the page') + ' does not say "' + words + '"');
    }

    /* The live connection the page opened last, and something arriving on it. */
    push(name, data) {
        const stream = this.streams[this.streams.length - 1];
        assert.ok(stream, 'the page has not opened its live connection');
        assert.ok(stream.handlers[name], 'the page does not listen for "' + name + '"');
        stream.handlers[name]({ data: JSON.stringify(data) });
    }

    button(label, within) {
        const buttons = Array.from((within || this.document).querySelectorAll('button, a.btn'));
        return buttons.find((entry) => entry.textContent.trim() === label) || null;
    }

    async press(label, within) {
        const found = this.button(label, within);
        assert.ok(found, 'there is no button "' + label + '"');
        found.click();
        await pause();
    }

    /* Open a page: one of the top row, or of the small row below it. */
    async open(label) {
        const buttons = Array.from(this.document.querySelectorAll('button.tab, button.subtab'));
        const found = buttons.find((entry) => entry.textContent.trim() === label);
        assert.ok(found, 'there is no page "' + label + '" to open (there are: ' + buttons.map((entry) => entry.textContent.trim()).join(', ') + ')');
        found.click();
        await pause(60);        // what the page then loads by itself
    }

    posted() {
        return this.requests.filter((request) => request.method === 'POST');
    }

    /* Nothing went wrong anywhere, as far as anybody can tell. */
    check(where) {
        const found = this.problems.splice(0).concat(astray.splice(0));
        assert.deepStrictEqual(found.map((problem) => (problem && problem.stack) || String(problem)), [], 'the script failed' + (where ? ' on ' + where : ''));
    }

    close() {
        this.window.close();
    }
}

async function start(set, options) {
    const dashboard = new Dashboard(set, options);
    await pause(80);        // is anybody signed in, the state, the first drawing
    return dashboard;
}

async function withDashboard(set, options, run) {
    const dashboard = await start(set, options);
    try {
        await run(dashboard);
        dashboard.check();
    } finally {
        dashboard.close();
    }
}

// Every page there is, in an order in which each can be reached, with words that are on it
// when it has drawn what the recorded data holds.
const PAGES = [
    ['Overview', ['Purse', 'On auction', 'Total', 'Flipping time', 'Per hour', 'Inventory', 'Recent flips', 'Hyperion']],
    ['Nodes', ['Add a node', 'Nodes cannot reach this server yet']],
    ['Items', ['Auction house', 'Relist expired', 'Collect sold (1)', 'Treecapitator', 'Sell regularly']],
    ['Liquidate', ['In the purse', 'Still to come', 'End value', 'Sell inventory', 'Stop at', 'Start selling out']],
    ['Statistics', ['Bought today', 'Profit', 'Flips per day', 'Worth over time']],
    ['Network', ['What holds the bot back', 'Ping to Hypixel', 'TPM memory', 'Machine load', 'MB of memory']],
    ['Leaderboard', ['All time', 'With a profit', 'Time to sell', 'Most profitable flips', 'Terminator', 'Most flipped']],
    ['Console', ['TPM console', 'Quick commands:']],
    ['Screenshots', ['Take screenshot', 'Library', 'Asked for', 'Auction House', 'Purse:', 'Menus, for the checks']],
    ['Settings', ['Scheduler settings', 'Planned restart every', 'Restart when not flipping for', 'Restart when TPM holds more than (MB)', 'Reaching the dashboard', 'Passkeys',
        'Public report', 'Share the report', 'About nijasc-tpm']],
    ['Accounts', ['Every account is a bot of its own', 'Minecraft account', 'Coflnet account']],
    ['TPM config', ['Save and restart TPM']],
    ['Coflnet', ['Flip settings', 'Premium Plus', 'Plans', 'Read from Coflnet']],
    ['Danger zone', ['Reset data', 'Statistics', 'Worth and flipping time', 'Network measurements', 'Screenshots', 'Reset everything', 'Reset all data']],
];

test('with one account every page draws, and draws again as news comes in', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        dashboard.says('Notch', 'the first page');
        for (const [label, words] of PAGES) {
            await dashboard.open(label);
            for (const expected of words) dashboard.says(expected, 'the page "' + label + '"');
            dashboard.check('the page "' + label + '"');
            // the live connection: the state every two seconds, and what TPM prints
            dashboard.push('state', ANSWERS.one['/api/state']);
            dashboard.push('lines', ['\u001b[92mNotch logged in!\u001b[0m', 'a plain line']);
            await pause();
            dashboard.check('the page "' + label + '" when the state arrives again');
        }
    });
});

test('what TPM prints shows up in the console, in order', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Console');
        dashboard.push('backlog', ['first line', '\u001b[91mred line\u001b[0m']);
        dashboard.push('lines', ['second line']);
        const lines = Array.from(dashboard.document.querySelectorAll('#console > div')).map((entry) => entry.textContent);
        assert.deepStrictEqual(lines, ['first line', 'red line', 'second line']);
        assert.strictEqual(dashboard.document.querySelector('#console .a91').textContent, 'red line');
    });
});

test('a button asks first and then tells the server', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.press('Restart');
        dashboard.says('Restart TPM now?');
        assert.deepStrictEqual(dashboard.posted(), []);                 // nothing happened yet
        await dashboard.press('Restart', dashboard.document.querySelector('.dialog'));
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.action]), [['/api/action', 'restart']]);
        assert.strictEqual(dashboard.document.querySelector('.dialog'), null);
    });
});

test('a fresh install is met with the set-up steps', async () => {
    await withDashboard('fresh', {}, async (dashboard) => {
        dashboard.says('Set up your bot');
        dashboard.says('Which Minecraft account should the bot play on?');
        assert.strictEqual(dashboard.document.querySelector('button.tab'), null);       // no pages before there is a bot
    });
});

test('nobody signed in: the sign-in form and nothing else', async () => {
    const answers = { '/api/session': { authenticated: false, password_set: true, version: '' } };
    await withDashboard('one', { answers: answers }, async (dashboard) => {
        dashboard.says('Sign in to manage your TPM bot.');
        assert.ok(dashboard.document.querySelector('input[type="password"]'));
        assert.deepStrictEqual(dashboard.requests.map((request) => request.path), ['/api/session']);
        assert.strictEqual(dashboard.streams.length, 0);
    });
});

// A stand-in for the phone or security key behind WebAuthn's two calls. It answers with fixed
// bytes and keeps what it was asked; "refuses" makes it behave like somebody pressing Cancel.
function passkeyDevice(window, device) {
    const bytes = (text) => Uint8Array.from(Buffer.from(text)).buffer;
    const call = (kind, answer) => async (options) => {
        device.asked.push([kind, options.publicKey]);
        if (device.refuses) throw Object.assign(new Error('The operation either timed out or was not allowed.'), { name: 'NotAllowedError' });
        return answer;
    };
    window.PublicKeyCredential = function PublicKeyCredential() {};
    Object.defineProperty(window.navigator, 'credentials', { configurable: true, value: {
        create: call('create', { rawId: bytes('new-key'), response: { clientDataJSON: bytes('client data'), attestationObject: bytes('what was made') } }),
        get: call('get', { rawId: bytes('key-one'), response: { clientDataJSON: bytes('client data'), authenticatorData: bytes('device data'), signature: bytes('signed') } }),
    } });
}
const asText = (text) => Buffer.from(text).toString('base64url');
const fromBytes = (bytes) => Buffer.from(Array.from(new Uint8Array(bytes))).toString();

test('a passkey signs in where one was added, and the form says when none was used', async () => {
    const signedOut = { authenticated: false, password_set: true, passkey: true, version: '' };
    const login = { publicKey: { challenge: 'AAEC', rpId: 'tpm.example', timeout: 180000, userVerification: 'required', allowCredentials: [{ type: 'public-key', id: asText('key-one') }] } };
    const device = { asked: [], refuses: true };
    await withDashboard('one', { answers: { '/api/session': signedOut }, posts: { '/api/passkey/options': login }, before: (window) => passkeyDevice(window, device) }, async (dashboard) => {
        const withKey = dashboard.button('Sign in with a passkey');
        assert.ok(withKey, 'the sign-in form does not offer the passkey');
        // cancelled on the device: the form says so and can be used again
        withKey.click();
        await pause(60);
        dashboard.says('No passkey was used');
        assert.strictEqual(withKey.disabled, false);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.path), ['/api/passkey/options']);
        // the device answers: what it is asked are bytes, and its answer goes to the server as text
        device.refuses = false;
        device.asked.length = 0;
        dashboard.requests.length = 0;
        dashboard.answers['/api/session'] = ANSWERS.one['/api/session'];        // the server lets it in
        withKey.click();
        await pause(150);
        assert.strictEqual(device.asked.length, 1);
        const [kind, asked] = device.asked[0];
        assert.strictEqual(kind, 'get');
        assert.deepStrictEqual(Array.from(new Uint8Array(asked.challenge)), [0, 1, 2]);
        assert.deepStrictEqual([asked.rpId, asked.userVerification, asked.allowCredentials.length, fromBytes(asked.allowCredentials[0].id)], ['tpm.example', 'required', 1, 'key-one']);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [
            ['/api/passkey/options', { for: 'login' }],
            ['/api/passkey/login', { id: asText('key-one'), client: asText('client data'), device: asText('device data'), signature: asText('signed') }]]);
        dashboard.says('Notch', 'the dashboard after the sign-in');
        assert.strictEqual(dashboard.document.querySelector('input[type="password"]'), null);
    });
    // the server does not take it: its words are shown, and the form stays
    await withDashboard('one', { answers: { '/api/session': signedOut }, posts: { '/api/passkey/options': login }, failing: { '/api/passkey/login': [401, 'That passkey is not known here.'] },
        before: (window) => passkeyDevice(window, { asked: [] }) }, async (dashboard) => {
        await dashboard.press('Sign in with a passkey');
        await pause(60);
        dashboard.says('That passkey is not known here.');
        assert.ok(dashboard.document.querySelector('input[type="password"]'), 'the sign-in form is gone');
    });
    // no passkey was added, or the browser knows none: only the password
    await withDashboard('one', { answers: { '/api/session': Object.assign({}, signedOut, { passkey: false }) }, before: (window) => passkeyDevice(window, { asked: [] }) }, async (dashboard) => {
        assert.strictEqual(dashboard.button('Sign in with a passkey'), null);
    });
    await withDashboard('one', { answers: { '/api/session': signedOut } }, async (dashboard) => {
        assert.strictEqual(dashboard.button('Sign in with a passkey'), null);
        assert.ok(dashboard.document.querySelector('input[type="password"]'));
    });
});

test('passkeys are added with the password and removed after a yes, under Settings', async () => {
    const one = { id: asText('key-one'), name: 'My phone', origin: ORIGIN, added: 1800000000, used: null };
    const adding = { publicKey: { challenge: 'AAEC', timeout: 180000, rp: { id: 'tpm.example', name: 'nijasc-tpm' }, user: { id: asText('the owner'), name: 'dashboard', displayName: 'nijasc-tpm dashboard' },
        pubKeyCredParams: [{ type: 'public-key', alg: -7 }, { type: 'public-key', alg: -257 }], authenticatorSelection: { residentKey: 'preferred', userVerification: 'required' },
        attestation: 'none', excludeCredentials: [{ type: 'public-key', id: one.id }] } };
    const device = { asked: [] };
    const posts = { '/api/passkey/options': adding };
    await withDashboard('one', { answers: { '/api/passkeys': { limit: 10, passkeys: [one] } }, posts: posts, before: (window) => passkeyDevice(window, device) }, async (dashboard) => {
        await dashboard.open('Settings');
        const card = () => Array.from(dashboard.document.querySelectorAll('.card')).find((box) => box.querySelector('.card-title') && box.querySelector('.card-title').textContent === 'Passkeys');
        const dialog = () => dashboard.document.querySelector('.dialog');
        assert.ok(card(), 'Settings has no card for passkeys');
        assert.ok(card().textContent.includes('My phone') && card().textContent.includes('not used yet'), card().textContent);
        // adding one: a name, the password, then the device
        await dashboard.press('Add a passkey', card());
        assert.ok(dialog().querySelector('input[type="password"]'), 'the dialog does not ask for the password');
        await dashboard.press('Continue', dialog());
        await pause(40);
        assert.deepStrictEqual(dashboard.posted(), [], 'something was sent without the password');
        await dashboard.press('Add a passkey', card());
        dialog().querySelector('input[aria-label="Name of the passkey"]').value = 'Laptop';
        dialog().querySelector('input[type="password"]').value = 'correct horse';
        await dashboard.press('Continue', dialog());
        await pause(150);
        const [kind, asked] = device.asked[0];
        assert.strictEqual(kind, 'create');
        assert.deepStrictEqual([fromBytes(asked.user.id), Array.from(new Uint8Array(asked.challenge)), fromBytes(asked.excludeCredentials[0].id), asked.rp.id, asked.attestation],
            ['the owner', [0, 1, 2], 'key-one', 'tpm.example', 'none']);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [
            ['/api/passkey/options', { for: 'add', password: 'correct horse' }],
            ['/api/passkey/add', { name: 'Laptop', client: asText('client data'), attestation: asText('what was made') }]]);
        dashboard.says('The passkey was added');
        // removing one asks first
        dashboard.requests.length = 0;
        card().querySelector('button[aria-label="Remove the passkey My phone"]').click();
        await pause(30);
        await dashboard.press('Cancel', dialog());
        assert.deepStrictEqual(dashboard.posted(), []);
        card().querySelector('button[aria-label="Remove the passkey My phone"]').click();
        await pause(30);
        await dashboard.press('Remove', dialog());
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [['/api/passkey/remove', { id: one.id }]]);
    });
    // the password was wrong: said, and the button can be pressed again
    await withDashboard('one', { failing: { '/api/passkey/options': [403, 'Wrong password.'] }, before: (window) => passkeyDevice(window, { asked: [] }) }, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.press('Add a passkey');
        dashboard.document.querySelector('.dialog input[type="password"]').value = 'not it';
        await dashboard.press('Continue', dashboard.document.querySelector('.dialog'));
        await pause(80);
        dashboard.says('Wrong password.');
        assert.strictEqual(dashboard.button('Add a passkey').disabled, false);
    });
    // a browser without passkeys: the card says where they can be had, and offers nothing to press
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Settings');
        dashboard.says('No passkey yet. The password is the only way in.');
        dashboard.says('Passkeys need https and an address that is a name');
        assert.strictEqual(dashboard.button('Add a passkey').disabled, true);
    });
});

test('the first page says how long the bot flipped and what an hour of it earned', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        const told = ANSWERS.one['/api/flipping'];
        assert.ok(told.per_hour !== null && told.points.length >= 2, 'the recorded data has no flipping to show');
        const card = Array.from(dashboard.document.querySelectorAll('.card')).find((entry) => entry.textContent.includes('Flipping time'));
        assert.ok(card, 'there is no flipping card');
        for (const words of ['Flipping time', 'flipping right now', 'Profit', 'Per hour', 'of flipping', 'Today', '7 days', '30 days']) {
            assert.ok(card.textContent.includes(words), 'the flipping card does not say "' + words + '"');
        }
        // the line of the worth, with its start and its end marked
        assert.ok(card.querySelector('svg.linechart path.series-line'), 'the flipping card has no line');
        assert.strictEqual(card.querySelectorAll('svg.linechart circle.dot').length >= 2, true);
        // the labels of the axis end where the chart begins, with room for all of their letters
        const labels = Array.from(card.querySelectorAll('svg.linechart text.axis-text')).filter((label) => label.getAttribute('text-anchor') === 'end').slice(0, 3);
        assert.strictEqual(labels.length, 3);
        for (const label of labels) {
            assert.ok(Number(label.getAttribute('x')) - 7 * label.textContent.length >= 0, 'the label "' + label.textContent + '" is cut off');
        }
        // another period is asked for and drawn
        dashboard.requests.length = 0;
        await dashboard.press('7 days', card);
        await pause(60);
        assert.ok(dashboard.requests.some((request) => request.path === '/api/flipping' && request.span === '7d'), JSON.stringify(dashboard.requests));
        dashboard.says('Flipping time');
    });
});

test('a picture of the screen is drawn the way the game lays it out, and the library leads to the others', async () => {
    const taken = Object.assign({}, ANSWERS.one['/api/screens'], { ok: true, shot: ANSWERS.one['/api/screens'].newest });
    await withDashboard('one', { posts: { '/api/screens': taken } }, async (dashboard) => {
        await dashboard.open('Console');
        await dashboard.open('Screenshots');
        const screen = dashboard.document.querySelector('.mc-screen');
        assert.ok(screen, 'no screen is drawn');
        // the scoreboard with the game's colours, the chat, the open menu and the hotbar
        assert.ok(screen.querySelector('.mc-board').textContent.includes('SKYBLOCK'));
        assert.ok(screen.querySelector('.mc-board .mc-6'), 'the scoreboard has lost its colours');
        assert.ok(screen.querySelector('.mc-chat').textContent.includes('Someone: hello'));
        assert.strictEqual(screen.querySelector('.mc-window-title').textContent, 'Auction House');
        assert.strictEqual(screen.querySelectorAll('.mc-window .mc-slot').length, 54);
        assert.strictEqual(screen.querySelectorAll('.mc-hotbar .mc-slot').length, 9);
        assert.strictEqual(screen.querySelectorAll('.mc-hotbar .mc-slot.held').length, 1);
        assert.ok(!screen.textContent.includes('\u00a7'), 'a colour code is shown as text');
        // the library: one button per picture, newest first, the one shown marked
        const shots = Array.from(dashboard.document.querySelectorAll('button.shot'));
        assert.strictEqual(shots.length, ANSWERS.one['/api/screens'].shots.length);
        assert.strictEqual(shots[0].getAttribute('aria-pressed'), 'true');
        dashboard.requests.length = 0;
        shots[shots.length - 1].click();
        await pause(60);
        assert.ok(dashboard.requests.some((request) => request.path === '/api/screen'), 'the older picture was not asked for');
        dashboard.says('Automatic');
        // the button takes one now
        await dashboard.press('Take screenshot');
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.action]), [['/api/screens', 'take']]);
        dashboard.says('Asked for');
    });
});

test('selling out is put together on its page, started after a yes, and ended with "Flip again"', async () => {
    const idle = ANSWERS.one['/api/liquidation'];
    const row = idle.accounts[0];
    assert.ok(row.inventory_value > 0 && row.auctions > 0 && row.items.length > 0, 'the recorded account has nothing to sell out');
    // what the server answers once it runs: the account takes part, without its inventory, and is on hold
    const running = JSON.parse(JSON.stringify(idle));
    Object.assign(running, { ok: true, state: 'running', target: 500000000, purse_at_start: row.purse, started: 1800000000,
        events: [{ t: 1800000000, account: 'Notch', text: 'stopped buying' }, { t: 1800000000, account: '', text: 'Started' }] });
    Object.assign(running.accounts[0], { part: true, inventory: false, hold: true });
    await withDashboard('one', { posts: { '/api/liquidation': running } }, async (dashboard) => {
        // the Overview has the button, and it leads to the page
        await dashboard.press('Liquidate');
        await pause(60);
        const tile = (label) => Array.from(dashboard.document.querySelectorAll('.card.stat')).find((entry) => entry.querySelector('.stat-label').textContent === label);
        const value = (label) => tile(label).querySelector('.stat-value').getAttribute('title');
        const coins = (n) => Number(n).toLocaleString('en-US') + ' coins';
        // the estimate: the purse, what is still to come, and the two together
        assert.strictEqual(value('In the purse'), coins(row.purse));
        assert.ok(value('Still to come').startsWith(coins(row.auctions + row.bids + row.inventory_value)), value('Still to come'));
        assert.strictEqual(value('End value'), coins(row.purse + row.auctions + row.bids + row.inventory_value));
        // the inventory is there to look at: every item of it, and nothing that could be pressed
        const cells = dashboard.document.querySelectorAll('.liq-inv .inv-cell');
        assert.strictEqual(cells.length, row.items.length);
        assert.strictEqual(dashboard.document.querySelectorAll('.liq-inv button').length, 0);
        // without the inventory the end value is the purse and the auctions
        dashboard.document.querySelector('button[aria-label="Sell the inventory of Notch"]').click();
        await pause(30);
        assert.strictEqual(value('End value'), coins(row.purse + row.auctions + row.bids));
        assert.ok(dashboard.document.querySelector('.liq-inv.off'), 'the inventory does not look switched off');
        // an amount: how it may be written, and what the page says to it
        const type = async (text) => {
            const field = dashboard.document.querySelector('input[aria-label="Stop when the purses hold this many coins"]');
            field.value = text;
            field.dispatchEvent(new dashboard.window.Event('input', { bubbles: true }));
            field.dispatchEvent(new dashboard.window.Event('change', { bubbles: true }));
            await pause(30);
        };
        const start = () => dashboard.button('Start selling out');
        await type('lots');
        dashboard.says('Write it like 500m, 1.5b or 250000000.');
        assert.strictEqual(start().disabled, true);
        await type('5m');
        dashboard.says('The purses hold that already.');
        assert.strictEqual(start().disabled, true);
        await type('0.5b');
        dashboard.says('Stops when the purses hold 500,000,000 coins.');
        assert.strictEqual(start().disabled, false);
        assert.strictEqual(value('Stops at'), coins(500000000));
        // starting asks first
        assert.deepStrictEqual(dashboard.posted(), []);
        start().click();
        await pause(30);
        const dialog = dashboard.document.querySelector('.dialog');
        assert.ok(dialog.textContent.includes('Notch (without its inventory) stops buying at once'), dialog.textContent);
        assert.ok(dialog.textContent.includes('500,000,000 coins'), dialog.textContent);
        await dashboard.press('Start', dialog);
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'start', accounts: { main: { inventory: false } }, target: 500000000 }]);
        // while it runs: how far it is, what was done, and the way out
        for (const words of ['Selling out', 'Until the purses hold 500,000,000 coins', 'On hold', 'What was done', 'stopped buying', 'Flip again']) dashboard.says(words, 'the running liquidation');
        assert.ok(dashboard.document.querySelector('.liq-progress [role="progressbar"]'), 'there is no progress bar');
        assert.strictEqual(dashboard.button('Start selling out'), null);
        // the inventory switch still works, and goes to the server at once
        dashboard.requests.length = 0;
        dashboard.document.querySelector('button[aria-label="Sell the inventory of Notch"]').click();
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'start', accounts: { main: { inventory: true } }, target: 500000000 }]);
        dashboard.requests.length = 0;
        await dashboard.press('Flip again');
        await pause(30);
        await dashboard.press('Flip again', dashboard.document.querySelector('.dialog'));
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'end' }]);
        // the first page says so while accounts sell out, and when they are done
        await dashboard.open('Overview');
        const state = JSON.parse(JSON.stringify(ANSWERS.one['/api/state']));
        state.liquidation = { state: 'running', reason: '' };
        state.instances[0].hold = true;
        dashboard.push('state', state);
        await pause(40);
        dashboard.says('The accounts that take part buy nothing and sell what they hold.');
        dashboard.says('On hold');
        state.liquidation = { state: 'done', reason: 'target' };
        dashboard.push('state', state);
        await pause(40);
        dashboard.says('Sold out: the amount is reached');
        // on hold while nothing sells out (a plan that is gone): the first page offers the way out
        state.liquidation = { state: 'idle', reason: '' };
        dashboard.push('state', state);
        await pause(40);
        dashboard.says('Notch is on hold');
        dashboard.requests.length = 0;
        await dashboard.press('Buy again');
        await pause(40);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'release', instance: 'main' }]);
        state.instances[0].hold = false;
        dashboard.push('state', state);
        await pause(40);
        assert.ok(!dashboard.text().includes('is on hold'), 'the hold is still announced after it was lifted');
    });
});

test('how an amount of coins may be written', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Items');
        await dashboard.open('Liquidate');
        const field = () => dashboard.document.querySelector('input[aria-label="Stop when the purses hold this many coins"]');
        const said = async (text) => {
            field().value = text;
            field().dispatchEvent(new dashboard.window.Event('input', { bubbles: true }));
            await pause(10);
            return field().parentNode.querySelector('span').textContent;
        };
        for (const [text, coins] of [['500m', '500,000,000'], ['1.5b', '1,500,000,000'], ['1,5B', '1,500,000,000'], ['250000000', '250,000,000'],
            ['250,000,000', '250,000,000'], ['250.000.000', '250,000,000'], [' 900 m ', '900,000,000'], ['750000k', '750,000,000']]) {
            assert.strictEqual(await said(text), 'Stops when the purses hold ' + coins + ' coins.', text);
        }
        for (const text of ['lots', '5x', '-5m', '1e9', 'm', '1.2.3b']) assert.strictEqual(await said(text), 'Write it like 500m, 1.5b or 250000000.', text);
        // thousands in groups of three, with or without a letter behind them (all above what the purse holds:
        // below it the page says "The purses hold that already.")
        for (const [text, coins] of [['1,250,000k', '1,250,000,000'], ['1.250.000k', '1,250,000,000'], ['2,25b', '2,250,000,000'], ['1.25b', '1,250,000,000'],
            ['1,250,000,000', '1,250,000,000']]) {
            assert.strictEqual(await said(text), 'Stops when the purses hold ' + coins + ' coins.', text);
        }
        // "1,500k" can be a thousand and a half or one and a half: an amount of coins is asked for again, not guessed
        for (const text of ['1,500k', '1.500b', '2,250m', '1.5', '12,34', '1,2345']) assert.strictEqual(await said(text), 'Write it like 500m, 1.5b or 250000000.', text);
        assert.strictEqual(await said(''), 'Until everything is sold.');
        assert.strictEqual(await said('   '), 'Until everything is sold.');
    });
});

test('an account without a booster cookie says "Action required", and one that runs out soon says when', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        assert.ok(!dashboard.text().includes('Action required'), 'an account with a cookie asks for action');
        const state = JSON.parse(JSON.stringify(ANSWERS.one['/api/state']));
        // the cookie has run out
        state.instances[0].cookies = [{ name: 'Notch', active: false, ends: null }];
        dashboard.push('state', state);
        await pause(40);
        dashboard.says('Action required: Notch has no booster cookie');
        dashboard.says('Buy a booster cookie in the game and eat it, then restart the bot.');
        assert.ok(Array.from(dashboard.document.querySelectorAll('.hero .badge')).some((badge) => badge.textContent === 'Action required'), 'the account has no badge');
        // one is active and has a day left: no alarm, but the account says when it ends
        state.instances[0].cookies = [{ name: 'Notch', active: true, ends: Math.round(Date.now() / 1000) + 30 * 3600 }];
        dashboard.push('state', state);
        await pause(40);
        assert.ok(!dashboard.text().includes('Action required'));
        dashboard.says('cookie ends in 1d');
        // plenty of time, or nothing known: nothing is said
        state.instances[0].cookies = [{ name: 'Notch', active: true, ends: Math.round(Date.now() / 1000) + 5 * 86400 }];
        dashboard.push('state', state);
        await pause(40);
        assert.ok(!dashboard.text().includes('cookie ends'));
        state.instances[0].cookies = [{ name: 'Notch', active: null, ends: null }];
        dashboard.push('state', state);
        await pause(40);
        assert.ok(!dashboard.text().includes('Action required') && !dashboard.text().includes('cookie ends'));
    });
    await withDashboard('two', {}, async (dashboard) => {
        const state = JSON.parse(JSON.stringify(ANSWERS.two['/api/state']));
        state.instances[1].cookies = [{ name: 'Steve', active: false, ends: null }];
        dashboard.push('state', state);
        await pause(40);
        dashboard.says('Action required: Steve has no booster cookie');
        const rows = Array.from(dashboard.document.querySelectorAll('.account-row'));
        assert.deepStrictEqual(rows.map((row) => row.textContent.includes('Action required')), [false, true]);
        // TPM learns of a new cookie when it starts: the alert restarts that bot, and only that one
        const alert = Array.from(dashboard.document.querySelectorAll('.alert')).find((box) => box.textContent.includes('no booster cookie'));
        Array.from(alert.querySelectorAll('button')).find((entry) => entry.textContent.trim() === 'Restart').click();
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'restart', instance: state.instances[1].id }]);
    });
});

test('an account says where it is in the game: its island, the hub, a lobby, limbo', async () => {
    await withDashboard('two', {}, async (dashboard) => {
        const rows = () => Array.from(dashboard.document.querySelectorAll('.account-row'));
        const places = (row) => Array.from(row.querySelectorAll('.place')).map((place) => place.textContent);
        // the recorded data has Notch on its island; Steve waits for his sign-in and is nowhere
        assert.deepStrictEqual(rows().map(places), [['Private Island'], []]);
        assert.strictEqual(rows()[0].querySelector('.place.away'), null);
        const state = JSON.parse(JSON.stringify(ANSWERS.two['/api/state']));
        // sent to limbo: set apart, and the tooltip says what that means
        state.instances[0].locations = [{ name: 'Notch', kind: 'limbo', label: 'Limbo', area: '' }];
        dashboard.push('state', state);
        await pause(40);
        assert.deepStrictEqual(rows().map(places), [['Limbo'], []]);
        const limbo = rows()[0].querySelector('.place.away');
        assert.ok(limbo, 'limbo is not set apart from the places where the bot flips');
        assert.ok(limbo.title.includes('In limbo'), limbo.title);
        // in the hub: the tooltip has what the scoreboard itself says
        state.instances[0].locations = [{ name: 'Notch', kind: 'hub', label: 'Hub', area: 'Village' }];
        dashboard.push('state', state);
        await pause(40);
        const hub = rows()[0].querySelector('.place');
        assert.deepStrictEqual([hub.textContent, hub.title, hub.classList.contains('away')], ['Hub', 'In the hub (Village)', false]);
        // a bot that plays several accounts says whose place is which
        state.instances[0].locations = [{ name: 'Notch', kind: 'island', label: 'Private Island', area: 'Your Island' }, { name: 'Alex', kind: 'lobby', label: 'Lobby', area: '' }];
        dashboard.push('state', state);
        await pause(40);
        assert.deepStrictEqual(rows().map(places), [['Notch: Private Island', 'Alex: Lobby'], []]);
        // nothing is known: nothing is said
        state.instances[0].locations = [];
        dashboard.push('state', state);
        await pause(40);
        assert.deepStrictEqual(rows().map(places), [[], []]);
    });
    // one account: the same, in the line under its name
    await withDashboard('one', {}, async (dashboard) => {
        const place = () => dashboard.document.querySelector('.hero .place');
        assert.strictEqual(place().textContent, 'Private Island');
        const state = JSON.parse(JSON.stringify(ANSWERS.one['/api/state']));
        state.instances[0].locations = [{ name: 'Notch', kind: 'lobby', label: 'Lobby', area: '' }];
        dashboard.push('state', state);
        await pause(40);
        assert.deepStrictEqual([place().textContent, place().classList.contains('away')], ['Lobby', true]);
        state.instances[0].locations = [];
        dashboard.push('state', state);
        await pause(40);
        assert.strictEqual(place(), null);
    });
});

test('the Coflnet page says what became of the flips of the last hour, and why none was bought', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.open('Coflnet');
        const state = JSON.parse(JSON.stringify(ANSWERS.one['/api/state']));
        const card = () => Array.from(dashboard.document.querySelectorAll('.card')).find((box) => box.textContent.includes('Flips in the last'));
        const rows = () => {
            const found = {};
            for (const term of card().querySelectorAll('dt')) found[term.textContent] = term.nextElementSibling.textContent;
            return found;
        };
        const show = async (flow) => {
            state.status.flow = Object.assign({ offered: 0, blocked: 0, bought: 0, lost: 0, busy: 0, away: 0, poor: 0, minutes: 60 }, flow);
            dashboard.push('state', state);
            await pause(40);
        };
        // an hour of flipping: every count in a row, and the rare ones only where there are any
        await show({ offered: 40, blocked: 1350, bought: 3, lost: 30, busy: 4, poor: 1 });
        dashboard.says('Flips in the last hour');
        assert.deepStrictEqual(rows(), { 'Sent by Coflnet': '40', 'Blocked by your settings': '1,350', 'Bought': '3', 'Somebody else was faster': '30',
            'Came while the bot was busy': '4', 'Not enough coins': '1' });
        assert.strictEqual(card().querySelector('p'), null, 'something was bought: there is nothing to explain');
        // the scheduler started a quarter of an hour ago: the card says how much it counted
        await show({ offered: 2, bought: 1, minutes: 15 });
        dashboard.says('Flips in the last 15 minutes');
        assert.deepStrictEqual(Object.keys(rows()), ['Sent by Coflnet', 'Blocked by your settings', 'Bought', 'Somebody else was faster']);
        // nothing was bought: the card says what the numbers mean
        await show({ blocked: 500 });
        dashboard.says('your settings blocked every one of them');
        await show({});
        dashboard.says('Coflnet sent no flips');
        await show({ offered: 10, lost: 8 });
        dashboard.says('Others were faster');
        await show({ offered: 10, busy: 3, away: 3 });
        dashboard.says('Most flips came while the bot was doing something else');
        await show({ offered: 10, lost: 1, poor: 2 });
        dashboard.says('The purse was too small');
        // too early to say anything
        await show({ minutes: 5 });
        assert.strictEqual(card().querySelector('p'), null);
        await show({ minutes: 0 });
        dashboard.says('Counted from now on');
    });
});

test('what the server refuses is said, and the page shows what is and not what was asked for', async () => {
    await withDashboard('one', { failing: { 'POST /api/items': [409, 'Notch is not online right now.'] } }, async (dashboard) => {
        await dashboard.open('Items');
        const own = () => dashboard.document.querySelector('button[aria-label="Sell the inventory of Notch regularly"]');
        assert.strictEqual(own().getAttribute('aria-checked'), 'false');
        own().click();
        await pause(80);
        dashboard.says('Notch is not online right now.');
        assert.strictEqual(own().getAttribute('aria-checked'), 'false', 'the switch says on although the server refused');
        // and once the server takes it, it stays
        delete dashboard.failing['POST /api/items'];
        own().click();
        await pause(80);
        assert.strictEqual(dashboard.posted().length, 2);
    });
    // a settings page that cannot be loaded says so, and can be asked again
    await withDashboard('one', { failing: { '/api/account': [502, 'Bad gateway'] } }, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.open('Accounts');
        dashboard.says('This page could not be loaded.');
        assert.ok(!dashboard.document.getElementById('view').textContent.includes('Loading'), 'the page still says that something is coming');
        delete dashboard.failing['/api/account'];
        await dashboard.press('Try again');
        await pause(60);
        dashboard.says('Minecraft account');
    });
});

test('an account is only shown once the server has answered for it', async () => {
    await withDashboard('two', {}, async (dashboard) => {
        const choose = async (name) => {
            await dashboard.press(dashboard.document.querySelector('.switcher').textContent.trim());
            Array.from(dashboard.document.querySelectorAll('.menu.accounts button')).find((entry) => entry.textContent.includes(name)).click();
            await pause(80);
        };
        await choose('Notch');
        assert.strictEqual(dashboard.document.querySelector('.switcher').textContent.trim(), 'Notch');
        const streams = dashboard.streams.length;
        // the switch to Steve fails: the page stays Notch's, and so do its buttons
        dashboard.failing['/api/state'] = [502, 'Bad gateway'];
        await choose('Steve');
        delete dashboard.failing['/api/state'];
        dashboard.says('Bad gateway');
        assert.strictEqual(dashboard.document.querySelector('.switcher').textContent.trim(), 'Notch');
        assert.strictEqual(dashboard.streams.length, streams, 'a new live connection was opened for an account that is not shown');
        dashboard.requests.length = 0;
        await dashboard.press('Restart');
        await dashboard.press('Restart', dashboard.document.querySelector('.dialog'));
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'restart', instance: 'main' }]);
        // and it works when the server answers
        await choose('Steve');
        assert.strictEqual(dashboard.document.querySelector('.switcher').textContent.trim(), 'Steve');
        // ... with what belongs to Steve: nothing that was loaded for Notch is kept and shown under the new name
        assert.ok(dashboard.requests.some((request) => request.path === '/api/items' && request.instance === 'steve'),
            'the new account is shown with what was loaded for the other one');
    });
});

test('a session that ended shows the sign-in form once, and what is typed there stays', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        dashboard.failing['/api/items'] = [401, 'Please log in.'];
        dashboard.failing['/api/network'] = [401, 'Please log in.'];
        dashboard.slow['/api/network'] = 500;
        // a request is on its way (it takes half a second), and another one finds the session gone
        await dashboard.open('Statistics');
        await dashboard.open('Network');
        await dashboard.open('Items');
        const field = dashboard.document.querySelector('input[type="password"]');
        assert.ok(field, 'no sign-in form after the session ended');
        field.value = 'half-typed';
        // the first one comes back with the same answer: the form that is there stays, with what was typed
        await pause(600);
        assert.strictEqual(dashboard.document.querySelector('input[type="password"]'), field, 'the form was drawn anew');
        assert.strictEqual(field.value, 'half-typed');
        assert.strictEqual(dashboard.requests.filter((request) => request.path === '/api/network').length, 1);
    });
});

test('the console sends a line once and empties its field at once', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Console');
        const field = dashboard.document.querySelector('input[aria-label="Command"]');
        const form = field.closest('form');
        const enter = () => form.dispatchEvent(new dashboard.window.Event('submit', { bubbles: true, cancelable: true }));
        field.value = '/cofl ping';
        enter();
        assert.strictEqual(field.value, '', 'the field waits for the answer before it is emptied');
        field.value = 'typed meanwhile';
        await pause(40);
        assert.strictEqual(field.value, 'typed meanwhile');
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [['/api/send', { instance: 'main', text: '/cofl ping' }]]);
        // a line that was refused is put back into the field
        dashboard.failing['/api/send'] = [409, 'TPM is not running right now.'];
        field.value = '/stats';
        enter();
        await pause(40);
        dashboard.says('TPM is not running right now.');
        assert.strictEqual(field.value, '/stats');
    });
});

test('a dialog puts the keyboard where a slip costs nothing, and takes Enter and Escape', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        const dialog = () => dashboard.document.querySelector('.dialog');
        const key = (name, target) => (target || dashboard.document).dispatchEvent(new dashboard.window.KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
        // a restart: the cursor is on "Cancel", so that a second Enter on the button behind it is not the yes
        await dashboard.press('Restart');
        assert.strictEqual(dashboard.document.activeElement.textContent.trim(), 'Cancel');
        assert.strictEqual(dialog().getAttribute('aria-labelledby'), 'dialog-title');
        key('Escape');
        await pause(20);
        assert.strictEqual(dialog(), null);
        assert.deepStrictEqual(dashboard.posted(), []);
        // a dialog with a field: the cursor is in it, and Enter there goes on
        await dashboard.open('Settings');
        await dashboard.open('Danger zone');
        await dashboard.press('Reset all data');
        const password = dialog().querySelector('input[type="password"]');
        assert.strictEqual(dashboard.document.activeElement, password);
        password.value = 'correct horse';
        key('Enter', password);
        await pause(60);
        assert.strictEqual(dialog(), null);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.what, request.body.password]), [['/api/reset', 'all', 'correct horse']]);
    });
});

test('the theme button changes the colours and leaves the page as it is', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Console');
        const field = dashboard.document.querySelector('input[aria-label="Command"]');
        field.value = 'half a command';
        const before = dashboard.document.documentElement.dataset.theme;
        dashboard.document.querySelector('button[aria-label="Switch theme"]').click();
        await pause(20);
        assert.notStrictEqual(dashboard.document.documentElement.dataset.theme, before);
        assert.strictEqual(dashboard.document.querySelector('input[aria-label="Command"]'), field, 'the page was drawn anew');
        assert.strictEqual(field.value, 'half a command');
        assert.ok(dashboard.document.querySelector('button[aria-label="Switch theme"] svg'), 'the button lost its picture');
    });
});

test('the menus the bot recorded: one switch to record them, and one button to download them', async () => {
    const view = { files: 3, menus: [{ menu: 'auction-house', count: 1, newest: '20261206-153045' }, { menu: 'manage-auctions', count: 2, newest: '20261206-160000' }],
        wanted: [{ title: 'Auction House', seen: true }, { title: 'Manage Auctions', seen: true }, { title: 'Your Bids', seen: false }],
        recording: false, seconds_left: 0, online: true };
    const recording = Object.assign({}, view, { ok: true, recording: true, seconds_left: 1800 });
    await withDashboard('one', { answers: { '/api/menus': view }, posts: { '/api/menus': recording } }, async (dashboard) => {
        await dashboard.open('Console');
        await dashboard.open('Screenshots');
        const card = () => dashboard.document.getElementById('menus');
        assert.ok(card(), 'the page has no card for the recorded menus');
        assert.ok(card().textContent.includes('3 recordings of 2 menus. Still missing: Your Bids.'), card().textContent);
        assert.strictEqual(card().querySelector('a[download]').getAttribute('href'), '/api/menus.zip?instance=main');
        // one switch: the bot is told to write its menus down, and the card says for how long
        const record = card().querySelector('button[role="switch"]');
        assert.strictEqual(record.getAttribute('aria-checked'), 'false');
        record.click();
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [['/api/menus', { instance: 'main', action: 'record', on: true }]]);
        assert.strictEqual(card().querySelector('button[role="switch"]').getAttribute('aria-checked'), 'true');
        assert.ok(card().textContent.includes('On for another 30m 00s'), card().textContent);
    });
    // nothing recorded yet and the bot away: nothing to download, nothing to switch
    const nothing = Object.assign({}, view, { files: 0, menus: [], online: false, wanted: view.wanted.map((entry) => ({ title: entry.title, seen: false })) });
    await withDashboard('one', { answers: { '/api/menus': nothing } }, async (dashboard) => {
        await dashboard.open('Console');
        await dashboard.open('Screenshots');
        const card = dashboard.document.getElementById('menus');
        assert.ok(card.textContent.includes('Nothing recorded yet.') && card.textContent.includes('The bot is not online right now.'), card.textContent);
        assert.strictEqual(card.querySelector('a[download]'), null);
        assert.strictEqual(card.querySelector('button[role="switch"]').disabled, true);
    });
    // the server refuses: said, and the switch is back where it was
    await withDashboard('one', { answers: { '/api/menus': view }, failing: { 'POST /api/menus': [409, 'Notch is not online right now.'] } }, async (dashboard) => {
        await dashboard.open('Console');
        await dashboard.open('Screenshots');
        const record = dashboard.document.querySelector('#menus button[role="switch"]');
        record.click();
        await pause(60);
        dashboard.says('Notch is not online right now.');
        assert.strictEqual(record.getAttribute('aria-checked'), 'false');
    });
});

test('a total that is not of this moment says so', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        const total = () => Array.from(dashboard.document.querySelectorAll('.money .stat')).find((tile) => tile.textContent.includes('Total')).textContent;
        assert.ok(total().includes('purse + auctions'), total());
        const state = JSON.parse(JSON.stringify(ANSWERS.one['/api/state']));
        const own = state.status.money.per_account[0];
        // the bot went away an hour ago: the numbers are what it had then
        Object.assign(own, { live: false, at: Math.round(Date.now() / 1000) - 3600 });
        state.status.money.purse += 1;         // something on the tiles changes, so that they are drawn anew
        dashboard.push('state', state);
        await pause(40);
        assert.ok(/as of .+, not online/.test(total()), total());
        assert.ok(!total().includes('Notch'), 'one account: no need to say whose');
        // back, and the auctions were not looked at yet: the sum is short of them, and says so
        Object.assign(own, { live: true, at: null, auctions_known: false });
        state.status.money.purse += 1;
        dashboard.push('state', state);
        await pause(40);
        assert.ok(total().includes('auctions not read yet'), total());
    });
    await withDashboard('two', {}, async (dashboard) => {
        const total = () => Array.from(dashboard.document.querySelectorAll('.money .stat')).find((tile) => tile.textContent.includes('Total')).textContent;
        const state = JSON.parse(JSON.stringify(ANSWERS.two['/api/state']));
        state.totals.money.per_account = [{ name: 'Notch', purse: 5, total: 5, live: true, at: null, auctions_known: true },
            { name: 'Steve', purse: 7, total: 7, live: false, at: Math.round(Date.now() / 1000) - 3 * 86400, auctions_known: true }];
        dashboard.push('state', state);
        await pause(40);
        assert.ok(/Steve as of .+, not online/.test(total()), total());      // with several accounts: whose
    });
});

test('a step of the upkeep that keeps failing in the game is told on the first page', async () => {
    const trouble = [{ account: 'Notch', step: 'bids', times: 3, text: 'Could not look at the bids: "Some Menu" opened instead of the list of bids', at: 1800000000 }];
    for (const set of ['one', 'two']) {
        await withDashboard(set, {}, async (dashboard) => {
            assert.ok(!dashboard.text().includes('does not work for'), 'trouble is told where there is none');
            const state = JSON.parse(JSON.stringify(ANSWERS[set]['/api/state']));
            state.instances[0].trouble = trouble;
            dashboard.push('state', state);
            await pause(40);
            dashboard.says('Claiming bids does not work for Notch');
            dashboard.says('It failed 3 times in a row');
            dashboard.says('"Some Menu" opened instead of the list of bids');
            // it leads to where the bot's answers and the auctions are
            const alert = Array.from(dashboard.document.querySelectorAll('.alert')).find((box) => box.textContent.includes('does not work for'));
            Array.from(alert.querySelectorAll('button')).find((entry) => entry.textContent.trim() === 'Open Items').click();
            await pause(60);
            dashboard.says('Auction house');
            // it works again: the alert goes
            await dashboard.open('Overview');
            state.instances[0].trouble = [];
            dashboard.push('state', state);
            await pause(40);
            assert.ok(!dashboard.text().includes('does not work for'));
        });
    }
});

test('"Sell regularly" is switched for one account, and for all of them at once', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Items');
        const own = dashboard.document.querySelector('button[aria-label="Sell the inventory of Notch regularly"]');
        assert.ok(own, 'the inventory has no switch for selling it regularly');
        assert.strictEqual(own.getAttribute('aria-checked'), 'false');
        // one account: no switch "for all"
        assert.strictEqual(dashboard.document.querySelector('button[aria-label="Sell the inventory of every account regularly"]'), null);
        own.click();
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'regular', instance: 'main', on: true }]);
    });
    await withDashboard('two', {}, async (dashboard) => {
        await dashboard.open('Items');
        const all = dashboard.document.querySelector('button[aria-label="Sell the inventory of every account regularly"]');
        assert.ok(all, 'with several accounts there is no switch for all of them');
        dashboard.says('Sell regularly, all accounts');
        all.click();
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'regular', instance: 'all', on: true }]);
    });
});

test('the plans of Coflnet are read through the bot and moved between accounts', async () => {
    // what the bot hands back of Coflnet's answers (the same for both questions here)
    const told = { ok: true, default: 'Steve', uncovered: null,
        licenses: [{ id: 1, name: 'Alex', tier: 'Premium', left: '3 days', expired: false }, { id: null, name: 'Herobrine', tier: 'Premium', left: '', expired: true }],
        slots: [{ id: 12, tier: 'Premium Plus', until: '2027-01-01 21:08:00', own: true, assigned: 'a'.repeat(32), free: false, name: 'Notch' },
            { id: 13, tier: 'Premium', until: '2026-12-24 10:00:00', own: true, assigned: null, free: true, name: null },
            { id: null, tier: 'Premium', until: '2026-12-20 08:00:00', own: false, assigned: null, free: false, name: null }],
        said: ['Your default account is Steve', 'Your tier slots:'] };
    await withDashboard('two', { posts: { '/api/cofl': told } }, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.open('Coflnet');
        const card = () => Array.from(dashboard.document.querySelectorAll('.card')).find((entry) => entry.querySelector('.card-title') && entry.querySelector('.card-title').textContent === 'Plans');
        assert.ok(card(), 'there is no Plans card');
        await dashboard.press('Read from Coflnet', card());
        await pause(80);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.action, request.body.do]),
            [['/api/cofl', 'licenses', 'list'], ['/api/cofl', 'licenses', 'slots']]);
        // every account of this scheduler in a row, with how it is covered
        const rows = Array.from(card().querySelectorAll('.account-row'));
        assert.strictEqual(rows.length, 2);
        assert.ok(rows[0].textContent.includes('Notch') && rows[0].textContent.includes('Slot 12'), rows[0].textContent);
        assert.ok(rows[1].textContent.includes('Steve') && rows[1].textContent.includes('Account plan'), rows[1].textContent);
        // what is on no account here: the free slot, the foreign one, the licenses
        for (const words of ['Slot 13', 'free', 'managed by another Coflnet account', 'License 1', 'Alex', 'expired', 'What Coflnet answered', 'Your tier slots:']) {
            assert.ok(card().textContent.includes(words), 'the Plans card does not say "' + words + '"');
        }
        // moving the account plan asks first, then tells the bot
        dashboard.requests.length = 0;
        card().querySelector('button[aria-label="Use the account plan on Notch"]').click();
        await pause(30);
        const dialog = dashboard.document.querySelector('.dialog');
        assert.ok(dialog.textContent.includes('Steve loses it'), dialog.textContent);
        assert.deepStrictEqual(dashboard.posted(), []);
        await dashboard.press('Move it', dialog);
        await pause(80);
        const sent = dashboard.posted().map((request) => [request.body.do, request.body.name || request.body.number || '']);
        assert.deepStrictEqual(sent, [['default', 'Notch'], ['list', ''], ['slots', '']]);
        // a slot is released by its number
        dashboard.requests.length = 0;
        card().querySelector('button[aria-label="Release the slot of Notch"]').click();
        await pause(30);
        await dashboard.press('Release', dashboard.document.querySelector('.dialog'));
        await pause(80);
        assert.deepStrictEqual(dashboard.posted()[0].body, { action: 'licenses', do: 'release', number: 12, instance: dashboard.posted()[0].body.instance });
    });
});

test('one kind of data is reset after a yes, everything only with the password', async () => {
    await withDashboard('one', { posts: { '/api/reset': { ok: true, reset: ['stats'], instances: ['main'] } } }, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.open('Danger zone');
        const dialog = () => dashboard.document.querySelector('.dialog');
        // a single kind: asked once, and nothing happens on "Cancel"
        dashboard.document.querySelector('button[aria-label="Reset statistics"]').click();
        await pause(30);
        assert.ok(dialog().textContent.includes('Reset statistics?'), dialog().textContent);
        await dashboard.press('Cancel', dialog());
        await pause(30);
        assert.deepStrictEqual(dashboard.posted(), []);
        dashboard.document.querySelector('button[aria-label="Reset worth and flipping time"]').click();
        await pause(30);
        await dashboard.press('Reset', dialog());
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.what, request.body.instance]), [['/api/reset', 'worth', 'main']]);
        // everything: not without the password
        dashboard.requests.length = 0;
        await dashboard.press('Reset all data');
        await pause(30);
        assert.ok(dialog().querySelector('input[type="password"]'), 'the dialog does not ask for the password');
        await dashboard.press('Reset everything', dialog());
        await pause(60);
        assert.deepStrictEqual(dashboard.posted(), []);
        await dashboard.press('Reset all data');
        await pause(30);
        dialog().querySelector('input[type="password"]').value = 'correct horse';
        await dashboard.press('Reset everything', dialog());
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body.what, request.body.password]), [['/api/reset', 'all', 'correct horse']]);
    });
});

test('with one account nothing on the page speaks of several', async () => {
    await withDashboard('one', {}, async (dashboard) => {
        assert.strictEqual(dashboard.document.querySelector('.switcher'), null);
        assert.ok(!dashboard.text().includes('All accounts'));
        // and what the page asks is about the one account there is
        assert.ok(dashboard.requests.every((request) => request.instance === '' || request.instance === 'main'), JSON.stringify(dashboard.requests));
    });
});

test('with two accounts the first page is about both: the sums, and each in a row', async () => {
    await withDashboard('two', {}, async (dashboard) => {
        const switcher = dashboard.document.querySelector('.switcher');
        assert.ok(switcher, 'there is no account switch in the top bar');
        assert.strictEqual(switcher.textContent.trim(), 'All accounts');
        for (const words of ['Purse', 'On auction', 'Total', 'Flipping time', 'Accounts', 'Notch', 'Steve', 'Recent flips', 'worth', 'per hour']) dashboard.says(words, 'the page of all accounts');
        // what the account that waits needs is said with its name, and its code is there
        dashboard.says('Microsoft sign-in needed for Steve');
        dashboard.says('ABCD1234');
        const rows = Array.from(dashboard.document.querySelectorAll('.account-row'));
        assert.strictEqual(rows.length, 2);
        // each row shows the account's skin
        assert.deepStrictEqual(rows.map((row) => row.querySelector('img.head').getAttribute('src')),
            ['https://mc-heads.net/head/Notch/64', 'https://mc-heads.net/head/Steve/64']);
        assert.ok(rows[0].textContent.includes('Online'));
        assert.ok(rows[1].textContent.includes('Sign-in needed'));
        // the flips of both in one list, each with the head of who made it
        assert.ok(dashboard.document.querySelector('.table img.head.xs'));
        // a button in a row is for that account alone
        rows[0].querySelector('button[aria-label="Pause Notch"]').click();
        await pause();
        assert.deepStrictEqual(dashboard.posted().map((request) => [request.path, request.body]), [['/api/action', { action: 'pause', instance: 'main' }]]);
    });
});

test('with two accounts every page draws, for both together and for each alone', async () => {
    await withDashboard('two', {}, async (dashboard) => {
        for (const [label] of PAGES) {
            await dashboard.open(label);
            dashboard.push('state', ANSWERS.two['/api/state']);
            await pause();
            dashboard.check('the page "' + label + '" with two accounts');
        }
        // the pages that show a sum asked for everybody; the others for the first account
        const asked = (pathname) => dashboard.requests.filter((request) => request.path === pathname).map((request) => request.instance);
        assert.ok(asked('/api/items').includes('all'));
        assert.ok(asked('/api/worth').includes('all'));
        assert.ok(asked('/api/leaderboard').includes('all'));
        assert.deepStrictEqual(Array.from(new Set(asked('/api/network'))), ['main']);
        assert.deepStrictEqual(Array.from(new Set(asked('/api/tpm-config'))), ['main']);

        // choose the second account in the top bar: everything is then about it
        await dashboard.open('Overview');
        await dashboard.press('All accounts');
        const menu = dashboard.document.querySelector('.menu.accounts');
        assert.ok(menu, 'the list of accounts did not open');
        const choices = Array.from(menu.querySelectorAll('button')).map((entry) => entry.textContent.trim());
        assert.deepStrictEqual(choices.map((entry) => entry.replace(/(Online|Sign-in needed)$/, '')), ['All accounts', 'Notch', 'Steve', 'Add or remove accounts']);
        Array.from(menu.querySelectorAll('button')).find((entry) => entry.textContent.includes('Steve')).click();
        await pause(80);
        assert.strictEqual(dashboard.document.querySelector('.switcher').textContent.trim(), 'Steve');
        assert.ok(dashboard.streams[dashboard.streams.length - 1].url.endsWith('/api/stream?instance=steve'));
        dashboard.says('Microsoft sign-in needed');
        dashboard.says('ABCD1234');
        assert.strictEqual(dashboard.document.querySelector('.account-row'), null);      // one account: its own page
        dashboard.requests.length = 0;
        for (const [label] of PAGES) {
            await dashboard.open(label);
            dashboard.push('state', ANSWERS.two['/api/state?instance=steve']);
            await pause();
            dashboard.check('the page "' + label + '" of the second account');
        }
        // everything that is about an account was asked for this one ('' is what all accounts share: settings, tunnel)
        const others = dashboard.requests.filter((request) => request.instance !== 'steve' && request.instance !== '');
        assert.deepStrictEqual(others, [], 'something was asked for another account');
        assert.ok(dashboard.requests.some((request) => request.path === '/api/tpm-config' && request.instance === 'steve'));
        await dashboard.open('Console');
        dashboard.says('TPM console of Steve');
    });
});

// What the server says for a leaderboard with something to rank: three flips of two accounts,
// two items, and both accounts next to each other. (The recorded data has one sale.)
function boardAnswer(change) {
    const flip = (item, tag, paid, price, real, held, account, finder) => ({ t: 1796500000, item: item, tag: tag, auction: 'a'.repeat(32), paid: paid, price: price,
        real: real, held: held, finder: finder, who: account, account: account });
    const flips = [flip('Hyperion', 'HYPERION', 900000000, 1100000000, 178000000, 5400, 'Notch', 'SNIPER'),
        flip('Terminator', 'TERMINATOR', 500000000, 560000000, 48800000, 86400, 'Steve', 'FLIPPER'),
        flip('Juju Shortbow', 'JUJU_SHORTBOW', 30000000, 36000000, 5280000, 42, 'Notch', 'SNIPER')];
    const item = (name, tag, sold, profit, held, best) => ({ key: tag, tag: tag, name: name, sold: sold, profit: profit, held: held, best: best });
    const hyperion = item('Hyperion', 'HYPERION', 2, 180000000, 5000, 178000000), juju = item('Juju Shortbow', 'JUJU_SHORTBOW', 12, 40000000, 600, 5280000);
    return Object.assign({
        span: 'all', since: 1796400000, sold: 40, won: 31, profit: 250000000, paid: 2000000000, earned: 2300000000, held: 7200,
        flips: flips, quick: flips[2], best_day: { day: '2026-12-05', profit: 190000000, sold: 22 },
        most: [juju, hyperion], earning: [hyperion, juju], kinds: 9,
        accounts: [{ id: 'main', label: 'Notch', head: 'Notch', sold: 30, won: 25, profit: 200000000, paid: 1500000000, held: 6000, best: 178000000 },
            { id: 'steve', label: 'Steve', head: 'Steve', sold: 10, won: 6, profit: 50000000, paid: 500000000, held: 9000, best: 48800000 }],
    }, change || {});
}

test('the leaderboard ranks flips, items and accounts, for the period that is chosen', async () => {
    const answers = { '/api/leaderboard?instance=all': boardAnswer(), '/api/leaderboard?instance=steve': boardAnswer({ sold: 0, won: 0, profit: 0, paid: 0, held: null,
        flips: [], quick: null, best_day: null, most: [], earning: [], kinds: 0 }) };
    await withDashboard('two', { answers: answers }, async (dashboard) => {
        await dashboard.open('Leaderboard');
        const card = (title) => Array.from(dashboard.document.querySelectorAll('.card')).find((box) => box.querySelector('.card-title') && box.querySelector('.card-title').textContent === title);
        const names = (title) => Array.from(card(title).querySelectorAll('tbody tr')).map((row) => row.querySelector('td.truncate').textContent.trim());
        const cells = (title, index) => Array.from(card(title).querySelectorAll('tbody tr')[index].querySelectorAll('td')).map((cell) => cell.textContent.trim());
        // asked for everybody and for everything that was ever counted, which is what the page opens with
        const asked = () => dashboard.requests.filter((request) => request.path === '/api/leaderboard').map((request) => [request.instance, request.span]);
        assert.deepStrictEqual(asked(), [['all', 'all']]);
        assert.strictEqual(dashboard.document.querySelector('[aria-pressed="true"]').textContent, 'All time');
        dashboard.says('All accounts');
        // the four figures at the top
        const tiles = Array.from(dashboard.document.querySelectorAll('.card.stat')).map((tile) => [tile.querySelector('.stat-label').textContent, tile.querySelector('.stat-value').textContent,
            tile.querySelector('.stat-sub').textContent]);
        assert.deepStrictEqual(tiles.map((tile) => tile.slice(0, 2)), [['Profit', '+250M'], ['With a profit', '78%'], ['Time to sell', '2h 0m'], ['Best day', '+190M']]);
        assert.strictEqual(tiles[0][2], 'from 40 sales · +6.25M each');
        assert.strictEqual(tiles[1][2], '31 of 40 sales earned more than the item cost');
        assert.strictEqual(tiles[2][2], 'quickest: 42s, Juju Shortbow');
        assert.ok(tiles[3][2].endsWith('22 sales'), tiles[3][2]);
        // the flips, the best one first, each with what it cost, what it sold for and what that earned
        assert.deepStrictEqual(names('Most profitable flips'), ['Hyperion', 'Terminator', 'Juju Shortbow']);
        assert.deepStrictEqual(cells('Most profitable flips', 0).slice(0, 6), ['1', 'Hyperion', '900M', '1.10B', '+178M', '1h 30m']);
        assert.ok(card('Most profitable flips').querySelector('tbody tr .rank').classList.contains('first'));
        assert.strictEqual(card('Most profitable flips').querySelectorAll('.rank.first').length, 1);
        // ... of which account, and where Coflnet shows the auction
        assert.deepStrictEqual(Array.from(card('Most profitable flips').querySelectorAll('img.head')).map((head) => head.alt), ['Notch', 'Steve', 'Notch']);
        assert.strictEqual(card('Most profitable flips').querySelector('tbody a').href, 'https://sky.coflnet.com/auction/' + 'a'.repeat(32));
        // the items: the one flipped most first, or the one that earned most
        assert.deepStrictEqual(names('Items'), ['Juju Shortbow', 'Hyperion']);
        // (next to the accounts the card is half as wide: how long an item took to sell is in the hint of its profit)
        assert.deepStrictEqual(cells('Items', 0), ['1', 'Juju Shortbow', '12', '+40.0M', '+3.33M']);
        assert.strictEqual(card('Items').querySelector('tbody tr td.strong').title, '40,000,000 coins from 12 sales (+3.33M each), the best one +5.28M, sold after 10m 00s on average');
        assert.strictEqual(card('Items').querySelector('.card-description').textContent, '9 different items sold in this period.');
        await dashboard.press('Most profit');
        assert.deepStrictEqual(names('Items'), ['Hyperion', 'Juju Shortbow']);
        assert.strictEqual(dashboard.button('Most profit').getAttribute('aria-pressed'), 'true');
        assert.deepStrictEqual(asked(), [['all', 'all']]);                 // sorted on the page: nothing was asked again
        // the accounts next to each other, the one that earned most first
        assert.deepStrictEqual(names('Accounts'), ['Notch', 'Steve']);
        assert.deepStrictEqual(cells('Accounts', 1), ['2', 'Steve', '10', '+50.0M', '+5.00M', '60%']);
        assert.strictEqual(card('Accounts').querySelectorAll('tbody tr')[1].querySelector('td.strong').title, '50,000,000 coins from 10 sales (+5.00M each), the best flip +48.8M');
        // another period is asked for, and shown once it arrived
        dashboard.answers['/api/leaderboard?instance=all'].kinds_more = true;         // a period in which more items were sold than a ranking keeps
        await dashboard.press('7 days');
        assert.deepStrictEqual(asked(), [['all', 'all'], ['all', '7d']]);
        assert.strictEqual(card('Items').querySelector('.card-description').textContent, 'More than 9 different items sold in this period.');
        assert.strictEqual(dashboard.button('7 days').getAttribute('aria-pressed'), 'true');
        assert.deepStrictEqual(names('Most profitable flips'), ['Hyperion', 'Terminator', 'Juju Shortbow']);
        // today has no best day: what the coins that were put in came to, in percent
        await dashboard.press('Today');
        assert.deepStrictEqual(Array.from(dashboard.document.querySelectorAll('.card.stat .stat-label')).map((label) => label.textContent), ['Profit', 'With a profit', 'Time to sell', 'Return']);
        assert.strictEqual(dashboard.document.querySelectorAll('.card.stat .stat-value')[3].textContent, '12.5%');
        // the state arrives again and again: nothing is drawn anew, and nothing is asked before half a minute is over
        const table = card('Most profitable flips');
        dashboard.push('state', ANSWERS.two['/api/state']);
        await pause();
        assert.strictEqual(card('Most profitable flips'), table);
        assert.strictEqual(asked().length, 3);

        // one account alone that sold nothing: the page says so, and the period can still be chosen
        await dashboard.press('All accounts');
        Array.from(dashboard.document.querySelectorAll('.menu.accounts button')).find((entry) => entry.textContent.includes('Steve')).click();
        await pause(80);
        dashboard.says('Nothing to rank yet');
        dashboard.says('No item the bot bought was sold in this period.');
        assert.strictEqual(card('Most profitable flips'), undefined);
        assert.ok(dashboard.button('All time'));
        assert.deepStrictEqual(asked()[asked().length - 1], ['steve', 'today']);
    });
});

test('a leaderboard that cannot be loaded says so, and one that never counted a sale says how it fills', async () => {
    await withDashboard('one', { failing: { '/api/leaderboard': [502, 'The scheduler does not answer.'] } }, async (dashboard) => {
        await dashboard.open('Leaderboard');
        dashboard.says('This page could not be loaded.');
        assert.strictEqual(dashboard.text().includes('Loading'), false);
        delete dashboard.failing['/api/leaderboard'];
        dashboard.answers['/api/leaderboard'] = boardAnswer({ since: null, sold: 0, won: 0, profit: 0, paid: 0, held: null, flips: [], quick: null, best_day: null,
            most: [], earning: [], kinds: 0, accounts: [{ id: 'main', label: 'Notch', head: 'Notch', sold: 0, won: 0, profit: 0, paid: 0, held: null, best: null }] });
        await dashboard.press('Try again');
        await pause(60);
        dashboard.says('Nothing to rank yet');
        dashboard.says('The first such sale starts it.');
        // with one account there is nobody to stand next to
        assert.strictEqual(dashboard.text().includes('Every account over the same period'), false);
    });
    // the one sale of the recorded data: first of one, without the accounts
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Leaderboard');
        dashboard.says('Most profitable flips');
        assert.strictEqual(dashboard.document.querySelectorAll('.rank.first').length, 2);          // the flip and its item
        // alone the card of the items has the whole width, and a column for how long an item took to sell
        const headings = Array.from(dashboard.document.querySelectorAll('.card')).filter((box) => box.querySelector('.card-title') && box.querySelector('.card-title').textContent === 'Items')
            .map((box) => Array.from(box.querySelectorAll('th')).map((cell) => cell.textContent));
        assert.deepStrictEqual(headings, [['#', 'Item', 'Sales', 'Profit', 'Per sale', 'Time to sell']]);
        assert.strictEqual(dashboard.text().includes('Every account over the same period'), false);
        assert.strictEqual(dashboard.document.querySelector('.grid.cols-2'), null);
    });
});

test('an account is added and removed under Settings', async () => {
    const posts = { '/api/accounts': { ok: true, instance: 'steve', instances: ANSWERS.two['/api/state'].instances } };
    await withDashboard('two', { posts: posts }, async (dashboard) => {
        await dashboard.open('Settings');
        await dashboard.open('Accounts');
        const name = dashboard.document.querySelector('input[aria-label="Minecraft name of the new account"]');
        assert.ok(name, 'there is no field for the new account');
        name.value = 'Alex';
        await dashboard.press('Add account');
        await pause(60);
        const added = dashboard.posted().find((request) => request.path === '/api/accounts');
        assert.deepStrictEqual(added.body, { action: 'add', name: 'Alex', like: 'main' });
        // removing asks first, and says what is deleted
        dashboard.requests.length = 0;
        const row = Array.from(dashboard.document.querySelectorAll('.list-item')).find((entry) => entry.textContent.includes('Notch'));
        await dashboard.press('Remove', row);
        dashboard.says('Remove Notch?');
        dashboard.says('its saved Microsoft login');
        assert.deepStrictEqual(dashboard.posted(), []);
        await dashboard.press('Remove', dashboard.document.querySelector('.dialog'));
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().map((request) => request.body), [{ action: 'remove', instance: 'main' }]);
    });
});

// ------------------------------------------------------------- the public report

/* The page anybody may open, with what its one request is answered. */
async function publicPage(answer, status = 200) {
    const page = { problems: [], requests: [], printed: 0 };
    const virtualConsole = new VirtualConsole();
    virtualConsole.on('jsdomError', (error) => {
        const kind = error && error.type;
        if (kind === 'not-implemented' || kind === 'unhandled-exception') return;
        page.problems.push(error);
    });
    const dom = new JSDOM(PUBLIC_PAGE, { url: ORIGIN + '/public', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: virtualConsole });
    const window = page.window = dom.window;
    page.document = window.document;
    window.addEventListener('error', (event) => { page.problems.push(event.error || new Error(String(event.message))); });
    window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
    window.print = () => { page.printed += 1; };
    window.fetch = async (address, init) => {
        page.requests.push({ address: String(address), init: init || {} });
        const copy = JSON.parse(JSON.stringify(answer));
        return { ok: status === 200, status: status, json: async () => copy };
    };
    window.eval(PUBLIC_SCRIPT);
    await pause(40);
    page.press = async (label) => {
        const found = Array.from(page.document.querySelectorAll('button')).find((entry) => entry.textContent.trim() === label);
        assert.ok(found, 'the report has no button "' + label + '"');
        found.click();
        await pause(40);
    };
    return page;
}

test('the public report shows numbers and charts, and nothing that says whose they are', async () => {
    const told = ANSWERS.two['/api/public'];
    assert.ok(told && told.accounts.length === 2 && told.line.length >= 2 && told.accounts.some((account) => account.rank === 'MVP+'), 'the recorded data has no report to show');
    const page = await publicPage(told);
    try {
        const text = () => page.document.body.textContent;
        for (const words of ['Flipping report', 'Today', '2 accounts', 'Profit', 'Per hour', 'Flipping time', 'Flips', 'Worth', 'Flips per day', 'Accounts', 'Export PDF', 'Coins and counts are rounded']) {
            assert.ok(text().includes(words), 'the report does not say "' + words + '"');
        }
        // profit per hour was measured over part of the flipping time here: the report says over how much
        assert.ok(told.totals.seconds - told.totals.measured > 60, 'the recorded report has no rate that was measured over a part of the flipping time');
        assert.ok(text().includes('over ' + Math.floor(told.totals.measured / 60) + 'm of flipping'), 'the report does not say over how much flipping the rate was measured');
        // the worth as a line with both ends marked, and two bars for every day
        const charts = page.document.querySelectorAll('svg.linechart');
        assert.strictEqual(charts.length, 2);
        assert.ok(charts[0].querySelector('path.series-line') && charts[0].querySelectorAll('circle.dot').length === 2, 'the worth has no line');
        assert.strictEqual(charts[1].querySelectorAll('rect.bar-bought').length, told.days.length);
        assert.strictEqual(charts[1].querySelectorAll('rect.bar-sold').length, told.days.length);
        // every account: its place, a face that is nobody's, and a bar with nothing in it and nothing under it
        const rows = Array.from(page.document.querySelectorAll('.account'));
        assert.deepStrictEqual(rows.map((row) => row.querySelector('.position').textContent), ['#1', '#2']);
        for (const row of rows) {
            const bar = row.querySelector('.redacted');
            assert.ok(bar, 'an account has no bar where its name would be');
            assert.strictEqual(bar.childNodes.length, 0);
            assert.strictEqual(bar.getAttribute('title'), null);
            assert.ok(row.querySelector('svg.face rect'), 'an account has no face');
        }
        assert.deepStrictEqual(rows.map((row) => (row.querySelector('.rank') ? row.querySelector('.rank').textContent : '')).sort(), ['', '[MVP+]']);
        // the names of the accounts the data was recorded from are nowhere: not in the text, not in an attribute
        const all = page.document.documentElement.outerHTML;
        for (const name of ['Notch', 'Steve', 'notch', 'steve', 'tpm-server', 'Hyperion']) assert.ok(!all.includes(name), 'the report contains "' + name + '"');
        // nothing is loaded from anywhere, and nothing leads anywhere
        assert.strictEqual(page.document.querySelectorAll('img, a, iframe, form, input').length, 0);
        assert.deepStrictEqual(page.requests.map((request) => [request.address, request.init.credentials]), [['/api/public', 'omit']]);
        // another period is asked for
        await page.press('7 days');
        assert.deepStrictEqual(page.requests.map((request) => request.address), ['/api/public', '/api/public?span=7d']);
        // "Export PDF" prints the page, which a browser can do into a file
        await page.press('Export PDF');
        assert.strictEqual(page.printed, 1);
        // on paper it is light, whatever the device is set to
        assert.strictEqual(page.document.documentElement.dataset.theme, 'dark');
        page.window.dispatchEvent(new page.window.Event('beforeprint'));
        assert.strictEqual(page.document.documentElement.dataset.theme, 'light');
        page.window.dispatchEvent(new page.window.Event('afterprint'));
        assert.strictEqual(page.document.documentElement.dataset.theme, 'dark');
        assert.deepStrictEqual(page.problems.map((problem) => (problem && problem.stack) || String(problem)), []);
    } finally {
        page.window.close();
    }
});

test('a report with nothing known yet, and no report at all', async () => {
    const empty = { v: 1, span: 'today', spans: [['today', 'Today'], ['7d', '7 days'], ['30d', '30 days']], at: 1800000000,
        totals: { profit: null, per_hour: null, seconds: 0, worth: null, start: null, bought: 0, sold: 0, earned: 0 },
        line: [], days: [{ day: '2027-01-15', bought: 0, sold: 0, earned: 0 }], accounts: [{ n: 1, rank: null, worth: null, profit: null, per_hour: null, seconds: 0, bought: 0, sold: 0 }] };
    let page = await publicPage(empty);
    try {
        const text = page.document.body.textContent;
        for (const words of ['Flipping report', '1 account', 'The line starts once the worth was written down twice']) assert.ok(text.includes(words), 'the empty report does not say "' + words + '"');
        assert.deepStrictEqual(page.problems, []);
    } finally {
        page.window.close();
    }
    page = await publicPage({ error: 'There is no public report here.' }, 404);
    try {
        assert.ok(page.document.body.textContent.includes('There is no public report here.'));
        assert.strictEqual(page.document.querySelectorAll('button').length, 0);
        assert.deepStrictEqual(page.problems, []);
    } finally {
        page.window.close();
    }
});

test('other servers: a node with its accounts, its sign-in code, its console and its buttons', async () => {
    const made = { ok: true, code: 'ntj1-abc', command: 'curl -fsSL https://example/install.sh | sudo bash -s -- --join ntj1-abc', url: 'https://tpm.example.com', expires: 1800003600, name: 'vps-2' };
    await withDashboard('two', { posts: { '/api/nodes': made } }, async (dashboard) => {
        await dashboard.open('Nodes');
        const node = ANSWERS.two['/api/nodes'].nodes[0];
        for (const words of ['vps-chicago', 'Online', 'Nodes online', 'Notch', 'Steve', 'Microsoft sign-in needed for Steve', 'Add account']) dashboard.says(words, 'the nodes page');
        const rows = () => Array.from(dashboard.document.querySelectorAll('.account-row'));
        assert.strictEqual(rows().length, 2);
        // pause the first account of the node: the command names the node and the account
        rows()[0].querySelector('button[aria-label^="Pause"]').click();
        await pause(40);
        assert.deepStrictEqual(dashboard.posted().pop().body, { action: 'command', node: node.id, command: { action: 'pause', instance: node.instances[0].id } });
        // its console: asked for, shown, typed into
        rows()[0].querySelector('button[aria-label^="Console"]').click();
        await pause(80);
        assert.ok(dashboard.requests.some((request) => request.path === '/api/nodes/console'), 'the console was not asked for');
        dashboard.says('Console of Notch on vps-chicago');
        dashboard.says('ready for input');
        const field = dashboard.document.querySelector('#node-console + form input');
        field.value = '/stats';
        field.closest('form').dispatchEvent(new dashboard.window.Event('submit', { cancelable: true }));
        await pause(40);
        assert.deepStrictEqual(dashboard.posted().pop().body, { action: 'command', node: node.id, command: { action: 'send', instance: node.instances[0].id, text: '/stats' } });
        // the news of a moment later does not throw away what is being typed
        field.value = 'half a comm';
        dashboard.answers['/api/nodes'] = JSON.parse(JSON.stringify(ANSWERS.two['/api/nodes']));
        dashboard.push('state', ANSWERS.two['/api/state']);
        await pause(60);
        assert.strictEqual(dashboard.document.querySelector('#node-console + form input').value, 'half a comm');
        dashboard.check('the nodes page');
    });
    // a server nobody can reach yet: no join code, and why
    await withDashboard('one', {}, async (dashboard) => {
        await dashboard.open('Nodes');
        dashboard.says('Nodes cannot reach this server yet');
        assert.ok(dashboard.button('Add a node').disabled);
    });
    // a server that can be reached: the join code is made and shown as a command
    const reachable = Object.assign({}, ANSWERS.one['/api/nodes'], { url: 'https://tpm.example.com', url_problem: '' });
    await withDashboard('one', { answers: { '/api/nodes': reachable }, posts: { '/api/nodes': made } }, async (dashboard) => {
        await dashboard.open('Nodes');
        await dashboard.press('Add a node');
        dashboard.document.querySelector('.dialog input').value = 'vps-2';
        await dashboard.press('Make a join code', dashboard.document.querySelector('.dialog'));
        await pause(60);
        assert.deepStrictEqual(dashboard.posted().pop().body, { action: 'invite', name: 'vps-2' });
        dashboard.says(made.command);
        await dashboard.press('Done', dashboard.document.querySelector('.dialog'));
    });
});
