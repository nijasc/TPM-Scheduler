// nijasc-tpm: checks of TPM-bot/Panel.js, which writes down what the dashboard shows
// (purse, inventory, auctions, Coflnet's settings), does what its buttons ask for and
// frees a bot that got stuck. Run by CI before every build, from an empty folder.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const registry = require('prismarine-registry')(compat.MINECRAFT_VERSION);
const { Panel, itemView, keepReason, itemKey, fingerprint, auctionView, settingsView, finderNames, readPurse, readRank, coins } = require('../TPM-bot/Panel.js');
const { Ledger } = require('../TPM-bot/Ledger.js');
const { config } = require('../config.js');

function text(value) {
    return { type: 'string', value: value };
}

function compound(value) {
    return { type: 'compound', value: value };
}

/* An item as the server sends it: a name, lore lines and SkyBlock data. */
function thing(kind, name, lore, data, count = 1) {
    const components = [{ type: 'custom_name', data: text(name) }, { type: 'lore', data: (lore || []).map(text) }];
    if (data) {
        const fields = {};
        for (const key of Object.keys(data)) fields[key] = text(data[key]);
        components.push({ type: 'custom_data', data: compound(fields) });
    }
    return { type: 1, count: count, metadata: 0, nbt: null, name: kind, displayName: kind, stackSize: 64, components: components };
}

function menu(title, slots, size = 54) {
    const list = new Array(size + 36).fill(null);
    for (const key of Object.keys(slots)) {
        list[key] = slots[key];
        list[key].slot = Number(key);
    }
    return { id: 9, title: text(title), slots: list, inventoryStart: size };
}

const ACTIVE = ['§7Some lore', '', '§8-----------------', '§7Seller: §b[MVP§c+§b] Tester', '§7Buy it now: §61,250,000 coins', '', '§7Ends in: §e5h 30m 10s', '', '§eClick to inspect!'];
const SOLD = ['§7Seller: §bTester', '§7Sold for: §6900,000 coins', '§7Buyer: §a[VIP] Someone', '', '§7Status: §aSold!', '', '§eClick to inspect!'];
const EXPIRED = ['§7Seller: §bTester', '§7Buy it now: §62,000,000 coins', '', '§7Status: §cExpired!', '', '§eClick to inspect!'];

function fakeState(start = null) {
    return {
        value: start,
        queue: [],
        actions: 0,
        get() { return this.value; },
        set(next) { this.value = next; },
        setAction() { this.actions++; },
        queueAdd(action, state, priority) { this.queue.push({ action: action, state: state, priority: priority }); }
    };
}

function fakeRelist() {
    return {
        currentAuctions: 3,
        maxSlots: 14,
        useRelist: true,
        ready: true,
        forceRelist: new Set(),
        getItemUuid(item) {
            const view = itemView(item);
            return view ? itemKey(view) : null;
        },
        sillyPriceAlg(median, volume, lbin) {
            return Math.min(median, lbin);
        }
    };
}

/* A bot on its island with an inventory and a scripted auction house. */
function panelBot(options = {}) {
    const client = new EventEmitter();
    client.write = () => { };
    const bot = new EventEmitter();
    bot._client = client;
    bot.registry = registry;
    bot.currentWindow = null;
    bot.username = 'Tester';
    bot.said = [];
    bot.clicks = [];
    compat.setup(bot);
    bot.inventory = { slots: new Array(46).fill(null) };
    const inventory = options.inventory || {};
    for (const key of Object.keys(inventory)) {
        bot.inventory.slots[key] = inventory[key];
        inventory[key].slot = Number(key);
    }
    bot.scoreboard = options.scoreboard === null ? null : {
        sidebar: {
            items: (options.scoreboard || ['§fSkyBlock', 'Purse: §687,322,384 §e(+5)', 'Bits: 1,000']).map((line, index) => ({
                name: `entry${index}`,
                displayName: { getText: () => `${line}entry${index}` }
            }))
        }
    };
    const open = (window) => setTimeout(() => {
        bot.currentWindow = window;
        bot.emit('windowOpen', window);
    }, 3);
    const auctions = options.auctions === undefined ? { 10: thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: 'aaaa1111-2222' }) } : options.auctions;
    bot.chat = (message) => {
        bot.said.push(message);
        if (message !== '/ah') return;
        if (options.ahMenu) return open(options.ahMenu());
        const button = auctions ? thing('golden_horse_armor', '§aManage Auctions') : thing('golden_horse_armor', '§aCreate Auction');
        open(menu('Auction House', { 11: thing('gold_block', '§aAuctions Browser'), 15: button }));
    };
    bot.betterClick = (slot) => {
        const title = compat.windowTitle(bot.currentWindow ? bot.currentWindow.title : null);
        bot.clicks.push(`${title}:${slot}`);
        if (options.onClick) options.onClick(title, slot, open);       // a test's own menus
        if (title === 'Auction House' && slot === 15) open(options.manageMenu ? options.manageMenu() : menu('Manage Auctions', auctions || {}));
    };
    bot.betterWindowClose = () => { bot.currentWindow = null; };
    return bot;
}

function panel(bot, options = {}) {
    const folder = options.folder || fs.mkdtempSync(path.join(os.tmpdir(), 'panel-'));
    const state = options.state || fakeState();
    const cofl = new EventEmitter();
    const asked = [];
    const relist = options.relist || fakeRelist();
    const made = new Panel(bot, 'Tester', state, relist, { getWs: () => cofl, handleCommand: (command) => asked.push(command) },
        { onIslandCheck: () => options.onIsland !== false }, {
            folder: folder,
            timers: false,
            pause: () => new Promise((resolve) => setTimeout(resolve, 1)),
            fetchPrice: options.fetchPrice || (async () => ({ median: 1000000, volume: 5, lbin: 900000 }))
        });
    const read = () => JSON.parse(fs.readFileSync(path.join(folder, 'panel-Tester.json'), 'utf8'));
    return { panel: made, state: state, cofl: cofl, relist: relist, asked: asked, read: read, folder: folder };
}

test('amounts, colours and the item data are read from an item', () => {
    panelBot();
    assert.strictEqual(coins('§7Buy it now: §61,250,000 coins'), 1250000);
    assert.strictEqual(coins('Top bid: 1 coin'), 1);
    assert.strictEqual(coins('Ends in: 5h'), null);
    assert.strictEqual(coins(null), null);
    const sword = thing('diamond_sword', '§6Heroic Hyperion §6✪✪', ['§7Damage: §c+500'], { id: 'HYPERION', uuid: 'aaaa1111-2222-3333' });
    assert.deepStrictEqual(itemView(sword, 12), { slot: 12, kind: 'diamond_sword', name: 'Heroic Hyperion ✪✪', color: '6', count: 1, tag: 'HYPERION', icon: 'HYPERION', uuid: 'aaaa1111-2222-3333' });
    assert.strictEqual(itemKey(itemView(sword, 12)), 'aaaa1111-2222-3333');
    assert.strictEqual(fingerprint(itemView(sword, 12)), 'aaaa1111');
    const stack = thing('paper', '§fEnchanted Paper', [], { id: 'ENCHANTED_PAPER' }, 16);
    assert.strictEqual(itemKey(itemView(stack, 9)), 'ENCHANTED_PAPER');
    assert.strictEqual(fingerprint(itemView(stack, 9)), 'ENCHANTE');
    assert.strictEqual(itemView(null, 3), null);
    assert.strictEqual(itemView(undefined, 3), null);
    const bare = { name: 'stone', displayName: 'Stone', count: 3, components: [] };
    assert.deepStrictEqual(itemView(bare, 20), { slot: 20, kind: 'stone', name: 'Stone', color: '', count: 3, tag: '', icon: '', uuid: '' });
    // a pet's picture goes by its kind, which sits inside the item's data
    const pet = thing('player_head', '§7[Lvl 100] §6Ender Dragon', [], { id: 'PET', petInfo: JSON.stringify({ type: 'ENDER_DRAGON', tier: 'LEGENDARY' }) });
    assert.deepStrictEqual([itemView(pet, 9).tag, itemView(pet, 9).icon], ['PET', 'PET_ENDER_DRAGON']);
    for (const broken of ['not json', JSON.stringify({ type: 5 }), JSON.stringify({ type: 'bad kind!' }), JSON.stringify(null)]) {
        assert.strictEqual(itemView(thing('player_head', '§6Pet', [], { id: 'PET', petInfo: broken }), 9).icon, 'PET');
    }
});

test('what "sell inventory" leaves alone', () => {
    panelBot();
    const view = (tag, count = 1) => ({ tag: tag, count: count, name: 'x', uuid: '' });
    assert.strictEqual(keepReason(view('HYPERION'), ['§7Damage']), '');
    assert.strictEqual(keepReason(view(''), []), 'not a SkyBlock item');
    assert.strictEqual(keepReason(view('SKYBLOCK_MENU'), []), 'the bot needs it');
    assert.strictEqual(keepReason(view('BOOSTER_COOKIE'), []), 'the bot needs it');
    assert.strictEqual(keepReason(view('ABIPHONE_XIII_PRO'), []), 'the bot needs it');
    assert.strictEqual(keepReason(view('HYPERION'), ['§8§l* §8Co-op Soulbound §8§l*']), 'soulbound');
    assert.strictEqual(keepReason(view('ENCHANTED_PAPER', 16), []), 'a stack (sell it by hand)');
    assert.strictEqual(keepReason(view('TERMINATOR'), [], ['TERMINATOR']), 'on your keep list');
    assert.strictEqual(keepReason(view('HYPERION'), undefined, 'not a list'), '');
    assert.strictEqual(keepReason(null, []), 'not a SkyBlock item');
});

test('own auctions are read as running, sold or expired', () => {
    panelBot();
    const now = 1700000000000;
    const active = auctionView(thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: 'u-1' }), 10, now);
    assert.strictEqual(active.status, 'active');
    assert.strictEqual(active.price, 1250000);
    assert.strictEqual(active.bin, true);
    assert.strictEqual(active.ends, Math.round((now + (5 * 3600 + 30 * 60 + 10) * 1000) / 1000));
    assert.strictEqual(active.name, 'Hyperion');
    assert.strictEqual(active.tag, 'HYPERION');
    assert.strictEqual(active.slot, 10);
    const sold = auctionView(thing('golden_axe', '§5Treecapitator', SOLD, { id: 'TREECAPITATOR_AXE' }), 11, now);
    assert.deepStrictEqual([sold.status, sold.price, sold.buyer, sold.ends], ['sold', 900000, 'Someone', null]);
    const expired = auctionView(thing('bow', '§6Terminator', EXPIRED, { id: 'TERMINATOR', uuid: 'u-3' }), 12, now);
    assert.deepStrictEqual([expired.status, expired.price, expired.ends, expired.bin], ['expired', 2000000, null, true]);
    const bids = auctionView(thing('stone', '§fJunk', ['§7Seller: §bTester', '§7Starting bid: §6500 coins', '', '§7Ends in: §e2d 3h'], { id: 'JUNK' }), 13, now);
    assert.deepStrictEqual([bids.status, bids.price, bids.bin], ['active', 500, false]);
    assert.strictEqual(bids.ends, Math.round((now + (2 * 86400 + 3 * 3600) * 1000) / 1000));
    // buttons and filler are not auctions
    assert.strictEqual(auctionView(thing('arrow', '§aGo Back', ['§7To Auction House']), 49, now), null);
    assert.strictEqual(auctionView(null, 0, now), null);
});

