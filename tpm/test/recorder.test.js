// nijasc-tpm: checks of TPM-bot/Recorder.js, which writes down the menus the server opens so
// that the other checks can run against what Hypixel really sends. Run by CI before every build.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const registry = require('prismarine-registry')(compat.MINECRAFT_VERSION);
const { Recorder, snapshot, scrub, toWindow, slug, plainCopy } = require('../TPM-bot/Recorder.js');

function text(value) {
    return { type: 'string', value: value };
}

function thing(kind, name, lore, data) {
    const components = [{ type: 'custom_name', data: text(name) }, { type: 'lore', data: (lore || []).map(text) }];
    if (data) {
        const fields = {};
        for (const key of Object.keys(data)) fields[key] = text(data[key]);
        components.push({ type: 'custom_data', data: { type: 'compound', value: fields } });
    }
    return { type: 7, count: 2, metadata: 0, nbt: null, name: kind, displayName: kind, stackSize: 64, components: components };
}

function menu(title, slots, size = 27) {
    const list = new Array(size + 36).fill(null);
    for (const key of Object.keys(slots)) {
        list[key] = slots[key];
        list[key].slot = Number(key);
    }
    return { id: 4, type: 'minecraft:generic_9x3', title: text(title), slots: list, inventoryStart: size };
}

function auctionHouse() {
    const window = menu('§8Auction House', {
        11: thing('gold_block', '§aAuctions Browser', ['§7Find items for sale by Tester', '', '§eClick to browse!']),
        15: thing('golden_horse_armor', '§aManage Auctions', ['§7You own §e3 auctions']),
        40: thing('diamond_sword', '§6In the inventory of Tester', ['§7Private'], { id: 'HYPERION', uuid: 'private-item' })
    });
    return window;
}

function fakeState(start = null) {
    return { value: start, get() { return this.value; }, set(next) { this.value = next; }, setAction() { } };
}

function recorderBot(options = {}) {
    const client = new EventEmitter();
    client.write = () => { };
    const bot = new EventEmitter();
    bot._client = client;
    bot.registry = registry;
    bot.currentWindow = null;
    bot.username = 'Tester';
    bot.said = [];
    compat.setup(bot);
    bot.chat = (message) => {
        bot.said.push(message);
        if (options.opens === false) return;
        setTimeout(() => {
            bot.currentWindow = auctionHouse();
            bot.emit('windowOpen', bot.currentWindow);
        }, 3);
    };
    bot.betterWindowClose = () => { bot.currentWindow = null; };
    return bot;
}

function recorder(bot, options = {}) {
    const folder = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'menus-')), 'menus');
    const state = options.state || fakeState();
    const made = new Recorder(bot, 'Tester', state, { onIslandCheck: () => options.onIsland !== false }, {
        folder: folder, enabled: options.enabled === true, pause: () => new Promise((resolve) => setTimeout(resolve, 1)), later: 20
    });
    const files = () => (fs.existsSync(folder) ? fs.readdirSync(folder).sort() : []);
    const read = (file) => JSON.parse(fs.readFileSync(path.join(folder, file), 'utf8'));
    return { recorder: made, state: state, folder: folder, files: files, read: read };
}

test('a menu is written down as it arrived, without the inventory below it', () => {
    recorderBot();
    const data = snapshot(auctionHouse(), new Date('2026-12-04T18:00:00.000Z'));
    assert.strictEqual(data.v, 1);
    assert.strictEqual(data.at, '2026-12-04T18:00:00.000Z');
    assert.strictEqual(data.title, 'Auction House');
    assert.deepStrictEqual(data.rawTitle, text('§8Auction House'));
    assert.strictEqual(data.inventoryStart, 27);
    assert.strictEqual(data.slots.length, 27);                       // slot 40 is the player's own: not part of the menu
    assert.strictEqual(JSON.stringify(data).includes('private-item'), false);
    assert.strictEqual(data.slots[0], null);
    const button = data.slots[15];
    assert.deepStrictEqual([button.slot, button.name, button.count, button.type], [15, 'golden_horse_armor', 2, 7]);
    assert.deepStrictEqual(button.says, { name: 'Manage Auctions', lore: ['You own 3 auctions'] });
    assert.deepStrictEqual(button.components[0], { type: 'custom_name', data: text('§aManage Auctions') });     // exactly as it arrived
    assert.strictEqual(button.legacy, null);
    // a copy, not the item itself
    button.components[0].data.value = 'changed';
    assert.strictEqual(auctionHouse().slots[15].components[0].data.value, '§aManage Auctions');
});

