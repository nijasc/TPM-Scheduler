// nijasc-tpm: checks of TPM-bot/Verify.js, which places the one bid Coflnet asks for to
// verify an account. Run by CI before every build, from an empty folder (see
// compat.test.js for why).
//
// The server is played by a small script: it opens the menus Hypixel opens, changes the
// amount when the sign is answered and says that the bid was placed. What matters is
// what the verifier refuses to do when a menu is not what it must be.

const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');

const compat = require('../TPM-bot/Compat.js');
const registry = require('prismarine-registry')(compat.MINECRAFT_VERSION);
const { CoflVerifier, pickAuction, coinAmounts, MAX_BID } = require('../TPM-bot/Verify.js');

const OWN = 'f'.repeat(32);
const AUCTION = 'a'.repeat(32);

function text(value) {
    return { type: 'string', value: value };
}

function menuItem(name, title, lore) {
    return {
        type: 1, count: 1, metadata: 0, nbt: null, name: name, displayName: name, stackSize: 64,
        components: [{ type: 'custom_name', data: text(title) }, { type: 'lore', data: (lore || []).map(text) }]
    };
}

function menu(title, slots) {
    const list = new Array(90).fill(null);
    for (const key of Object.keys(slots)) {
        list[key] = slots[key];
        list[key].slot = Number(key);
    }
    return { id: 7, title: text(title), slots: list, inventoryStart: 54 };
}