test("Coflnet's settings are cut down to what a person reads", () => {
    const view = settingsView({
        minProfit: 500000, minProfitPercent: 5, minVolume: 2.5, maxCost: 0, lbin: false, onlyBin: true, fastMode: true,
        publishedAs: 'GodflipperBETA', loadedVersion: '146', changer: 'user-1234', finders: 6, lastChange: null,
        mod: { justProfit: true, soundOnFlip: false, format: 'x'.repeat(500), nested: { deep: 1 }, maxItemsInInventory: 1 },
        visibility: { cost: true, sellerOpenBtn: false },
        filters: { MinProfitPercentage: '>5' },
        whitelist: [{ tag: 'HYPERION', displayName: '§6Hyperion', filter: { Stars: '5', nested: {} } }, null, 'text'],
        blacklist: new Array(250).fill({ tag: 'JUNK', filter: {} })
    });
    assert.deepStrictEqual(view.main, {
        minProfit: 500000, minProfitPercent: 5, minVolume: 2.5, maxCost: 0, lbin: false, onlyBin: true, fastMode: true,
        publishedAs: 'GodflipperBETA', loadedVersion: '146', finders: 'Sniper, Sniper (median)'
    });
    assert.strictEqual(view.mod.justProfit, true);
    assert.strictEqual(view.mod.maxItemsInInventory, 1);
    assert.strictEqual(view.mod.format.length, 160);
    assert.strictEqual(view.mod.nested, undefined);
    assert.deepStrictEqual(view.visibility, { cost: true, sellerOpenBtn: false });
    assert.deepStrictEqual(view.filters, { MinProfitPercentage: '>5' });
    assert.deepStrictEqual(view.whitelist, { count: 3, items: [{ tag: 'HYPERION', name: 'Hyperion', filter: { Stars: '5' } }] });
    assert.strictEqual(view.blacklist.count, 250);
    assert.strictEqual(view.blacklist.items.length, 100);
    assert.strictEqual(JSON.stringify(view).includes('user-1234'), false);
    assert.strictEqual(settingsView(null), null);
    assert.strictEqual(settingsView('text'), null);
    assert.strictEqual(settingsView([]), null);
    assert.strictEqual(finderNames(1 | 16 | 1024), 'Flipper, User, other (1024)');
    assert.strictEqual(finderNames(0), 'none');
    assert.strictEqual(finderNames('SNIPER, USER'), 'SNIPER, USER');
    assert.strictEqual(finderNames(null), undefined);
});

test('the purse is read from the scoreboard without touching anything', () => {
    assert.strictEqual(readPurse(panelBot()), 87322384);
    assert.strictEqual(readPurse(panelBot({ scoreboard: ['Piggy: §6120'] })), 120);
    assert.strictEqual(readPurse(panelBot({ scoreboard: ['§fSkyBlock', 'Bits: 5'] })), null);
    assert.strictEqual(readPurse(panelBot({ scoreboard: null })), null);
    assert.strictEqual(readPurse(null), null);
});

test("the rank is read off the account's own name tag, and is still known in the next run", () => {
    const bot = panelBot();
    assert.strictEqual(readRank(bot), null);                        // no name tags known yet
    assert.strictEqual(readRank(null), null);
    bot.teamMap = { Tester: { prefix: { toString: () => '[MVP+] ' } }, Other: { prefix: '[VIP] ' } };
    assert.strictEqual(readRank(bot), 'MVP+');                      // its own, not somebody else's
    const tags = [['§a[VIP] ', 'VIP'], ['[VIP+] ', 'VIP+'], ['§b[MVP] ', 'MVP'], ['§b[MVP§c++§b] ', 'MVP++'], ['§c[§fYOUTUBE§c] ', 'YOUTUBE'],
        ['§7', null], ['', null], ['[123] ', null], ['[ADMIN] ', null], ['[MVP+] and more', null], [null, null], [undefined, null]];
    for (const [prefix, rank] of tags) {
        bot.teamMap.Tester.prefix = prefix;
        assert.strictEqual(readRank(bot), rank, String(prefix));
    }
    // seen in the lobby, written with the rest
    bot.teamMap.Tester.prefix = '§b[MVP§c+§b] ';
    const made = panel(bot);
    made.panel.tick();
    assert.strictEqual(made.read().rank, 'MVP+');
    // in SkyBlock the tag shows other things: what was seen stays
    bot.teamMap.Tester.prefix = '§8[§a312§8] ';
    made.panel.tick();
    assert.strictEqual(made.read().rank, 'MVP+');
    // a new run that goes straight to SkyBlock still knows it, from the file
    const next = new Panel(panelBot(), 'Tester', fakeState(), fakeRelist(), { getWs: () => new EventEmitter(), handleCommand: () => { } },
        { onIslandCheck: () => true }, { folder: made.folder, timers: false });
    assert.strictEqual(next.data.rank, 'MVP+');
    next.tick();
    assert.strictEqual(made.read().rank, 'MVP+');
    // a file somebody else wrote into does not put a rank of its own making on the account
    fs.writeFileSync(path.join(made.folder, 'panel-Tester.json'), JSON.stringify({ rank: '<b>OWNER</b>' }));
    const careful = new Panel(panelBot(), 'Tester', fakeState(), fakeRelist(), { getWs: () => new EventEmitter(), handleCommand: () => { } },
        { onIslandCheck: () => true }, { folder: made.folder, timers: false });
    assert.strictEqual(careful.data.rank, null);
    assert.strictEqual(panel(panelBot()).panel.data.rank, null);    // an account whose tag never showed one
});

test('the hold is switched from the dashboard, written down first, and said in the file it reads', async () => {
    const { readHold } = require('../TPM-bot/Hold.js');
    const made = panel(panelBot());
    made.panel.tick();
    assert.strictEqual(made.read().hold, false);
    assert.strictEqual(await made.panel.command('hold on'), true);
    assert.strictEqual(made.state.hold, true);                       // what the buying looks at (AutoBuy.js)
    assert.strictEqual(readHold('Tester', made.folder), true);       // what the next start reads
    assert.strictEqual(made.read().hold, true);
    assert.ok(made.read().note.text.includes('buys nothing'), made.read().note.text);
    made.panel.tick();
    assert.strictEqual(made.read().hold, true);
    assert.strictEqual(await made.panel.command('hold off'), true);
    assert.strictEqual(made.state.hold, false);
    assert.strictEqual(readHold('Tester', made.folder), false);
    assert.strictEqual(made.read().hold, false);
    // anything but "on" and "off" changes nothing
    for (const words of ['hold', 'hold maybe', 'hold ON please']) {
        made.state.hold = true;
        const done = await made.panel.command(words);
        assert.strictEqual(done, words === 'hold ON please', words);
        assert.strictEqual(made.state.hold, true, words);
    }
    // a bot that was on hold when it was started says so from its first write
    const state = fakeState();
    state.hold = true;
    const next = panel(panelBot(), { state: state });
    assert.strictEqual(next.panel.data.hold, true);
    next.panel.tick();
    assert.strictEqual(next.read().hold, true);
});

test('purse, slots and inventory are written to the file the dashboard reads', async () => {
    const bot = panelBot({
        inventory: {
            9: thing('diamond_sword', '§6Hyperion', ['§7Damage'], { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
            10: thing('paper', '§fEnchanted Paper', [], { id: 'ENCHANTED_PAPER' }, 16),
            44: thing('nether_star', '§aSkyBlock Menu §7(Click)', [], { id: 'SKYBLOCK_MENU' })
        }
    });
    const { panel: made, read, cofl } = panel(bot);
    made.lastScan = Date.now();         // no look at the auction house in this check
    made.tick();
    let data = read();
    assert.strictEqual(data.v, 1);
    assert.strictEqual(data.name, 'Tester');
    assert.strictEqual(data.purse, 87322384);
    assert.deepStrictEqual(data.slots, { used: 3, max: 14, relist: true });
    assert.deepStrictEqual(data.inventory.items.map((entry) => [entry.slot, entry.tag, entry.count, entry.keep, entry.value]), [
        [9, 'HYPERION', 1, '', null],
        [10, 'ENCHANTED_PAPER', 16, 'a stack (sell it by hand)', null],
        [44, 'SKYBLOCK_MENU', 1, 'the bot needs it', null]
    ]);
    assert.ok(Math.abs(data.at - Date.now() / 1000) < 5);
    // prices arrive one item at a time
    await made.priceOne();
    await made.priceOne();
    await made.priceOne();
    made.tick();
    data = read();
    assert.deepStrictEqual(data.inventory.items.map((entry) => entry.value), [900000, 900000, null]);
    assert.deepStrictEqual(data.inventory.items.map((entry) => entry.priced), [true, true, false]);
    // Coflnet's settings arrive as a message
    cofl.emit('jsonSettings', { type: 'settings', data: JSON.stringify({ minProfit: 500000, finders: 2 }) });
    cofl.emit('jsonSettings', { type: 'settings', data: 'not json' });
    cofl.emit('jsonSettings', null);
    assert.deepStrictEqual(read().cofl.settings.main, { minProfit: 500000, finders: 'Sniper' });
    // no temporary file is left: the panel's data, and next to it what is on the screen (Screen.js)
    assert.deepStrictEqual(fs.readdirSync(path.dirname(made.file)).sort(), ['panel-Tester.json', 'screen-Tester.json']);
});

test('nothing is written before the bot is in the game', () => {
    const bot = panelBot({ scoreboard: null });
    bot.inventory = null;
    const { panel: made, folder } = panel(bot);
    made.lastScan = Date.now();
    made.tick();
    assert.deepStrictEqual(fs.readdirSync(folder), []);
});

test('a price that Coflnet does not have stays empty and is not asked for again at once', async () => {
    let asked = 0;
    const bot = panelBot({ inventory: { 9: thing('diamond_sword', '§6Hyperion', [], { id: 'HYPERION', uuid: 'aaaa1111-2222' }) } });
    const { panel: made, read } = panel(bot, {
        fetchPrice: async () => {
            asked++;
            throw new Error('offline');
        }
    });
    made.lastScan = Date.now();
    made.tick();
    await made.priceOne();
    await made.priceOne();
    made.tick();
    assert.strictEqual(asked, 1);
    assert.strictEqual(read().inventory.items[0].value, null);
    assert.strictEqual(read().inventory.items[0].priced, true);      // looked up, and there is none
});

test('the auction house is looked at and the bot is given back', async () => {
    const bot = panelBot({
        auctions: {
            10: thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: 'u-1' }),
            11: thing('golden_axe', '§5Treecapitator', SOLD, { id: 'TREECAPITATOR_AXE', uuid: 'u-2' }),
            12: thing('bow', '§6Terminator', EXPIRED, { id: 'TERMINATOR', uuid: 'u-3' }),
            49: thing('arrow', '§aGo Back', ['§7To Auction House'])
        }
    });
    const { panel: made, state, read, asked } = panel(bot);
    assert.strictEqual(await made.refresh(), true);
    assert.deepStrictEqual(bot.said, ['/ah']);
    assert.deepStrictEqual(bot.clicks, ['Auction House:15']);
    assert.strictEqual(bot.currentWindow, null);
    assert.strictEqual(state.get(), null);
    assert.deepStrictEqual(asked, ['/cofl get json']);
    const data = read();
    assert.deepStrictEqual(data.auctions.items.map((entry) => [entry.name, entry.status, entry.price]), [
        ['Hyperion', 'active', 1250000], ['Treecapitator', 'sold', 900000], ['Terminator', 'expired', 2000000]
    ]);
    assert.strictEqual(data.note.ok, true);
    assert.match(data.note.text, /3 auctions/);
});

