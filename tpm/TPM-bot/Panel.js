const fs = require('fs');
const path = require('path');
const axios = require('axios');
const { logmc, debug } = require('../logger.js');
const { config } = require('../config.js');
const { nbtOf, legacyItem, describeWindow } = require('./Compat.js');
const { sleep, betterOnce, getWindowName, getSlotLore, noColorCodes, normalTime } = require('./Utils.js');
const { Recorder } = require('./Recorder.js');
const { Screen } = require('./Screen.js');
const { planCut } = require('./Ledger.js');
const { writeHold } = require('./Hold.js');

// nijasc-tpm: what the dashboard shows about an account, and what it can ask the bot to do.
//
// Every quarter of a minute this writes SavedData/panel-<account>.json:
//
//     purse       coins in the purse, from the scoreboard
//     slots       auction slots in use and available
//     inventory   the items the bot carries, each with Coflnet's price for it
//     auctions    the account's own auctions as last seen in "Manage Auctions"
//     cofl        the flip settings Coflnet uses for this connection
//     note        what the last action asked for from the dashboard did
//     rank        the account's Hypixel rank ("MVP+"), once its name tag has shown one
//     hold        true while the bot is on hold: it buys nothing (see Hold.js)
//     bids        what the account bid on, as last seen in "View Bids", each with Coflnet's price
//     cookie      the booster cookie: whether one is active, and when it runs out
//     pending     coins paid for purchases whose item has not been seen yet (it is on its way
//                 into the inventory, or waits in "View Bids" because the inventory was full)
//
// An item of the inventory that the bot itself brought there (it bought it, claimed it from
// its bids, or took it back from the auction house) says so: "bought", and "paid" where what
// it cost is known. The coins it cost are not lost, they are that item until it is listed;
// nijasc-tpm counts them towards what the account is worth, and may list such an item by
// itself. Which items those are is kept in SavedData/stock-<account>.json across restarts.
//
// nijasc-tpm reads that file; nothing is printed for it. The dashboard's buttons arrive
// as console commands:
//
//     /nt refresh          look at the auctions again and ask Coflnet for its settings
//     /nt relist           collect every expired auction and list it again
//     /nt sell all         list everything in the inventory that can be sold
//     /nt sell 9:1a2b3c4d  list the item in slot 9, if it still is the one that was shown
//     /nt sell bought      list what the bot itself brought into the inventory, and nothing else
//     /nt cut 1a2b3c4d     take that auction back and list it again cheaper
//     /nt screenshot       write down what is on the bot's screen right now (see Screen.js)
//     /nt hold on|off      stop buying, or buy again (selling and collecting go on either way)
//     /nt collect          claim the coins of auctions that sold
//     /nt bids             look at "View Bids", and claim what has ended there
//     /nt record ...       write menus down for the tests (see Recorder.js)
//
// Rules this file keeps:
//   - the bot is only taken while it is idle on its island, and always given back
//     (try/finally), so a menu that is not what was expected costs one attempt, not the bot;
//   - nothing is listed without a price from Coflnet of at least 500 coins;
//   - stacks, soulbound items, the SkyBlock menu and booster cookies are never listed;
//   - a state that has not changed for two minutes is cleared (see unstick), whoever set it;
//   - a price is cut by the percentage in "priceCuts", one auction at a time, and unless
//     "allowLoss" is set never to a price at which the flip loses coins (Ledger.js, planCut).

const VERSION = 1;
const WRITE_EVERY = 15000;
const PRICE_EVERY = 2500;
const PRICE_KEEP = 30 * 60 * 1000;
const PRICE_RETRY = 10 * 60 * 1000;
const STUCK_AFTER = 120000;
const STUCK_GETTING_READY = 240000;
const STRAY_AFTER = 15000;          // a menu that is open this long while nothing is going on is closed
const NEVER_STUCK = ['moving', 'DEAAAATHHH'];
const NEVER_SOLD = ['SKYBLOCK_MENU', 'BOOSTER_COOKIE'];
const MIN_PRICE = 500;
const MAX_LIST = 100;
const CUT_GAP = 3 * 60 * 1000;      // between two price cuts
const ARRIVAL = 20000;              // after a purchase or a claim: this long, something new in the inventory is the bot's doing
const STOCK_GRACE = 90000;          // an item that was just claimed may take this long to show up
const PENDING_KEEP = 30 * 60 * 1000;    // a purchase whose item was never seen counts for this long at most
const MAX_PENDING = 12;             // ... and no more than this many of them at a time
const MAX_STOCK = 200;
const MAX_CLAIM_VISITS = 8;         // how often one request goes back to a list to claim the next thing
const COOKIE_RETRY = 30 * 60 * 1000;    // after trying to get a new booster cookie: not again before this
const FINDERS = [[1, 'Flipper'], [2, 'Sniper'], [4, 'Sniper (median)'], [8, 'AI'], [16, 'User'], [32, 'TFM'], [64, 'Stonks'], [128, 'External'], [256, 'Craft cost']];

function plain(text) {
    return (noColorCodes(String(text === null || text === undefined ? '' : text)) || '').trim();
}

function firstColor(text) {
    const match = /§([0-9a-f])/i.exec(String(text || ''));
    return match ? match[1].toLowerCase() : '';
}

/* "Buy it now: 1,250,000 coins" -> 1250000, null without an amount. */
function coins(text) {
    const match = /(\d[\d,]*) coins?\b/.exec(plain(text));
    if (!match) return null;
    const value = parseInt(match[1].replace(/,/g, ''), 10);
    return Number.isFinite(value) ? value : null;
}

/* Two names for the same item: equal, or one inside the other ("Hyperion" and
   "Heroic Hyperion"). Never true for an empty name. */
function sameItem(a, b) {
    return Boolean(a) && Boolean(b) && (a === b || a.includes(b) || b.includes(a));
}

/* The same item under two of the ways TPM writes names ("Heroic Hyperion", "heroic hyperion",
   "§6Heroic Hyperion ✪"): letters and digits only, either may be the longer one. */
function sameName(a, b) {
    const bare = (text) => plain(text).toLowerCase().replace(/[^a-z0-9]/g, '');
    return sameItem(bare(a), bare(b));
}

/* The tag Coflnet has a picture for. In the game every pet is "PET" and says which one
   inside its data; Coflnet calls them PET_<kind>. */
function iconTag(id, extra) {
    try {
        if (id === 'PET' && extra && extra.petInfo && typeof extra.petInfo.value === 'string') {
            const pet = JSON.parse(extra.petInfo.value);
            if (pet && typeof pet.type === 'string' && /^[A-Z0-9_]{1,50}$/.test(pet.type)) return `PET_${pet.type}`;
        }
    } catch (e) {
        // the plain tag will do
    }
    return id;
}

/* What an item is, as plain data. */
function itemView(item, slot) {
    if (!item || typeof item !== 'object') return null;
    const tag = nbtOf(item);
    const display = tag && tag.value && tag.value.display && tag.value.display.value ? tag.value.display.value : null;
    const rawName = display && display.Name ? String(display.Name.value || '') : '';
    const extra = tag && tag.value && tag.value.ExtraAttributes && tag.value.ExtraAttributes.value ? tag.value.ExtraAttributes.value : null;
    const id = extra && extra.id && typeof extra.id.value === 'string' ? extra.id.value : '';
    const uuid = extra && extra.uuid && typeof extra.uuid.value === 'string' ? extra.uuid.value : '';
    return {
        slot: typeof slot === 'number' ? slot : Number(item.slot),
        kind: String(item.name || ''),
        name: (plain(rawName) || String(item.displayName || item.name || '')).slice(0, 80),
        color: firstColor(rawName),
        count: Number(item.count) > 0 ? Number(item.count) : 1,
        tag: id.slice(0, 60),
        icon: iconTag(id, extra).slice(0, 60),
        uuid: uuid.slice(0, 40)
    };
}

/* Why the dashboard's "sell" leaves an item alone ('' = it may be sold). */
function keepReason(view, lore, keep = []) {
    if (!view || !view.tag) return 'not a SkyBlock item';
    if (NEVER_SOLD.includes(view.tag) || view.tag.includes('ABIPHONE')) return 'the bot needs it';
    if (Array.isArray(keep) && keep.includes(view.tag)) return 'on your keep list';
    const text = (Array.isArray(lore) ? lore : []).map(plain).join('\n');
    if (/soulbound/i.test(text)) return 'soulbound';
    if (view.count > 1) return 'a stack (sell it by hand)';
    return '';
}

/* The key an item is recognised by: its uuid, or its tag when it has none. */
function itemKey(view) {
    return view.uuid || view.tag || '';
}