function commas(value) {
    return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

/* A bot in front of a scripted auction. options:
     startingBid   what the auction shows first
     afterSign     (typed) => the amount the menu shows after the sign was answered
     confirmSays   (amount) => the amount the confirmation names
     noConfirm     the bid goes in without a confirmation menu
     silent        the server never says that the bid was placed */
function auctionBot(options = {}) {
    const client = new EventEmitter();
    client.written = [];
    client.write = (name, params) => { client.written.push({ name: name, params: params }); };
    const bot = new EventEmitter();
    bot._client = client;
    bot.registry = registry;
    bot.currentWindow = null;
    bot.uuid = OWN;
    bot.username = 'Tester';
    bot.said = [];
    bot.clicks = [];
    bot.signs = [];
    bot.closed = 0;
    bot.placed = null;
    compat.setup(bot);

    let amount = options.startingBid === undefined ? 500 : options.startingBid;
    let signOpen = false;
    const view = () => menu('Auction View', {
        13: menuItem('stone', 'Some junk'),
        29: menuItem(options.button || 'gold_nugget', 'Submit Bid', [`New bid: ${commas(amount)} coins`, '', 'Click to bid!']),
        31: menuItem('gold_ingot', `Bid Amount: ${commas(amount)} coins`, ['Click to edit amount!']),
        33: menuItem('filled_map', 'Bid History')
    });
    const open = (window) => setTimeout(() => {
        bot.currentWindow = window;
        bot.emit('windowOpen', window);
    }, 3);
    const say = (line) => setTimeout(() => bot.emit('message', { getText: () => line }, 'system'), 3);
    const title = () => compat.windowTitle(bot.currentWindow ? bot.currentWindow.title : null);

    bot.chat = (message) => {
        bot.said.push(message);
        if (message.startsWith('/viewauction ')) open(options.firstMenu ? options.firstMenu() : view());
    };
    bot.betterClick = (slot) => {
        const name = title();
        bot.clicks.push(`${name}:${slot}`);
        if (name === 'Auction View' && slot === 31) {
            bot.currentWindow = null;
            signOpen = true;
        } else if (name === 'Auction View' && slot === 29) {
            if (options.noConfirm) {
                bot.currentWindow = null;
                bot.placed = amount;
                if (!options.silent) say(`Bid of ${commas(amount)} coins placed for Some junk!`);
                return;
            }
            const named = options.confirmSays ? options.confirmSays(amount) : amount;
            open(menu('Confirm Bid', {
                11: menuItem('green_terracotta', 'Confirm', [`Bidding: ${commas(named)} coins`]),
                15: menuItem('red_terracotta', 'Cancel')
            }));
        } else if (name === 'Confirm Bid' && slot === 11) {
            bot.currentWindow = null;
            bot.placed = amount;
            if (!options.silent) say(`Bid of ${commas(amount)} coins placed for Some junk!`);
        }
    };
    bot.editSign = (line) => {
        bot.signs.push(line);
        if (!signOpen) return;
        signOpen = false;
        amount = options.afterSign ? options.afterSign(line) : parseInt(line, 10);
        open(view());
    };
    bot.betterWindowClose = () => {
        if (bot.currentWindow) bot.closed++;
        bot.currentWindow = null;
    };
    return bot;
}

function fakeState(start = null) {
    return {
        value: start,
        actions: 0,
        get() { return this.value; },
        set(next) { this.value = next; },
        setAction() { this.actions++; }
    };
}

function listing(overrides = {}) {
    return Object.assign({
        uuid: AUCTION, auctioneer: '1'.repeat(32), bin: false, claimed: false, starting_bid: 500,
        highest_bid_amount: 0, bids: [], end: Date.now() + 3600 * 1000
    }, overrides);
}

function verifier(bot, options = {}) {
    const state = options.state || fakeState();
    const cofl = new EventEmitter();
    const made = new CoflVerifier(bot, state, { onIslandCheck: () => options.onIsland !== false }, { getWs: () => cofl }, {
        fetchPage: options.fetchPage || (async () => ({ totalPages: 1, auctions: [listing()] })),
        pause: () => new Promise((resolve) => setTimeout(resolve, 1)),
        gap: 0,
        every: 3600 * 1000
    });
    made.stop();        // the tests call tick() themselves
    return { verifier: made, state: state, cofl: cofl };
}

const REQUEST = '[Coflnet]: You connected from an unknown account. Please verify that you are indeed Tester by bidding 868 on a random auction. Alternative create one ending in 868';

test('amounts are read from what a menu says', () => {
    assert.deepStrictEqual(coinAmounts('Bid Amount: 868 coins'), [868]);
    assert.deepStrictEqual(coinAmounts('§7New bid: §61,500 coins'), [1500]);
    assert.deepStrictEqual(coinAmounts('Top bid: 1 coin, yours: 2,000,000 coins'), [1, 2000000]);
    assert.deepStrictEqual(coinAmounts('Click to bid!'), []);
    assert.deepStrictEqual(coinAmounts(null), []);
    assert.deepStrictEqual(coinAmounts(undefined), []);
});

test('only an auction the amount is a valid first bid on is chosen', () => {
    const now = Date.now();
    const good = listing({ uuid: 'b'.repeat(32), end: now + 2 * 3600 * 1000 });
    const longer = listing({ uuid: 'c'.repeat(32), end: now + 9 * 3600 * 1000 });
    const refused = [
        listing({ bin: true }),                                     // buy it now: no bids
        listing({ claimed: true }),
        listing({ starting_bid: 869 }),                             // too expensive to bid 868 on
        listing({ starting_bid: 0 }),
        listing({ highest_bid_amount: 600 }),                       // someone bid already
        listing({ bids: [{ amount: 600 }] }),
        listing({ end: now + 60 * 1000 }),                          // about to end
        listing({ auctioneer: OWN }),                               // our own
        listing({ uuid: 'not-a-uuid' }),
        null, 'text', 7
    ];
    assert.strictEqual(pickAuction(refused, 868, OWN, now), null);
    assert.strictEqual(pickAuction(refused.concat([good]), 868, OWN, now), good);
    assert.strictEqual(pickAuction([good, longer], 868, OWN, now), longer);
    assert.strictEqual(pickAuction(null, 868, OWN, now), null);
    assert.strictEqual(pickAuction({}, 868, OWN, now), null);
    assert.strictEqual(pickAuction([listing({ starting_bid: 868 })], 868, OWN, now).starting_bid, 868);
});

test("Coflnet's request is understood, and only a sensible number is taken", () => {
    const { verifier: made, cofl } = verifier(auctionBot());
    assert.strictEqual(made.code, null);
    cofl.emit('messageText', '§1[§6Coflnet§1]§7: §cYou connected from an unknown account. Please verify that you are indeed Tester by bidding 868 on a random auction.');
    assert.strictEqual(made.code, 868);
    cofl.emit('messageText', '[Chat] Someone: Please verify that you are indeed Tester by bidding 0 on a random auction');
    assert.strictEqual(made.code, 868);
    cofl.emit('messageText', `Please verify that you are indeed Tester by bidding ${MAX_BID + 1} on a random auction`);
    assert.strictEqual(made.code, 868);
    // the sentence is only Coflnet's at the start of Coflnet's own line: anybody can write it into Coflnet's chat
    cofl.emit('messageText', 'Please verify that you are indeed Tester by bidding 555 on a random auction');
    cofl.emit('messageText', '[Chat] Someone: [Coflnet]: You connected from an unknown account. Please verify that you are indeed Tester by bidding 555 on a random auction');
    cofl.emit('messageText', 'Someone says: [Coflnet]: You connected from an unknown account. Please verify that you are indeed Tester by bidding 555 on a random auction');
    assert.strictEqual(made.code, 868);
    // ... and only when it is this account that is asked about
    cofl.emit('messageText', '[Coflnet]: You connected from an unknown account. Please verify that you are indeed SomebodyElse by bidding 555 on a random auction');
    assert.strictEqual(made.code, 868);
    cofl.emit('messageText', '§1[§6Coflnet§1]§7:  §cYou connected from an unknown account. Please verify that you are indeed tester by bidding 412 on a random auction.');
    assert.strictEqual(made.code, 412);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(made.code, 868);
    cofl.emit('messageText', '[Coflnet]: You have premium but you haven\'t verified your account yet.');
    assert.strictEqual(made.code, 868);
    cofl.emit('messageText', '[Coflnet]: You successfully verified your account');
    assert.strictEqual(made.code, null);
    cofl.emit('messageText', null);
    cofl.emit('messageText', { not: 'text' });
    assert.strictEqual(made.code, null);
});

test('the bid Coflnet asks for is placed: exactly that amount, once', async () => {
    const bot = auctionBot({ startingBid: 500 });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), true);
    assert.strictEqual(bot.placed, 868);
    assert.deepStrictEqual(bot.said, [`/viewauction ${AUCTION}`]);
    assert.deepStrictEqual(bot.signs, ['868']);
    assert.deepStrictEqual(bot.clicks, ['Auction View:31', 'Auction View:29', 'Confirm Bid:11']);
    assert.strictEqual(state.get(), null);          // the bot is given back
    assert.ok(made.done.has(868));
    // nothing more happens for the same number
    bot.said.length = 0;
    made.tick();
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.deepStrictEqual(bot.said, []);
});