test('an account without auctions has an empty list, and no menu is clicked', async () => {
    const bot = panelBot({ auctions: null });
    const { panel: made, state, read } = panel(bot);
    assert.deepStrictEqual(await made.scanAuctions(), []);
    assert.deepStrictEqual(bot.clicks, []);
    assert.strictEqual(state.get(), null);
    made.tick();
    assert.deepStrictEqual(read().auctions.items, []);
});

test('a menu that is not the auction house costs one attempt, not the bot', async () => {
    for (const options of [{ ahMenu: () => menu('SkyBlock Menu', { 13: thing('nether_star', '§aSkyBlock Menu') }) },
        { manageMenu: () => menu('Create BIN Auction', { 13: thing('stone', '§7Click an item') }) }]) {
        const bot = panelBot(options);
        const { panel: made, state } = panel(bot);
        assert.strictEqual(await made.scanAuctions(), null);
        assert.strictEqual(bot.currentWindow, null);
        assert.strictEqual(state.get(), null);
        assert.strictEqual(made.data.auctions, null);
    }
});

test('the bot is not taken while it is busy', async () => {
    const bot = panelBot();
    const { panel: made, state } = panel(bot, { state: fakeState('buying') });
    assert.strictEqual(await made.visitAuctions(), null);
    assert.deepStrictEqual(bot.said, []);
    assert.strictEqual(state.get(), 'buying');
});

test('expired auctions are queued to be collected and listed again', async () => {
    const bot = panelBot({
        auctions: {
            10: thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: 'u-1' }),
            12: thing('bow', '§6Terminator', EXPIRED, { id: 'TERMINATOR', uuid: 'u-3' }),
            13: thing('bow', '§6Juju Shortbow', EXPIRED, { id: 'JUJU_SHORTBOW', uuid: 'u-4' })
        }
    });
    const { panel: made, state, relist, read } = panel(bot);
    assert.strictEqual(await made.command('relist'), true);
    assert.deepStrictEqual(state.queue, [{ action: 'u-3', state: 'expired', priority: 3 }, { action: 'u-4', state: 'expired', priority: 3 }]);
    assert.deepStrictEqual([...relist.forceRelist], ['u-3', 'u-4']);
    assert.strictEqual(state.get(), null);
    assert.match(read().note.text, /2 expired auctions/);
});

test('nothing is queued when no auction has expired', async () => {
    const bot = panelBot();
    const { panel: made, state, relist, read } = panel(bot);
    assert.strictEqual(await made.command('relist'), true);
    assert.deepStrictEqual(state.queue, []);
    assert.strictEqual(relist.forceRelist.size, 0);
    assert.strictEqual(read().note.text, 'No expired auctions.');
});