/* The short form of the key the dashboard sends back with a slot ("9:1a2b3c4d"). */
function fingerprint(view) {
    return itemKey(view).replace(/[^A-Za-z0-9_]/g, '').slice(0, 8);
}

/* One of the account's own auctions as "Manage Auctions" shows it, or null. */
function auctionView(item, slot, now = Date.now()) {
    const lore = (getSlotLore(item) || []).map(plain);
    const last = (prefix) => {
        for (let i = lore.length - 1; i >= 0; i--) {
            if (lore[i].startsWith(prefix)) return lore[i];
        }
        return null;
    };
    if (!last('Seller:')) return null;
    const view = itemView(item, slot);
    if (!view) return null;
    const binLine = last('Buy it now:');
    const bidLine = last('Top bid:') || last('Starting bid:');
    const soldLine = last('Sold for:');
    const buyer = last('Buyer:');
    const ends = last('Ends in:');
    const status = last('Status:') || '';
    view.status = 'active';
    if (buyer || soldLine || /sold/i.test(status)) view.status = 'sold';
    else if (/expired/i.test(status) || (!ends && lore.some((line) => line.includes('Expired')))) view.status = 'expired';
    else if (/ended/i.test(status)) view.status = 'ended';
    const price = [soldLine, binLine, bidLine].map(coins).find((value) => value !== null);
    view.price = price === undefined ? null : price;
    view.bin = Boolean(binLine);
    const left = view.status === 'active' && ends ? normalTime(ends) : null;
    view.ends = Number.isFinite(left) && left > 0 ? Math.round((now + left) / 1000) : null;
    view.buyer = buyer ? buyer.replace('Buyer:', '').trim().split(' ').pop().slice(0, 16) : '';
    return view;
}

function scalar(value) {
    if (typeof value === 'number') return Number.isFinite(value) ? value : undefined;
    if (typeof value === 'boolean') return value;
    if (typeof value === 'string') return value.slice(0, 160);
    return undefined;
}

function flat(object, limit = 80) {
    const out = {};
    if (!object || typeof object !== 'object' || Array.isArray(object)) return out;
    for (const key of Object.keys(object).slice(0, limit)) {
        const value = scalar(object[key]);
        if (value !== undefined) out[String(key).slice(0, 60)] = value;
    }
    return out;
}

function finderNames(value) {
    if (typeof value === 'string') return value.slice(0, 160);
    if (typeof value !== 'number' || !Number.isFinite(value)) return undefined;
    const names = [];
    let rest = value;
    for (const [bit, name] of FINDERS) {
        if (value & bit) {
            names.push(name);
            rest &= ~bit;
        }
    }
    if (rest) names.push(`other (${rest})`);
    return names.join(', ') || 'none';
}

function listEntry(entry) {
    if (!entry || typeof entry !== 'object') return null;
    return {
        tag: typeof entry.tag === 'string' ? entry.tag.slice(0, 60) : '',
        name: typeof entry.displayName === 'string' ? plain(entry.displayName).slice(0, 80) : '',
        filter: flat(entry.filter, 12)
    };
}

/* Coflnet's flip settings, cut down to what a person reads. */
function settingsView(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    const view = { main: {}, mod: {}, visibility: {}, filters: {}, whitelist: { count: 0, items: [] }, blacklist: { count: 0, items: [] } };
    for (const key of Object.keys(raw).slice(0, 120)) {
        const value = raw[key];
        if (key === 'changer') continue;                    // an account id: nothing to show
        if (key === 'finders') {
            const names = finderNames(value);
            if (names !== undefined) view.main.finders = names;
        } else if (key === 'mod' || key === 'visibility' || key === 'filters') {
            view[key] = flat(value);
        } else if (key === 'whitelist' || key === 'blacklist') {
            const list = Array.isArray(value) ? value : [];
            view[key] = { count: list.length, items: list.slice(0, MAX_LIST).map(listEntry).filter(Boolean) };
        } else {
            const simple = scalar(value);
            if (simple !== undefined) view.main[key] = simple;
        }
    }
    return view;
}

const RANKS = ['VIP', 'VIP+', 'MVP', 'MVP+', 'MVP++', 'YOUTUBE'];

/* The account's Hypixel rank, read off its own name tag. Outside of SkyBlock Hypixel puts
   every player into a team whose prefix is the rank ("[MVP+] "); in SkyBlock the tag shows
   other things, and an account without a rank has none. Reads only; null where no rank shows. */
function readRank(bot) {
    try {
        const team = bot && bot.teamMap ? bot.teamMap[bot.username] : null;
        if (!team || team.prefix === null || team.prefix === undefined) return null;
        const match = /^\[(VIP\+?|MVP\+{0,2}|YOUTUBE)\]$/.exec(plain(String(team.prefix)));
        return match ? match[1] : null;
    } catch (e) {
        return null;
    }
}

/* The purse as the scoreboard shows it, or null. Reads only. */
function readPurse(bot) {
    try {
        const items = bot && bot.scoreboard && bot.scoreboard.sidebar ? bot.scoreboard.sidebar.items : null;
        if (!Array.isArray(items)) return null;
        for (const item of items) {
            const line = plain(item.displayName.getText(null).replace(item.name, ''));
            if (!line.includes('Purse:') && !line.includes('Piggy:')) continue;
            let text = line.substring(line.indexOf(':') + 1);
            if (text.includes('(')) text = text.split('(')[0];
            const value = parseInt(text.replace(/\D/g, ''), 10);
            return Number.isFinite(value) ? value : null;
        }
    } catch (e) {
        debug(`Could not read the purse: ${e}`);
    }
    return null;
}

async function coflPrice(item) {
    const window = { _events: {}, _eventsCount: 0, id: 0, type: 'minecraft:inventory', title: 'Inventory', slots: [legacyItem(item)] };
    const response = await axios.post('https://sky.coflnet.com/api/price/nbt', { jsonNbt: JSON.stringify(window) }, {
        headers: { accept: 'text/plain', 'Content-Type': 'application/json-patch+json' },
        timeout: 15000
    });
    return Array.isArray(response.data) ? response.data[0] : null;
}

class Panel {

    constructor(bot, name, state, relist, coflSocket, island, options = {}) {
        this.bot = bot;
        this.name = String(name);
        this.state = state;
        this.relist = relist;
        this.cofl = coflSocket;
        this.island = island;
        this.fetchPrice = options.fetchPrice || coflPrice;
        this.pause = options.pause || sleep;
        this.keep = Array.isArray(config.sellInventoryKeep) ? config.sellInventoryKeep : [];
        const base = options.folder || path.join(process.pkg ? path.dirname(process.execPath) : __dirname, 'SavedData');
        this.folder = base;
        this.holdFolder = options.folder;       // where the hold is written down (Hold.js); TPM's own folder unless a test says otherwise
        this.file = path.join(base, `panel-${this.name.replace(/[^A-Za-z0-9_]/g, '_')}.json`);
        this.data = { v: VERSION, name: this.name, at: 0, purse: null, slots: null, inventory: null, auctions: null, cofl: null, note: null, cuts: null, rank: null, hold: Boolean(state && state.hold), bids: null, cookie: null, pending: 0 };
        this.bidItems = new Map();      // item key -> the item as "View Bids" showed it, for its price
        // What the bot itself brought into the inventory and has not listed yet: item key -> { paid, at }.
        this.stockFile = path.join(base, `stock-${this.name.replace(/[^A-Za-z0-9_]/g, '_')}.json`);
        this.stock = new Map();
        this.seen = null;               // the keys that lay in the inventory at the last look in SkyBlock
        this.pending = [];              // purchases whose item has not shown up in the inventory yet
        this.arriving = 0;              // until when something new in the inventory is the bot's doing
        this.loadStock();
        // The booster cookie: what TPM last read of it (ms left, and when that was read).
        this.cookieLeft = null;
        this.cookieAt = 0;
        this.cookieTried = 0;
        this.stray = null;              // a menu that was open with nothing going on at the last look, and since when
        this.straySince = 0;
        // The rank shows on the way through the lobby only. What an earlier run saw still holds.
        try {
            const before = JSON.parse(fs.readFileSync(this.file, 'utf8'));
            if (before && RANKS.includes(before.rank)) this.data.rank = before.rank;
        } catch (e) {
            // no file yet
        }
        this.prices = new Map();        // item key -> { value, at }
        this.pricing = false;
        this.busy = false;
        this.stateSince = Date.now();
        this.lastScan = 0;
        this.ledger = options.ledger || null;       // what each listed item cost (Ledger.js), set by AhBot
        this.cutting = false;
        this.lastCut = 0;
        this.timers = [];
        this.onSettings = this.onSettings.bind(this);
        this.recorder = null;
        try {
            this.recorder = new Recorder(bot, this.name, state, island, { pause: this.pause, folder: options.folder ? path.join(options.folder, 'menus') : undefined });
        } catch (e) {
            debug(`Could not start the menu recorder: ${e}`);
        }
        this.screen = null;
        try {
            this.screen = new Screen(bot, this.name, itemView, { state: state, folder: options.folder });
        } catch (e) {
            debug(`Could not start the screen: ${e}`);
        }
        this.watchState();
        try {
            coflSocket.getWs().on('jsonSettings', this.onSettings);
        } catch (e) {
            debug(`Could not listen for Coflnet's settings: ${e}`);
        }
        if (options.timers !== false) {
            this.timers.push(setInterval(() => { this.tick(); }, options.every || WRITE_EVERY));
            this.timers.push(setInterval(() => { this.priceOne(); }, options.priceEvery || PRICE_EVERY));
            this.timers.push(setInterval(() => { this.unstick(); }, 5000));
            this.timers.push(setInterval(() => { this.lookForRank(); }, 1000));     // the lobby is passed in seconds
        }
        try {
            bot.once('end', () => this.stop());
        } catch (e) {
            this.stop();
        }
    }

