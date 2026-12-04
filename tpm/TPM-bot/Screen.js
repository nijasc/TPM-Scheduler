const fs = require('fs');
const path = require('path');
const { debug } = require('../logger.js');
const { windowTitle, legacyText, isChat } = require('./Compat.js');

// nijasc-tpm: what the bot would see on a screen, if it had one.
//
// TPM has no graphics: it is a client that exchanges packets with the server. Everything a
// player would have in front of them is there as data, though: the scoreboard on the right,
// the chat, the line above the hotbar, the menu that is open with its items, the inventory.
// This writes that down as SavedData/screen-<account>.json, together with the panel data
// every quarter of a minute and at once when asked ("/nt screenshot"). nijasc-tpm keeps
// such pictures in its library and the dashboard draws them the way the game lays them out.
//
// It only reads. Nothing here clicks, types or changes what the bot does, and a failure to
// read something leaves that part out of the picture instead of disturbing the bot.

const VERSION = 1;
const CHAT_LINES = 14;          // as many as fit on a screen
const MAX_TEXT = 240;
const MAX_SLOTS = 90;

function clip(text, limit = MAX_TEXT) {
    return String(text === null || text === undefined ? '' : text).replace(/[\r\n]+/g, ' ').slice(0, limit);
}

function number(value, digits = 0) {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return null;
    const factor = Math.pow(10, digits);
    return Math.round(parsed * factor) / factor;
}

/* An item of the picture: what it is and how many, not the data the bot works with. */
function slim(view) {
    return { slot: view.slot, kind: view.kind, name: view.name, color: view.color, count: view.count, tag: view.tag, icon: view.icon };
}

class Screen {

    /* itemView: Panel.js's reader of items (handed in, because Panel.js is what starts this). */
    constructor(bot, name, itemView, options = {}) {
        this.bot = bot;
        this.name = name;
        this.itemView = itemView;
        this.state = options.state || null;
        this.folder = options.folder || path.join(process.pkg ? path.dirname(process.execPath) : __dirname, 'SavedData');
        this.file = path.join(this.folder, `screen-${String(name).replace(/[^A-Za-z0-9_]/g, '_')}.json`);
        this.chat = [];         // the latest lines, oldest first, with their § colours
        this.bar = '';          // the line above the hotbar
        this.onMessage = this.onMessage.bind(this);
        try {
            bot.on('message', this.onMessage);
            bot.once('end', () => this.stop());
        } catch (e) {
            debug(`Could not listen for chat for the screen: ${e}`);
        }
    }

    stop() {
        try {
            this.bot.off('message', this.onMessage);
        } catch (e) {
            // nothing to take back
        }
    }

    onMessage(message, position) {
        try {
            const text = clip(message && typeof message.toMotd === 'function' ? message.toMotd() : message);
            if (!text.replace(/§./g, '').trim()) return;
            if (isChat(position)) {
                this.chat.push(text);
                if (this.chat.length > CHAT_LINES) this.chat.shift();
            } else if (position === 'game_info') {
                this.bar = text;
            }
        } catch (e) {
            // a line that cannot be read is not on the picture
        }
    }

    scoreboard() {
        try {
            const side = this.bot.scoreboard && this.bot.scoreboard.sidebar;
            if (!side || !Array.isArray(side.items)) return null;
            const lines = [];
            for (const item of side.items.slice(0, 20)) {
                // The visible text of a line is around its (invisible, unique) name.
                let line = '';
                try {
                    line = item.displayName.toMotd().replace(item.name, '');
                } catch (e) {
                    line = String(item.displayName.getText(null)).replace(item.name, '');
                }
                lines.push(clip(line, 80));
            }
            return { title: clip(legacyText(side.title), 60), lines: lines };
        } catch (e) {
            return null;
        }
    }

    items(slots, from, to) {
        const found = [];
        if (!Array.isArray(slots)) return found;
        for (let slot = from; slot < to && slot < slots.length; slot++) {
            try {
                const view = this.itemView(slots[slot], slot);
                if (view) found.push(slim(view));
            } catch (e) {
                // an item that cannot be read is an empty slot on the picture
            }
        }
        return found;
    }

    /* The menu that is open (a chest: the auction house, a confirmation), or null. */
    window() {
        try {
            const open = this.bot.currentWindow;
            if (!open || !Array.isArray(open.slots)) return null;
            const size = Math.min(typeof open.inventoryStart === 'number' ? open.inventoryStart : open.slots.length, MAX_SLOTS);
            return { title: clip(windowTitle(open.title) || '', 60), size: size, items: this.items(open.slots, 0, size) };
        } catch (e) {
            return null;
        }
    }

    snapshot() {
        const bot = this.bot;
        const position = bot.entity && bot.entity.position ? bot.entity.position : null;
        let state = null;
        try {
            state = this.state ? this.state.get() : null;
        } catch (e) {
            state = null;
        }
        return {
            v: VERSION,
            name: this.name,
            at: Math.round(Date.now() / 1000),
            state: state === null || state === undefined ? '' : clip(state, 30),
            health: number(bot.health, 1),
            food: number(bot.food),
            held: number(bot.quickBarSlot),
            position: position ? { x: number(position.x, 1), y: number(position.y, 1), z: number(position.z, 1) } : null,
            scoreboard: this.scoreboard(),
            chat: this.chat.slice(),
            bar: this.bar,
            window: this.window(),
            inventory: this.items(bot.inventory ? bot.inventory.slots : null, 9, 45)
        };
    }

    /* Write the picture down. Returns it, or null when it could not be written. */
    write() {
        try {
            const shot = this.snapshot();
            if (!fs.existsSync(this.folder)) fs.mkdirSync(this.folder, { recursive: true });
            const temporary = `${this.file}.${process.pid}.tmp`;
            fs.writeFileSync(temporary, JSON.stringify(shot));
            fs.renameSync(temporary, this.file);
            return shot;
        } catch (e) {
            debug(`Could not write ${this.file}: ${e}`);
            return null;
        }
    }
}

module.exports = { Screen, slim };