function fullInventory() {
    return {
        9: thing('diamond_sword', '§6Hyperion', ['§7Damage'], { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
        10: thing('paper', '§fEnchanted Paper', [], { id: 'ENCHANTED_PAPER' }, 16),
        11: thing('bow', '§6Terminator', ['§8* Soulbound *'], { id: 'TERMINATOR', uuid: 'bbbb1111-2222' }),
        12: thing('golden_axe', '§5Treecapitator', [], { id: 'TREECAPITATOR_AXE', uuid: 'cccc1111-2222' }),
        13: thing('stick', '§fCheap Stick', [], { id: 'CHEAP_STICK', uuid: 'dddd1111-2222' }),
        20: { name: 'stone', displayName: 'Stone', count: 1, components: [] },
        44: thing('nether_star', '§aSkyBlock Menu §7(Click)', [], { id: 'SKYBLOCK_MENU' })
    };
}

function pricesByTag(item) {
    const tag = itemView(item).tag;
    if (tag === 'HYPERION') return { median: 900000000, volume: 5, lbin: 880000000 };
    if (tag === 'TREECAPITATOR_AXE') return { median: 1200000, volume: 9, lbin: 1100000 };
    if (tag === 'CHEAP_STICK') return { median: 120, volume: 50, lbin: 100 };
    return null;
}

test('"sell all" lists what can be sold, with a price from Coflnet, and says what it left', async () => {
    const bot = panelBot({ inventory: fullInventory() });
    const { panel: made, state, read } = panel(bot, { fetchPrice: async (item) => pricesByTag(item) });
    assert.strictEqual(await made.command('sell all'), true);
    assert.deepStrictEqual(state.queue, [
        { action: { price: 880000000, auctionID: 'aaaa1111-2222', inv: 'aaaa1111-2222', time: null, name: 'Hyperion', tag: 'HYPERION' }, state: 'listingNoName', priority: 10 },
        { action: { price: 1100000, auctionID: 'cccc1111-2222', inv: 'cccc1111-2222', time: null, name: 'Treecapitator', tag: 'TREECAPITATOR_AXE' }, state: 'listingNoName', priority: 10 }
    ]);
    const note = read().note;
    assert.strictEqual(note.ok, true);
    assert.match(note.text, /^Listing 2 items for 881,100,000 coins in total\./);
    assert.match(note.text, /Cheap Stick: worth less than 500 coins/);
    assert.strictEqual(bot.said.length, 0);         // listing itself is done by TPM's own queue
});

test('chosen items are sold only if the slot still holds what the dashboard showed', async () => {
    const bot = panelBot({ inventory: fullInventory() });
    const { panel: made, state, read } = panel(bot, { fetchPrice: async (item) => pricesByTag(item) });
    // 9 is right, 12 was something else when the page was drawn, 11 is soulbound, 30 is empty, "x" is nonsense
    assert.strictEqual(await made.command('sell 9:aaaa1111 12:ffff0000 11:bbbb1111 30:aaaa1111 x'), true);
    assert.deepStrictEqual(state.queue.map((entry) => entry.action.name), ['Hyperion']);
    const note = read().note.text;
    assert.match(note, /slot 12 holds something else now/);
    assert.match(note, /Terminator: soulbound/);
});

test('without a price nothing is listed', async () => {
    const bot = panelBot({ inventory: fullInventory() });
    const { panel: made, state, read } = panel(bot, { fetchPrice: async () => { throw new Error('offline'); } });
    assert.strictEqual(await made.command('sell all'), false);
    assert.deepStrictEqual(state.queue, []);
    assert.match(read().note.text, /Coflnet has no price/);
    for (const broken of [async () => null, async () => ({ median: 'x', lbin: undefined }), async () => ({ median: 0, volume: 0, lbin: 0 }), async () => ({ median: -5, volume: 1, lbin: -5 })]) {
        const again = panel(panelBot({ inventory: fullInventory() }), { fetchPrice: broken });
        assert.strictEqual(await again.panel.command('sell all'), false);
        assert.deepStrictEqual(again.state.queue, []);
    }
});

test('an unknown request and an empty one change nothing', async () => {
    const bot = panelBot({ inventory: fullInventory() });
    const { panel: made, state } = panel(bot);
    assert.strictEqual(await made.command('sell'), false);
    assert.strictEqual(await made.command('destroy everything'), false);
    assert.strictEqual(await made.command(''), false);
    assert.strictEqual(await made.command(null), false);
    assert.deepStrictEqual(state.queue, []);
    assert.deepStrictEqual(bot.said, []);
});

test('what TPM lists, sells and collects itself shows up between two looks at the menu', () => {
    const bot = panelBot();
    const { panel: made, read } = panel(bot);
    made.lastScan = Date.now();
    made.tick();
    made.listed({ name: 'Hyperion', tag: 'HYPERION', uuid: 'u-1', price: 880000000, hours: 48, count: 1 });
    let items = read().auctions.items;
    assert.deepStrictEqual([items[0].name, items[0].status, items[0].price, items[0].tag], ['Hyperion', 'active', 880000000, 'HYPERION']);
    assert.ok(Math.abs(items[0].ends - (Date.now() / 1000 + 48 * 3600)) < 5);
    made.sold('§6Hyperion', 123);               // another price: not this one
    assert.strictEqual(read().auctions.items[0].status, 'active');
    made.sold('§6Hyperion', 880000000);
    assert.strictEqual(read().auctions.items[0].status, 'sold');
    made.collected('Hyperion');
    assert.deepStrictEqual(read().auctions.items, []);
    made.collected('Hyperion');                 // nothing left: fine
    made.sold(null, null);
    made.listed({});
    assert.strictEqual(read().auctions.items.length, 1);
});

test('a menu that is open with nothing going on is closed, so that flips are bought again', () => {
    const bot = panelBot();
    const state = fakeState();
    const { panel: made } = panel(bot, { state: state });
    const start = Date.now();
    assert.strictEqual(made.unstick(start), false);                         // nothing is open: nothing to do
    // the auction house arrived after whoever asked for it had stopped waiting: nobody closes it,
    // and with a menu open every flip is "added to pipeline" instead of bought
    bot.currentWindow = menu('Auction House', {});
    assert.strictEqual(made.unstick(start + 1000), false);                  // seen for the first time
    assert.strictEqual(made.unstick(start + 10 * 1000), false);             // not there for long enough
    assert.ok(bot.currentWindow);
    assert.strictEqual(made.unstick(start + 17 * 1000), true);
    assert.strictEqual(bot.currentWindow, null);
    assert.strictEqual(made.unstick(start + 40 * 1000), false);
    // a menu somebody is using is not a stray one, however long it is open
    bot.currentWindow = menu('BIN Auction View', {});
    state.set('buying');
    assert.strictEqual(made.unstick(start + 20 * 1000), false);
    assert.strictEqual(made.unstick(start + 60 * 1000), false);
    assert.ok(bot.currentWindow);
    // ... and where its user is done and leaves it open, the quarter of a minute starts then
    state.set(null);
    assert.strictEqual(made.unstick(start + 61 * 1000), false);
    assert.strictEqual(made.unstick(start + 70 * 1000), false);
    assert.ok(bot.currentWindow);
    // another menu in its place starts the count over
    bot.currentWindow = menu('Auction House', {});
    assert.strictEqual(made.unstick(start + 77 * 1000), false);
    assert.strictEqual(made.unstick(start + 93 * 1000), true);
    assert.strictEqual(bot.currentWindow, null);
});

test('without a booster cookie the auction house is not asked for, and the bot is not held waiting for it', async () => {
    const bot = panelBot({ ahMenu: houseWithBids(["§7You don't have any outstanding bids."]) });
    const relist = fakeRelist();
    relist.hasCookie = false;                   // the game said so: "You need the Cookie Buff"
    const made = panel(bot, { relist: relist });
    assert.strictEqual(made.panel.reachable(), false);
    made.panel.lastScan = 0;
    made.panel.tick();                          // the regular look is due, and is not taken
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.strictEqual(await made.panel.command('collect'), false);
    assert.deepStrictEqual(bot.said, []);       // "/ah" was never typed
    assert.strictEqual(made.state.get(), null);
    assert.ok(made.read().note.text.includes('auction house') || made.read().note.text.includes('booster cookie'), made.read().note.text);
    // with a cookie it is asked for as ever
    relist.hasCookie = true;
    assert.strictEqual(made.panel.reachable(), true);
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.strictEqual(bot.said.filter((line) => line === '/ah').length, 1);
});

test('an item is in one place: listed again or taken back, it is in the list once and counts once', async () => {
    const bot = panelBot({ inventory: { 9: thing('diamond_sword', '§6Hyperion', [], { id: 'HYPERION', uuid: 'aaaa1111-2222' }), 44: thing('nether_star', '§aSkyBlock Menu §7(Click)', [], { id: 'SKYBLOCK_MENU' }) } });
    const made = panel(bot);
    made.panel.look();
    assert.deepStrictEqual(made.panel.data.inventory.items.map((view) => view.tag), ['HYPERION', 'SKYBLOCK_MENU']);
    // it is listed: from that moment it is an auction, and no longer something in the inventory
    made.panel.listed({ name: 'Hyperion', tag: 'HYPERION', uuid: 'aaaa1111-2222', price: 600000000, hours: 48, count: 1 });
    let data = made.read();
    assert.deepStrictEqual(data.inventory.items.map((view) => view.tag), ['SKYBLOCK_MENU']);
    assert.deepStrictEqual(data.auctions.items.map((entry) => [entry.uuid, entry.status, entry.price]), [['aaaa1111-2222', 'active', 600000000]]);
    assert.ok(Math.abs(data.auctions.items[0].since - Date.now() / 1000) < 5);          // when: so that it can be told from an older look
    // it expired and was listed again for less before anybody opened the list: one entry, the new one
    made.panel.data.auctions.items[0].status = 'expired';
    made.panel.listed({ name: 'Hyperion', tag: 'HYPERION', uuid: 'aaaa1111-2222', price: 582000000, hours: 48, count: 1 });
    data = made.read();
    assert.deepStrictEqual(data.auctions.items.map((entry) => [entry.uuid, entry.status, entry.price]), [['aaaa1111-2222', 'active', 582000000]]);
    // taken back (expired, or to be listed for less): it is off the list
    made.panel.listed({ name: 'Stick', tag: 'STICK', uuid: 'bbbb1111-2222', price: 500, hours: 48, count: 1 });
    made.panel.unlisted('aaaa1111-2222');
    assert.deepStrictEqual(made.panel.data.auctions.items.map((entry) => entry.uuid), ['bbbb1111-2222']);
    made.panel.unlisted('not-there');
    made.panel.unlisted(null);
    made.panel.unlisted('');
    assert.strictEqual(made.panel.data.auctions.items.length, 1);
    // things without an id of their own are left alone: two of them cannot be told apart
    made.panel.listed({ name: 'Arrow', tag: 'ARROW', price: 600, hours: 48, count: 64 });
    made.panel.listed({ name: 'Arrow', tag: 'ARROW', price: 600, hours: 48, count: 64 });
    assert.strictEqual(made.panel.data.auctions.items.filter((entry) => entry.tag === 'ARROW').length, 2);
});

test('a state that nobody cleared is cleared after two minutes', () => {
    const bot = panelBot();
    bot.currentWindow = menu('Auction House', {});
    const state = fakeState();
    const { panel: made, relist } = panel(bot, { state: state });
    const start = Date.now();
    state.set('expired');
    assert.strictEqual(made.unstick(start + 60 * 1000), false);
    assert.strictEqual(state.get(), 'expired');
    assert.strictEqual(made.unstick(start + 125 * 1000), true);
    assert.strictEqual(state.get(), null);
    assert.strictEqual(bot.currentWindow, null);
    // an idle bot, a bot on its way and a bot that is being stopped are left alone
    assert.strictEqual(made.unstick(start + 999 * 1000), false);
    for (const fine of ['moving', 'DEAAAATHHH']) {
        state.set(fine);
        assert.strictEqual(made.unstick(Date.now() + 999 * 1000), false);
        assert.strictEqual(state.get(), fine);
    }
    // every change of state starts the clock again
    state.set('buying');
    state.set('buying');
    assert.strictEqual(made.unstick(Date.now() + 100 * 1000), false);
    // a start-up check that never ran gets longer, and the bot flips afterwards
    relist.ready = false;
    state.set('getting ready');
    assert.strictEqual(made.unstick(Date.now() + 130 * 1000), false);
    assert.strictEqual(made.unstick(Date.now() + 250 * 1000), true);
    assert.strictEqual(state.get(), null);
    assert.strictEqual(relist.ready, true);
});

test('after a while the auctions are looked at again without being asked, but only by an idle bot', async () => {
    const bot = panelBot();
    const { panel: made, state } = panel(bot);
    made.lastScan = Date.now() - 31 * 60 * 1000;
    state.set('buying');
    made.tick();
    assert.deepStrictEqual(bot.said, []);
    state.set(null);
    made.tick();
    assert.deepStrictEqual(bot.said, ['/ah']);
    made.tick();                                    // not a second time while the first is under way
    assert.deepStrictEqual(bot.said, ['/ah']);
    await new Promise((resolve) => setTimeout(resolve, 60));
    assert.strictEqual(state.get(), null);
    assert.strictEqual(made.data.auctions.items.length, 1);
});

// ---------------------------------------------------------------------------------------
// lower prices for auctions that do not sell

const HYP = 'aaaa1111-2222-3333-4444-555566667777';
const TERM = 'bbbb1111-2222-3333-4444-555566667777';
const HOUR = 3600 * 1000;

/* Run something with other "priceCuts" settings and put the old ones back. */
async function withCuts(settings, run) {
    const before = { ...config.priceCuts };
    Object.assign(config.priceCuts, settings);
    try {
        return await run();
    } finally {
        config.priceCuts = before;
    }
}

/* A panel with a ledger. Taking an auction back puts the item into the inventory, the way
   the game does, unless options.comesBack is false. */
function cutter(options = {}) {
    const bot = panelBot(options.auctions ? { auctions: options.auctions } : {});
    const relist = fakeRelist();
    const made = panel(bot, { relist: relist });
    const book = new Ledger('Tester', { folder: made.folder });
    made.panel.ledger = book;
    relist.delisted = [];
    relist.roundNumber = (number) => number;
    relist.delistAuction = async (uuid) => {
        relist.delisted.push(uuid);
        if (options.comesBack !== false) bot.inventory.slots[20] = thing('diamond_sword', '§6Hyperion', [], { id: 'HYPERION', uuid: uuid });
    };
    return { panel: made.panel, state: made.state, read: made.read, bot: bot, relist: relist, book: book };
}

test('prices are not cut by themselves unless that is switched on', async () => {
    const { panel: made, relist, book, state } = cutter();
    book.listed({ uuid: HYP, name: 'Hyperion', tag: 'HYPERION', price: 2_000_000, paid: 1_000_000 }, Date.now() - 30 * HOUR);
    assert.deepStrictEqual(made.cutSettings(), { afterHours: 0, percent: 3, maxCuts: 3, allowLoss: false });       // as delivered
    assert.strictEqual(await made.reprice(), false);
    assert.deepStrictEqual(relist.delisted, []);
    assert.deepStrictEqual(state.queue, []);
});

test('an auction that waited long enough is taken back and queued to be listed cheaper', async () => {
    await withCuts({ afterHours: 24 }, async () => {
        const { panel: made, relist, book, state, read } = cutter();
        book.listed({ uuid: HYP, name: '§6Hyperion', tag: 'HYPERION', price: 2_000_000, paid: 1_000_000 }, Date.now() - 30 * HOUR);
        book.listed({ uuid: TERM, name: 'Fresh Terminator', tag: 'TERMINATOR', price: 3_000_000, paid: 1_000_000 }, Date.now() - HOUR);
        assert.strictEqual(await made.reprice(), true);
        assert.deepStrictEqual(relist.delisted, [HYP]);                       // not the one listed an hour ago
        assert.deepStrictEqual(state.queue, [{ action: { price: 1_940_000, auctionID: HYP, inv: HYP, time: null, name: 'Hyperion', tag: 'HYPERION' }, state: 'listingNoName', priority: 4 }]);
        const entry = book.find(HYP);
        assert.deepStrictEqual([entry.cuts, entry.price, entry.paid], [1, null, 1_000_000]);
        assert.match(read().note.text, /^Price of Hyperion cut from 2,000,000 to 1,940,000 coins \(cut 1 of 3\)\./);
        assert.strictEqual(read().note.ok, true);
        assert.strictEqual(state.get(), null);
        // one at a time: the next one waits a few minutes
        book.find(TERM).listed = Date.now() - 40 * HOUR;
        assert.strictEqual(await made.reprice(), false);
        assert.deepStrictEqual(relist.delisted, [HYP]);
        assert.strictEqual(await made.reprice(Date.now() + 4 * 60 * 1000), true);
        assert.deepStrictEqual(relist.delisted, [HYP, TERM]);
        assert.strictEqual(state.queue[1].action.price, 2_910_000);
    });
});

test('an auction that does not come back keeps its price', async () => {
    await withCuts({ afterHours: 24 }, async () => {
        const { panel: made, relist, book, state, read } = cutter({ comesBack: false });
        book.listed({ uuid: HYP, name: 'Hyperion', price: 2_000_000, paid: 1_000_000 }, Date.now() - 30 * HOUR);
        assert.strictEqual(await made.reprice(), false);
        assert.deepStrictEqual(relist.delisted, [HYP]);                       // it tried
        assert.deepStrictEqual(state.queue, []);                              // and listed nothing
        assert.deepStrictEqual([book.find(HYP).cuts, book.find(HYP).price], [0, 2_000_000]);
        assert.strictEqual(read().note.ok, false);
        assert.match(read().note.text, /did not come back/);
        assert.strictEqual(made.cutting, false);
    });
});

test('no price is cut into a loss, without a known cost, at the limit, or while the bot is busy', async () => {
    await withCuts({ afterHours: 24, maxCuts: 2 }, async () => {
        const { panel: made, relist, book, state, bot } = cutter();
        const old = Date.now() - 30 * HOUR;
        book.listed({ uuid: HYP, name: 'Tight', price: 1_050_000, paid: 1_000_000 }, old);          // 3% less would lose coins
        book.listed({ uuid: TERM, name: 'Unknown', price: 5_000_000 }, old);                        // nobody knows what it cost
        book.listed({ uuid: 'cccc1111-2222-3333-4444-555566667777', name: 'Cut twice', price: 5_000_000, paid: 1 }, old).cuts = 2;
        assert.strictEqual(await made.reprice(), false);
        assert.deepStrictEqual(relist.delisted, []);
        // something that may be cut, but not now
        book.listed({ uuid: 'dddd1111-2222-3333-4444-555566667777', name: 'Fine', price: 2_000_000, paid: 1_000_000 }, old);
        state.set('buying');
        assert.strictEqual(await made.reprice(), false);
        state.set(null);
        bot.currentWindow = menu('Auction House', {});
        assert.strictEqual(await made.reprice(), false);
        bot.currentWindow = null;
        relist.ready = false;
        assert.strictEqual(await made.reprice(), false);
        made.busy = true;
        relist.ready = true;
        assert.strictEqual(await made.reprice(), false);
        assert.deepStrictEqual(relist.delisted, []);
        made.busy = false;
        assert.strictEqual(await made.reprice(), true);
        assert.deepStrictEqual(relist.delisted, ['dddd1111-2222-3333-4444-555566667777']);
    });
    // told to cut regardless, the first two are cut as well (the one at its limit never)
    await withCuts({ afterHours: 24, maxCuts: 2, allowLoss: true }, async () => {
        const { panel: made, relist, book } = cutter();
        book.listed({ uuid: HYP, name: 'Tight', price: 1_050_000, paid: 1_000_000 }, Date.now() - 30 * HOUR);
        assert.strictEqual(await made.reprice(), true);
        assert.deepStrictEqual(relist.delisted, [HYP]);
    });
});

test('a price can be cut by hand, whatever the schedule says', async () => {
    const { panel: made, relist, book, state, read } = cutter();
    book.listed({ uuid: HYP, name: 'Hyperion', tag: 'HYPERION', price: 2_000_000, paid: 1_000_000 });     // listed this second, schedule off
    book.find(HYP).cuts = 9;                                                                              // and cut often before
    assert.strictEqual(await made.command('cut aaaa1111'), true);
    assert.deepStrictEqual(relist.delisted, [HYP]);
    assert.strictEqual(state.queue[0].action.price, 1_940_000);
    assert.match(read().note.text, /^Price of Hyperion cut from 2,000,000 to 1,940,000 coins\./);
    assert.strictEqual(book.find(HYP).cuts, 10);
    // nothing is done without knowing which auction is meant
    assert.strictEqual(await made.command('cut'), false);
    assert.strictEqual(await made.command('cut ffff0000'), false);
    assert.match(read().note.text, /not known/);
    assert.strictEqual(await made.command('cut aaaa1111'), false);          // it is not listed right now
    assert.deepStrictEqual(relist.delisted, [HYP]);
});

test('by hand: an auction TPM did not list may be cut, a known loss may not', async () => {
    const foreign = cutter({ auctions: { 10: thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: HYP }) } });
    await foreign.panel.scanAuctions();
    const seen = foreign.panel.data.auctions.items[0];
    assert.deepStrictEqual([seen.cut, seen.hold, seen.paid], [1_212_500, '', undefined]);          // 3% off 1,250,000
    assert.strictEqual(await foreign.panel.command('cut aaaa1111'), true);
    assert.deepStrictEqual(foreign.relist.delisted, [HYP]);
    assert.strictEqual(foreign.state.queue[0].action.price, 1_212_500);
    assert.deepStrictEqual([foreign.book.find(HYP).paid, foreign.book.find(HYP).cuts], [null, 1]);

    const tight = cutter();
    tight.book.listed({ uuid: HYP, name: 'Tight', price: 1_050_000, paid: 1_000_000 });
    assert.strictEqual(await tight.panel.command('cut aaaa1111'), false);
    assert.match(tight.read().note.text, /^The price of Tight stays as it is: at 1,018,500 coins it would lose 12,370 coins\.$/);
    assert.deepStrictEqual(tight.relist.delisted, []);
    await withCuts({ allowLoss: true }, async () => {
        assert.strictEqual(await tight.panel.command('cut aaaa1111'), true);
    });
    assert.deepStrictEqual(tight.relist.delisted, [HYP]);
});