    stop() {
        for (const timer of this.timers) clearInterval(timer);
        this.timers = [];
    }

    // -- a state nobody ever cleared -------------------------------------------------

    watchState() {
        const { state } = this;
        const original = state.set.bind(state);
        state.set = (next) => {
            this.stateSince = Date.now();
            return original(next);
        };
    }

    /* Whatever the bot is doing, it does not take two minutes. A state that old means a
       menu never opened or an error went unnoticed, and until it is cleared no flip is
       bought. Returns true when it cleared one. */
    unstick(now = Date.now()) {
        try {
            const current = this.state.get();
            if (current === null || current === undefined) return this.closeStray(now);
            this.stray = null;
            if (NEVER_STUCK.includes(current)) return false;
            const limit = current === 'getting ready' ? STUCK_GETTING_READY : STUCK_AFTER;
            if (now - this.stateSince < limit) return false;
            logmc(`§6[§bTPM§6] §c${this.name} was stuck in "${current}" for ${Math.round((now - this.stateSince) / 1000)}s. Closing the menu and carrying on.`);
            try { this.bot.betterWindowClose(); } catch (e) { /* nothing open */ }
            if (current === 'getting ready' && this.relist) this.relist.ready = true;
            this.state.set(null);
            this.state.setAction();
            return true;
        } catch (e) {
            debug(`Could not check for a stuck state: ${e}`);
            return false;
        }
    }

    /* A menu that is open while nothing is going on. It arrived after whoever asked for it had
       stopped waiting (the game was slow), so nobody closes it: and with a menu open no flip is
       opened ("added to pipeline because Auction House is open") until the next restart. One
       that has been there for a quarter of a minute is closed. Returns true when it closed one. */
    closeStray(now = Date.now()) {
        const open = this.bot.currentWindow || null;
        if (!open) {
            this.stray = null;
            return false;
        }
        if (this.stray !== open) {
            this.stray = open;
            this.straySince = now;
            return false;
        }
        if (now - this.straySince < STRAY_AFTER) return false;
        this.stray = null;
        logmc(`§6[§bTPM§6] §cA menu ("${getWindowName(open) || '?'}") was left open with nothing going on. Closing it, so that flips are bought again.`);
        try { this.bot.betterWindowClose(); } catch (e) { /* nothing open */ }
        this.state.setAction();
        return true;
    }

    /* The auction house is reached with "/ah", and that needs the booster cookie. Without one
       the game answers with a line of chat and no menu, and every look would hold the bot for
       the five seconds it waits for a menu that does not come. */
    reachable() {
        return config.useCookie !== false && !(this.relist && this.relist.hasCookie === false);
    }

    /* Look again in a moment and write it down: after something happened that the scoreboard
       and the inventory take a moment to show (coins that were collected, an item that came back). */
    lookSoon(ms = 1500) {
        const timer = setTimeout(() => {
            try {
                this.look();
                this.write();
            } catch (e) {
                debug(`Could not look again: ${e}`);
            }
        }, ms);
        if (typeof timer.unref === 'function') timer.unref();
    }

    // -- what is written down --------------------------------------------------------

    lookForRank() {
        const rank = readRank(this.bot);
        if (rank) this.data.rank = rank;
    }

    /* "/nt hold on" and "/nt hold off": stop buying, or buy again. Written down first, so
       that a restart does not undo it; only then does the bot act on it. */
    hold(words) {
        const wanted = String(words[0] || '').toLowerCase();
        if (wanted !== 'on' && wanted !== 'off') {
            this.note('Hold: say "on" or "off".', false);
            return false;
        }
        const on = wanted === 'on';
        if (!writeHold(this.name, on, this.holdFolder)) {
            this.note('The hold could not be written down, so nothing was changed.', false);
            return false;
        }
        this.state.hold = on;
        this.data.hold = on;
        this.note(on ? 'On hold: the bot buys nothing. It still sells and collects.' : 'The hold is off: the bot buys flips again.');
        this.write();
        return true;
    }

    /* Purse, inventory and auction slots as they are right now. */
    look() {
        try {
            this.lookForRank();
            this.data.hold = Boolean(this.state && this.state.hold);
            const purse = readPurse(this.bot);
            if (purse !== null) this.data.purse = purse;
            this.readInventory();
            if (this.relist && Number.isFinite(this.relist.currentAuctions) && Number.isFinite(this.relist.maxSlots)) {
                this.data.slots = { used: Math.max(0, this.relist.currentAuctions), max: this.relist.maxSlots, relist: Boolean(this.relist.useRelist) };
            }
        } catch (e) {
            debug(`Could not look at purse and inventory: ${e}`);
        }
    }

    // -- the booster cookie ----------------------------------------------------------
    //
    // On its island the bot reaches the auction house and the bazaar through the cookie's
    // buff. TPM reads how long the cookie lasts when it starts, and buys the next one then if
    // little is left ("autoCookie"). Two things were missing: it only looked at its start, so
    // a cookie that ran low between two starts ran out; and nobody was told when there was
    // none. Without a cookie the bot cannot buy one either (the bazaar needs the buff too),
    // so that is something only a person can fix.

    /* Write down whether a cookie is active and when it runs out, from what TPM knows. */
    lookAtCookie(now = Date.now()) {
        if (config.useCookie === false || !this.relist) {
            this.data.cookie = null;        // the bot flips from the hub: it needs none
            return;
        }
        const left = this.relist.cookieTime;
        if (typeof left === 'number' && Number.isFinite(left) && left !== this.cookieLeft) {
            this.cookieLeft = left;         // read in the SkyBlock menu, or worked out after eating one
            this.cookieAt = now;
        }
        const ends = this.cookieLeft === null ? null : this.cookieAt + this.cookieLeft;
        let active = null;
        if (this.relist.hasCookie === false) active = false;        // the game said so: "You need the Cookie Buff"
        else if (ends !== null) active = ends > now;
        this.data.cookie = { active: active, ends: active && ends !== null ? Math.round(ends / 1000) : null };
    }

    /* Get the next cookie while the last one still runs: when less is left than "autoCookie"
       says, the bot is idle, and it was not tried in the last half hour. TPM's own way of
       buying and eating one is used (RelistHandler.buyCookie); this only decides when. */
    async feedCookie(now = Date.now()) {
        if (config.useCookie === false || !this.relist || typeof this.relist.buyCookie !== 'function') return false;
        const within = normalTime(String(config.autoCookie === undefined ? '' : config.autoCookie));
        if (!(within > 0) || this.cookieLeft === null || this.relist.hasCookie === false) return false;
        const left = this.cookieAt + this.cookieLeft - now;
        if (left <= 0 || left > within) return false;
        if (now - this.cookieTried < COOKIE_RETRY || this.busy || !this.idle()) return false;
        this.cookieTried = now;
        this.busy = true;
        const { state } = this;
        try {
            state.set('cookie');            // no flip is opened while the bazaar's menus are
            state.setAction();
            logmc(`§6[§bTPM§6] §3The booster cookie runs out in ${Math.max(1, Math.round(left / 60000))} minutes. Getting the next one.`);
            const failed = await this.relist.buyCookie(left / 1000);
            this.note(failed ? `No new booster cookie: ${failed}` : 'Ate a new booster cookie.', !failed);
            return !failed;
        } catch (e) {
            this.note(`No new booster cookie: ${e && e.message ? e.message : e}`, false);
            return false;
        } finally {
            if (state.get() === 'cookie') state.set(null);
            state.setAction();
            this.busy = false;
        }
    }

