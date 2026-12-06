const fs = require('fs');
const path = require('path');
const { logmc, debug } = require('../logger.js');
const { config } = require('../config.js');
const { nbtOf, windowTitle, rawItem, itemFromRaw } = require('./Compat.js');
const { sleep, betterOnce, getSlotLore, noColorCodes } = require('./Utils.js');

// nijasc-tpm: writes down the menus Hypixel opens, for the tests.
//
// Everything in TPM that clicks through a menu was written from memory of what that menu
// looks like: its title, which slot holds which button, what the lore says. The checks in
// test/ play those menus from the same memory, so a wrong memory passes the check and fails
// on the server. A recording is the menu as Hypixel really sent it: the title, and for
// every slot the item with its components exactly as they arrived, plus name and lore as
// plain text so that a person can read the file.
//
//     /nt record            write down the menu that is open right now
//     /nt record /ah        open a menu with that command, write it down, close it
//     /nt record on         write down every menu the bot opens from now on
//     /nt record off        stop that
//     "recordMenus": true   in config.json5: the same as "on", from the start
//
// The files go to SavedData/menus/<title>-<time>.json, at most three per title. Copy the
// ones you want into tpm/test/menus/ and the checks in test/menus.test.js run against them.
//
// Recording only reads. The one thing it sends is the command you give it. The bot's own
// name is replaced by "Player"; other players' names (sellers, buyers) are in the lore
// and stay, so read a recording before you share it.

const VERSION = 1;
const PER_TITLE = 3;
const MAX_FILES = 150;
const MAX_BYTES = 800 * 1024;

/* A copy that JSON can hold (item data may carry 64-bit numbers). */
function plainCopy(value) {
    return JSON.parse(JSON.stringify(value === undefined ? null : value, (key, inner) => (typeof inner === 'bigint' ? inner.toString() : inner)));
}

function plain(text) {
    return (noColorCodes(String(text === null || text === undefined ? '' : text)) || '').trim();
}

/* The menu as data. Only the menu's own slots: the player's inventory below it is not
   part of the menu and nobody else's business. */
function snapshot(window, now = new Date()) {
    const end = typeof window.inventoryStart === 'number' ? window.inventoryStart : Math.max(0, window.slots.length - 36);
    const slots = [];
    for (let slot = 0; slot < end; slot++) {
        const item = window.slots[slot];
        if (!item) {
            slots.push(null);
            continue;
        }
        const tag = nbtOf(item);
        const display = tag && tag.value && tag.value.display && tag.value.display.value ? tag.value.display.value : null;
        const raw = plainCopy(rawItem(item));
        slots.push({
            slot: slot,
            name: String(item.name || ''),
            count: Number(item.count) || 1,
            type: typeof item.type === 'number' ? item.type : null,
            metadata: item.metadata || 0,
            components: raw.components,
            legacy: raw.legacy,
            says: {
                name: plain(display && display.Name ? display.Name.value : ''),
                lore: (getSlotLore(item) || []).map(plain)
            }
        });
    }
    return {
        v: VERSION,
        at: now.toISOString(),
        title: windowTitle(window.title) || '',
        rawTitle: plainCopy(window.title),
        type: typeof window.type === 'string' || typeof window.type === 'number' ? window.type : null,
        inventoryStart: end,
        slots: slots
    };
}

/* Every occurrence of the bot's own name becomes "Player". */
function scrub(value, name) {
    if (!name || name.length < 3) return value;
    const walk = (inner) => {
        if (typeof inner === 'string') return inner.split(name).join('Player');
        if (Array.isArray(inner)) return inner.map(walk);
        if (inner && typeof inner === 'object') {
            const out = {};
            for (const key of Object.keys(inner)) out[key] = walk(inner[key]);
            return out;
        }
        return inner;
    };
    return walk(value);
}

/* A recording as the window TPM would see, for the checks in test/. */
function toWindow(recording) {
    const slots = recording.slots.map((entry, slot) => (entry ? itemFromRaw(entry, slot) : null));
    // the player's inventory, which a recording leaves out, is empty
    for (let extra = 0; extra < 36; extra++) slots.push(null);
    return { id: 1, type: recording.type, title: recording.rawTitle, slots: slots, inventoryStart: recording.inventoryStart };
}

function slug(title) {
    return (String(title || 'untitled').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'untitled').slice(0, 40);
}

class Recorder {