test('the list of auctions says what each cost and what its next price would be', async () => {
    const made = cutter({ auctions: {
        10: thing('diamond_sword', '§6Hyperion', ACTIVE, { id: 'HYPERION', uuid: HYP }),
        12: thing('bow', '§6Terminator', EXPIRED, { id: 'TERMINATOR', uuid: TERM })
    } });
    made.book.listed({ uuid: HYP, name: 'Hyperion', price: 1_250_000, paid: 1_240_000 }, Date.now() - 5 * HOUR);
    await made.panel.scanAuctions();
    const [first, second] = made.panel.data.auctions.items;
    assert.deepStrictEqual([first.paid, first.cuts, first.cut], [1_240_000, 0, null]);
    assert.match(first.hold, /it would lose/);
    assert.ok(Math.abs(first.since - (Date.now() - 5 * HOUR) / 1000) < 5, String(first.since));
    assert.deepStrictEqual([second.status, second.cut, second.hold, second.paid], ['expired', undefined, undefined, undefined]);
    made.panel.tick();
    assert.deepStrictEqual(made.read().cuts, { afterHours: 0, percent: 3, maxCuts: 3, allowLoss: false });
});

// ------------------------------------------------------ claiming, and what was bid on

const BID_RUNNING = ['§7Seller: §a[VIP] Someone', '§7Top bid: §61,000 coins', '§7Bidder: §b[MVP§c+§b] Tester', '', '§7Ends in: §e5h 30m 10s', '', '§eClick to inspect!'];
const BID_WON = ['§7Seller: §a[VIP] Someone', '§7Top bid: §6868 coins', '§7Bidder: §b[MVP§c+§b] Tester', '', '§7Status: §aEnded!', '', '§eClick to inspect!'];
const BID_LOST = ['§7Seller: §a[VIP] Someone', '§7Top bid: §65,000 coins', '§7Bidder: §7Other', '', '§7Status: §aEnded!', '', '§eClick to inspect!'];

function houseWithBids(lore) {
    return () => menu('Auction House', {
        11: thing('gold_block', '§aAuctions Browser'),
        13: thing('golden_carrot', '§aView Bids', lore || ['§7You placed §a2 bids§7.']),
        15: thing('golden_horse_armor', '§aManage Auctions')
    });
}

test('an account without bids: the menu says so, and nothing is opened', async () => {
    const bot = panelBot({ ahMenu: houseWithBids(["§7You don't have any outstanding bids."]) });
    const made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(made.read().bids.items, []);
    assert.deepStrictEqual(bot.clicks, []);
    assert.strictEqual(made.read().note.text, 'No bids.');
    assert.strictEqual(made.state.get(), null);
    assert.strictEqual(bot.currentWindow, null);
});

test('bids are written down with what the item would sell for, and what has ended is claimed', async () => {
    const bids = () => menu('Your Bids', {
        10: thing('diamond_sword', '§6Hyperion', BID_RUNNING, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
        11: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }),
        49: thing('arrow', '§aGo Back')
    });
    const bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(bids());
            if (title === 'Your Bids' && slot === 11) {
                open(menu('Auction View', { 13: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }),
                    29: thing('gold_block', '§aCollect Auction', ['§7Click to claim the item!']), 49: thing('arrow', '§aGo Back') }));
            }
        }
    });
    const made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:11', 'Auction View:29']);
    assert.strictEqual(made.read().note.text, '2 bids: 1 claimed, 1 still running.');
    // what was claimed is no longer a bid; what runs is kept, with whose the top bid is
    const left = made.read().bids.items;
    assert.deepStrictEqual(left.map((entry) => [entry.name, entry.tag, entry.status, entry.price, entry.mine]), [['Hyperion', 'HYPERION', 'active', 1000, true]]);
    assert.ok(left[0].ends > Date.now() / 1000);
    // its worth is Coflnet's price for the item, looked up like the inventory's
    assert.strictEqual(left[0].value, null);
    await made.panel.priceOne();
    assert.strictEqual(made.read().bids.items[0].value, 900000);
    assert.strictEqual(made.read().bids.items[0].priced, true);
    // the bot was given back
    assert.strictEqual(made.state.get(), null);
    assert.strictEqual(bot.currentWindow, null);
});