    tick() {
        try {
            this.look();
            this.lookAtCookie();
            this.feedCookie().catch((e) => debug(`Could not see to the booster cookie: ${e}`));
            this.data.cuts = this.cutSettings();
            this.reprice().catch((e) => debug(`Could not cut a price: ${e}`));
            const every = Number(config.panelRefreshMinutes === undefined ? 30 : config.panelRefreshMinutes);
            if (every > 0 && this.relist && this.relist.ready && Date.now() - this.lastScan > every * 60000 && this.idle() && this.reachable()) {
                this.scanAuctions().catch((e) => debug(`Could not look at the auctions: ${e}`));
            }
            this.write();
            // what is on the screen, next to it: the dashboard's picture of the bot is never old
            if (this.screen && (this.data.purse !== null || this.data.inventory)) this.screen.write();
        } catch (e) {
            debug(`Could not write the panel data: ${e}`);
        }
    }

    readInventory() {
        const slots = this.bot.inventory && Array.isArray(this.bot.inventory.slots) ? this.bot.inventory.slots : null;
        if (!slots) return;
        const items = [];
        for (let slot = 9; slot <= 44; slot++) {
            const view = itemView(slots[slot], slot);
            if (!view) continue;
            view.keep = keepReason(view, getSlotLore(slots[slot]), this.keep);
            const known = this.prices.get(itemKey(view));
            view.value = known && Number.isFinite(known.value) ? Math.round(known.value) : null;
            view.priced = Boolean(known);       // false: not looked up yet; true without a value: Coflnet has none
            items.push(view);
        }
        this.takeStock(items);
        for (const view of items) {
            const held = view.uuid ? this.stock.get(view.uuid) : null;
            view.bought = Boolean(held);
            view.paid = held && Number.isFinite(held.paid) ? held.paid : null;
        }
        this.data.inventory = { at: Math.round(Date.now() / 1000), items: items };
    }

    // -- what the bot itself brought into the inventory -------------------------------

    loadStock() {
        try {
            const data = JSON.parse(fs.readFileSync(this.stockFile, 'utf8'));
            for (const key of Object.keys(data && data.items && typeof data.items === 'object' ? data.items : {})) {
                const entry = data.items[key];
                if (key.length > 60 || !entry || typeof entry !== 'object' || this.stock.size >= MAX_STOCK) continue;
                const paid = Number(entry.paid);
                this.stock.set(key, { paid: entry.paid !== null && Number.isFinite(paid) && paid >= 0 ? Math.round(paid) : null, at: Number(entry.at) > 0 ? Number(entry.at) : 0 });
            }
            // purchases whose item had not been seen when TPM stopped
            for (const entry of Array.isArray(data && data.pending) ? data.pending : []) {
                if (!entry || typeof entry !== 'object' || typeof entry.name !== 'string' || !entry.name || this.pending.length >= MAX_PENDING) continue;
                const paid = Number(entry.paid);
                const at = Number(entry.at);
                if (!(at > 0) || Date.now() - at >= PENDING_KEEP) continue;
                this.pending.push({ name: entry.name.slice(0, 120), paid: entry.paid !== null && Number.isFinite(paid) && paid >= 0 ? Math.round(paid) : null, at: at });
            }
        } catch (e) {
            // no file yet
        }
    }

    saveStock() {
        try {
            if (!fs.existsSync(this.folder)) fs.mkdirSync(this.folder, { recursive: true });
            const temporary = `${this.stockFile}.${process.pid}.tmp`;
            fs.writeFileSync(temporary, JSON.stringify({ v: 1, items: Object.fromEntries(this.stock), pending: this.pending }));
            fs.renameSync(temporary, this.stockFile);
        } catch (e) {
            debug(`Could not write ${this.stockFile}: ${e}`);
        }
    }

    /* "You purchased <item> for <price> coins!": the item is on its way into the inventory. */
    bought(name, price) {
        const paid = Number(price);
        this.pending.push({ name: plain(name).slice(0, 120), paid: Number.isFinite(paid) && paid >= 0 ? Math.round(paid) : null, at: Date.now() });
        if (this.pending.length > MAX_PENDING) this.pending.shift();
        this.saveStock();
        this.expectArrival();
        // look soon, not at the next quarter of a minute: by then the bot may have listed it already
        const timer = setTimeout(() => {
            try {
                this.look();
                this.write();
            } catch (e) {
                debug(`Could not look at the inventory after a purchase: ${e}`);
            }
        }, 1500);
        if (typeof timer.unref === 'function') timer.unref();
    }

    /* A purchase is accounted for elsewhere now (its item is listed, or is seen among the bids):
       it stops counting as "paid for, not seen yet". */
    settle(name) {
        const index = this.pending.findIndex((entry) => sameName(entry.name, name));
        if (index === -1) return false;
        this.pending.splice(index, 1);
        this.saveStock();
        return true;
    }

    /* What was paid for purchases whose item has not been seen anywhere yet. */
    pendingCoins() {
        return this.pending.reduce((sum, entry) => sum + (Number.isFinite(entry.paid) ? entry.paid : 0), 0);
    }

    /* For a while from now, what newly lies in the inventory was brought there by the bot. */
    expectArrival(ms = ARRIVAL) {
        this.arriving = Math.max(this.arriving, Date.now() + ms);
    }

    /* Keep the list of what the bot brought into the inventory in step with the inventory as it
       is: something new that the bot bought, claimed or took back joins it, what is gone leaves.

       Only while the inventory is SkyBlock's (its menu lies in it): in a lobby, and before the
       server has sent the inventory at all, there is nothing to conclude from what is missing.
       And only items with an id of their own: two sticks cannot be told apart. */
    takeStock(items, now = Date.now()) {
        const waiting = this.pending.filter((entry) => now - entry.at < PENDING_KEEP);
        let changed = waiting.length !== this.pending.length;
        this.pending = waiting;
        if (!items.some((view) => view.tag === 'SKYBLOCK_MENU')) {
            if (changed) this.saveStock();
            return;
        }
        const here = new Map();
        for (const view of items) if (view.uuid) here.set(view.uuid, view);
        // The first look of a run: what lies there was there before, and is not the bot's, except
        // what it bought right before TPM was stopped (those purchases were written down).
        const first = this.seen === null;
        for (const [key, view] of here) {
            if ((!first && this.seen.has(key)) || this.stock.has(key) || this.stock.size >= MAX_STOCK) continue;
            let paid = null;
            let ours = false;
            const index = this.pending.findIndex((entry) => sameName(entry.name, view.name));
            if (index !== -1) {
                paid = this.pending[index].paid;       // just bought
                this.pending.splice(index, 1);
                ours = true;
            } else if (!first) {
                // it was on the auction house before (taken back for a lower price, or expired):
                // what it cost if the bot bought it, else what was asked for it
                const known = this.ledger && typeof this.ledger.find === 'function' ? this.ledger.find(key) : null;
                if (known) {
                    paid = known.paid !== null && known.paid !== undefined ? known.paid : known.price;
                    ours = true;
                } else if (now < this.arriving) {
                    ours = true;                        // claimed: the bot's, at a cost not known here
                }
            }
            if (ours) {
                this.stock.set(key, { paid: Number.isFinite(paid) && paid >= 0 ? Math.round(paid) : null, at: now });
                changed = true;
            }
        }
        // what is no longer there was listed (or taken out by hand). An item that was just
        // claimed gets a moment to arrive.
        for (const [key, entry] of Array.from(this.stock)) {
            if (!here.has(key) && now - entry.at > STOCK_GRACE) {
                this.stock.delete(key);
                changed = true;
            }
        }
        this.seen = new Set(here.keys());
        if (changed) this.saveStock();
    }

    write() {
        if (this.data.purse === null && !this.data.inventory) return;       // not in the game yet
        this.data.at = Math.round(Date.now() / 1000);
        this.data.pending = this.pendingCoins();
        try {
            if (!fs.existsSync(this.folder)) fs.mkdirSync(this.folder, { recursive: true });
            const temporary = `${this.file}.${process.pid}.tmp`;
            fs.writeFileSync(temporary, JSON.stringify(this.data));
            fs.renameSync(temporary, this.file);
        } catch (e) {
            debug(`Could not write ${this.file}: ${e}`);
        }
    }

    note(text, ok = true) {
        this.data.note = { at: Math.round(Date.now() / 1000), text: String(text).slice(0, 300), ok: Boolean(ok) };
        logmc(`§6[§bTPM§6] ${ok ? '§3' : '§c'}${text}`);
        this.look();        // an answer is written down even if the regular look has not happened yet
        this.write();
    }