    constructor(bot, name, state, island, options = {}) {
        this.bot = bot;
        this.name = String(name || '');
        this.state = state;
        this.island = island;
        this.pause = options.pause || sleep;
        this.folder = options.folder || path.join(process.pkg ? path.dirname(process.execPath) : __dirname, 'SavedData', 'menus');
        this.enabled = options.enabled === undefined ? config.recordMenus === true : Boolean(options.enabled);
        this.count = 0;
        this.later = options.later === undefined ? 1500 : options.later;        // ms: see below
        this.onWindow = (window) => {
            if (!this.enabled) return;
            // A flip is being bought: nothing is done in its way, and writing a menu down takes a
            // moment. That menu is written down a moment later, as it is then (the window still
            // holds what the server sent after it has closed).
            let buying = false;
            try {
                buying = Boolean(this.state) && this.state.get() === 'buying';
            } catch (e) {
                buying = false;
            }
            if (!buying) {
                this.save(window);
                return;
            }
            const timer = setTimeout(() => this.save(window), this.later);
            if (typeof timer.unref === 'function') timer.unref();
        };
        try {
            bot.on('windowOpen', this.onWindow);
            bot.once('end', () => bot.off('windowOpen', this.onWindow));
        } catch (e) {
            debug(`Could not listen for menus: ${e}`);
        }
    }

    /* Write one menu down. Returns the file's name, or null when there was nothing to write. */
    save(window, now = new Date()) {
        try {
            if (!window || !Array.isArray(window.slots)) return null;
            const data = scrub(snapshot(window, now), this.name);
            const text = JSON.stringify(data, null, 1);
            if (text.length > MAX_BYTES) {
                debug(`A menu of ${text.length} bytes was not recorded`);
                return null;
            }
            if (!fs.existsSync(this.folder)) fs.mkdirSync(this.folder, { recursive: true });
            const stamp = now.toISOString().replace(/[-:]/g, '').replace('T', '-').slice(0, 15);
            const file = `${slug(data.title)}-${stamp}-${String(this.count++ % 1000).padStart(3, '0')}.json`;
            fs.writeFileSync(path.join(this.folder, file), text);
            this.prune(slug(data.title));
            return file;
        } catch (e) {
            debug(`Could not record a menu: ${e}`);
            return null;
        }
    }

    /* Keep the newest few recordings of a menu, and not too many files in all. */
    prune(title) {
        try {
            const files = fs.readdirSync(this.folder).filter((file) => file.endsWith('.json')).sort();
            const same = files.filter((file) => file.startsWith(`${title}-`) && /^-\d{8}-\d{6}-\d{3}\.json$/.test(file.slice(title.length)));
            const extra = same.slice(0, Math.max(0, same.length - PER_TITLE));
            const tooMany = files.filter((file) => !extra.includes(file)).slice(0, Math.max(0, files.length - extra.length - MAX_FILES));
            for (const file of extra.concat(tooMany)) fs.unlinkSync(path.join(this.folder, file));
        } catch (e) {
            debug(`Could not tidy the recordings: ${e}`);
        }
    }

    idle() {
        return this.state.get() === null && !this.bot.currentWindow && this.island.onIslandCheck();
    }

    /* What "/nt record ..." asks for. Returns a sentence for the console and the dashboard. */
    async command(words) {
        const first = (words[0] || '').toLowerCase();
        if (first === 'on' || first === 'off') {
            this.enabled = first === 'on';
            return { ok: true, text: this.enabled ? `Recording every menu the bot opens, into ${this.folder}.` : 'No longer recording menus.' };
        }
        if (!first) {
            if (!this.bot.currentWindow) return { ok: false, text: 'No menu is open. Give a command that opens one, for example: /nt record /ah' };
            const file = this.save(this.bot.currentWindow);
            return file ? { ok: true, text: `Recorded "${windowTitle(this.bot.currentWindow.title)}" as ${file}.` } : { ok: false, text: 'That menu could not be recorded.' };
        }
        if (!first.startsWith('/')) return { ok: false, text: '/nt record knows: on, off, nothing (the open menu), or a command that opens a menu, such as /ah.' };
        if (!this.idle()) return { ok: false, text: 'The bot is busy. Try again in a moment.' };
        const { bot, state } = this;
        state.set('checking');
        state.setAction();
        try {
            bot.chat(words.join(' ').slice(0, 100));
            await betterOnce(bot, 'windowOpen');
            await this.pause(300);
            if (!bot.currentWindow) return { ok: false, text: 'The menu closed again before it could be recorded.' };
            const title = windowTitle(bot.currentWindow.title);
            // with recording switched on, the listener above has written it down already
            const file = this.enabled ? 'the newest file' : this.save(bot.currentWindow);
            return file ? { ok: true, text: `Recorded "${title}" as ${file} in ${this.folder}.` } : { ok: false, text: 'That menu could not be recorded.' };
        } catch (e) {
            return { ok: false, text: `No menu opened for "${words.join(' ').slice(0, 60)}".` };
        } finally {
            try { bot.betterWindowClose(); } catch (e) { /* nothing open */ }
            if (state.get() === 'checking') state.set(null);
            state.setAction();
        }
    }
}

module.exports = { Recorder, snapshot, scrub, toWindow, slug, plainCopy };