test('bids that piled up are claimed one after the other in a single request', async () => {
    // three that ended and no "Claim All": the list is visited again until none is left
    const left = ['bbbb1111-2222', 'cccc1111-2222', 'dddd1111-2222'];
    const bot = panelBot({
        inventory: { 44: thing('nether_star', '§aSkyBlock Menu §7(Click)', [], { id: 'SKYBLOCK_MENU' }) },
        ahMenu: () => (left.length ? houseWithBids()() : houseWithBids(["§7You don't have any outstanding bids."])()),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) {
                const slots = { 16: thing('diamond_sword', '§6Hyperion', BID_RUNNING, { id: 'HYPERION', uuid: 'aaaa1111-2222' }) };
                left.forEach((uuid, index) => { slots[10 + index] = thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: uuid }); });
                open(menu('Your Bids', slots));
            }
            if (title === 'Your Bids') open(menu('Auction View', { 31: thing('gold_block', '§aCollect Auction') }));
            if (title === 'Auction View' && slot === 31) left.shift();
        }
    });
    const made = panel(bot);
    made.panel.look();
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10', 'Auction View:31', 'Auction House:13', 'Your Bids:10', 'Auction View:31',
        'Auction House:13', 'Your Bids:10', 'Auction View:31']);
    assert.strictEqual(made.read().note.text, '4 bids: 3 claimed, 1 still running.');
    assert.deepStrictEqual(made.read().bids.items.map((entry) => entry.tag), ['HYPERION']);
    // every one of them is the bot's own now, at what was bid, and "sell bought" will list it
    assert.deepStrictEqual(Array.from(made.panel.stock.keys()).sort(), ['bbbb1111-2222', 'cccc1111-2222', 'dddd1111-2222']);
    assert.ok(Array.from(made.panel.stock.values()).every((entry) => entry.paid === 868));
    assert.strictEqual(made.state.get(), null);
    assert.strictEqual(bot.currentWindow, null);
    // a claim that does not work stops it: the same thing is not tried eight times
    const stuck = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }), 11: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'cccc1111-2222' }) }));
            if (title === 'Your Bids') open(menu('Auction View', { 31: thing('gold_block', '§aCollect Auction') }));
        }
    });
    const second = panel(stuck);
    assert.strictEqual(await second.panel.command('bids'), false);
    // the second visit finds what the first one claimed still there: it stops, and says so
    assert.strictEqual(stuck.clicks.filter((click) => click === 'Auction House:13').length, 2);
    assert.strictEqual(stuck.clicks.filter((click) => click === 'Auction View:31').length, 1);
    assert.strictEqual(second.read().note.text, '2 bids; what has ended could not be claimed: a bid that was claimed is still in the list');
    assert.strictEqual(second.read().note.ok, false);
    assert.strictEqual(second.state.get(), null);                                                        // and it gives the bot back
    assert.strictEqual(stuck.currentWindow, null);
});

test('"Claim All" is one click where the list offers it', async () => {
    const bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) {
                open(menu('Your Bids', {
                    10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }),
                    11: thing('stick', '§fStick', BID_LOST, { id: 'STICK', uuid: 'cccc1111-2222' }),
                    12: thing('diamond_sword', '§6Hyperion', BID_RUNNING, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
                    21: thing('cauldron', '§aClaim All', ['§7Click to claim them all!'])
                }));
            }
        }
    });
    const made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:21']);
    assert.strictEqual(made.read().note.text, '3 bids: 2 claimed, 1 still running.');
    assert.deepStrictEqual(made.read().bids.items.map((entry) => [entry.tag, entry.mine]), [['HYPERION', true]]);
});

test('a menu that is not what was expected is left alone, and the bot is given back', async () => {
    // the auction opens without anything to claim
    let bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('Auction View', { 13: thing('stick', '§fStick', BID_WON, { id: 'STICK' }), 29: thing('gold_nugget', '§6Submit Bid'), 31: thing('gold_ingot', '§fBid Amount') }));
        }
    });
    let made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10']);          // nothing was pressed in the auction
    assert.ok(made.read().note.text.includes('could not be claimed'), made.read().note.text);
    assert.strictEqual(made.read().note.ok, false);
    assert.strictEqual(made.read().bids.items.length, 1);                              // still written down
    assert.strictEqual(made.state.get(), null);
    assert.strictEqual(bot.currentWindow, null);
    // two things that look like a claim button: no telling which, so neither
    bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('Auction View', { 29: thing('gold_block', '§aCollect Auction'), 31: thing('gold_nugget', '§aCollect Coins') }));
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10']);
    // something else opens instead of the list of bids
    bot = panelBot({ ahMenu: houseWithBids(), onClick: (title, slot, open) => { if (title === 'Auction House' && slot === 13) open(menu('Auctions Browser', {})); } });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.ok(made.read().note.text.includes('instead of the list of bids'), made.read().note.text);
    assert.strictEqual(made.read().bids, null);
    assert.strictEqual(made.state.get(), null);
    // an auction house whose menu is laid out differently: nothing is clicked at all
    bot = panelBot({ ahMenu: () => menu('Auction House', { 13: thing('golden_horse_armor', '§aManage Auctions') }) });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.deepStrictEqual(bot.clicks, []);
    // the usual place of the claim button holds something to buy with: that is never pressed
    bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('BIN Auction View', { 31: thing('gold_nugget', '§6Buy Item Right Now') }));
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10']);
    // a SkyBlock item that happens to be called like a button is not one
    bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('Auction View', { 13: thing('gold_block', '§aCollect Auction', BID_WON, { id: 'ENCHANTED_GOLD_BLOCK' }) }));
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), false);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10']);
});