    onSettings(message) {
        try {
            const raw = typeof message.data === 'string' ? JSON.parse(message.data) : message.data;
            const view = settingsView(raw);
            if (!view) return;
            this.data.cofl = { at: Math.round(Date.now() / 1000), settings: view };
            this.write();
        } catch (e) {
            debug(`Could not read Coflnet's settings: ${e}`);
        }
    }

    // -- prices ----------------------------------------------------------------------

    /* The price to list an item for, or null. Never throws. */
    async priceOf(item) {
        try {
            const estimate = await this.fetchPrice(item);
            if (!estimate || typeof estimate !== 'object') return null;
            const price = this.relist.sillyPriceAlg(Number(estimate.median), Number(estimate.volume), Number(estimate.lbin));
            return Number.isFinite(price) && price > 0 ? Math.round(price) : null;
        } catch (e) {
            debug(`No price from Coflnet: ${e}`);
            return null;
        }
    }

    /* Look up one price that is missing or old. One at a time, so that a full inventory
       is a trickle of requests and not a burst. */
    async priceOne() {
        if (this.pricing || (!this.data.inventory && !this.data.bids)) return;
        const slots = this.bot.inventory && Array.isArray(this.bot.inventory.slots) ? this.bot.inventory.slots : null;
        if (!slots) return;
        const now = Date.now();
        for (const view of (this.data.inventory ? this.data.inventory.items : [])) {
            if (!view.tag || view.tag === 'SKYBLOCK_MENU') continue;
            const key = itemKey(view);
            const known = this.prices.get(key);
            if (known && now - known.at < (known.value === null ? PRICE_RETRY : PRICE_KEEP)) continue;
            const item = slots[view.slot];
            const current = itemView(item, view.slot);
            if (!current || itemKey(current) !== key) continue;        // it moved since it was written down
            this.pricing = true;
            try {
                this.prices.set(key, { value: await this.priceOf(item), at: Date.now() });
            } finally {
                this.pricing = false;
            }
            return;
        }
        // then what the account bid on: an item it may win is worth what it would sell for
        for (const view of (this.data.bids ? this.data.bids.items : [])) {
            const key = itemKey(view);
            const known = this.prices.get(key);
            const item = this.bidItems.get(key);
            if (!view.tag || !item) continue;
            if (!known || now - known.at >= (known.value === null ? PRICE_RETRY : PRICE_KEEP)) {
                this.pricing = true;
                try {
                    this.prices.set(key, { value: await this.priceOf(item), at: Date.now() });
                } finally {
                    this.pricing = false;
                }
                this.priceBids();
                this.write();
                return;
            }
        }
        if (this.prices.size > 400) this.prices.clear();
    }

    /* Put the prices that are known onto what was bid on. */
    priceBids() {
        for (const view of (this.data.bids ? this.data.bids.items : [])) {
            const known = this.prices.get(itemKey(view));
            view.value = known && Number.isFinite(known.value) ? Math.round(known.value) : null;
            view.priced = Boolean(known);
        }
    }

    // -- the auction house -----------------------------------------------------------

    idle() {
        return this.state.get() === null && !this.bot.currentWindow && this.island.onIslandCheck();
    }

    /* Write down the auctions an open "Manage Auctions" menu shows. */
    sawAuctions(window) {
        try {
            if (!window || !Array.isArray(window.slots)) return [];
            const end = typeof window.inventoryStart === 'number' ? window.inventoryStart : window.slots.length - 36;
            const items = [];
            const settings = this.cutSettings();
            for (let slot = 0; slot < end; slot++) {
                const view = auctionView(window.slots[slot], slot);
                if (!view) continue;
                // what it cost and what its next, lower price would be, where that is known
                const known = this.ledger ? this.ledger.find(view.uuid) : null;
                if (known) {
                    view.paid = known.paid;
                    view.since = known.listed ? Math.round(known.listed / 1000) : null;
                    view.cuts = known.cuts;
                }
                if (view.status === 'active' && view.uuid && view.price) {
                    const plan = planCut(known || { price: view.price, paid: null, fees: 0, cuts: 0 },
                        { percent: settings.percent, maxCuts: Infinity, allowLoss: settings.allowLoss || !known || known.paid === null }, this.rounder());
                    view.cut = plan.price || null;
                    view.hold = plan.skip || '';
                }
                items.push(view);
            }
            this.lastScan = Date.now();
            this.data.auctions = { at: Math.round(Date.now() / 1000), items: items };
            return items;
        } catch (e) {
            debug(`Could not read the auctions: ${e}`);
            return [];
        }
    }

    /* Open "Manage Auctions", write down what is there, hand the open menu to `work` and
       close it again. Returns the auctions, or null when the menus could not be opened
       (the reason is printed). The bot is given back in every case. */
    async visitAuctions(work = null) {
        if (!this.idle()) return null;
        if (!this.reachable()) {
            logmc(`§6[§bTPM§6] §cThe auction house cannot be opened without a booster cookie.`);
            return null;
        }
        const { bot, state } = this;
        state.set('checking');
        state.setAction();
        try {
            bot.chat('/ah');
            await betterOnce(bot, 'windowOpen');
            await this.pause(300);
            let title = getWindowName(bot.currentWindow) || '';
            if (!title.includes('Auction House')) throw new Error(`"${title}" opened instead of the Auction House`);
            const manage = itemView(bot.currentWindow.slots[15], 15);
            if (!manage || !manage.name.includes('Manage Auctions')) {
                // the button says "Create Auction": there is nothing listed
                this.lastScan = Date.now();
                this.data.auctions = { at: Math.round(Date.now() / 1000), items: [] };
                return [];
            }
            bot.betterClick(15);
            await betterOnce(bot, 'windowOpen');
            await this.pause(300);
            title = getWindowName(bot.currentWindow) || '';
            if (!title.includes('Auctions') || title.includes('Auction House')) {
                throw new Error(`"${title}" opened instead of the list of auctions. Menu: ${describeWindow(bot.currentWindow)}`);
            }
            const items = this.sawAuctions(bot.currentWindow);
            if (work) await work(bot.currentWindow, items);
            return items;
        } catch (e) {
            logmc(`§6[§bTPM§6] §cCould not look at the auctions: ${e && e.message ? e.message : e}`);
            return null;
        } finally {
            try { bot.betterWindowClose(); } catch (e) { /* nothing open */ }
            if (state.get() === 'checking') state.set(null);
            state.setAction();
            this.write();
        }
    }

    async scanAuctions() {
        this.lastScan = Date.now();         // also when it fails: not again right away
        return this.visitAuctions();
    }

    // -- claiming what has ended, and what the account bid on -------------------------

    /* The one thing in an open menu that claims, or null when there is none, or more than one
       and so no telling which.

       In a list it is "Claim All": a cauldron (that is how TPM has always found it, see
       RelistHandler's start). In an auction that has ended it is the block of gold in slot 31,
       the place where a running auction has its nugget to buy with (AutoBuy.js claims a sold
       auction by exactly that); failing that, the one button that says "Claim" or "Collect".
       A nugget is never pressed unless it says so: a nugget is also what buys. */
    claimButton(window, all) {
        const end = typeof window.inventoryStart === 'number' ? window.inventoryStart : window.slots.length - 36;
        const button = (slot) => {
            const view = itemView(window.slots[slot], slot);
            return view && !view.tag ? view : null;         // a button is not a SkyBlock item
        };
        if (!all) {
            const usual = button(31);
            if (usual && usual.kind === 'gold_block') return 31;
        }
        const found = [];
        for (let slot = 0; slot < end; slot++) {
            const view = button(slot);
            if (!view) continue;
            const name = view.name.trim();
            if (all ? (view.kind === 'cauldron' || /^claim all$/i.test(name)) : (/^(claim|collect)\b/i.test(name) && ['gold_block', 'gold_nugget'].includes(view.kind))) found.push(slot);
        }
        return found.length === 1 ? found[0] : null;
    }

