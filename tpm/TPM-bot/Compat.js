const { debug } = require('../logger.js');
const prismarineChat = require('prismarine-chat');

// nijasc-tpm: the original TPM spoke the Minecraft 1.8 protocol. Hypixel only lets recent
// versions into SkyBlock (26.2 or later since December 2026), and almost everything TPM
// looks at arrives in a different shape there. This file is the one place that knows about
// those differences, so that the rest of TPM can keep reading windows, items and chat the
// way it always did:
//
//   window titles   were JSON strings, are NBT text components       -> windowTitle()
//   item names/lore were in the item's NBT tag (display.Name, .Lore),
//                   are the components custom_name and lore          -> nbtOf()
//   SkyBlock data   was the NBT tag ExtraAttributes, is the
//                   component custom_data                            -> nbtOf()
//   server messages arrived as 'chat', arrive as 'system'            -> isChat()
//   clicks          needed an action number and a confirmation,
//                   need the window's state id                       -> clickSlot()
//   sign input      was a JSON line at a guessed position, is plain
//                   text at the position the server names            -> writeSign()
//   item ids        bed, stained_glass_pane were single items,
//                   are one item per colour                          -> itemKind()
//   kick reasons    were JSON strings, are NBT text components       -> reasonText()

// The version TPM joins as: the newest release of Minecraft. Hypixel raises the oldest version
// it accepts for SkyBlock every few months, so being on the newest leaves the most time until
// the next change. Everything else follows from this one line (the tests read it from here);
// what has to exist for a version is in tpm/README.md, "Moving to a newer Minecraft version".
const MINECRAFT_VERSION = '26.3';

let ChatMessage = null;
const states = new WeakMap();       // bot -> { stateId, sign }
const legacyTags = new WeakMap();   // item -> the 1.8-shaped tag built for it

/* Call once per bot, right after createBot. */
function setup(bot) {
    try {
        if (!ChatMessage && bot.registry) ChatMessage = prismarineChat(bot.registry);
    } catch (e) {
        debug(`Could not load the chat reader: ${e}`);
    }
    const state = { stateId: 0, sign: null };
    states.set(bot, state);
    const client = bot._client;
    // Every click has to name the state of the window it was made in.
    const remember = (packet) => {
        if (packet && typeof packet.stateId === 'number') state.stateId = packet.stateId;
    };
    client.on('window_items', remember);
    client.on('set_slot', remember);
    // The server says where the sign is that it wants typed on.
    client.on('open_sign_entity', (packet) => {
        state.sign = { location: packet.location, isFrontText: packet.isFrontText !== false, at: Date.now() };
    });
    client.on('open_window', () => { state.sign = null; });
    return state;
}

/* Any text component the server sent (JSON string, parsed JSON, NBT, or already read). */
function toMessage(value) {
    if (value === null || value === undefined) return null;
    if (typeof value.toMotd === 'function' && typeof value.toString === 'function' && typeof value !== 'string') return value;
    if (!ChatMessage) return null;
    try {
        return ChatMessage.fromNotch(value);
    } catch (e) {
        debug(`Could not read a text component: ${e}`);
        return null;
    }
}

function withoutCodes(text) {
    return String(text).replace(/§./g, '').replace(/§/g, '');
}

/* The text without colours. */
function plainText(value) {
    const message = toMessage(value);
    if (message) return withoutCodes(message.toString());
    if (typeof value !== 'string') return null;
    try {
        const parsed = JSON.parse(value);
        if (typeof parsed === 'string') return withoutCodes(parsed);
        const extra = Array.isArray(parsed.extra) ? parsed.extra.map((part) => (typeof part === 'string' ? part : part.text || '')).join('') : '';
        return withoutCodes((parsed.text || '') + extra);
    } catch (e) {
        return withoutCodes(value);
    }
}

/* The text with § colour codes, the way 1.8 stored item names and lore. Current versions
   also know colours given as #rrggbb, which would be written as "§#rrggbb": TPM strips
   codes as "§ plus one character" and would leave "rrggbb" standing inside names and,
   worse, inside prices. Those colours are dropped. */
