const fs = require('fs');
const path = require('path');
const { debug } = require('../logger.js');
const { stripItemName } = require('./Utils.js');

// nijasc-tpm: what each item on the auction house cost.
//
// TPM knows what it paid for an item when it buys it and what it asks when it lists it.
// The two were never brought together, so nobody could say what a flip really earned,
// only what Coflnet expected it to earn. This keeps one line per item TPM listed, in
// SavedData/ledger-<account>.json so that a sale after a restart is still matched:
//
//     uuid    the item's id ('' for items that have none)
//     name    as chat names it, without stack size and punctuation, in lower case
//     tag     the item's tag
//     paid    what it cost; null when TPM did not buy it itself
//     fees    Hypixel's listing fees paid for it so far (every new listing costs again)
//     price   what it is listed for now; null while it is not listed
//     listed  when it was listed (ms)
//     cuts    how many times its price was lowered
//     bought  when it was bought (ms), finder: which of Coflnet's finders found the flip
//
// It only ever counts. Nothing here buys, lists or clicks.

const VERSION = 1;
const MAX_ITEMS = 400;
const KEEP = 45 * 86400 * 1000;
const UUID = /^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i;

/* Hypixel's fee for creating a buy-it-now auction: 1%, 2% from ten million, 2.5% from a hundred million. */
function listingFee(price) {
    if (!(price > 0)) return 0;
    const rate = price < 10_000_000 ? 0.01 : (price < 100_000_000 ? 0.02 : 0.025);
    return Math.round(price * rate);
}

/* What arrives in the purse when a sale is collected: from a million on, 1% stays with Hypixel. */
function collected(price) {
    if (!(price > 0)) return 0;
    if (price < 1_000_000) return Math.round(price);
    return Math.max(1_000_000, Math.round(price * 0.99));
}

/* What a sale at `price` earned: what it brought, minus every listing fee paid for the
   item, minus what the item cost. null when the cost is not known. */
function realProfit(entry, price) {
    if (!entry || entry.paid === null || entry.paid === undefined) return null;
    return Math.round(collected(price) - entry.fees - entry.paid);
}

/* The lowest price at which listing the item once more still loses nothing.
   null when the cost is not known. */
function breakEven(entry) {
    if (!entry || entry.paid === null || entry.paid === undefined) return null;
    const owed = entry.paid + entry.fees;
    let price = Math.max(1, Math.ceil(owed));
    for (let round = 0; round < 80; round++) {
        const left = collected(price) - listingFee(price) - owed;
        if (left >= 0) return price;
        price += Math.max(1, Math.ceil(-left));
    }
    return price;
}

function amount(value) {
    const number = Number(value);
    return value !== null && value !== undefined && value !== '' && Number.isFinite(number) && number >= 0 ? Math.round(number) : null;
}

function nameKey(name) {
    try {
        return String(stripItemName(String(name || '')) || '').replace(/\s+/g, ' ').trim().toLowerCase().slice(0, 80);
    } catch (e) {
        return '';
    }
}

class Ledger {

    constructor(name, options = {}) {
        this.folder = options.folder || path.join(process.pkg ? path.dirname(process.execPath) : __dirname, 'SavedData');
        this.file = path.join(this.folder, `ledger-${String(name).replace(/[^A-Za-z0-9_]/g, '_')}.json`);
        this.items = [];
        this.load();
    }

    load() {
        try {
            if (!fs.existsSync(this.file)) return;
            const data = JSON.parse(fs.readFileSync(this.file, 'utf8'));
            if (!data || data.v !== VERSION || !Array.isArray(data.items)) return;
            for (const raw of data.items.slice(-MAX_ITEMS)) {
                if (!raw || typeof raw !== 'object') continue;
                const fees = amount(raw.fees);
                if (fees === null) continue;
                this.items.push({
                    uuid: typeof raw.uuid === 'string' && UUID.test(raw.uuid) ? raw.uuid : '',
                    name: typeof raw.name === 'string' ? raw.name.slice(0, 80) : '',
                    tag: typeof raw.tag === 'string' ? raw.tag.slice(0, 60) : '',
                    paid: amount(raw.paid),
                    finder: typeof raw.finder === 'string' ? raw.finder.slice(0, 24) : '',
                    bought: amount(raw.bought),
                    fees: fees,
                    price: amount(raw.price),
                    listed: amount(raw.listed),
                    cuts: amount(raw.cuts) || 0
                });
            }
        } catch (e) {
            debug(`Could not read the ledger: ${e}`);
            this.items = [];
        }
    }