    /* Claim in an open list of auctions (the account's own, or the ones it bid on). With
       "Claim All" on offer and `whole` true, one click; otherwise the first of `ended` is
       opened and its button pressed. Returns how many were claimed. A menu that is not as
       expected is left alone: the error says what was there. */
    async claimIn(window, ended, whole, beside = 0) {
        const { bot } = this;
        if (!ended.length) return 0;
        const everything = whole ? this.claimButton(window, true) : null;
        if (everything !== null) {
            // `beside`: -1 presses the button next to "Claim All", which on a co-op claims one's own only
            bot.betterClick(everything + beside);
            await this.pause(900);
            return ended.length;
        }
        bot.betterClick(ended[0].slot);
        await betterOnce(bot, 'windowOpen');
        await this.pause(300);
        const title = getWindowName(bot.currentWindow) || '';
        if (!title.includes('Auction View')) throw new Error(`"${title}" opened instead of the auction. Menu: ${describeWindow(bot.currentWindow)}`);
        const button = this.claimButton(bot.currentWindow, false);
        if (button === null) throw new Error(`the auction shows nothing to claim. Menu: ${describeWindow(bot.currentWindow)}`);
        bot.betterClick(button);
        await this.pause(900);
        return 1;
    }

    /* "/nt collect": the coins of the account's own auctions that sold. Expired ones are left
       to "/nt relist", which lists them again; "Claim All" would take them back as well, so
       it is only pressed when nothing has expired. Without it one auction is collected per
       visit, so it goes back for the next one, a handful of times: what piled up is cleared
       in one go. */
    async collect() {
        if (this.busy) {
            this.note('Still busy with the last request.', false);
            return false;
        }
        this.busy = true;
        try {
            if (!(await this.waitUntilIdle())) {
                this.note('The bot is busy, so nothing was collected. Try again in a moment.', false);
                return false;
            }
            // "angryCoopPrevention": what a co-op member sold is theirs to collect, as at the start
            const careful = config.angryCoopPrevention === true;
            let total = 0;
            let failed = null;
            let opened = false;
            let waiting = Infinity;     // how many sold auctions the visit before found
            let last = '';              // ... and which one it collected
            let lastCount = 0;
            for (let visit = 0; visit < MAX_CLAIM_VISITS; visit++) {
                let claimed = 0;
                let sold = [];
                const items = await this.visitAuctions(async (window, seen) => {
                    const own = (view) => {
                        const seller = (getSlotLore(window.slots[view.slot]) || []).map(plain).find((line) => line.startsWith('Seller:')) || '';
                        return seller.includes(this.name);
                    };
                    sold = seen.filter((view) => (view.status === 'sold' || view.status === 'ended') && (!careful || own(view)));
                    if (last && sold.length >= waiting && sold.some((view) => itemKey(view) === last)) {
                        // collecting changed nothing: not again and again
                        total -= lastCount;
                        failed = 'an auction that was collected is still in the list';
                        return;
                    }
                    const expired = seen.some((view) => view.status === 'expired');
                    try {
                        claimed = await this.claimIn(window, sold, !expired, careful ? -1 : 0);
                    } catch (e) {
                        failed = e && e.message ? e.message : String(e);
                    }
                });
                if (items === null) break;      // the menu did not open, or the bot is at something else by now
                opened = true;
                total += claimed;
                if (failed || !claimed || sold.length <= claimed) break;       // done, or it did not work
                waiting = sold.length;
                last = itemKey(sold[0]);
                lastCount = claimed;
                await this.pause(700);
            }
            if (!opened) {
                this.note('Could not open the auction house.', false);
                return false;
            }
            if (failed && total <= 0) {
                this.note(`Nothing was collected: ${failed}`, false);
                return false;
            }
            this.lastScan = 0;      // the list changed: look again soon
            if (failed) {
                this.note(`Collected ${total} sold auction${total === 1 ? '' : 's'}, then it stopped: ${failed}`, false);
                return false;
            }
            this.note(total ? `Collected ${total} sold auction${total === 1 ? '' : 's'}.` : 'No sold auctions to collect.');
            return true;
        } finally {
            this.busy = false;
        }
    }

    /* Write down what an open "Your Bids" menu shows. */
    sawBids(window) {
        const end = typeof window.inventoryStart === 'number' ? window.inventoryStart : window.slots.length - 36;
        const items = [];
        const before = new Set(this.bidItems.keys());
        this.bidItems.clear();
        for (let slot = 0; slot < end; slot++) {
            const view = auctionView(window.slots[slot], slot);
            if (!view) continue;
            // who holds the top bid, where the menu says so
            const lines = (getSlotLore(window.slots[slot]) || []).map(plain);
            const holder = lines.slice().reverse().find((line) => line.startsWith('Bidder:') || line.startsWith('Buyer:')) || '';
            view.mine = holder ? holder.split(/\s+/).pop() === this.name : null;
            // a purchase that landed here (the inventory was full) is counted as a bid from now on
            if (!before.has(itemKey(view))) this.settle(view.name);
            this.bidItems.set(itemKey(view), window.slots[slot]);
            items.push(view);
            if (items.length >= MAX_LIST) break;
        }
        this.data.bids = { at: Math.round(Date.now() / 1000), items: items };
        this.priceBids();
        return items;
    }

    /* One visit to "View Bids": write down what is there and claim what has ended. Returns
       null where the auction house says that there are no bids; otherwise what was seen, how
       many were claimed, and why not where claiming failed. A menu that is not what was
       expected throws. The caller holds the bot and closes what is open. */
    async visitBids(before = null) {
        const { bot } = this;
        bot.chat('/ah');
        await betterOnce(bot, 'windowOpen');
        await this.pause(300);
        let title = getWindowName(bot.currentWindow) || '';
        if (!title.includes('Auction House')) throw new Error(`"${title}" opened instead of the Auction House`);
        const button = itemView(bot.currentWindow.slots[13], 13);
        if (!button || !/bids/i.test(button.name)) throw new Error(`the auction house has no "View Bids" where it was expected. Menu: ${describeWindow(bot.currentWindow)}`);
        const about = (getSlotLore(bot.currentWindow.slots[13]) || []).map(plain).join(' ');
        if (/don't have any|no (outstanding )?bids/i.test(about)) {
            this.data.bids = { at: Math.round(Date.now() / 1000), items: [] };
            this.bidItems.clear();
            return null;
        }
        bot.betterClick(13);
        await betterOnce(bot, 'windowOpen');
        await this.pause(300);
        title = getWindowName(bot.currentWindow) || '';
        if (!/bids/i.test(title)) throw new Error(`"${title}" opened instead of the list of bids. Menu: ${describeWindow(bot.currentWindow)}`);
        const items = this.sawBids(bot.currentWindow);
        const ended = items.filter((view) => view.status !== 'active');
        // What the visit before claimed is still there, and no fewer have ended than then:
        // claiming does not work here. Not again and again: every visit holds the bot.
        if (before && ended.length >= before.count && ended.some((view) => itemKey(view) === before.key)) {
            return { items: items, ended: ended, claimed: 0, why: 'a bid that was claimed is still in the list', stuck: true };
        }
        let claimed = 0;
        let why = '';
        try {
            claimed = await this.claimIn(bot.currentWindow, ended, true);
        } catch (e) {
            why = e && e.message ? e.message : String(e);
        }
        if (claimed) {
            // what was claimed is no longer a bid: the next look writes down what is left
            const gone = new Set(ended.slice(0, claimed).map((view) => view.slot));
            this.data.bids.items = this.data.bids.items.filter((view) => !gone.has(view.slot));
            // ... and what was won comes into the inventory as the bot's own, at what was bid for it
            const now = Date.now();
            for (const view of ended.slice(0, claimed)) {
                if (view.uuid && view.mine !== false && this.stock.size < MAX_STOCK) this.stock.set(view.uuid, { paid: Number.isFinite(view.price) ? view.price : null, at: now });
            }
            this.saveStock();
            this.expectArrival();
        }
        return { items: items, ended: ended, claimed: claimed, why: why };
    }