test('the claim buttons are found the way TPM has always found them', async () => {
    // "Claim All" is the cauldron, whatever it is called
    let bot = panelBot({ manageMenu: () => menu('Manage Auctions', {
        10: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
        22: thing('cauldron', '§aClaim Everything')
    }) });
    let made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:15', 'Manage Auctions:22']);
    // an ended auction is claimed with the block of gold in slot 31, whatever it says
    bot = panelBot({
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('Auction View', { 13: thing('stick', '§fStick', BID_WON, { id: 'STICK' }), 31: thing('gold_block', '§aSome Words') }));
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:13', 'Your Bids:10', 'Auction View:31']);
});

test('on a co-op with "angryCoopPrevention" only what the account itself sold is collected', async () => {
    const { config } = require('../config.js');
    const before = config.angryCoopPrevention;
    config.angryCoopPrevention = true;
    try {
        const theirs = ['§7Seller: §bPartner', '§7Sold for: §6500,000 coins', '§7Buyer: §aSomeone', '', '§7Status: §aSold!'];
        // the button next to "Claim All" claims one's own; the partner's sale does not count
        let bot = panelBot({ manageMenu: () => menu('Manage Auctions', {
            10: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
            11: thing('stick', '§fStick', theirs, { id: 'STICK', uuid: 'dddd1111-2222' }),
            22: thing('cauldron', '§aClaim All')
        }) });
        let made = panel(bot);
        assert.strictEqual(await made.panel.command('collect'), true);
        assert.deepStrictEqual(bot.clicks, ['Auction House:15', 'Manage Auctions:21']);
        assert.strictEqual(made.read().note.text, 'Collected 1 sold auction.');
        // only the partner sold something: nothing is pressed
        bot = panelBot({ manageMenu: () => menu('Manage Auctions', { 11: thing('stick', '§fStick', theirs, { id: 'STICK', uuid: 'dddd1111-2222' }), 22: thing('cauldron', '§aClaim All') }) });
        made = panel(bot);
        assert.strictEqual(await made.panel.command('collect'), true);
        assert.deepStrictEqual(bot.clicks, ['Auction House:15']);
    } finally {
        config.angryCoopPrevention = before;
    }
});

test('the coins of sold auctions are collected; expired ones are left for relisting', async () => {
    // only sold ones: "Claim All" takes them in one click
    let bot = panelBot({ manageMenu: () => menu('Manage Auctions', {
        10: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
        11: thing('diamond_axe', '§5Treecapitator', ACTIVE, { id: 'TREECAPITATOR_AXE', uuid: 'cccc1111-2222' }),
        21: thing('cauldron', '§aClaim All')
    }) });
    let made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:15', 'Manage Auctions:21']);
    assert.strictEqual(made.read().note.text, 'Collected 1 sold auction.');
    // an expired one among them: "Claim All" would take it back too, so the sold one is opened by itself
    bot = panelBot({
        manageMenu: () => menu('Manage Auctions', {
            10: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION', uuid: 'aaaa1111-2222' }),
            11: thing('diamond_axe', '§5Treecapitator', EXPIRED, { id: 'TREECAPITATOR_AXE', uuid: 'cccc1111-2222' }),
            21: thing('cauldron', '§aClaim All')
        }),
        onClick: (title, slot, open) => {
            if (title === 'Manage Auctions' && slot === 10) open(menu('BIN Auction View', { 13: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION' }), 31: thing('gold_block', '§aCollect Auction') }));
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:15', 'Manage Auctions:10', 'BIN Auction View:31']);
    // nothing sold: nothing is clicked in the list
    bot = panelBot();
    made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(bot.clicks, ['Auction House:15']);
    assert.strictEqual(made.read().note.text, 'No sold auctions to collect.');
    assert.strictEqual(made.state.get(), null);
});

test('sold auctions that piled up are collected one after the other in a single request', async () => {
    const view = () => menu('BIN Auction View', { 13: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION' }), 31: thing('gold_block', '§aCollect Auction') });
    // three that sold and one that expired: "Claim All" would take the expired one back, so they are opened one by one
    const list = (uuids) => () => {
        const slots = { 20: thing('diamond_axe', '§5Treecapitator', EXPIRED, { id: 'TREECAPITATOR_AXE', uuid: 'eeee1111-2222' }), 21: thing('cauldron', '§aClaim All') };
        uuids.forEach((uuid, index) => { slots[10 + index] = thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION', uuid: uuid }); });
        return menu('Manage Auctions', slots);
    };
    const round = ['Auction House:15', 'Manage Auctions:10', 'BIN Auction View:31'];
    let left = ['aaaa1111-2222', 'bbbb1111-2222', 'cccc1111-2222'];
    let bot = panelBot({
        manageMenu: () => list(left)(),
        onClick: (title, slot, open) => {
            if (title === 'Manage Auctions' && slot === 10) open(view());
            if (title === 'BIN Auction View' && slot === 31) left = left.slice(1);
        }
    });
    let made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(left, []);
    assert.deepStrictEqual(bot.clicks, [...round, ...round, ...round]);
    assert.strictEqual(made.read().note.text, 'Collected 3 sold auctions.');
    assert.strictEqual(made.state.get(), null);
    // collecting changes nothing (the game did not take the click): it is said, and not tried eight times
    bot = panelBot({
        manageMenu: list(['aaaa1111-2222', 'bbbb1111-2222']),
        onClick: (title, slot, open) => { if (title === 'Manage Auctions' && slot === 10) open(view()); }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), false);
    assert.deepStrictEqual(bot.clicks, [...round, 'Auction House:15']);
    assert.strictEqual(made.read().note.text, 'Nothing was collected: an auction that was collected is still in the list');
    // the first is collected and the second cannot be: both are said
    left = ['aaaa1111-2222', 'bbbb1111-2222'];
    bot = panelBot({
        manageMenu: () => list(left)(),
        onClick: (title, slot, open) => {
            if (title === 'Manage Auctions' && slot === 10) open(left.length === 2 ? view() : menu('BIN Auction View', { 13: thing('diamond_sword', '§6Hyperion', SOLD, { id: 'HYPERION' }) }));
            if (title === 'BIN Auction View' && slot === 31) left = left.slice(1);
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), false);
    assert.deepStrictEqual(bot.clicks, [...round, 'Auction House:15', 'Manage Auctions:10']);
    assert.ok(made.read().note.text.startsWith('Collected 1 sold auction, then it stopped: the auction shows nothing to claim.'), made.read().note.text);
    assert.strictEqual(made.read().note.ok, false);
    // a flip comes in between two visits: what was collected is said, the rest waits for the next time
    left = ['aaaa1111-2222', 'bbbb1111-2222'];
    bot = panelBot({
        manageMenu: () => list(left)(),
        onClick: (title, slot, open) => {
            if (title === 'Manage Auctions' && slot === 10) open(view());
            if (title === 'BIN Auction View' && slot === 31) { left = left.slice(1); made.state.set('buying'); }
        }
    });
    made = panel(bot);
    assert.strictEqual(await made.panel.command('collect'), true);
    assert.deepStrictEqual(bot.clicks, round);
    assert.strictEqual(made.read().note.text, 'Collected 1 sold auction.');
    assert.strictEqual(made.state.get(), 'buying');                    // the flip keeps the bot
});

// ------------------------------------------ what the bot itself brought into the inventory

const MENU = () => thing('nether_star', '§aSkyBlock Menu §7(Click)', [], { id: 'SKYBLOCK_MENU' });
const hyperion = (uuid = 'aaaa1111-2222') => thing('diamond_sword', '§6Hyperion', ['§7Damage'], { id: 'HYPERION', uuid: uuid });

function put(bot, slot, item) {
    bot.inventory.slots[slot] = item;
    if (item) item.slot = slot;
}

function inventoryOf(made) {
    made.panel.look();
    const out = {};
    for (const view of made.panel.data.inventory.items) out[view.slot] = [view.bought, view.paid];
    return out;
}

test('an item the bot bought counts at what it cost until it is listed, also after a restart', async () => {
    const bot = panelBot({ inventory: { 44: MENU() } });
    const made = panel(bot);
    assert.deepStrictEqual(inventoryOf(made), { 44: [false, null] });
    // "You purchased Hyperion for 1,250,000 coins!", and the item arrives
    made.panel.bought('§6Hyperion', 1250000);
    put(bot, 9, hyperion());
    assert.deepStrictEqual(inventoryOf(made), { 9: [true, 1250000], 44: [false, null] });
    made.panel.write();
    assert.deepStrictEqual(made.read().inventory.items.map((view) => [view.tag, view.bought, view.paid]), [['HYPERION', true, 1250000], ['SKYBLOCK_MENU', false, null]]);
    // TPM is restarted: the item is still the bot's, at the same cost
    const next = new Panel(bot, 'Tester', fakeState(), fakeRelist(), { getWs: () => new EventEmitter(), handleCommand: () => { } },
        { onIslandCheck: () => true }, { folder: made.folder, timers: false });
    next.look();
    assert.deepStrictEqual(next.data.inventory.items.map((view) => [view.tag, view.bought, view.paid]), [['HYPERION', true, 1250000], ['SKYBLOCK_MENU', false, null]]);
    // it is listed: gone from the inventory, and after a moment from the list
    put(bot, 9, null);
    next.look();
    assert.strictEqual(next.stock.size, 1);                              // it may only be on its way
    next.takeStock(next.data.inventory.items, Date.now() + 100000);
    assert.strictEqual(next.stock.size, 0);
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(path.join(made.folder, 'stock-Tester.json'), 'utf8')).items, {});
});

test('what lies in the inventory without the bot having brought it is not the bot\'s', () => {
    const bot = panelBot({ inventory: { 9: hyperion('eeee1111-2222'), 44: MENU() } });
    const made = panel(bot);
    assert.deepStrictEqual(inventoryOf(made), { 9: [false, null], 44: [false, null] });          // it was there before
    put(bot, 10, hyperion('ffff1111-2222'));                                                     // put there by hand
    assert.deepStrictEqual(inventoryOf(made)[10], [false, null]);
    // two of them bought at once, at different prices: each is matched to its message by name
    made.panel.bought('§6Hyperion', 100);
    made.panel.bought('§5Treecapitator', 200);
    put(bot, 11, thing('diamond_axe', '§5Treecapitator', [], { id: 'TREECAPITATOR_AXE', uuid: 'cccc1111-2222' }));
    put(bot, 12, hyperion('dddd1111-2222'));
    const seen = inventoryOf(made);
    assert.deepStrictEqual([seen[11], seen[12]], [[true, 200], [true, 100]]);
    // a stack has no id of its own: it cannot be told from another one, so it is never counted
    made.panel.bought('§fEnchanted Paper', 5000);
    put(bot, 13, thing('paper', '§fEnchanted Paper', [], { id: 'ENCHANTED_PAPER' }, 16));
    assert.deepStrictEqual(inventoryOf(made)[13], [false, null]);
});

test('outside of SkyBlock nothing is concluded from what is missing', () => {
    const bot = panelBot({ inventory: { 44: MENU() } });
    const made = panel(bot);
    made.panel.look();
    made.panel.bought('§6Hyperion', 1250000);
    put(bot, 9, hyperion());
    assert.deepStrictEqual(inventoryOf(made)[9], [true, 1250000]);
    // the lobby: another inventory altogether, without the SkyBlock menu
    put(bot, 9, null);
    put(bot, 44, null);
    put(bot, 36, thing('compass', '§aGame Menu', [], null));
    made.panel.look();
    made.panel.takeStock(made.panel.data.inventory.items, Date.now() + 500000);
    assert.strictEqual(made.panel.stock.size, 1);
    // back on the island it is all still there
    put(bot, 36, null);
    put(bot, 44, MENU());
    put(bot, 9, hyperion());
    assert.deepStrictEqual(inventoryOf(made)[9], [true, 1250000]);
});

test('an item that comes back from the auction house, or is claimed from the bids, is the bot\'s too', async () => {
    // taken back for a lower price, or expired: the ledger knows what it cost, or at least what was asked
    let bot = panelBot({ inventory: { 44: MENU() } });
    let made = panel(bot);
    made.panel.ledger = { find: (uuid) => ({ 'aaaa1111-2222': { paid: 900000, price: 1200000 }, 'bbbb1111-2222': { paid: null, price: 500000 } })[uuid] || null, items: [] };
    made.panel.look();
    put(bot, 9, hyperion('aaaa1111-2222'));
    put(bot, 10, hyperion('bbbb1111-2222'));
    assert.deepStrictEqual(inventoryOf(made), { 9: [true, 900000], 10: [true, 500000], 44: [false, null] });
    // won on an auction and claimed: the bot's, at what was bid
    bot = panelBot({
        inventory: { 44: MENU() },
        ahMenu: houseWithBids(),
        onClick: (title, slot, open) => {
            if (title === 'Auction House' && slot === 13) open(menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) }));
            if (title === 'Your Bids' && slot === 10) open(menu('Auction View', { 31: thing('gold_block', '§aCollect Auction') }));
        }
    });
    made = panel(bot);
    made.panel.look();
    assert.strictEqual(await made.panel.command('bids'), true);
    assert.deepStrictEqual(Array.from(made.panel.stock), [['bbbb1111-2222', { paid: 868, at: made.panel.stock.get('bbbb1111-2222').at }]]);
    put(bot, 9, thing('stick', '§fStick', [], { id: 'STICK', uuid: 'bbbb1111-2222' }));
    assert.deepStrictEqual(inventoryOf(made)[9], [true, 868]);
});

test('"sell bought" lists what the bot brought in, and leaves the rest of the inventory alone', async () => {
    const bot = panelBot({ inventory: { 9: hyperion('eeee1111-2222'), 44: MENU() } });       // somebody's own sword
    const made = panel(bot);
    made.panel.look();
    assert.strictEqual(await made.panel.command('sell bought'), false);                      // nothing of the bot's is there
    assert.deepStrictEqual(made.state.queue, []);
    made.panel.bought('§5Treecapitator', 200000);
    put(bot, 10, thing('diamond_axe', '§5Treecapitator', [], { id: 'TREECAPITATOR_AXE', uuid: 'cccc1111-2222' }));
    made.panel.look();
    assert.strictEqual(await made.panel.command('sell bought'), true);
    assert.deepStrictEqual(made.state.queue.map((entry) => [entry.state, entry.action.inv, entry.action.price]), [['listingNoName', 'cccc1111-2222', 900000]]);
    // "sell all" still means all of it
    made.state.queue.length = 0;
    assert.strictEqual(await made.panel.command('sell all'), true);
    assert.deepStrictEqual(made.state.queue.map((entry) => entry.action.inv).sort(), ['cccc1111-2222', 'eeee1111-2222']);
});

test('a list of the bot\'s own that was tampered with does no harm', () => {
    const bot = panelBot({ inventory: { 9: hyperion(), 44: MENU() } });
    const first = panel(bot);
    for (const content of ['', '{', '[]', '{"items": 5}', JSON.stringify({ items: { 'aaaa1111-2222': { paid: 'lots', at: 'now' }, ['x'.repeat(80)]: { paid: 1 }, other: null } })]) {
        fs.writeFileSync(path.join(first.folder, 'stock-Tester.json'), content);
        const made = new Panel(bot, 'Tester', fakeState(), fakeRelist(), { getWs: () => new EventEmitter(), handleCommand: () => { } },
            { onIslandCheck: () => true }, { folder: first.folder, timers: false });
        made.look();
        const view = made.data.inventory.items.find((entry) => entry.slot === 9);
        assert.strictEqual(view.paid, null, content);                   // never a cost that is not a number
        assert.ok(made.stock.size <= 1, content);
    }
});

// ---------------------------------------------------------------------- the booster cookie

test('the cookie: whether one is active and when it runs out', () => {
    const { config } = require('../config.js');
    const made = panel(panelBot());
    const relist = made.relist;
    made.panel.tick();
    assert.deepStrictEqual(made.read().cookie, { active: null, ends: null });               // TPM has not read it yet
    relist.cookieTime = 3 * 24 * HOUR;                                                      // "Duration: 3d" in the SkyBlock menu
    const before = Date.now();
    made.panel.tick();
    const cookie = made.read().cookie;
    assert.strictEqual(cookie.active, true);
    assert.ok(Math.abs(cookie.ends - (before + 3 * 24 * HOUR) / 1000) < 5, String(cookie.ends));
    // time passes: the end stays where it is, it does not move along with the clock
    made.panel.lookAtCookie(before + 2 * HOUR);
    assert.strictEqual(made.panel.data.cookie.ends, cookie.ends);
    // it has run out: no cookie, and no end to name
    made.panel.lookAtCookie(before + 4 * 24 * HOUR);
    assert.deepStrictEqual(made.panel.data.cookie, { active: false, ends: null });
    // the game said there is none ("You need the Cookie Buff"): that counts whatever was read before
    made.panel.lookAtCookie(before);
    relist.hasCookie = false;
    made.panel.lookAtCookie(before);
    assert.deepStrictEqual(made.panel.data.cookie, { active: false, ends: null });
    // one was eaten: TPM adds four days to what it knows, and the end moves
    relist.hasCookie = true;
    relist.cookieTime += 4 * 24 * HOUR;
    made.panel.lookAtCookie(before + HOUR);
    assert.ok(Math.abs(made.panel.data.cookie.ends - (before + HOUR + 7 * 24 * HOUR) / 1000) < 5);
    // a bot that flips from the hub needs none, and says nothing about one
    const kept = config.useCookie;
    config.useCookie = false;
    try {
        made.panel.lookAtCookie(before);
        assert.strictEqual(made.panel.data.cookie, null);
    } finally {
        config.useCookie = kept;
    }
});

test('the next cookie is got while the last one still runs, and not more often than every half hour', async () => {
    const { config } = require('../config.js');
    assert.strictEqual(config.autoCookie, '1h');
    const made = panel(panelBot());
    const relist = made.relist;
    const asked = [];
    let answer;
    relist.hasCookie = true;
    relist.buyCookie = async (seconds) => {
        asked.push([Math.round(seconds), made.state.get()]);
        if (!answer) relist.cookieTime += 4 * 24 * HOUR;
        return answer;
    };
    const start = Date.now();
    // nothing is known about the cookie: nothing is bought on a guess
    assert.strictEqual(await made.panel.feedCookie(start), false);
    relist.cookieTime = 2 * HOUR;
    made.panel.lookAtCookie(start);
    assert.strictEqual(await made.panel.feedCookie(start), false);                          // two hours left: not yet
    assert.deepStrictEqual(asked, []);
    // less than "autoCookie" is left: TPM's own way of buying one is used, and no flip is opened meanwhile
    assert.strictEqual(await made.panel.feedCookie(start + 90 * 60000), true);
    assert.deepStrictEqual(asked, [[1800, 'cookie']]);
    assert.strictEqual(made.state.get(), null);                                              // the bot was given back
    assert.strictEqual(made.read().note.text, 'Ate a new booster cookie.');
    made.panel.lookAtCookie(start + 90 * 60000);
    assert.ok(made.panel.data.cookie.ends * 1000 > start + 4 * 24 * HOUR);                   // four days more
    // it did not work (too expensive, the inventory is full): said so, and not tried again for half an hour
    relist.cookieTime = HOUR / 2;
    made.panel.lookAtCookie(start + 10 * HOUR);
    made.panel.cookieTried = 0;
    answer = 'Cookie expensive :(';
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR), false);
    assert.strictEqual(made.read().note.text, 'No new booster cookie: Cookie expensive :(');
    assert.strictEqual(made.read().note.ok, false);
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 10 * 60000), false);
    assert.strictEqual(asked.length, 2);
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 25 * 60000), false);  // still within the half hour
    assert.strictEqual(asked.length, 2);
    made.panel.cookieTried = 0;
    // not while the bot is at something else, not once the cookie has run out (it cannot buy one then), and not when told not to
    made.state.set('buying');
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 26 * 60000), false);
    made.state.set(null);
    assert.strictEqual(await made.panel.feedCookie(start + 11 * HOUR), false);               // past its end
    relist.hasCookie = false;
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 26 * 60000), false);
    relist.hasCookie = true;
    const kept = config.autoCookie;
    try {
        for (const off of ['', '0', 'off', undefined]) {
            config.autoCookie = off;
            assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 26 * 60000), false, String(off));
        }
    } finally {
        config.autoCookie = kept;
    }
    assert.strictEqual(asked.length, 2);
    // a way of buying that throws does not take the bot with it
    relist.buyCookie = async () => { throw new Error('the bazaar did not open'); };
    made.panel.cookieTried = 0;
    assert.strictEqual(await made.panel.feedCookie(start + 10 * HOUR + 27 * 60000), false);
    assert.strictEqual(made.state.get(), null);
    assert.ok(made.read().note.text.includes('the bazaar did not open'));
});