test('numbers that JSON cannot hold do not stop a recording', () => {
    assert.deepStrictEqual(plainCopy({ a: 12345678901234567890n, b: [1n], c: 'x', d: undefined }), { a: '12345678901234567890', b: ['1'], c: 'x' });
    assert.strictEqual(plainCopy(undefined), null);
    recorderBot();
    const window = menu('Odd', { 3: thing('stone', 'Stone', [], { id: 'STONE' }) });
    window.slots[3].components.push({ type: 'max_damage', data: 99n });
    assert.strictEqual(snapshot(window).slots[3].components[3].data, '99');
});

test("the bot's own name is taken out", () => {
    const data = { title: 'Tester\'s menu', slots: [{ says: { lore: ['Seller: Tester', 'Buyer: Someone'] }, components: [{ data: { value: '§bTester' } }] }, null], count: 5 };
    assert.deepStrictEqual(scrub(data, 'Tester'), { title: 'Player\'s menu', slots: [{ says: { lore: ['Seller: Player', 'Buyer: Someone'] }, components: [{ data: { value: '§bPlayer' } }] }, null], count: 5 });
    assert.deepStrictEqual(scrub({ a: 'ab' }, 'ab'), { a: 'ab' });           // too short to be a name: left alone
    assert.deepStrictEqual(scrub({ a: 'x' }, ''), { a: 'x' });
});

test('file names are made from the title and nothing else', () => {
    assert.strictEqual(slug('Auction House'), 'auction-house');
    assert.strictEqual(slug('§8BIN Auction View'), '8bin-auction-view');
    assert.strictEqual(slug('../../etc/passwd'), 'etc-passwd');
    assert.strictEqual(slug(''), 'untitled');
    assert.strictEqual(slug(null), 'untitled');
    assert.strictEqual(slug('!!!'), 'untitled');
    assert.strictEqual(slug('x'.repeat(100)).length, 40);
});

test('a recording becomes the window TPM would see', () => {
    recorderBot();
    const original = auctionHouse();
    const recording = JSON.parse(JSON.stringify(snapshot(original)));       // through a file and back
    const window = toWindow(recording);
    assert.strictEqual(compat.windowTitle(window.title), 'Auction House');
    assert.strictEqual(window.inventoryStart, 27);
    assert.strictEqual(window.slots.length, 27 + 36);
    for (const slot of [11, 15]) {
        const before = compat.nbtOf(original.slots[slot]).value.display.value;
        const after = compat.nbtOf(window.slots[slot]).value.display.value;
        assert.strictEqual(after.Name.value, before.Name.value);
        assert.deepStrictEqual(after.Lore.value.value, before.Lore.value.value);
        assert.strictEqual(window.slots[slot].name, original.slots[slot].name);
        assert.strictEqual(window.slots[slot].slot, slot);
    }
    assert.strictEqual(window.slots[0], null);
    assert.strictEqual(compat.describeWindow(window), '"Auction House": 11=gold_block "Auctions Browser" | 15=golden_horse_armor "Manage Auctions"');
});

test('nothing is recorded unless asked for', () => {
    const bot = recorderBot();
    const { recorder: made, files } = recorder(bot);
    bot.emit('windowOpen', auctionHouse());
    assert.deepStrictEqual(files(), []);
    assert.strictEqual(made.enabled, false);
});