    /* "/nt bids": look at what the account bid on, and claim what has ended: an item that
       was won comes into the inventory, the coins of a bid that was beaten come back. Where
       the list has no "Claim All", one is claimed per visit, so it goes back for the next one,
       a handful of times: what piled up is cleared in one go. */
    async bids() {
        if (this.busy) {
            this.note('Still busy with the last request.', false);
            return false;
        }
        this.busy = true;
        const { bot, state } = this;
        let taken = false;
        try {
            if (!(await this.waitUntilIdle())) {
                this.note('The bot is busy, so the bids were not looked at. Try again in a moment.', false);
                return false;
            }
            state.set('checking');
            state.setAction();
            taken = true;
            if (!this.reachable()) {
                this.note('The bids cannot be looked at without a booster cookie.', false);
                return false;
            }
            let first = null;       // what the first visit saw
            let last = null;
            let claimed = 0;
            let before = null;      // what the visit before found, and what it claimed
            for (let visit = 0; visit < MAX_CLAIM_VISITS; visit++) {
                const seen = await this.visitBids(before);
                if (seen === null) break;
                if (first === null) first = seen;
                last = seen;
                if (seen.stuck) claimed -= before.claimed;      // it did not go through after all
                claimed += seen.claimed;
                if (seen.why || !seen.claimed || seen.ended.length <= seen.claimed) break;      // done, or it did not work
                before = { count: seen.ended.length, key: itemKey(seen.ended[0]), claimed: seen.claimed };
                try { bot.betterWindowClose(); } catch (e) { /* nothing open */ }
                state.setAction();
                await this.pause(700);
            }
            if (first === null) {
                this.note('No bids.');
                return true;
            }
            const count = first.items.length;
            const running = first.items.length - first.ended.length;
            claimed = Math.max(0, Math.min(claimed, first.ended.length));        // never more than there were to claim
            if (last.why) this.note(`${count} bid${count === 1 ? '' : 's'}${claimed ? `, ${claimed} claimed` : ''}; what has ended could not be claimed: ${last.why}`, false);
            else this.note(`${count} bid${count === 1 ? '' : 's'}: ${claimed} claimed, ${running} still running.`);
            return !last.why;
        } catch (e) {
            this.note(`Could not look at the bids: ${e && e.message ? e.message : e}`, false);
            return false;
        } finally {
            if (taken) {
                try { bot.betterWindowClose(); } catch (e) { /* nothing open */ }
                if (state.get() === 'checking') state.set(null);
                state.setAction();
            }
            this.busy = false;
            this.write();
        }
    }

    /* Something TPM itself just listed: shown at once, the next look at the menu corrects it. */
    listed(entry) {
        try {
            // it is on the auction house now: no longer something that was bought and waits. The
            // item itself where it was seen in the inventory, else the purchase it came from.
            if (typeof entry.uuid === 'string' && this.stock.delete(entry.uuid)) this.saveStock();
            else this.settle(entry.name);
            if (!this.data.auctions) this.data.auctions = { at: Math.round(Date.now() / 1000), items: [] };
            const hours = Number(entry.hours);
            const uuid = typeof entry.uuid === 'string' ? entry.uuid.slice(0, 40) : '';
            if (uuid) {
                // One item is in one place. What the list still has of it (it expired, or was taken
                // back to be listed for less) is this listing now; and it no longer lies in the
                // inventory, whatever was read there a moment ago. Counted twice, the same coins
                // would be in the total twice until the next look.
                this.data.auctions.items = this.data.auctions.items.filter((known) => known.uuid !== uuid);
                if (this.data.inventory && Array.isArray(this.data.inventory.items)) {
                    this.data.inventory.items = this.data.inventory.items.filter((item) => item.uuid !== uuid);
                }
            }
            this.data.auctions.items.push({
                slot: -1, kind: '', name: plain(entry.name).slice(0, 80), color: '', count: Number(entry.count) > 0 ? Number(entry.count) : 1,
                tag: typeof entry.tag === 'string' ? entry.tag.slice(0, 60) : '', icon: typeof entry.tag === 'string' ? entry.tag.slice(0, 60) : '',
                uuid: uuid,
                status: 'active', price: Number.isFinite(Number(entry.price)) ? Math.round(Number(entry.price)) : null, bin: true,
                ends: Number.isFinite(hours) && hours > 0 ? Math.round(Date.now() / 1000 + hours * 3600) : null, buyer: '',
                since: Math.round(Date.now() / 1000)
            });
            this.write();
        } catch (e) {
            debug(`Could not note a new auction: ${e}`);
        }
    }

    /* An auction of ours was taken back (it had expired, or to list it for less): it is not on
       the auction house any more, whatever the list says that was last read there. Written down
       in a moment, with the inventory as it is then: the item is on its way into it. */
    unlisted(uuid) {
        try {
            if (!this.data.auctions || typeof uuid !== 'string' || !uuid) return;
            const kept = this.data.auctions.items.filter((entry) => entry.uuid !== uuid);
            if (kept.length === this.data.auctions.items.length) return;
            this.data.auctions.items = kept;
            this.lookSoon();
        } catch (e) {
            debug(`Could not note an auction that was taken back: ${e}`);
        }
    }

    /* "[Auction] X bought <item> for <price> coins": mark it sold until it is collected. */
    sold(name, price) {
        try {
            if (!this.data.auctions) return;
            const wanted = plain(name);
            const found = this.data.auctions.items.find((entry) => entry.status === 'active' && entry.price === Number(price) && sameItem(entry.name, wanted));
            if (found) {
                found.status = 'sold';
                found.ends = null;
                this.write();
            }
        } catch (e) {
            debug(`Could not note a sale: ${e}`);
        }
    }

    /* "You collected ... from selling <item>": it is gone from the list. */
    collected(name) {
        try {
            if (!this.data.auctions) return;
            const wanted = plain(name);
            const index = this.data.auctions.items.findIndex((entry) => entry.status === 'sold' && sameItem(entry.name, wanted));
            if (index !== -1) {
                this.data.auctions.items.splice(index, 1);
                this.write();
                this.lookSoon();        // the coins show in the purse a moment later: until then the total is short of them
            }
        } catch (e) {
            debug(`Could not note a collected auction: ${e}`);
        }
    }

    // -- lower prices for auctions that do not sell ----------------------------------

    cutSettings() {
        const raw = config.priceCuts && typeof config.priceCuts === 'object' ? config.priceCuts : {};
        const number = (value, fallback) => (value !== null && value !== '' && Number.isFinite(Number(value)) ? Number(value) : fallback);
        return {
            afterHours: Math.max(0, number(raw.afterHours, 0)), percent: number(raw.percent, 3),
            maxCuts: Math.max(0, Math.round(number(raw.maxCuts, 3))), allowLoss: raw.allowLoss === true
        };
    }

    /* Listing prices are rounded the way TPM rounds them ("roundTo"). */
    rounder() {
        return (price) => {
            try {
                return this.relist && typeof this.relist.roundNumber === 'function' ? this.relist.roundNumber(price, config.roundTo) : price;
            } catch (e) {
                return price;
            }
        };
    }

    hasItem(uuid) {
        const slots = this.bot.inventory && Array.isArray(this.bot.inventory.slots) ? this.bot.inventory.slots : [];
        return slots.some((item) => item && this.relist.getItemUuid(item, false) === uuid);
    }

    /* The schedule: an auction that has waited long enough gets a lower price. One at a
       time, a few minutes apart, and only while the bot has nothing else to do. */
    async reprice(now = Date.now()) {
        const settings = this.cutSettings();
        if (!(settings.afterHours > 0) || !this.ledger || this.busy || this.cutting) return false;
        if (now - this.lastCut < CUT_GAP || !this.relist || !this.relist.ready || !this.idle()) return false;
        for (const entry of this.ledger.due(settings.afterHours * 3600000, settings.maxCuts, now)) {
            const plan = planCut(entry, settings, this.rounder());
            if (plan.price) return this.cutPrice(entry, plan.price, settings);
        }
        return false;
    }

    /* Take one auction back and queue the item to be listed again for `price`. The item is
       only queued once it is really back in the inventory; otherwise nothing changes. */
    async cutPrice(entry, price, settings) {
        if (this.cutting) return false;
        this.cutting = true;
        this.lastCut = Date.now();
        const label = entry.title || entry.name || entry.tag || 'an item';
        const before = entry.price;
        try {
            if (!this.idle()) return false;
            logmc(`§6[§bTPM§6] §3Taking ${label} back to list it for ${price.toLocaleString('en-US')} instead of ${before.toLocaleString('en-US')} coins`);
            this.expectArrival(60000);
            await this.relist.delistAuction(entry.uuid, entry.uuid, label);
            let back = this.hasItem(entry.uuid);
            for (let waited = 0; waited < 15000 && !back; waited += 500) {
                await this.pause(500);
                back = this.hasItem(entry.uuid);
            }
            if (!back) {
                this.note(`${label} did not come back from the auction house, so its price stays as it is. It may just have sold.`, false);
                return false;
            }
            this.ledger.cut(entry.uuid);
            this.unlisted(entry.uuid);      // it is in the inventory again until it is listed anew
            this.state.queueAdd({ price: price, auctionID: entry.uuid, inv: entry.uuid, time: null, name: label, tag: entry.tag }, 'listingNoName', 4);
            const most = settings && Number.isFinite(settings.maxCuts) ? ` (cut ${entry.cuts} of ${settings.maxCuts})` : '';
            this.note(`Price of ${label} cut from ${before.toLocaleString('en-US')} to ${price.toLocaleString('en-US')} coins${most}. It is listed again in a moment.`);
            this.lastScan = 0;      // look at the auctions again soon: the list changed
            return true;
        } catch (e) {
            this.note(`The price of ${label} was not cut: ${e && e.message ? e.message : e}`, false);
            return false;
        } finally {
            this.cutting = false;
        }
    }