function legacyText(value) {
    const message = toMessage(value);
    if (message) return message.toMotd().replace(/§#[0-9a-fA-F]{6}/g, '');
    return typeof value === 'string' ? value : '';
}

/* The title of a window as plain text ("BIN Auction View"), or null. */
function windowTitle(title) {
    if (title === null || title === undefined) return null;
    const text = plainText(title);
    return text === null ? null : text.trim();
}

/* Messages the server writes into chat. On 1.8 they came as 'chat'; now player chat is
   'chat' and everything the server itself says is 'system'. The action bar is neither. */
function isChat(position) {
    return position === 'chat' || position === 'system';
}

/* The item's id as TPM knows it from 1.8. */
function itemKind(item) {
    if (!item) return item;
    const name = item.name;
    if (typeof name !== 'string') return name;
    if (name.endsWith('_bed')) return 'bed';
    if (name.endsWith('stained_glass_pane')) return 'stained_glass_pane';
    return name;
}

function buildLegacyTag(item) {
    const data = {};
    for (const entry of item.components) {
        if (entry && typeof entry.type === 'string') data[entry.type.replace(/^minecraft:/, '')] = entry.data;
    }
    const custom = data.custom_data;
    const name = data.custom_name !== undefined ? data.custom_name : data.item_name;
    const lore = Array.isArray(data.lore) ? data.lore : null;
    if (custom === undefined && name === undefined && !lore) return null;

    const display = {};
    if (name !== undefined) display.Name = { type: 'string', value: legacyText(name) };
    if (lore) display.Lore = { type: 'list', value: { type: 'string', value: lore.map(legacyText) } };
    const value = { display: { type: 'compound', value: display } };
    if (custom && custom.type === 'compound' && custom.value) {
        // SkyBlock's data is the component itself; accept it one level down as well.
        const inner = custom.value.ExtraAttributes;
        value.ExtraAttributes = inner && inner.type === 'compound' && inner.value ? inner : custom;
    }
    return { type: 'compound', name: '', value: value };
}

/* The item's data in the shape 1.8 had it:
     nbtOf(item).value.display.value.Name.value          name with § codes
     nbtOf(item).value.display.value.Lore.value.value    lore lines with § codes
     nbtOf(item).value.ExtraAttributes.value.<key>.value SkyBlock data (id, uuid, ...)
   null when the item carries none of that. */
function nbtOf(item) {
    if (!item || typeof item !== 'object') return null;
    const old = item.nbt;
    if (old && old.value && (old.value.display || old.value.ExtraAttributes)) return old;
    if (!Array.isArray(item.components)) return old || null;
    if (legacyTags.has(item)) return legacyTags.get(item);
    let built = null;
    try {
        built = buildLegacyTag(item);
    } catch (e) {
        debug(`Could not read an item's data: ${e}`);
    }
    legacyTags.set(item, built);
    return built;
}

/* A window (the inventory) the way mineflayer wrote it out on 1.8. Coflnet reads the
   uploaded inventory in that form. */
function legacyWindow(window) {
    if (!window || !Array.isArray(window.slots)) return window;
    return {
        id: window.id,
        type: window.type,
        title: windowTitle(window.title),
        slots: window.slots.map(legacyItem),
        inventoryStart: window.inventoryStart,
        inventoryEnd: window.inventoryEnd,
        hotbarStart: window.hotbarStart,
        craftingResultSlot: window.craftingResultSlot,
        requiresConfirmation: false,
        selectedItem: null
    };
}

/* Why the server closed the connection, as one line of plain text. */
function reasonText(reason) {
    let text = null;
    try {
        text = plainText(reason);
    } catch (e) {
        text = null;
    }
    if (text === null || text === undefined) {
        try {
            text = typeof reason === 'string' ? reason : JSON.stringify(reason);
        } catch (e) {
            text = String(reason);
        }
    }
    return String(text).replace(/\s*\n\s*/g, ' ').trim();
}

/* Click a slot the way a player clicks a button in a menu: nothing is picked up, so
   nothing is claimed to have moved. mouseButton and mode as in the protocol
   (0, 0 = left click; 0, 1 = shift click; n, 2 = swap with hotbar slot n).
   windowId defaults to the open window, or the player's own inventory. */
function clickSlot(bot, slot, mouseButton = 0, mode = 0, windowId = null) {
    const state = states.get(bot);
    const id = windowId !== null && windowId !== undefined ? windowId : (bot.currentWindow ? bot.currentWindow.id : 0);
    try {
        bot._client.write('window_click', {
            windowId: id,
            stateId: state ? state.stateId : 0,
            slot: slot,
            mouseButton: mouseButton,
            mode: mode,
            changedSlots: [],
            cursorItem: undefined
        });
        return true;
    } catch (e) {
        debug(`Could not click slot ${slot}: ${e}`);
        return false;
    }
}

/* Type one line onto the sign the server opened (prices, hours, bank amounts) and
   close it. TPM calls this a moment after the click that asks for the sign, so wait
   briefly if the sign has not been announced yet. Never types on a stale sign. */
function writeSign(bot, line) {
    const state = states.get(bot);
    if (!state) return;
    const text = String(line).replace(/^"(.*)"$/, '$1');
    const started = Date.now();
    const attempt = () => {
        const sign = state.sign;
        if (sign && Date.now() - sign.at < 10000) {
            state.sign = null;
            try {
                bot._client.write('update_sign', {
                    location: sign.location,
                    isFrontText: sign.isFrontText,
                    text1: text,
                    text2: '^^^^^^^^^^^^^^^',
                    text3: '    Auction    ',
                    text4: '     hours     '
                });
            } catch (e) {
                debug(`Could not write the sign: ${e}`);
            }
            return true;
        }
        return false;
    };
    if (attempt()) return;
    const timer = setInterval(() => {
        if (attempt() || Date.now() - started > 3000) {
            clearInterval(timer);
            if (Date.now() - started > 3000) debug(`No sign opened, so "${text}" was not typed`);
        }
    }, 20);
}

/* The command behind a clickable chat message ("/viewauction ..."), or null. The click
   used to sit on the message as clickEvent.value; current versions send click_event with
   a command field, on the message or on one of its parts, and the slash is optional. */
function clickCommand(message) {
    const visit = (node, depth) => {
        if (!node || typeof node !== 'object' || depth > 8) return null;
        const event = node.click_event || node.clickEvent;
        if (event && typeof event === 'object') {
            const command = typeof event.command === 'string' ? event.command : event.value;
            if (typeof command === 'string' && command.trim()) return command.trim();
        }
        for (const key of ['extra', 'with']) {
            if (!Array.isArray(node[key])) continue;
            for (const part of node[key]) {
                const found = visit(part && part.json ? part.json : part, depth + 1);
                if (found) return found;
            }
        }
        return null;
    };
    let command = null;
    try {
        command = visit(message && message.json ? message.json : message, 0);
    } catch (e) {
        command = null;
    }
    if (!command) return null;
    return command.startsWith('/') ? command : '/' + command;
}

/* One line that says what a menu looks like: its title and the named items in it.
   Written to the log when a menu is not what TPM expected, so that the difference can
   be seen without standing next to the bot. */
function describeWindow(window, limit = 14) {
    try {
        if (!window || !Array.isArray(window.slots)) return 'no menu open';
        const end = typeof window.inventoryStart === 'number' ? window.inventoryStart : window.slots.length;
        const parts = [];
        for (let slot = 0; slot < end && parts.length < limit; slot++) {
            const item = window.slots[slot];
            if (!item) continue;
            const tag = nbtOf(item);
            const name = withoutCodes((tag && tag.value.display.value.Name && tag.value.display.value.Name.value) || '').trim();
            if (!name) continue;        // unnamed filler panes say nothing
            parts.push(`${slot}=${item.name} "${name.slice(0, 40)}"`);
        }
        return `"${windowTitle(window.title)}": ${parts.join(' | ') || 'nothing named'}`;
    } catch (e) {
        return `a menu that could not be read (${e})`;
    }
}

/* Where an error was thrown ("RelistHandler.js:113:52"), for messages that otherwise only
   say what went wrong. Empty when that is not known. */
function whereThrown(e) {
    try {
        const lines = String((e && e.stack) || '').split('\n').slice(1);
        for (const line of lines) {
            const match = line.match(/([\w.-]+\.js:\d+:\d+)\)?\s*$/);
            if (match && !line.includes('node:') && !line.includes('node_modules')) return match[1];
        }
    } catch (ignored) {
        // not worth a second error
    }
    return '';
}