test('an auction that already starts at the amount needs no sign', async () => {
    const bot = auctionBot({ startingBid: 868, noConfirm: true });
    const { verifier: made, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), true);
    assert.deepStrictEqual(bot.signs, []);
    assert.deepStrictEqual(bot.clicks, ['Auction View:29']);
    assert.strictEqual(bot.placed, 868);
});

test('no bid when the menu shows another amount after the sign', async () => {
    const bot = auctionBot({ startingBid: 500, afterSign: () => 8680 });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.strictEqual(bot.placed, null);
    assert.deepStrictEqual(bot.clicks, ['Auction View:31']);    // the bid button was never pressed
    assert.strictEqual(bot.currentWindow, null);                // and the menu is closed again
    assert.strictEqual(state.get(), null);
    assert.ok(!made.done.has(868));
});

test('no bid when somebody was faster and the lowest bid is higher now', async () => {
    const bot = auctionBot({ startingBid: 1200 });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.clicks, []);
    assert.deepStrictEqual(bot.signs, []);
    assert.strictEqual(bot.placed, null);
    assert.strictEqual(state.get(), null);
});

test('no bid when the bid cannot be afforded or the button is something else', async () => {
    const bot = auctionBot({ startingBid: 868, button: 'poisonous_potato' });
    const { verifier: made, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.clicks, []);
    assert.strictEqual(bot.placed, null);
});