    /* "/nt cut <id>": the dashboard's "Cut price" on one auction. The id is the start of
       the item's uuid. Asked for by hand, so neither the waiting time nor the number of
       cuts applies, and an item whose cost is not known may be cut; a loss on a known
       cost still needs "allowLoss". */
    async cutNow(words) {
        const wanted = String(words[0] || '').replace(/[^A-Za-z0-9_]/g, '').slice(0, 8);
        if (!wanted || !this.ledger) {
            this.note('Which auction? Use the "Cut price" button on the dashboard.', false);
            return false;
        }
        if (this.busy || this.cutting) {
            this.note('Still busy with the last request.', false);
            return false;
        }
        const short = (uuid) => String(uuid || '').replace(/[^A-Za-z0-9_]/g, '').slice(0, 8);
        let entry = this.ledger.items.find((known) => known.uuid && known.price !== null && short(known.uuid) === wanted) || null;
        if (!entry) {
            // an auction TPM did not list itself: known from the last look at the menu
            const seen = this.data.auctions ? this.data.auctions.items.find((view) => view.status === 'active' && view.uuid && view.price > 0 && short(view.uuid) === wanted) : null;
            if (seen) entry = this.ledger.listed({ uuid: seen.uuid, name: seen.name, tag: seen.tag, price: seen.price });
        }
        if (!entry || !entry.uuid) {
            this.note('That auction is not known (any more). Press Refresh and try again.', false);
            return false;
        }
        const settings = this.cutSettings();
        const plan = planCut(entry, { percent: settings.percent, maxCuts: Infinity, allowLoss: settings.allowLoss || entry.paid === null }, this.rounder());
        if (!plan.price) {
            this.note(`The price of ${entry.title || entry.name || entry.tag} stays as it is: ${plan.skip}.`, false);
            return false;
        }
        if (!(await this.waitUntilIdle())) {
            this.note('The bot is busy, so no price was cut. Try again in a moment.', false);
            return false;
        }
        return this.cutPrice(entry, plan.price, null);
    }

    // -- what the dashboard asks for -------------------------------------------------

    async command(text) {
        const words = String(text || '').trim().split(/\s+/).filter(Boolean);
        const action = (words.shift() || '').toLowerCase();
        try {
            if (action === 'refresh') return await this.refresh();
            if (action === 'relist') return await this.relistExpired();
            if (action === 'sell') return await this.sellInventory(words);
            if (action === 'cut') return await this.cutNow(words);
            if (action === 'hold') return this.hold(words);
            if (action === 'collect') return await this.collect();
            if (action === 'bids') return await this.bids();
            if (action === 'screenshot') {
                const shot = this.screen ? this.screen.write() : null;
                this.note(shot ? 'Wrote down what is on the screen.' : 'What is on the screen could not be written down.', Boolean(shot));
                return Boolean(shot);
            }
            if (action === 'record' && this.recorder) {
                const answer = await this.recorder.command(words);
                this.note(answer.text, answer.ok);
                return answer.ok;
            }
            logmc(`§6[§bTPM§6] §c/nt knows: refresh, relist, collect, bids, sell all, sell bought, sell <slot:id> ..., cut <id>, hold on|off, screenshot, record`);
        } catch (e) {
            this.busy = false;
            this.note(`That did not work: ${e && e.message ? e.message : e}`, false);
        }
        return false;
    }

    async waitUntilIdle(limit = 20000) {
        for (let waited = 0; waited < limit; waited += 500) {
            if (this.idle()) return true;
            await this.pause(500);
        }
        return this.idle();
    }

    async refresh() {
        this.lastScan = Date.now();         // the look below is the one: tick() must not start another
        try {
            this.cofl.handleCommand('/cofl get json', false);
        } catch (e) {
            debug(`Could not ask Coflnet for its settings: ${e}`);
        }
        this.tick();
        if (!(await this.waitUntilIdle())) {
            this.note('The bot is busy, so the auctions were not looked at. Try again in a moment.', false);
            return false;
        }
        const items = await this.scanAuctions();
        if (items === null) {
            this.note('Could not open the auction house.', false);
            return false;
        }
        this.note(`Looked at the auction house: ${items.length} auction${items.length === 1 ? '' : 's'}.`);
        return true;
    }

    async relistExpired() {
        if (this.busy) {
            this.note('Still busy with the last request.', false);
            return false;
        }
        this.busy = true;
        try {
            if (!(await this.waitUntilIdle())) {
                this.note('The bot is busy, so nothing was relisted. Try again in a moment.', false);
                return false;
            }
            const keys = [];
            const items = await this.visitAuctions((window, seen) => {
                for (const view of seen) {
                    if (view.status !== 'expired') continue;
                    const key = this.relist.getItemUuid(window.slots[view.slot], false);
                    if (key) keys.push(key);
                }
            });
            if (items === null) {
                this.note('Could not open the auction house.', false);
                return false;
            }
            if (!keys.length) {
                this.note('No expired auctions.');
                return true;
            }
            for (const key of keys) {
                this.relist.forceRelist.add(key);
                this.state.queueAdd(key, 'expired', 3);
            }
            this.note(`Collecting ${keys.length} expired auction${keys.length === 1 ? '' : 's'} and listing ${keys.length === 1 ? 'it' : 'them'} again.`);
            return true;
        } finally {
            this.busy = false;
        }
    }

    /* The inventory items a request to sell means. words: ["all"] or ["9:1a2b3c4d", ...]. */
    chosen(words) {
        const slots = this.bot.inventory && Array.isArray(this.bot.inventory.slots) ? this.bot.inventory.slots : [];
        const everything = words.length === 1 && words[0].toLowerCase() === 'all';
        const own = words.length === 1 && words[0].toLowerCase() === 'bought';      // only what the bot brought in itself
        const wanted = new Map();
        if (!everything && !own) {
            for (const word of words.slice(0, 40)) {
                const match = /^(\d{1,2}):([A-Za-z0-9_]{1,8})$/.exec(word);
                if (match) wanted.set(Number(match[1]), match[2]);
            }
        }
        const picked = [];
        const left = [];
        for (let slot = 9; slot <= 44; slot++) {
            const item = slots[slot];
            const view = itemView(item, slot);
            if (!view) continue;
            if (own) {
                if (!view.uuid || !this.stock.has(view.uuid)) continue;
            } else if (!everything) {
                if (!wanted.has(slot)) continue;
                if (wanted.get(slot) !== fingerprint(view)) {
                    left.push(`slot ${slot} holds something else now`);
                    continue;
                }
            }
            const reason = keepReason(view, getSlotLore(item), this.keep);
            if (reason) {
                if (!everything && !own) left.push(`${view.name}: ${reason}`);
                continue;
            }
            picked.push({ view: view, item: item });
        }
        return { picked: picked, left: left };
    }

    async sellInventory(words) {
        if (this.busy) {
            this.note('Still busy with the last request.', false);
            return false;
        }
        if (!words.length) {
            this.note('Nothing was chosen to sell.', false);
            return false;
        }
        this.busy = true;
        try {
            const { picked, left } = this.chosen(words);
            const seen = new Set();
            let queued = 0;
            let total = 0;
            for (const { view, item } of picked) {
                const key = itemKey(view);
                if (seen.has(key)) {
                    left.push(`${view.name}: twice in the inventory, one at a time`);
                    continue;
                }
                seen.add(key);
                const price = await this.priceOf(item);
                if (price === null || price < MIN_PRICE) {
                    left.push(`${view.name}: ${price === null ? 'Coflnet has no price' : 'worth less than 500 coins'}`);
                    continue;
                }
                this.prices.set(key, { value: price, at: Date.now() });
                this.state.queueAdd({ price: price, auctionID: key, inv: key, time: null, name: view.name, tag: view.tag }, 'listingNoName', 10);
                queued++;
                total += price;
                await this.pause(400);
            }
            const leftText = left.length ? ` Left alone: ${left.slice(0, 6).join('; ')}${left.length > 6 ? ` and ${left.length - 6} more` : ''}.` : '';
            if (!queued) {
                this.note(`Nothing to sell.${leftText}`, left.length === 0);
                return false;
            }
            this.note(`Listing ${queued} item${queued === 1 ? '' : 's'} for ${total.toLocaleString('en-US')} coins in total.${leftText}`);
            return true;
        } finally {
            this.busy = false;
        }
    }
}

module.exports = { Panel, itemView, keepReason, itemKey, fingerprint, auctionView, settingsView, finderNames, readPurse, readRank, coins };