test('a purchase counts from the moment the game confirms it until its item is seen or listed', async () => {
    const bot = panelBot({ inventory: { 44: MENU() } });
    const made = panel(bot);
    const pending = () => { made.panel.look(); made.panel.write(); return made.read().pending; };
    assert.strictEqual(pending(), 0);
    // bought: the coins have left the purse and the item is not there yet
    made.panel.bought('§6Heroic Hyperion', 45000000);
    assert.strictEqual(made.panel.pendingCoins(), 45000000);
    assert.strictEqual(pending(), 45000000);
    // it arrives: from now on it is that item that counts, once
    put(bot, 9, thing('diamond_sword', '§6Heroic Hyperion §6✪', [], { id: 'HYPERION', uuid: 'aaaa1111-2222' }));
    assert.strictEqual(pending(), 0);
    assert.deepStrictEqual(made.panel.data.inventory.items.map((view) => [view.tag, view.bought, view.paid]).slice(0, 1), [['HYPERION', true, 45000000]]);
    // a second one is bought while the first still lies there, and the first is listed, under the
    // name TPM lists things by: the item goes, the second purchase still counts
    made.panel.bought('§6Heroic Hyperion', 46000000);
    made.panel.listed({ name: 'heroic hyperion', tag: 'HYPERION', uuid: 'aaaa1111-2222', price: 60000000, hours: 48, count: 1 });
    assert.strictEqual(made.panel.stock.size, 0);
    assert.strictEqual(made.panel.pendingCoins(), 46000000);
    // bought and listed before anybody looked at the inventory: the purchase is settled by the listing
    made.panel.listed({ name: 'heroic hyperion', tag: 'HYPERION', uuid: 'eeee1111-2222', price: 60000000, hours: 48, count: 1 });
    assert.strictEqual(pending(), 0);
    // bought while the inventory was full: it waits in "View Bids", and is counted there once that is looked at
    made.panel.bought('§fStick', 868);
    assert.strictEqual(pending(), 868);
    const bids = () => menu('Your Bids', { 10: thing('stick', '§fStick', BID_WON, { id: 'STICK', uuid: 'bbbb1111-2222' }) });
    assert.strictEqual(made.panel.sawBids(bids()).length, 1);
    assert.strictEqual(pending(), 0);
    // another one is bought and arrives normally: the stick that still waits among the bids is not taken for it
    made.panel.bought('§fStick', 900);
    made.panel.sawBids(bids());
    assert.strictEqual(pending(), 900);
    // two of the same bought: one listing settles one
    made.panel.bought('§fStick', 100);
    assert.strictEqual(pending(), 1000);
    made.panel.listed({ name: 'stick', tag: 'STICK', uuid: 'dddd1111-2222', price: 500, hours: 48, count: 1 });
    assert.strictEqual(pending(), 100);
    // an item that never shows up anywhere stops counting after half an hour
    made.panel.takeStock(made.panel.data.inventory.items, Date.now() + 31 * 60000);
    assert.strictEqual(made.panel.pending.length, 0);
    assert.strictEqual(pending(), 0);
    // a price that is no number counts as nothing, and does no harm
    made.panel.bought('§fStick', 'many');
    assert.strictEqual(pending(), 0);
});

test('a purchase made right before TPM stopped still counts after the restart, and its item is the bot\'s', async () => {
    const bot = panelBot({ inventory: { 44: MENU() } });
    const first = panel(bot);
    first.panel.look();
    first.panel.bought('§6Heroic Hyperion', 45000000);
    first.panel.bought('§fStick', 868);
    const file = first.panel.stockFile;
    assert.deepStrictEqual(JSON.parse(fs.readFileSync(file, 'utf8')).pending.map((entry) => [entry.name, entry.paid]), [['Heroic Hyperion', 45000000], ['Stick', 868]]);
    // TPM is stopped before it looked at the inventory again; the Hyperion arrived meanwhile, the stick did not
    put(bot, 9, thing('diamond_sword', '§6Heroic Hyperion §6✪', [], { id: 'HYPERION', uuid: 'aaaa1111-2222' }));
    put(bot, 10, thing('diamond_axe', '§5Treecapitator', [], { id: 'TREECAPITATOR_AXE', uuid: 'ffff1111-2222' }));
    const second = panel(bot, { folder: first.panel.folder });
    assert.strictEqual(second.panel.pendingCoins(), 45000868);
    second.panel.look();
    second.panel.write();
    const data = second.read();
    assert.strictEqual(data.pending, 868);                                                 // the stick is still on its way
    const seen = Object.fromEntries(data.inventory.items.map((view) => [view.tag, [view.bought, view.paid]]));
    assert.deepStrictEqual(seen.HYPERION, [true, 45000000]);                               // what was bought right before the stop
    assert.deepStrictEqual(seen.TREECAPITATOR_AXE, [false, null]);                         // what was there anyway is nobody's purchase
    // a file somebody wrote nonsense into does no harm, and old purchases are not taken up again
    fs.writeFileSync(file, JSON.stringify({ v: 1, items: {}, pending: [null, 'Stick', { name: 5, paid: 1, at: Date.now() }, { name: 'Stick', paid: -4, at: Date.now() },
        { name: 'Old', paid: 7, at: Date.now() - 31 * 60000 }, { name: 'No time', paid: 7 }, { name: 'x'.repeat(500), paid: 3, at: Date.now() }] }));
    const third = panel(bot, { folder: first.panel.folder });
    assert.deepStrictEqual(third.panel.pending.map((entry) => [entry.name.length, entry.paid]), [[5, null], [120, 3]]);
    fs.writeFileSync(file, JSON.stringify({ v: 1, items: {}, pending: 'everything' }));
    assert.strictEqual(panel(bot, { folder: first.panel.folder }).panel.pending.length, 0);
});