/* An item in the shape mineflayer wrote it out on 1.8 (with the tag as .nbt). */
function legacyItem(item) {
    if (!item) return null;
    return {
        type: item.type,
        count: item.count,
        metadata: item.metadata || 0,
        nbt: nbtOf(item),
        name: item.name,
        displayName: item.displayName,
        stackSize: item.stackSize,
        slot: item.slot
    };
}

/* An item's data exactly as it arrived, for a recording of a menu (Recorder.js) ... */
function rawItem(item) {
    return { components: Array.isArray(item.components) ? item.components : null, legacy: item.nbt || null };
}

/* ... and a recorded item back into the shape mineflayer hands out, for the checks in test/. */
function itemFromRaw(entry, slot) {
    return {
        type: entry.type === undefined || entry.type === null ? 1 : entry.type, count: Number(entry.count) || 1, metadata: entry.metadata || 0,
        nbt: entry.legacy || null, name: String(entry.name || ''), displayName: String(entry.name || ''), stackSize: 64, slot: slot,
        components: Array.isArray(entry.components) ? entry.components : []
    };
}

/* Say something or run a command. */
function sendChat(bot, text) {
    try {
        bot.chat(String(text));
        return true;
    } catch (e) {
        debug(`Could not send "${text}": ${e}`);
        return false;
    }
}

module.exports = { MINECRAFT_VERSION, setup, windowTitle, plainText, legacyText, isChat, itemKind, nbtOf, legacyWindow, reasonText, clickSlot, writeSign, sendChat, clickCommand, describeWindow, whereThrown, legacyItem, rawItem, itemFromRaw };