    save() {
        try {
            if (!fs.existsSync(this.folder)) fs.mkdirSync(this.folder, { recursive: true });
            const temporary = `${this.file}.${process.pid}.tmp`;
            fs.writeFileSync(temporary, JSON.stringify({ v: VERSION, items: this.items }));
            fs.renameSync(temporary, this.file);
        } catch (e) {
            debug(`Could not write the ledger: ${e}`);
        }
    }

    /* The line of an item with a real id, or null. Items without one are never looked up
       this way: two stacks of the same thing are two lines. */
    find(uuid) {
        if (typeof uuid !== 'string' || !UUID.test(uuid)) return null;
        return this.items.find((entry) => entry.uuid === uuid) || null;
    }

    /* An item went onto the auction house. info: { uuid, name, tag, price, paid, finder, bought }. */
    listed(info, now = Date.now()) {
        try {
            const price = amount(info && info.price);
            if (!price) return null;
            let entry = this.find(info.uuid);
            if (!entry) {
                entry = {
                    uuid: typeof info.uuid === 'string' && UUID.test(info.uuid) ? info.uuid : '',
                    name: nameKey(info.name), tag: typeof info.tag === 'string' ? info.tag.slice(0, 60) : '',
                    paid: null, finder: '', bought: null, fees: 0, price: null, listed: null, cuts: 0
                };
                this.items.push(entry);
            }
            // What it cost is written down once. A later listing of the same item does not change it.
            if (entry.paid === null && amount(info.paid) !== null) {
                entry.paid = amount(info.paid);
                entry.bought = amount(info.bought);
                entry.finder = typeof info.finder === 'string' && /^[A-Za-z0-9_]{1,24}$/.test(info.finder) ? info.finder : '';
            }
            if (!entry.name) entry.name = nameKey(info.name);
            if (!entry.tag && typeof info.tag === 'string') entry.tag = info.tag.slice(0, 60);
            entry.fees += listingFee(price);
            entry.price = price;
            entry.listed = now;
            this.trim(now);
            this.save();
            return entry;
        } catch (e) {
            debug(`Could not note a listing: ${e}`);
            return null;
        }
    }

    /* It sold. what: { uuid, name, price }. Returns what is known about it and forgets it,
       or null when this is not one of the items written down here. */
    sold(what, now = Date.now()) {
        try {
            const price = amount(what && what.price);
            if (!price) return null;
            const listedNow = this.items.map((entry, index) => ({ entry: entry, index: index })).filter((pair) => pair.entry.price !== null);
            let found = null;
            const byId = this.find(what.uuid);
            if (byId && byId.price !== null) found = listedNow.find((pair) => pair.entry === byId);
            if (!found && what.name) {
                // the one listed longest ago for exactly this price under this name
                const wanted = nameKey(what.name);
                const same = listedNow.filter((pair) => pair.entry.price === price && pair.entry.name === wanted);
                same.sort((a, b) => (a.entry.listed || 0) - (b.entry.listed || 0));
                found = same[0] || null;
            }
            if (!found) {
                // names differ in ways nobody foresaw; a price that only one listed item has is enough
                const same = listedNow.filter((pair) => pair.entry.price === price);
                if (same.length === 1) found = same[0];
            }
            if (!found) return null;
            const entry = found.entry;
            this.items.splice(found.index, 1);
            this.save();
            return {
                uuid: entry.uuid, tag: entry.tag, paid: entry.paid, fees: entry.fees, finder: entry.finder, cuts: entry.cuts,
                price: price, real: realProfit(entry, price),
                held: entry.bought ? Math.max(0, Math.round((now - entry.bought) / 1000)) : null
            };
        } catch (e) {
            debug(`Could not note a sale: ${e}`);
            return null;
        }
    }

    /* It left the auction house without being sold (expired and collected, or taken back).
       It is still ours and still cost what it cost. */
    unlisted(uuid) {
        const entry = this.find(uuid);
        if (!entry) return null;
        entry.price = null;
        entry.listed = null;
        this.save();
        return entry;
    }

    /* Items listed for at least `age` ms whose price was lowered fewer than `maxCuts` times,
       the one listed longest first. Only items with a real id: a price cut has to find
       exactly that auction again. */
    due(age, maxCuts, now = Date.now()) {
        return this.items
            .filter((entry) => entry.uuid && entry.price !== null && entry.listed !== null && now - entry.listed >= age && entry.cuts < maxCuts)
            .sort((a, b) => a.listed - b.listed);
    }

    trim(now = Date.now()) {
        this.items = this.items.filter((entry) => now - (entry.listed || entry.bought || now) < KEEP);
        if (this.items.length > MAX_ITEMS) this.items = this.items.slice(-MAX_ITEMS);
    }
}

module.exports = { Ledger, listingFee, collected, realProfit, breakEven, nameKey };