test('no confirmation when it names another amount', async () => {
    const bot = auctionBot({ startingBid: 868, confirmSays: () => 86800 });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.clicks, ['Auction View:29']);     // never the confirm button
    assert.strictEqual(bot.placed, null);
    assert.strictEqual(bot.currentWindow, null);
    assert.strictEqual(state.get(), null);
});

test('another menu than the auction is left alone', async () => {
    const bot = auctionBot({ firstMenu: () => menu('SkyBlock Menu', { 13: menuItem('nether_star', 'SkyBlock Menu') }) });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.clicks, []);
    assert.strictEqual(bot.currentWindow, null);
    assert.strictEqual(state.get(), null);
});

test('a bid the server stays silent about is not counted as done', async () => {
    const bot = auctionBot({ startingBid: 868, silent: true });
    const { verifier: made, state, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.ok(!made.done.has(868));
    assert.strictEqual(state.get(), null);
});

test('without a fitting auction nothing is opened', async () => {
    const bot = auctionBot();
    const pages = [];
    const { verifier: made, state, cofl } = verifier(bot, {
        fetchPage: async (page) => {
            pages.push(page);
            return { totalPages: 3, auctions: [listing({ bin: true })] };
        }
    });
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(pages, [0, 1, 2]);
    assert.deepStrictEqual(bot.said, []);
    assert.strictEqual(state.get(), null);
    assert.strictEqual(state.actions, 0);       // the bot was never taken
});

test('an auction list that cannot be loaded changes nothing', async () => {
    const bot = auctionBot();
    const { verifier: made, state, cofl } = verifier(bot, { fetchPage: async () => { throw new Error('offline'); } });
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.said, []);
    assert.strictEqual(state.get(), null);
});

test('it waits while the bot is busy, away from its island or has a menu open', async () => {
    for (const setting of [{ state: fakeState('buying') }, { onIsland: false }, { window: true }]) {
        const bot = auctionBot();
        if (setting.window) bot.currentWindow = menu('Auction House', {});
        const { verifier: made, cofl } = verifier(bot, setting);
        cofl.emit('messageText', REQUEST);
        made.tick();
        await new Promise((resolve) => setTimeout(resolve, 20));
        assert.deepStrictEqual(bot.said, [], JSON.stringify(Object.keys(setting)));
        assert.strictEqual(made.tries, 0);
    }
});

test('a flip that arrives while the auction list loads goes first', async () => {
    const bot = auctionBot();
    const state = fakeState();
    const { verifier: made, cofl } = verifier(bot, {
        state: state,
        fetchPage: async () => {
            state.set('buying');
            return { totalPages: 1, auctions: [listing()] };
        }
    });
    cofl.emit('messageText', REQUEST);
    assert.strictEqual(await made.attempt(), false);
    assert.deepStrictEqual(bot.said, []);
    assert.strictEqual(state.get(), 'buying');      // untouched
    assert.strictEqual(made.tries, 0);              // and it does not count as a try
});

test('it gives up after a few tries and says how to do it by hand', async () => {
    const bot = auctionBot({ startingBid: 1200 });
    const { verifier: made, cofl } = verifier(bot);
    cofl.emit('messageText', REQUEST);
    for (let i = 0; i < 6; i++) {
        made.tick();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }
    assert.strictEqual(made.tries, 3);
    assert.strictEqual(bot.said.length, 3);
    assert.strictEqual(made.gaveUp, true);
    // a new number starts over
    cofl.emit('messageText', REQUEST.replace(/868/g, '412'));
    assert.strictEqual(made.code, 412);
    assert.strictEqual(made.tries, 0);
    assert.strictEqual(made.gaveUp, false);
});