test('switched on, every menu the bot opens is written down, three per title at most', async () => {
    const bot = recorderBot();
    const { recorder: made, files, read } = recorder(bot);
    assert.deepStrictEqual(await made.command(['on']), { ok: true, text: `Recording every menu the bot opens, into ${made.folder}.` });
    for (let i = 0; i < 5; i++) bot.emit('windowOpen', auctionHouse());
    bot.emit('windowOpen', menu('Manage Auctions', { 4: thing('stone', 'Stone', []) }));
    const names = files();
    assert.strictEqual(names.filter((name) => name.startsWith('auction-house-')).length, 3);
    assert.strictEqual(names.filter((name) => name.startsWith('manage-auctions-')).length, 1);
    for (const name of names) assert.match(name, /^[a-z0-9-]+-\d{8}-\d{6}-\d{3}\.json$/);
    const data = read(names[0]);
    assert.strictEqual(data.title, 'Auction House');
    assert.deepStrictEqual(data.slots[11].says.lore, ['Find items for sale by Player', '', 'Click to browse!']);     // the name is out
    assert.strictEqual(JSON.stringify(data).includes('Tester'), false);
    assert.strictEqual((await made.command(['off'])).ok, true);
    bot.emit('windowOpen', menu('Another', {}));
    assert.strictEqual(files().length, 4);
});

test('while a flip is being bought nothing is written in its way: that menu is written down a moment later', async () => {
    const bot = recorderBot();
    const { recorder: made, state, files } = recorder(bot);
    await made.command(['on']);
    state.set('buying');
    bot.emit('windowOpen', menu('BIN Auction View', { 31: thing('gold_nugget', 'Buy Item Right Now', []) }));
    assert.deepStrictEqual(files(), []);                    // not now: the click that buys comes first
    await new Promise((resolve) => setTimeout(resolve, 80));
    assert.strictEqual(files().filter((name) => name.startsWith('bin-auction-view-')).length, 1);
    // a bot that is not buying writes it down at once, as ever
    state.set(null);
    bot.emit('windowOpen', auctionHouse());
    assert.strictEqual(files().filter((name) => name.startsWith('auction-house-')).length, 1);
});

test('the open menu, or a menu opened by a command, is recorded on request', async () => {
    const bot = recorderBot();
    const { recorder: made, state, files, read } = recorder(bot);
    assert.strictEqual((await made.command([])).ok, false);                // no menu is open
    bot.currentWindow = auctionHouse();
    const open = await made.command([]);
    assert.strictEqual(open.ok, true);
    assert.match(open.text, /^Recorded "Auction House" as auction-house-\d{8}-\d{6}-000\.json\.$/);
    assert.notStrictEqual(bot.currentWindow, null);                       // a menu somebody else opened is left open
    bot.currentWindow = null;
    const asked = await made.command(['/ah']);
    assert.strictEqual(asked.ok, true);
    assert.deepStrictEqual(bot.said, ['/ah']);
    assert.strictEqual(bot.currentWindow, null);                          // the one it opened itself is closed again
    assert.strictEqual(state.get(), null);
    assert.strictEqual(files().length, 2);
    assert.strictEqual(read(files()[1]).title, 'Auction House');
});

test('a busy bot is not taken, and a command that opens nothing gives the bot back', async () => {
    const busy = recorderBot();
    const taken = recorder(busy, { state: fakeState('buying') });
    assert.strictEqual((await taken.recorder.command(['/ah'])).ok, false);
    assert.deepStrictEqual(busy.said, []);
    assert.strictEqual(taken.state.get(), 'buying');
    const away = recorderBot();
    assert.strictEqual((await recorder(away, { onIsland: false }).recorder.command(['/ah'])).ok, false);
    assert.deepStrictEqual(away.said, []);
    const words = recorderBot();
    assert.strictEqual((await recorder(words).recorder.command(['everything'])).ok, false);
    assert.deepStrictEqual(words.said, []);
    const silent = recorderBot({ opens: false });
    const nothing = recorder(silent);
    const answer = await nothing.recorder.command(['/nonsense', 'with', 'words']);
    assert.strictEqual(answer.ok, false);
    assert.match(answer.text, /No menu opened/);
    assert.deepStrictEqual(silent.said, ['/nonsense with words']);
    assert.strictEqual(nothing.state.get(), null);
    assert.deepStrictEqual(nothing.files(), []);
});
