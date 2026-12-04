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
const ORIGIN = 'https://tpm.example';

// A promise of the page that failed with nobody waiting for it ends up here; every check looks.
const astray = [];
process.on('unhandledRejection', (reason) => { astray.push(reason); });

const pause = (ms = 25) => new Promise((resolve) => setTimeout(resolve, ms));

class Dashboard {
    constructor(set, options = {}) {
        this.answers = Object.assign({}, ANSWERS[set], options.answers || {});
        this.posts = options.posts || {};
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

        window.eval(SCRIPT);
    }

    /* The server's side: an answer from the recorded data, and a note of what was asked. */
    async answer(address, init) {
        const url = new URL(String(address), ORIGIN);
        const method = init.method || 'GET';
        const body = init.body ? JSON.parse(init.body) : undefined;
        const instance = url.searchParams.get('instance') || '';
        this.requests.push({ method: method, path: url.pathname, instance: instance || (body && body.instance) || '', body: body });
        let data;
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
    ['Overview', ['Purse', 'On auction', 'Total', 'Inventory', 'Recent flips', 'Hyperion']],
    ['Items', ['Auction house', 'Relist expired', 'Treecapitator']],
    ['Statistics', ['Bought today', 'Profit', 'Flips per day', 'Worth over time']],
    ['Network', ['What holds the bot back', 'Ping to Hypixel']],
    ['Console', ['TPM console', 'Quick commands:']],
    ['Settings', ['Scheduler settings', 'Reaching the dashboard', 'About nijasc-tpm']],
    ['Accounts', ['Minecraft accounts', 'Coflnet account']],
    ['TPM config', ['Save and restart TPM']],
    ['Coflnet', ['Flip settings', 'Premium Plus']],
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

test('with two accounts the page still draws', async () => {
    await withDashboard('two', {}, async (dashboard) => {
        for (const [label] of PAGES) {
            await dashboard.open(label);
            dashboard.check('the page "' + label + '" with two accounts');
        }
    });
});
